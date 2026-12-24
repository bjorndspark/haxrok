"""The over-voltage pull-up calculation."""

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation
from tests.debug.fakes import _design


def _pulled(rail: str, pin: str, mcu: str = "ESP32-C3-MINI-1", extra: list[str] = ()) -> Design:
    """U1 on +3V3 with ``pin`` pulled up to ``rail`` through R1."""
    return _design(
        {"U1": (mcu, "x:y"), "R1": ("10k", "Device:R"), "R2": ("10k", "Device:R")},
        {
            "+3V3": ["U1.1(VDD)"],
            rail: ["R1.1"],
            "SIG": ["R1.2", f"U1.5({pin})", *extra],
            "GND": ["R2.2"],
        },
    )


def test_a_pullup_above_the_ic_supply_is_flagged_off_i2c_too():
    def over(d: Design) -> list[Calculation]:
        return [c for c in calc_lookup(d) if c.kind == "overvoltage_pullup"]

    (c,) = over(_pulled("+5V", "GPIO3"))
    assert c.flagged and c.value == 5 and c.expected == 3.3 and "protection diode" in c.text

    (c,) = over(_pulled("+5V", "PA8", mcu="STM32F030C8Tx"))
    assert not c.flagged and "FT" in c.text  # maybe 5 V tolerant: a hint

    assert over(_pulled("+3V3", "GPIO3")) == []  # its own supply
    assert over(_pulled("VBUS", "VBUS_DET")) == []  # a sense pin, by design
    assert over(_pulled("+5V", "EN")) == []  # an enable
    assert over(_pulled("+5V", "GPIO3", extra=["R2.1"])) == []  # a divider, not a pull-up
