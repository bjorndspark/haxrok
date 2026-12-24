"""The RC delay and divider calculations."""

import pytest

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from tests.debug.fakes import _design


def test_rc_delay_and_divider():
    design = _design(
        {
            "U1": ("ESP32-C3-MINI-1", "x:y"),
            "R1": ("10k", "Device:R"),
            "C1": ("1u", "Device:C"),
            "R2": ("100k", "Device:R"),
            "R3": ("100k", "Device:R"),
        },
        {
            "+3V3": ["R1.1"],
            "EN": ["R1.2", "C1.1", "U1.8(EN)"],
            "GND": ["C1.2", "R3.2"],
            "VBAT": ["R2.1"],
            "BAT_SENSE": ["R2.2", "R3.1", "U1.5(GPIO2)"],
        },
    )
    kinds = {c.kind: c for c in calc_lookup(design)}
    assert kinds["rc_delay"].value == pytest.approx(10.0)  # ms
    assert kinds["divider"].unit == "×" and kinds["divider"].value == pytest.approx(0.5)
