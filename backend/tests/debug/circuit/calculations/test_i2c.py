"""The I2C pull-up calculation."""

from dataclasses import replace

import pytest

from app.features.debug.circuit.calculations.i2c import i2c_line
from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.kicad.design import Design
from tests.debug.fakes import _design, _vbus_i2c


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


def _excluded(design: Design, ref: str) -> Design:
    """``design`` with ``ref`` excluded from the bill of materials."""
    parts = design.parts | {ref: replace(design.parts[ref], exclude_from_bom=True)}
    return Design(parts, design.nets)


NOTE = "(excluded from the BOM, maybe a connector)"


def test_a_u_part_excluded_from_the_bom_is_named_as_maybe_a_connector():
    design = _excluded(_vbus_i2c(), "U1")
    c = next(c for c in calc_lookup(design) if c.kind == "i2c_pullup" and c.flagged)
    assert f"U1 {NOTE} (supply +3V3, 3.3 V), U2 (supply" in c.text
    assert c.ic == "U2"  # not the part that may be a connector
    line = i2c_line(design, c)
    assert line is not None
    assert line.supplied == f"U1 {NOTE}, U2" and line.c_farad == pytest.approx(30e-12)


def test_a_missing_pullup_is_flagged_when_the_only_ic_is_excluded_from_the_bom():
    design = _design({"U1": ("MODULE", "x:y")}, {"SDA": ["U1.2(SDA)", "J1.1"]})
    (c,) = calc_lookup(_excluded(design, "U1"))
    assert c.flagged and c.ic == "U1"
    assert f"unless a module on J1, U1 {NOTE} provides one" in c.text


def test_a_pullup_above_the_supply_of_a_part_excluded_from_the_bom_is_flagged():
    design = _design(
        {"U1": ("MCU", "x:y"), "U2": ("SENSOR", "x:y"), "R1": ("4k7", "Device:R")},
        {
            "VBUS": ["R1.1", "U1.1(VDD)"],
            "+3V3": ["U2.1(VDD)"],
            "SDA": ["R1.2", "U1.2(SDA)", "U2.2(SDA)"],
        },
    )
    design = _excluded(design, "U2")
    c = next(c for c in calc_lookup(design) if c.kind == "i2c_pullup")
    assert c.flagged and c.ic == "U1" and f"above the supply of U2 {NOTE}" in c.text
    line = i2c_line(design, c)
    assert line is not None and line.supplied == f"U2 {NOTE}"
