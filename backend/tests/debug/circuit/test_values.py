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
