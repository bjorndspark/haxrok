"""A simulation's waveform as an SVG file, for its report (``report``): the
voltage over time, and each limit as a labelled line across the plot."""

import math
from html import escape

from app.features.debug.schemas import Simulation
from app.features.debug.spice.rc import one_line

_W, _H = 960, 380
_LEFT, _TOP, _RIGHT, _BOTTOM = 60, 44, 640, 328  # the plot's edges
_LABEL_GAP = 15  # between two limits' labels
_LABEL_CHARS = 34
_INK, _SOFT, _GRID, _AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
_LINE, _DANGER = "#257de0", "#dc3c3d"


def ticks(lo: float, hi: float) -> list[float]:
    """Round values from ``lo`` to ``hi``, about five of them."""
    raw = (hi - lo) / 5
    size = 10 ** math.floor(math.log10(raw))
    step = next(m * size for m in (1, 2, 5, 10) if m * size >= raw)
    first = math.ceil(lo / step - 1e-9)
    return [round(i * step, 10) for i in range(first, math.floor(hi / step + 1e-9) + 1)]


def _spread(wanted: list[float]) -> list[float]:
    """Heights for labels, top to bottom, at least ``_LABEL_GAP`` apart and
    above the plot's foot, each as near the wanted one as that allows."""
    got: list[float] = []
    for y in wanted:
        got.append(max(y, got[-1] + _LABEL_GAP) if got else y)
    floor = float(_BOTTOM)
    for i in reversed(range(len(got))):
        got[i] = min(got[i], floor)
        floor = got[i] - _LABEL_GAP
    return got


def _text(x: float, y: float, text: str, ink: str = _SOFT, more: str = "") -> str:
    return f'<text x="{x:.1f}" y="{y:.1f}" fill="{ink}"{more}>{escape(one_line(text))}</text>'


def waveform(sim: Simulation, plotted: str) -> str:
    """``sim``'s waveform as an SVG document; ``plotted`` says what the
    voltage is of. ``sim`` must have samples."""
    volts = [*sim.v, *(level.v for level in sim.levels), 0.0]
    v_lo, v_hi = min(volts), max(volts)
    pad = 0.06 * (v_hi - v_lo) or 1.0
    v_hi += pad
    if v_lo < 0:
        v_lo -= pad
    t_lo, t_hi = sim.t[0], sim.t[-1]
    span = (t_hi - t_lo) or 1.0

    def x(t: float) -> float:
        return _LEFT + (t - t_lo) / span * (_RIGHT - _LEFT)

    def y(v: float) -> float:
        return _BOTTOM - (v - v_lo) / (v_hi - v_lo) * (_BOTTOM - _TOP)

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_W} {_H}" '
        f'width="{_W}" height="{_H}" font-family="sans-serif" font-size="12">',
        f'<rect width="{_W}" height="{_H}" fill="#ffffff"/>',
        _text(_LEFT, 22, f"Voltage of {plotted[:110]} (V)", _INK, ' font-size="14"'),
    ]
    for v in ticks(v_lo, v_hi):
        out.append(
            f'<line x1="{_LEFT}" x2="{_RIGHT}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{_GRID}"/>'
        )
        out.append(_text(_LEFT - 8, y(v) + 4, f"{v:g}", more=' text-anchor="end"'))
    for t in ticks(t_lo, t_lo + span):
        out.append(_text(x(t), _BOTTOM + 18, f"{t:g}", more=' text-anchor="middle"'))
    out.append(f'<line x1="{_LEFT}" x2="{_RIGHT}" y1="{_BOTTOM}" y2="{_BOTTOM}" stroke="{_AXIS}"/>')
    out.append(
        _text(
            (_LEFT + _RIGHT) / 2, _BOTTOM + 38, f"time, {sim.t_unit}", more=' text-anchor="middle"'
        )
    )
    levels = sorted(sim.levels, key=lambda level: -level.v)
    for level, at in zip(levels, _spread([y(lv.v) for lv in levels]), strict=True):
        ink = _DANGER if level.danger else _SOFT
        dash = "" if level.danger else ' stroke-dasharray="5 4"'
        out.append(
            f'<path d="M{_LEFT} {y(level.v):.1f}H{_RIGHT}L{_RIGHT + 14} {at:.1f}" '
            f'fill="none" stroke="{ink}"{dash}/>'
        )
        label = level.label if len(level.label) <= _LABEL_CHARS else level.label[:33] + "…"
        volts_said = f"{level.v:g} V"
        # An RC's labels hold the voltage already ("rail 3.3 V").
        said = label if volts_said in label else f"{volts_said}  {label}"
        out.append(_text(_RIGHT + 18, at + 4, said, _INK))
    points = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in zip(sim.t, sim.v, strict=True))
    out.append(
        f'<polyline points="{points}" fill="none" stroke="{_LINE}" stroke-width="2" '
        'stroke-linejoin="round"/>'
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"
