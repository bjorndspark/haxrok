"""The RC simulations (``rc``): I2C lines and RC delays, from a steady rail
and from a regulator's ramp. ngspice is faked."""

import pytest

from tests.debug.fakes import (
    FakeSpice,
    _design,
    _ldo_reading,
    _ramped,
    _rc_design,
    _regulated_rc_design,
    _simulated,
    _vbus_i2c,
)


async def test_a_flagged_i2c_line_gets_a_simulated_rise():
    design = _vbus_i2c()
    fake = FakeSpice()
    calcs, sims = await _simulated(design, fake)
    sda = next(c for c in calcs if "SDA" in c.text)
    scl = next(c for c in calcs if "SCL" in c.text)
    assert sda.flagged and not scl.flagged
    assert len(fake.decks) == 1  # only the flagged line runs

    deck = fake.decks[0]
    assert "Vpull rail 0 DC 5" in deck and "Rpull rail sda 4700" in deck
    assert "Cbus sda 0 3e-11 IC=0" in deck  # 2 IC pins x 10 pF + 10 pF trace
    assert "tran " in deck and " uic" in deck and "wrdata out.txt v(sda)" in deck

    (sim,) = sims
    assert (sim.id, sim.calc_id, sim.deck) == ("sim1", sda.id, deck)
    assert sim.title == "I²C SDA rising after release" and sim.t_unit == "ns"
    assert [(lv.v, lv.danger) for lv in sim.levels] == [(5.0, False), (3.6, True)]
    assert len(sim.t) == len(sim.v) <= 202 and sim.v[0] == 0
    # 30→70 % of an RC is ln(7/3)·RC = 0.847 × 141 ns.
    assert "Rise time 30→70% is 119 ns" in sim.text
    assert "3.3 V supply + 0.3 V" in sim.text
    # What a what-if needs to rebuild the deck; the bus C is an estimate, no part.
    assert sim.circuit is not None
    assert sim.circuit.model_dump() == {
        "kind": "i2c",
        "net": "SDA",
        "r_ohm": 4700,
        "c_farad": pytest.approx(30e-12),
        "v_rail": 5.0,
        "v_supply": 3.3,
        "r_ref": "R1",
        "c_ref": None,
        "ramp": None,
    }


async def test_an_rc_delay_gets_a_simulated_rise_in_milliseconds():
    fake = FakeSpice()
    calcs, (sim,) = await _simulated(_rc_design(), fake)
    rc = next(c for c in calcs if c.kind == "rc_delay")
    (deck,) = fake.decks
    assert "Rpull rail pin 10000" in deck and "Cbus pin 0 1e-06 IC=0" in deck

    assert sim.calc_id == rc.id and sim.title == "EN rising through its RC delay"
    assert sim.t_unit == "ms" and sim.t[-1] == pytest.approx(50)
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "63% 2.09 V"]
    assert not any(lv.danger for lv in sim.levels)
    assert "after 10 ms" in sim.text and "R×C = 10 ms" in sim.text
    assert sim.circuit is not None
    assert (sim.circuit.kind, sim.circuit.r_ref, sim.circuit.c_ref) == ("rc_delay", "R1", "C1")
    assert (sim.circuit.r_ohm, sim.circuit.c_farad, sim.circuit.v_rail) == (10_000, 1e-6, 3.3)


def test_only_a_regulator_output_feeds_a_rail():
    from app.features.debug.spice.regulators.cut import regulator_of

    assert regulator_of(_regulated_rc_design(), "+3V3") == "U2"
    # The ESP32's VDD pin is on +3V3 too, but it's no output; +5V has no regulator.
    assert regulator_of(_rc_design(), "+3V3") is None
    assert regulator_of(_regulated_rc_design(), "+5V") is None
    assert regulator_of(_regulated_rc_design(), "nowhere") is None
    # A buck's rail is past its inductor: LX -> L1 -> +3V3 (rust-board's SY8088).
    buck = _design(
        {"U2": ("SY8088", "x:y"), "L1": ("2.2u", "Device:L"), "R1": ("10k", "Device:R")},
        {
            "+5V": ["U2.4(IN)", "U2.1(EN)"],
            "SW": ["U2.3(LX)", "L1.1"],
            "+3V3": ["L1.2", "R1.1"],
            "GND": ["U2.2(GND)"],
        },
    )
    assert regulator_of(buck, "+3V3") == "U2"
    assert regulator_of(buck, "SW") is None


async def test_a_regulated_en_rc_ramps_its_rail_and_passes_when_it_releases_late():
    fake = FakeSpice()
    sim = await _ramped(_regulated_rc_design(), _ldo_reading(1000), fake)
    (deck,) = fake.decks
    # The rail rises linearly from 0 V over the 1 ms start-up time; the run
    # lasts the ramp plus 5 RC.
    assert "Vpull rail 0 PWL(0 0 0.001 3.3)" in deck and "DC" not in deck
    assert "rail ramping up over 1 ms" in deck.splitlines()[0]
    assert sim.title == "EN rising as U2's rail ramps up"
    assert sim.t_unit == "ms" and sim.t[-1] == pytest.approx(51)
    assert sim.verdict == "passed"
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "band 3.23 V", "release 2.31 V"]
    assert "ramps from 0 to 3.3 V over 1 ms (U2's start-up time)" in sim.text
    # R×C = 10 ms, ten times the ramp: EN lags the rail by far.
    assert "releases (0.7 × 3.3 = 2.31 V) at 12" in sim.text
    assert "the rail is in band (≥ 3.23 V, ±2 %) at 980 µs" in sim.text
    assert sim.text.endswith("The pin releases after the rail is in band.")
    assert sim.circuit is not None and sim.circuit.ramp is not None
    assert sim.circuit.ramp.model_dump() == {
        "regulator": "U2",
        "t_s": pytest.approx(1e-3),
        "accuracy": pytest.approx(0.02),
        "accuracy_cited": True,
    }


async def test_a_small_en_capacitor_releases_before_the_rail_is_in_band():
    sim = await _ramped(_regulated_rc_design("1n"), _ldo_reading(1000), FakeSpice())
    # R×C = 10 µs: EN follows the ramp and passes 2.31 V at about 0.71 ms,
    # while the rail is in band only at 0.98 ms.
    assert sim.verdict == "flagged"
    assert "releases (0.7 × 3.3 = 2.31 V) at 710 µs" in sim.text
    assert "before the rail is in band: the IC may start on a low supply" in sim.text


async def test_without_a_start_up_time_the_rail_stays_a_step_and_the_caption_says_why():
    fake = FakeSpice()
    sim = await _ramped(_regulated_rc_design(), _ldo_reading(None), fake)
    (deck,) = fake.decks
    assert "Vpull rail 0 DC 3.3" in deck and "PWL" not in deck
    assert sim.title == "EN rising through its RC delay" and sim.verdict is None
    assert "U2's datasheet facts give no start-up time" in sim.text
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "63% 2.09 V"]
    assert sim.circuit is not None and sim.circuit.ramp is not None
    assert sim.circuit.ramp.t_s is None


async def test_no_simulation_when_ngspice_fails_or_answers_garbage():
    for reply in (None, "", "No. of Data Rows : 0"):
        _, sims = await _simulated(_vbus_i2c(), FakeSpice(reply))
        assert sims == []


async def test_no_simulation_without_a_pullup_to_size():
    design = _design({"U1": ("MCU", "x:y")}, {"+3V3": ["U1.1(VDD)"], "SDA": ["U1.2(SDA)"]})
    fake = FakeSpice()
    (c,), sims = await _simulated(design, fake)
    assert c.flagged and sims == [] and fake.decks == []


class SlowSpice(FakeSpice):
    """Counts how many runs overlap."""

    def __init__(self) -> None:
        super().__init__()
        self.running = self.peak = 0

    async def run(self, netlist: str) -> str | None:
        import asyncio

        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        return await super().run(netlist)


async def test_simulations_run_in_parallel_up_to_the_limit():
    from app.features.debug.spice import rc

    # Six EN pins, each with its own RC: six jobs.
    parts = {"U1": ("MCU", "x:y")}
    nets: dict[str, list[str]] = {"+3V3": ["U1.1(VDD)"], "GND": []}
    for i in range(6):
        parts |= {f"U{i + 2}": ("LDO", "x:y")}
        parts |= {f"R{i}": ("10k", "Device:R"), f"C{i}": ("1u", "Device:C")}
        nets["+3V3"].append(f"R{i}.1")
        nets["GND"].append(f"C{i}.2")
        nets[f"EN{i}"] = [f"R{i}.2", f"C{i}.1", f"U{i + 2}.3(EN)"]
    design = _design(parts, nets)
    fake = SlowSpice()
    _, sims = await _simulated(design, fake)
    assert len(sims) == 6 and len({s.id for s in sims}) == 6
    assert fake.peak == rc._PARALLEL


def test_net_name_cannot_add_lines_to_the_deck():
    from app.features.debug.circuit.calculations.i2c import I2cLine
    from app.features.debug.spice.rc import netlist

    # A crafted label could smuggle a .control block (and its `shell`
    # command) into the deck through the title line.
    line = I2cLine(
        net="SDA\n.control\nshell touch pwned\n.endc",
        r_ohm=4700,
        v_pull=3.3,
        v_supply=3.3,
        c_farad=50e-12,
    )
    deck = netlist(line).splitlines()
    assert deck[0].startswith("I2C SDA .control shell touch pwned .endc")
    assert not any(row.startswith("shell") for row in deck)
    assert deck.count(".control") == 1
