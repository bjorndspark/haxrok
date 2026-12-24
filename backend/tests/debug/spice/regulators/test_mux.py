"""The mux's model probe: once per mux, from its best input, stepped when the
model doesn't start from a ramp."""

import pytest

from app.features.debug.spice.regulators.mux import probe_muxes, probed
from app.features.debug.spice.regulators.types import Mux
from app.features.debug.spice.runner import Run
from tests.debug.spice.regulators.fakes import (
    MUX_LIB,
    FakeRunner,
    ProbeRunner,
    _mux_files,
    _mux_status,
    _muxed,
    _muxed_tree,
    _probe_log,
    _status,
)


def test_the_probe_wraps_a_model_whose_input_draws_too_little():
    m = _mux_files()
    assert probed(m, Run(0, "", _probe_log(2e-3, 0.1))) == Mux(m, True, 0.02)
    assert probed(m, Run(0, "", _probe_log(0.1, 0.1))) == Mux(m, False, 1.0)
    assert probed(m, Run(0, "", _probe_log(0.0, 0.01))) == (
        "its model's output didn't come up in its probe run (10 mA of 100 mA)"
    )
    assert probed(m, Run(None, None, "")) == "its model's probe run timed out"
    assert probed(m, Run(1, None, "Error: unknown subckt: x")).startswith(
        "its model's probe run failed: "
    )


class StepOnlyRunner(FakeRunner):
    """Answers a mux's probe as TI's TPS2121 model runs: its output stays
    off from a ramped input and comes up from a stepped one (``stepped``
    False: from neither)."""

    def __init__(self, stepped: bool = True) -> None:
        super().__init__()
        self.stepped = stepped

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        title = netlist.splitlines()[0]
        if "model probe" in title:
            self.decks.append(netlist)
            up = self.stepped and " stepped," in title
            return Run(0, "", _probe_log(1e-4, 0.1 if up else 5e-5))
        return await super().transient(netlist, files)


async def test_each_mux_is_probed_once_from_its_best_input():
    runner = ProbeRunner()
    upload = {"tps2121.lib": MUX_LIB}
    got = await probe_muxes([_mux_status(), _status()], upload, _muxed(), _muxed_tree(), runner)
    assert set(got) == {"U3"} and isinstance(got["U3"], Mux)
    assert got["U3"].wrap and got["U3"].share == pytest.approx(0.01)
    (deck,) = runner.decks
    lines = deck.splitlines()
    # USB ranks above the fused battery's /IN2, which has no source of its own.
    assert lines[0] == "U3's model probe from VBUS at 5.000 V, 0.1 A"
    assert "Vsrc src 0 PWL(0 0 5e-05 5)" in lines and "Rprobe lo 0 50" in lines
    assert "XU3 vin n1 out out 0 TPS2121_TRANS" in lines
    assert "C7 0 n1 1e-05" in lines and "Rleak_n1 n1 0 1G" in lines
    assert "meas tran iout AVG i(vam_out) from=0.0008 to=0.001" in lines


async def test_a_mux_down_from_a_ramp_is_probed_again_stepped():
    runner = StepOnlyRunner()
    upload = {"tps2121.lib": MUX_LIB}
    got = await probe_muxes([_mux_status(), _status()], upload, _muxed(), _muxed_tree(), runner)
    mux = got["U3"]
    assert isinstance(mux, Mux) and mux.stepped and mux.wrap
    assert mux.share == pytest.approx(1e-3)
    ramped, stepped = runner.decks
    assert "Vsrc src 0 PWL(0 0 5e-05 5)" in ramped.splitlines()
    assert stepped.splitlines()[0] == "U3's model probe from VBUS at 5.000 V stepped, 0.1 A"
    assert "Vsrc src 0 PWL(0 5 5e-05 5)" in stepped.splitlines()


async def test_a_mux_down_from_a_step_too_keeps_the_ramps_reason():
    runner = StepOnlyRunner(stepped=False)
    upload = {"tps2121.lib": MUX_LIB}
    got = await probe_muxes([_mux_status(), _status()], upload, _muxed(), _muxed_tree(), runner)
    assert got["U3"] == "its model's output didn't come up in its probe run (0 mA of 100 mA)"
    assert len(runner.decks) == 2


async def test_a_failed_probe_is_not_run_again_stepped():
    class Failing(FakeRunner):
        async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
            self.decks.append(netlist)
            return Run(1, None, "Error: unknown subckt: x")

    runner = Failing()
    upload = {"tps2121.lib": MUX_LIB}
    got = await probe_muxes([_mux_status(), _status()], upload, _muxed(), _muxed_tree(), runner)
    assert isinstance(got["U3"], str) and got["U3"].startswith("its model's probe run failed")
    assert len(runner.decks) == 1
