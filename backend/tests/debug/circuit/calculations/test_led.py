"""The LED current calculation."""

import pytest

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from tests.debug.fakes import _design


def test_led_current_and_a_missing_resistor():
    led = _design(
        {"D1": ("LED", "Device:LED"), "R1": ("1k", "Device:R")},
        {"+3V3": ["R1.1"], "Net-(D1-A)": ["R1.2", "D1.2(A)"], "GND": ["D1.1(K)"]},
    )
    (c,) = calc_lookup(led)
    assert c.kind == "led_current" and not c.flagged
    assert c.value == pytest.approx(1.5, abs=0.01)  # (3.3 - 1.8) / 1k

    bare = _design({"D1": ("LED", "Device:LED")}, {"+5V": ["D1.2(A)"], "GND": ["D1.1(K)"]})
    (c,) = calc_lookup(bare)
    assert c.flagged and "no resistor" in c.text
