"""The regulator calculations: the feedback divider's output and the dropout."""

import pytest

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.kicad.design import Design
from tests.debug.fakes import _buck, _design


def test_a_swapped_feedback_divider_is_flagged():
    from app.features.debug.circuit import reference

    swapped = calc_lookup(_buck("22k1", "100k"))
    assert len(swapped) == 1 and swapped[0].flagged
    assert swapped[0].value == pytest.approx(0.733, abs=0.01)
    assert reference.lookup(_buck("22k1", "100k"))[0].part == "SY8088"

    right = calc_lookup(_buck("100k", "22k1"))
    assert not right[0].flagged
    assert right[0].value == pytest.approx(3.31, abs=0.01)


def _ams1117(vin_net: str, value: str = "AMS1117-3.3") -> Design:
    return _design(
        {"U1": (value, "Regulator_Linear:AMS1117-3.3"), "C1": ("10u", "Device:C")},
        {
            vin_net: ["U1.3(VI)", "C1.1"],
            "+3V3": ["U1.2(VO)", "C1.2"],  # C1 isn't to ground: keeps decoupling out of it
            "GND": ["U1.1(GND)"],
        },
    )


def test_ams1117_dropout_is_calculated_and_flagged_below_the_typical_dropout():
    from app.features.debug.circuit import reference

    (ok,) = [c for c in calc_lookup(_ams1117("+5V")) if c.kind == "dropout"]
    assert not ok.flagged and ok.value == pytest.approx(1.7)

    (low,) = [c for c in calc_lookup(_ams1117("+3V7")) if c.kind == "dropout"]
    assert low.flagged and low.value == pytest.approx(0.4) and "below the dropout" in low.text

    (cell,) = [c for c in calc_lookup(_ams1117("+BATT")) if c.kind == "dropout"]
    assert not cell.flagged and "Li-ion" in cell.text and cell.value == pytest.approx(0.9)

    # The adjustable part has no voltage in its value; the output net's name gives it.
    (adj,) = [c for c in calc_lookup(_ams1117("+5V", "AMS1117")) if c.kind == "dropout"]
    assert adj.value == pytest.approx(1.7)
    notes = reference.lookup(_ams1117("+5V"))
    assert notes and all(n.part == "AMS1117-3.3" for n in notes)
    assert any("1.1 V typical" in n.text for n in notes)
