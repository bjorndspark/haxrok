"""The regulator decks: each analysis's sources, loads and limits, the
start-up corners, and the ideal-switch twin of a run with a mux's model."""

import dataclasses
import re

import pytest

from app.core.config import settings
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.schemas import LimitFact
from app.features.debug.spice.regulators.decks import _FOR_TIME, _LINEAR_OPTIONS, _because, plan
from app.features.debug.spice.regulators.types import _SWITCHING_OPTIONS, Job, Mux, Skip
from tests.debug.spice.regulators.fakes import (
    ORBIT_SETUP,
    TPS_LIB,
    TPS_PINS,
    _chain_jobs,
    _fact,
    _files,
    _jobs,
    _mux_files,
    _muxed,
    _muxed_job,
    _muxed_tree,
    _orbit,
    _reading,
    _status,
    _tps_facts,
)


def test_the_startup_deck_ramps_the_input_and_switches_on_the_rated_load():
    (job,) = _jobs()
    deck = job.deck
    assert job.ref == "U15" and job.analysis == "startup"
    assert job.title == "U15 (TPS63802) start-up, vendor model"
    assert job.files == {"tps63802.lib": TPS_LIB}
    lines = deck.splitlines()
    assert lines[0] == job.title
    assert '.include "tps63802.lib"' in lines
    assert "Vsrc src 0 PWL(0 0 5e-05 3.6)" in lines  # the datasheet's typical input
    assert "Vam_in src vin 0" in lines  # the input's ammeter
    # 3.3 V at the rated 2 A, switched on once the output passes U16's
    # 1.7 V minimum supply (with 2 % of 3.3 V hysteresis).
    assert "Rload out lsw 1.65" in lines and "Sload lsw 0 out 0 hx_load" in lines
    assert ".model hx_load sw vt=1.634 vh=0.066 ron=0.01 roff=1e9" in lines
    assert job.limits.setup == ORBIT_SETUP.strip()
    # L1 and L2 are switch nodes: each goes through an ammeter from its net.
    assert "XU15 0 vin n1 0 sw_l1 sw_l2 0 n4 vin out TPS63802" in lines
    assert "Vam_l1 n2 sw_l1 0" in lines and "Vam_l2 n3 sw_l2 0" in lines
    assert "* vam_l2: into U15.6 (L2) on /L2" in lines
    for part in ("R7 out n1 1e+06", "R8 n1 0 100000", "L1 n2 n3 4.7e-07", "C13 out 0 2.2e-05"):
        assert part in lines
    assert "R6 out n4 100000" in lines  # the PG pull-up
    assert "C14 vin 0 1e-05" in lines
    # The MCU is the load resistor; its reset RC is kept and probed.
    assert "R9 out rst 10000" in lines and "C9 rst 0 1e-07" in lines
    assert not any(ln.startswith("XU16") for ln in lines)
    assert "Rleak_out out 0 1G" in lines and "Rleak_rst rst 0 1G" in lines
    # A switching model gets the study's solver settings and skips the
    # operating point; PG (n4) is probed, each ammeter's peak measured.
    assert _SWITCHING_OPTIONS in lines and _LINEAR_OPTIONS not in lines
    assert "save v(out) v(vin) v(rst) v(n4) i(vam_in) i(vam_l1) i(vam_l2)" in lines
    assert "tran 2.5e-07 0.0006495 uic" in lines  # the ramp, then 1.1 × (224 + 321) µs
    for a in ("in", "l1", "l2"):
        assert f"meas tran pk_{a} MAX i(vam_{a})" in lines
        assert f"meas tran nk_{a} MIN i(vam_{a})" in lines
    assert "wrdata out.txt v(out) v(vin) v(rst) v(n4)" in lines
    assert job.limits.reset == "U16.7 (NRST)" and job.limits.pg == "U15.8 (PG)"
    assert job.limits.probes == ("out", "vin", "rst", "n4")
    assert [s.name for s in job.limits.switches] == ["l1", "l2"]
    assert job.limits.switch_limit == 4  # no switch current limit: 2 × the rated 2 A
    assert job.limits.switch_label == "2× the rated 2 A, not cited"


def test_a_cited_switch_current_limit_sets_the_burst_limit():
    more = {"U15": [*_tps_facts(), _fact("Switch current limit", None, 4.0, 4.5, "A")]}
    (job,) = _jobs(**more)
    assert job.limits.switch_limit == 4.5
    assert job.limits.switch_label == "the switch current limit, p. 1"
    assert job.limits.lo == pytest.approx(3.267) and job.limits.hi == pytest.approx(3.333)
    assert (job.limits.over, job.limits.over_label) == (3.6, "U16 supply max")
    assert (job.limits.droop, job.limits.droop_label) == (1.7, "U16 supply min")


def _row(job: Job, name: str) -> tuple[str, str, str]:
    """The report's row called ``name``: value, source, where."""
    assert job.grounds is not None
    (row,) = [v for v in job.grounds.values if v.name == name]
    return row.value, row.source, row.where


def _switch_row(job: Job) -> tuple[str, str, str]:
    """The report's row for the switch current limit: value, source, where."""
    return _row(job, "Switch current limit")


def _at_source(volts: float, *limits: LimitFact) -> Job:
    """The start-up run from a ``volts`` source, with ``limits`` among U15's facts."""
    got = plan(
        _muxed(),
        _status(),
        _files(),
        _reading(U15=[*_tps_facts(), *limits]),
        ["startup"],
        _muxed_tree(battery=(volts, volts), battery_override=True),
    )
    assert isinstance(got, list), got
    return next(j for j in got if j.corner == "nominal")


_BOOST = _fact("Peak current limit, boost mode", 4, 5, 5.75, "A")
_BUCK = _fact("Peak current limit, buck mode", None, 3.8, None, "A")


def test_the_switch_current_limit_is_the_one_of_the_mode_the_regulator_runs_in():
    buck = _at_source(3.6, _BOOST, _BUCK)
    assert buck.limits.switch_limit == 3.8
    assert buck.limits.switch_label == "the buck switch current limit, p. 1"
    assert _switch_row(buck) == (
        "3.8 A",
        "datasheet",
        "U15's datasheet, p. 1: the buck limit, as the source (3.600 V) is above "
        "the output (3.300 V)",
    )
    boost = _at_source(3.0, _BOOST, _BUCK)
    assert boost.limits.switch_limit == 5.75
    assert _switch_row(boost)[2] == (
        "U15's datasheet, p. 1: the boost limit, as the source (3.000 V) is below "
        "the output (3.300 V)"
    )


def test_each_corner_takes_the_limit_of_its_own_source_voltage():
    got = plan(
        _muxed(),
        _status(),
        _files(),
        _reading(U15=[*_tps_facts(), _BOOST, _BUCK]),
        ["startup"],
        _muxed_tree(),  # 3.0 V to 4.2 V
    )
    assert isinstance(got, list)
    assert {j.corner: j.limits.switch_limit for j in got} == {
        "nominal": 3.8,
        "bench": 5.75,  # its input can sag below the output
        "min": 5.75,
        "max": 3.8,
    }


def test_a_dropout_sweep_takes_the_highest_limit_of_the_modes_it_goes_through():
    limits = {"U15": [*_tps_facts(dropout=True), _BUCK, _BOOST]}
    startup, dropout = _jobs(("startup", "dropout"), **limits)
    assert startup.limits.switch_limit == 3.8
    assert dropout.limits.switch_limit == 5.75
    assert dropout.limits.switch_label == "the boost switch current limit, p. 1"
    assert _switch_row(dropout) == (
        "5.75 A",
        "datasheet",
        "U15's datasheet, p. 1: boost, the highest limit, as the source (3.600 V) is above the "
        "output (3.300 V) and the input can fall below the output in this run",
    )


def test_a_switch_current_limit_of_another_mode_only_is_an_assumption():
    job = _at_source(3.6, _BOOST)
    assert job.limits.switch_limit == 5.75
    assert job.limits.switch_label == (
        "the boost switch current limit, p. 1; no buck limit among the datasheet facts"
    )
    assert _switch_row(job) == (
        "5.75 A",
        "assumption",
        "U15's datasheet, p. 1, gives the boost limit; no buck limit among U15's datasheet "
        "facts, and the source (3.600 V) is above the output (3.300 V)",
    )
    equal = _at_source(3.3, _BOOST, _BUCK)
    assert "no buck-boost limit" in equal.limits.switch_label
    assert _switch_row(equal)[2].endswith("the source (3.300 V) is equal to the output (3.300 V)")


def test_a_switch_current_limit_without_a_mode_holds_in_every_mode():
    every = _fact("Switch current limit", None, 4.0, 4.5, "A")
    for volts in (3.0, 3.3, 3.6):
        job = _at_source(volts, every)
        assert _switch_row(job) == ("4.5 A", "datasheet", "U15's datasheet, p. 1")
    # Before a limit for another mode, and after one for the mode it runs in.
    assert _at_source(3.6, _BOOST, every).limits.switch_limit == 4.5
    assert _at_source(3.6, every, _BUCK).limits.switch_limit == 3.8


def test_the_start_up_window_row_names_both_parts_of_the_window():
    (job,) = _jobs()
    # The source's 50 µs rise, then 1.1 × (224 + 321) µs.
    assert _row(job, "Start-up window") == (
        "650 µs",
        "datasheet",
        "the source's 50 µs rise + 1.1 × the start-up time, U15's datasheet, p. 1",
    )


def test_load_step_and_dropout_decks():
    jobs = _jobs(("startup", "load_step", "dropout"))
    assert [j.analysis for j in jobs] == ["startup", "load_step"]  # no dropout fact

    step = jobs[1]
    assert "Rload out 0 16.5" in step.deck  # 10 % of the rated current
    assert "Istep out 0 PWL(0 0 0.0006495 0 0.0006505 1.8)" in step.deck
    assert step.limits.t_event == pytest.approx(649.5e-6)
    assert step.limits.stop == pytest.approx(799.5e-6)
    assert step.title == "U15 (TPS63802) load step to 2000 mA, vendor model"

    (drop,) = _jobs(("dropout",), dropout=True)
    vend = 3.3 * 0.99 * 0.9
    assert f"Vsrc src 0 PWL(0 0 5e-05 3.6 0.0006495 3.6 0.0011495 {vend:g})" in drop.deck
    assert drop.limits.vin_end == pytest.approx(vend) and drop.limits.dropout == 0.2


def test_downstream_supply_defaults_to_nominal_ten_percent():
    reading = _reading()
    reading = dataclasses.replace(reading, limits={"U15": _tps_facts()})
    got = plan(_orbit(), _status(), _files(), reading, ["startup"])
    assert isinstance(got, list)
    lim = got[0].limits
    assert lim.over == pytest.approx(3.63) and lim.over_label == "nominal +10 %"
    assert lim.droop == pytest.approx(2.97) and lim.droop_label == "nominal −10 %"


def test_regulators_that_cant_be_set_up_are_skipped_with_the_reason():
    def skip(design=None, status=None, files=None, reading=None) -> str:
        got = plan(
            design or _orbit(),
            status or _status(),
            files or _files(),
            reading or _reading(),
            ["startup"],
        )
        assert isinstance(got, Skip)
        return got.reason

    no_current = _reading()
    no_current = dataclasses.replace(
        no_current, limits={"U15": [f for f in _tps_facts() if "current" not in f.parameter]}
    )
    assert skip(reading=no_current) == (
        "the datasheet facts give no rated output current and its rail has no budget"
    )
    assert skip(files=_files([*TPS_PINS, "SYNC"])) == (
        "its model's pin SYNC has no pin of that name on U15"
    )
    assert skip(status=_status(reason="Its parameters are set by the schematic.")) == (
        "its model needs parameters the schematic sets"
    )

    renamed = _orbit()
    renamed.nets["/VREG"] = renamed.nets.pop("+3.3V")
    assert skip(design=Design(renamed.parts, renamed.nets)) == (
        "its output net /VREG doesn't name a voltage"
    )

    gated = _orbit()
    gated.nets["+BATT"] = [n for n in gated.nets["+BATT"] if n.pin != "2"]
    gated.nets["/EN"] = [Node("U15", "2", "EN"), Node("U16", "9", "PA0")]
    assert skip(design=Design(gated.parts, gated.nets)) == "its EN is driven by U16"


def test_startup_runs_at_nominal_bench_min_and_max():
    jobs = _chain_jobs(_muxed_tree(), ["startup", "load_step"], corner=None)
    assert [(j.analysis, j.corner) for j in jobs] == [
        ("startup", "nominal"),
        ("load_step", "nominal"),
        ("startup", "bench"),
        ("startup", "min"),
        ("startup", "max"),
    ]
    _, _, bench, lo, hi = jobs
    assert bench.title == (
        "U15 (TPS63802) start-up from VBAT on a 1 A current-limited supply (assumed), vendor model"
    )
    assert (
        lo.title == "U15 (TPS63802) start-up from VBAT at min 3.000 V, C and L −20 %, vendor model"
    )
    assert (
        hi.title == "U15 (TPS63802) start-up from VBAT at max 4.200 V, C and L −20 %, vendor model"
    )
    assert "Vsrc src 0 PWL(0 0 5e-05 3)" in lo.deck and "Vsrc src 0 PWL(0 0 5e-05 4.2)" in hi.deck
    assert (lo.limits.vin, hi.limits.vin) == (3.0, 4.2)
    assert lo.limits.setup == (
        "From the battery VBAT at 3.000 V (its min), as an ideal source through F1 (1A) as "
        "an ideal wire, U3 (TPS2121) as an ideal switch; load the rated 2000 mA, no budget "
        "for +3.3V; ceramic C and L −20 %."
    )


def test_the_bench_supply_is_an_ideal_source_behind_a_smooth_current_limit():
    (bench,) = _chain_jobs(_muxed_tree(), corner="bench")
    lines = bench.deck.splitlines()
    assert "Vsrc sup 0 PWL(0 0 5e-05 3.6)" in lines
    assert "Bbench sup src I=1*tanh((v(sup)-v(src))/0.05)" in lines
    assert "Vam_in src c0 0" in lines  # the ammeter still reads what it gives
    assert bench.limits.setup.startswith(
        "From the battery VBAT at 3.600 V (the middle of 3.000 V–4.200 V), "
        "as a 1 A current-limited supply (assumed) through F1"
    )
    # Without a chain, the regulator's own input is the bench supply's.
    (alone,) = _jobs(corner="bench")
    assert alone.limits.setup.startswith(
        "From a 1 A current-limited 3.600 V supply (assumed) on +BATT"
    )


def test_the_bench_limit_is_config(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "BENCH_CURRENT_LIMIT_A", 0.5)
    (bench,) = _jobs(corner="bench")
    assert "Bbench sup src I=0.5*tanh((v(sup)-v(src))/0.025)" in bench.deck
    assert "on a 0.5 A current-limited supply (assumed)" in bench.title


def test_min_and_max_derate_ceramic_c_and_l_but_not_a_polarized_cap():
    d = _muxed()
    parts = {**d.parts, "C13": Part("C13", "22u", "Device:C_Polarized", "")}
    design = Design(parts, d.nets)
    jobs = {
        j.corner: j.deck.splitlines()
        for j in _chain_jobs(_muxed_tree(), design=design, corner=None)
    }
    for corner in ("nominal", "bench"):
        assert "L1 n2 n3 4.7e-07" in jobs[corner] and "C14 vin 0 1e-05" in jobs[corner]
        assert "C9 rst 0 1e-07" in jobs[corner]
    for corner in ("min", "max"):
        assert "L1 n2 n3 3.76e-07" in jobs[corner]
        assert "C14 vin 0 8e-06" in jobs[corner] and "C7 0 c1 8e-06" in jobs[corner]
        assert "C9 rst 0 8e-08" in jobs[corner]  # the reset RC's too
        assert "C13 out 0 2.2e-05" in jobs[corner]  # polarized: no DC-bias derating


def test_a_source_with_one_voltage_has_no_min_or_max():
    tree = _muxed_tree(battery=(4.8, 4.8), battery_override=True)
    assert [j.corner for j in _chain_jobs(tree, corner=None)] == ["nominal", "bench"]
    assert [j.corner for j in _jobs(corner=None)] == ["nominal", "bench"]  # no chain


def test_a_mux_that_starts_only_from_a_step_steps_the_chains_source():
    got = plan(
        _muxed(),
        _status(),
        _files(),
        _reading(),
        ["startup"],
        _muxed_tree(),
        {"U3": Mux(_mux_files(), wrap=True, share=0.02, stepped=True)},
    )
    assert isinstance(got, list) and {j.corner for j in got} == {"nominal", "bench", "min", "max"}
    for job in (j for j in got if j.corner != "bench"):
        # Held at the corner's voltage from 0 s.
        vsrc = next(ln for ln in job.deck.splitlines() if ln.startswith("Vsrc"))
        assert re.fullmatch(r"Vsrc src 0 PWL\(0 (\S+) 5e-05 \1\)", vsrc), vsrc
        assert (
            "TPS2121_TRANS, its load current drawn from its input (the model draws 2 % of it "
            "there), the source stepped on at 0 s (the model doesn't start from a ramp); load"
        ) in job.limits.setup
    nominal = next(j for j in got if j.corner == "nominal")
    assert "Vsrc src 0 PWL(0 3.6 5e-05 3.6)" in nominal.deck.splitlines()
    # A stepped source has no rise, though the window keeps its 50 µs.
    assert _row(nominal, "Start-up window")[2].startswith("a fixed 50 µs + 1.1 × the start-up time")
    # Behind the bench supply's limit: ramped, and the mux an ideal switch.
    bench = next(j for j in got if j.corner == "bench")
    assert "Vsrc sup 0 PWL(0 0 5e-05 3.6)" in bench.deck.splitlines()
    assert "V_sw_U3 c1 vin 0" in bench.deck.splitlines()
    assert (
        "U3 (TPS2121) as an ideal switch (its model starts only from a stepped input, and "
        "the supply's limit ramps it)"
    ) in bench.limits.setup


def test_a_run_with_a_mux_model_carries_its_ideal_switch_twin():
    job = _muxed_job(Mux(_mux_files(), wrap=True, share=0.02))
    assert job.ideal is not None and job.ideal.ideal is None
    assert '.include "tps2121.lib"' not in job.ideal.deck
    assert any(ln.startswith("V_sw_U3") for ln in job.ideal.deck.splitlines())
    assert f"U3 (TPS2121) as an ideal switch ({_FOR_TIME})" in job.ideal.limits.setup
    because = _because(job.ideal, "a reason")
    assert "as an ideal switch (a reason)" in because.limits.setup
    # Already an ideal switch: nothing to fall back to.
    assert _muxed_job("its model didn't load").ideal is None
