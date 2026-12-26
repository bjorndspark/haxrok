"""A simulation's waveform as an SVG (``waveform``)."""

import xml.etree.ElementTree as ET

import pytest

from app.features.debug.schemas import SimLevel, Simulation
from app.features.debug.spice.waveform import _spread, ticks, waveform

_SVG = "{http://www.w3.org/2000/svg}"


def _sim(v: list[float], levels: list[SimLevel]) -> Simulation:
    return Simulation(
        id="vm1",
        title="t",
        deck="",
        t=[float(i) for i in range(len(v))],
        t_unit="µs",
        v=v,
        levels=levels,
        text="",
    )


def test_every_level_and_sample_is_inside_the_drawing():
    levels = [
        SimLevel(v=3.6, label="U16 <supply> & max", danger=True),
        SimLevel(v=3.333, label="band high", danger=False),
        SimLevel(v=3.267, label="band low", danger=False),
    ]
    root = ET.fromstring(waveform(_sim([-0.2, 1.0, 3.3], levels), "U15's <output>"))
    texts = [t.text or "" for t in root.iter(f"{_SVG}text")]
    assert "Voltage of U15's <output> (V)" in texts and "3.6 V  U16 <supply> & max" in texts
    assert "time, µs" in texts
    rail = SimLevel(v=3.3, label="rail 3.3 V", danger=False)
    assert ">rail 3.3 V<" in waveform(_sim([0.0, 1.0], [rail]), "EN")
    (line,) = root.iter(f"{_SVG}polyline")
    ys = [float(p.split(",")[1]) for p in line.attrib["points"].split()]
    assert ys == sorted(ys, reverse=True) and min(ys) > 44 and max(ys) < 328


def test_labels_of_close_levels_dont_overlap():
    got = _spread([100, 102, 104, 327, 328])
    assert all(b - a >= 15 for a, b in zip(got, got[1:], strict=False)) and got[-1] <= 328


def test_a_flat_waveform_still_draws():
    assert "<polyline" in waveform(_sim([0.0, 0.0], []), "x")


@pytest.mark.parametrize(("lo", "hi"), [(0, 3.8), (0, 649.5), (-0.4, 0.4), (0, 0.003)])
def test_ticks_are_round_and_in_range(lo, hi):
    got = ticks(lo, hi)
    assert 3 <= len(got) <= 7 and lo - 1e-9 <= got[0] and got[-1] <= hi + 1e-9
