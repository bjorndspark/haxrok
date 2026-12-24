"""Part values read from KiCad's value field."""

import pytest

from app.features.debug.circuit.values import parse_henries


@pytest.mark.parametrize(
    ("text", "henries"),
    [
        ("0.47uH", 0.47e-6),
        ("2u2", 2.2e-6),
        ("470nH", 470e-9),
        ("2.2 µH 3A", 2.2e-6),
        ("10mH", 10e-3),
        ("10uF", None),
        ("DFE201612E", None),
    ],
)
def test_parse_henries(text: str, henries: float | None):
    got = parse_henries(text)
    assert got == pytest.approx(henries) if henries is not None else got is None


def test_resistor_values_parse_in_kicad_styles():
    from app.features.debug.circuit.values import named_voltage, parse_farads, parse_ohms

    assert parse_ohms("22k1R 1%") == 22100
    assert parse_ohms("4k7") == 4700
    assert parse_ohms("470R") == 470
    assert parse_ohms("1M") == 1e6
    assert parse_ohms("DNP") is None
    assert named_voltage("+3V3") == 3.3
    assert named_voltage("/5V") == 5
    assert named_voltage("VBUS") == 5
    assert named_voltage("VCC") is None
    assert parse_farads("4u7") == pytest.approx(4.7e-6)
    assert parse_farads("100nF") == pytest.approx(1e-7)
    assert parse_farads("1uF/16V") == pytest.approx(1e-6)
