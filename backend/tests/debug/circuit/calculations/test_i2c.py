"""The I2C pull-up calculation."""

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from tests.debug.fakes import _design


def test_i2c_pullups_are_found_or_flagged_and_qspi_clocks_ignored():
    parts = {"U1": ("MCU", "x:y"), "U2": ("SENSOR", "x:y"), "R1": ("4k7", "Device:R")}
    design = _design(
        parts,
        {
            "+3V3": ["R1.1"],
            "IO8_SCL": ["R1.2", "U1.2(GPIO8)", "U2.1(SCL)"],
            "IO10_SDA": ["U1.3(GPIO10)", "U2.2(SDA)"],
            "QSPI_SCLK": ["U1.4(QSPI_SCLK)", "U2.3(CLK)"],
        },
    )
    calcs = calc_lookup(design)
    by_net = {c.text.split(" net ")[1].split(" ")[0]: c for c in calcs}
    assert set(by_net) == {"IO8_SCL", "IO10_SDA"}
    assert by_net["IO10_SDA"].flagged and calcs[0] is by_net["IO10_SDA"]  # flagged first
    assert by_net["IO8_SCL"].value == 4700


def test_an_i2c_pullup_above_the_ic_supply_is_flagged():
    design = _design(
        {"U1": ("MCU", "x:y"), "R1": ("10k", "Device:R")},
        {"VBUS": ["R1.1"], "+3V3": ["U1.1(VDD)"], "SDA": ["R1.2", "U1.2(SDA)"]},
    )
    (c,) = calc_lookup(design)
    assert c.flagged and "5 V" in c.text and "+3V3" in c.text


def test_an_i2c_pullup_is_compared_with_the_io_supply_not_the_core():
    design = _design(
        {"U1": ("RP2040", "x:y"), "R1": ("4k7", "Device:R")},
        {
            "+3V3": ["U1.1(IOVDD)", "R1.1"],
            "+1V1": ["U1.23(DVDD)", "U1.45(VREG_VOUT)"],
            "SDA": ["U1.6(GPIO4)", "R1.2"],
        },
    )
    (c,) = [c for c in calc_lookup(design) if c.kind == "i2c_pullup"]
    assert not c.flagged
