"""Running the regulator decks: the order, the with-fix runs and the time
budget, on fake runners; then toy models in the real ngspice, skipped when
it isn't installed."""

import dataclasses
import itertools
import shutil

import pytest

from app.features.debug.circuit import pins, roles
from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.kicad.design import Design, Node
from app.features.debug.schemas import PowerPart, PowerTree, Simulation, WiringFix
from app.features.debug.spice.ngspice import Ngspice
from app.features.debug.spice.regulators.decks import _LINEAR_OPTIONS
from app.features.debug.spice.regulators.mux import probe_muxes
from app.features.debug.spice.regulators.run import _fixed, _queued, simulate
from app.features.debug.spice.regulators.types import Fixed, Mux
from app.features.debug.spice.runner import Run
from tests.debug.spice.regulators.fakes import (
    MUX_LIB,
    TPS_LIB,
    FakeRunner,
    ProbeRunner,
    _chain_jobs,
    _design,
    _fact,
    _mux_files,
    _mux_status,
    _muxed,
    _muxed_job,
    _muxed_tree,
    _orbit,
    _rail,
    _reading,
    _status,
)

needs_ngspice = pytest.mark.skipif(shutil.which("ngspice") is None, reason="ngspice not installed")


async def test_simulate_yields_skips_first_then_each_verdict():
    design = _orbit()
    design.nets["/VREG"] = [Node("U17", "3", "VOUT")]
    design.nets["+BATT"].append(Node("U17", "1", "VIN"))
    design.nets["GND"].append(Node("U17", "2", "GND"))
    design = Design(design.parts, design.nets)
    upload = {
        "tps63802.lib": TPS_LIB,
        "ldo.lib": b".SUBCKT LDO1 VIN GND VOUT\nR1 VIN VOUT 1\n.ENDS\n",
    }
    statuses = [
        _status(),
        _status("U17", "LDO1", file="ldo.lib"),
        _status("U18", loads=False),  # never loaded: not simulated at all
    ]
    runner = FakeRunner()
    sims = [
        s
        async for s in simulate(
            statuses, upload, design, _reading(), ["startup", "load_step"], runner
        )
    ]
    # vm1 start-up and vm2 load step at nominal, vm3 start-up from the bench.
    assert [(s.id, s.ref, s.verdict) for s in sims] == [
        ("vm4", "U17", "skipped"),
        ("vm1", "U15", "passed"),
        ("vm3", "U15", "passed"),
    ]
    assert "/VREG doesn't name a voltage" in sims[0].text
    assert len(runner.decks) == 3  # the load step ran but ngspice "wasn't there"

    assert [s async for s in simulate(statuses, upload, design, _reading(), [], runner)] == []


def _l2_shorted() -> Design:
    """The orbit board with L2 drawn onto its own output, as the
    orbit-l2-shorted eval case and the private board have it."""
    design = _orbit()
    nets = {k: v for k, v in design.nets.items() if k != "/L2"}
    nets["+3.3V"] = [*nets["+3.3V"], Node("U15", "6", "L2"), Node("L1", "2", "")]
    return Design(design.parts, nets)


async def test_a_fixed_finding_runs_its_chain_again_with_the_fix():
    design = _l2_shorted()
    [finding] = pins.lookup(design).findings
    assert finding.fix is not None and finding.fix.pins == ["U15.6", "L1.2"]
    fixed = Fixed(finding.id, finding.fix, roles.apply_fix(design, finding.fix), None)
    runner = FakeRunner()
    sims = [
        s
        async for s in simulate(
            [_status()],
            {"tps63802.lib": TPS_LIB},
            design,
            _reading(),
            ["startup"],
            runner,
            None,
            [fixed],
        )
    ]
    # Nominal (vm1) and bench (vm2) as built, each again with the fix.
    built, bench, with_fix, bench_fix = sorted(sims, key=lambda s: s.id)
    assert (built.id, built.fix_of, built.finding) == ("vm1", None, None)
    assert (with_fix.id, with_fix.fix_of, with_fix.finding) == ("vm3", "vm1", "wf1")
    assert (bench_fix.id, bench_fix.fix_of) == ("vm4", "vm2")
    assert with_fix.title == f"{built.title}, with wf1's fix"
    assert bench_fix.title == f"{bench.title}, with wf1's fix"
    # Queued nominal before bench, each as built before its fix. As built
    # the L2 ammeter sits on the output; with the fix, on its own net.
    assert ["Vsrc sup" in d for d in runner.decks] == [False, False, True, True]
    assert ["Vam_l2 out sw_l2 0" in d for d in runner.decks] == [True, False, True, False]


async def test_a_fix_elsewhere_doesnt_run_again():
    design = _orbit()
    fix = WiringFix(
        pins=["U9.3", "L4.2"], leaves="/SW9", joins="Net-(U9-SW)", new_net=True, text=""
    )
    fixed = Fixed("wf1", fix, design, None)
    sims = [
        s
        async for s in simulate(
            [_status()],
            {"tps63802.lib": TPS_LIB},
            design,
            _reading(),
            ["startup"],
            FakeRunner(),
            None,
            [fixed],
        )
    ]
    assert [s.id for s in sims] == ["vm1", "vm2"]  # nominal and bench, no fix


def test_runs_queue_by_corner_each_as_built_before_its_fix():
    planned = _chain_jobs(_muxed_tree(), corner=None)
    jobs = [(f"vm{k}", j) for k, j in enumerate(planned, 1)]
    fixes = [
        (f"vm{k}", dataclasses.replace(j, fix_of=i)) for k, (i, j) in enumerate(jobs, len(jobs) + 1)
    ]
    queued = _queued([*reversed(jobs), *fixes])
    assert [(i, j.corner, j.fix_of) for i, j in queued] == [
        ("vm1", "nominal", None),
        ("vm5", "nominal", "vm1"),
        ("vm2", "bench", None),
        ("vm6", "bench", "vm2"),
        ("vm3", "min", None),
        ("vm7", "min", "vm3"),
        ("vm4", "max", None),
        ("vm8", "max", "vm4"),
    ]


async def test_a_run_still_queued_when_the_budget_is_spent_is_skipped():
    design = _l2_shorted()
    [finding] = pins.lookup(design).findings
    assert finding.fix is not None
    fixed = Fixed(finding.id, finding.fix, roles.apply_fix(design, finding.fix), None)
    ticks = itertools.chain([0.0, 0.0, 300.0], itertools.repeat(600.0))  # start, vm1, vm3, …
    runner = FakeRunner()
    sims = [
        s
        async for s in simulate(
            [_status()],
            {"tps63802.lib": TPS_LIB},
            design,
            _reading(),
            ["startup"],
            runner,
            None,
            [fixed],
            budget_s=600,
            clock=lambda: next(ticks),
        )
    ]
    got = {s.id: s for s in sims}
    assert len(runner.decks) == 2  # nominal as built and with the fix
    assert (got["vm1"].verdict, got["vm3"].verdict) == ("passed", "passed")
    assert (got["vm2"].verdict, got["vm4"].verdict) == ("skipped", "skipped")
    assert got["vm4"].fix_of == "vm2" and got["vm4"].finding == "wf1"  # still paired
    assert got["vm2"].title.endswith("current-limited supply (assumed), vendor model")
    assert got["vm2"].text == (
        "Not simulated: over the time budget (10 min for all of a request's vendor-model runs)."
    )


@needs_ngspice
async def test_a_toy_regulator_starts_up_in_real_ngspice():
    design = _design(
        {"U1": "TOYREG", "C1": "10u"},
        {
            "+5V": ["U1.1(VIN)", "U1.3(EN)"],
            "+3V3": ["U1.4(VOUT)", "C1.1"],
            "GND": ["U1.2(GND)", "C1.2"],
        },
    )
    upload = {
        "toy.lib": b".SUBCKT TOYREG VIN GND EN VOUT\n"
        b"B1 INT GND V=min(V(VIN,GND), 3.3)\n"
        b"RS INT VOUT 0.01\n"
        b".ENDS\n"
    }
    reading = DatasheetReading(
        limits={
            "U1": [
                _fact("Output current", None, None, 0.5, "A"),
                _fact("Start-up time", None, 100, None, "µs"),
            ]
        }
    )
    status = _status("U1", "TOYREG", value="TOYREG", status="ngspice", file="toy.lib")
    sim, bench = sorted(
        [
            s
            async for s in simulate(
                [status], upload, design, reading, ["startup"], Ngspice(timeout_s=60)
            )
        ],
        key=lambda s: s.id,
    )
    assert sim.verdict == "passed", sim.text
    # The bench supply's behavioural current limit runs in ngspice too.
    assert bench.verdict == "passed", bench.text
    assert "Bbench sup src I=1*tanh((v(sup)-v(src))/0.05)" in bench.deck
    assert sim.t_unit == "µs" and sim.t[-1] == pytest.approx(160)
    assert sim.v[-1] == pytest.approx(3.3, abs=0.01)
    # No switch-node pin: the linear solver settings, the operating point solved.
    assert _LINEAR_OPTIONS in sim.deck and " uic" not in sim.deck
    assert "meas tran pk_in MAX i(vam_in)" in sim.deck


async def test_simulate_puts_the_probed_mux_in_the_chain():
    runner = ProbeRunner()
    sims = [
        s
        async for s in simulate(
            [_mux_status(), _status()],
            {"tps2121.lib": MUX_LIB, "tps63802.lib": TPS_LIB},
            _muxed(),
            _reading(),
            ["startup"],
            runner,
            _muxed_tree(),
        )
    ]
    assert sims and all(s.ref == "U15" for s in sims)
    chain = [d for d in runner.decks if "model probe" not in d.splitlines()[0]]
    assert chain and all("FU3 c1 0 Vsense_U3 1" in d for d in chain)


@needs_ngspice
async def test_a_toy_mux_that_draws_nothing_is_wrapped_and_the_source_sees_the_load():
    design = _design(
        {"U1": "TOYREG", "U2": "TOYMUX", "C1": "10u", "C2": "1u"},
        {
            "VBUS": ["U2.1(IN1)"],
            "/IN2": ["U2.2(IN2)"],
            "+SYS": ["U2.3(OUT)", "U1.1(VIN)", "U1.3(EN)", "C2.1"],
            "+3V3": ["U1.4(VOUT)", "C1.1"],
            "GND": ["U1.2(GND)", "U2.4(GND)", "C1.2", "C2.2"],
        },
    )
    upload = {
        # A linear regulator: its load current drawn from VIN.
        "toy.lib": b".SUBCKT TOYREG VIN GND EN VOUT\n"
        b"B1 INT GND V=min(V(VIN,GND), 3.3)\n"
        b"VS INT X 0\n"
        b"RS X VOUT 0.01\n"
        b"F1 VIN GND VS 1\n"
        b".ENDS\n",
        # The output follows the higher input without drawing from it.
        "mux.lib": b".SUBCKT TOYMUX IN1 IN2 OUT GND\n"
        b"B1 INT GND V=max(V(IN1,GND), V(IN2,GND))\n"
        b"RS INT OUT 0.01\n"
        b".ENDS\n",
    }
    tree = PowerTree(
        rails=[
            _rail("VBUS", 5.0, 5.0, source="usb"),
            _rail("+SYS", 5.0, 5.0, fed_by=["U2"]),
            _rail("+3V3", 3.3, 3.3, fed_by=["U1"]),
        ],
        parts=[
            PowerPart(
                ref="U2", value="TOYMUX", kind="switch", inputs=["VBUS", "/IN2"], output="+SYS"
            ),
            PowerPart(ref="U1", value="TOYREG", kind="regulator", inputs=["+SYS"], output="+3V3"),
        ],
    )
    reading = DatasheetReading(
        limits={
            "U1": [
                _fact("Output current", None, None, 0.5, "A"),
                _fact("Start-up time", None, 100, None, "µs"),
            ]
        }
    )
    reg = _status("U1", "TOYREG", value="TOYREG", status="ngspice", file="toy.lib")
    mux = _status("U2", "TOYMUX", value="TOYMUX", status="ngspice", file="mux.lib")
    ngspice = Ngspice(timeout_s=60)
    probed = await probe_muxes([mux, reg], upload, design, tree, ngspice)
    assert isinstance(probed["U2"], Mux) and probed["U2"].wrap, probed
    assert abs(probed["U2"].share) < 0.01
    sims = [
        s async for s in simulate([mux, reg], upload, design, reading, ["startup"], ngspice, tree)
    ]
    sim = next(s for s in sims if s.id == "vm1")
    assert sim.verdict == "passed", sim.text
    assert "FU2 c0 0 Vsense_U2 1" in sim.deck.splitlines()
    # Through the F-source the source sees C1 charging (1e5 V/s on 10 µF),
    # the 0.5 A load and C2: about 1.6 A. Without it, only C2's 0.1 A.
    (peak,) = [p for p in sim.peaks if p.name == "in"]
    assert peak.a == pytest.approx(1.6, rel=0.1), sim.peaks


class TimedRunner(ProbeRunner):
    """``ProbeRunner`` on a fake clock: a run with the mux's model takes
    ``model_s``, one without it ``ideal_s``; ``timeout`` answers a model's
    run as stopped for taking too long."""

    def __init__(self, model_s: float, ideal_s: float = 50.0, timeout: bool = False) -> None:
        super().__init__()
        self.now, self.model_s, self.ideal_s, self.timeout = 0.0, model_s, ideal_s, timeout

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        if "model probe" in netlist.splitlines()[0]:
            return await super().transient(netlist, files)
        model = "FU3 " in netlist
        self.now += self.model_s if model else self.ideal_s
        if model and self.timeout:
            self.decks.append(netlist)
            return Run(None, None, "")
        return await super().transient(netlist, files)


async def _timed(runner: TimedRunner, budget_s: float) -> list[Simulation]:
    sims = [
        s
        async for s in simulate(
            [_mux_status(), _status()],
            {"tps2121.lib": MUX_LIB, "tps63802.lib": TPS_LIB},
            _muxed(),
            _reading(),
            ["startup"],
            runner,
            _muxed_tree(),
            budget_s=budget_s,
            clock=lambda: runner.now,
        )
    ]
    return sorted(sims, key=lambda s: s.id)


def _with_model(runner: TimedRunner) -> list[str]:
    """Each chain deck's corner, marked by whether the mux's model was in."""
    return [
        ("model " if "FU3 " in d else "ideal ") + d.splitlines()[0].split(" from ")[-1]
        for d in runner.decks
        if "model probe" not in d.splitlines()[0]
    ]


async def test_the_min_and_max_runs_get_the_mux_model_when_it_fits():
    runner = TimedRunner(model_s=400)
    sims = await _timed(runner, budget_s=3000)
    # nominal and bench first (800 s); min then max still fit at 400 s each.
    assert [d.split()[0] for d in _with_model(runner)] == ["model"] * 4
    assert len(sims) == 4 and all(s.verdict == "passed" for s in sims)


async def test_the_min_and_max_runs_fall_back_to_the_ideal_switch_saying_why():
    runner = TimedRunner(model_s=400)
    sims = await _timed(runner, budget_s=1000)
    # After 800 s, a 400 s model run (and the other corner's 50 s) leaves
    # 1025 s: over the 1000 s; each corner then fits as an ideal switch.
    assert [d.split()[0] for d in _with_model(runner)] == ["model", "model", "ideal", "ideal"]
    assert [s.verdict for s in sims] == ["passed"] * 4
    why = "its model's runs take"
    assert [why in s.text for s in sims] == [False, False, True, True]
    assert "more than what's left of the 16.6667 min time budget" in sims[3].text


async def test_a_mux_model_run_that_times_out_runs_again_as_an_ideal_switch():
    runner = TimedRunner(model_s=900, timeout=True)
    sims = await _timed(runner, budget_s=3000)
    marks = [d.split()[0] for d in _with_model(runner)]
    # nominal and bench time out and run again; min and max go straight to
    # the ideal switch.
    assert marks == ["model", "ideal", "model", "ideal", "ideal", "ideal"]
    assert [s.verdict for s in sims] == ["passed"] * 4
    assert "as an ideal switch (its model's run timed out after 900 s)" in sims[0].text
    assert "its model's run at another corner timed out after 900 s" in sims[2].text


async def test_the_min_and_max_runs_dont_wait_on_a_measurement_that_never_comes():
    runner = TimedRunner(model_s=400)
    # The budget is spent by nominal: bench is skipped unmeasured, and min
    # and max, waiting on a measurement, are skipped rather than left hanging.
    sims = await _timed(runner, budget_s=300)
    assert [d.split()[0] for d in _with_model(runner)] == ["model"]
    assert [s.verdict for s in sims] == ["passed", "skipped", "skipped", "skipped"]


def test_the_ideal_twin_of_a_run_with_a_fix_is_labelled_as_one():
    job = _fixed(_muxed_job(Mux(_mux_files(), True, 0.01)), "a title", "vm1", "wf1")
    assert job.ideal is not None and job.ideal.grounds is not None
    assert (job.ideal.title, job.ideal.fix_of, job.ideal.finding) == ("a title", "vm1", "wf1")
    assert "has wf1's fix; vm1 is the run as built" in job.ideal.grounds.why


async def test_a_dropout_run_without_a_dropout_voltage_is_skipped_saying_why():
    runner = FakeRunner()
    given = ([_status()], {"tps63802.lib": TPS_LIB}, _orbit())
    sims = [s async for s in simulate(*given, _reading(), ["dropout"], runner)]
    assert [(s.id, s.ref, s.verdict) for s in sims] == [("vm1", "U15", "skipped")]
    assert "no dropout voltage" in sims[0].text and runner.decks == []
    cited = [s async for s in simulate(*given, _reading(dropout=True), ["dropout"], runner)]
    assert [s.verdict for s in cited] != ["skipped"] and len(runner.decks) == 1
