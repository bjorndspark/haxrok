"""The RC delay and divider calculations, and the line behind an RC delay for
a simulation.

- **rc_delay**: R×C on an enable or reset pin with a pull-up and a
  capacitor to ground.
- **divider**: a two-resistor divider into an IC pin: the voltage there, or
  the ratio when the rail's name carries no voltage.
"""

from dataclasses import dataclass

from app.features.debug.circuit.calculations.nodes import (
    _DELAY_PIN,
    _capacitors,
    _ic_nodes,
    _pins_of,
    _resistors,
)
from app.features.debug.circuit.values import (
    format_farads,
    format_ohms,
    format_seconds,
    is_ground,
    named_voltage,
)
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation


def _rc(design: Design, net: str) -> Calculation | None:
    pins = [n for n in _ic_nodes(design, net) if _DELAY_PIN.match(n.function)]
    if not pins:
        return None
    ups = [r for r in _resistors(design, net) if not is_ground(r.other) and r.value > 0]
    caps = [c for c in _capacitors(design, net) if is_ground(c.other)]
    if len(ups) != 1 or len(caps) != 1:
        return None
    r, c = ups[0], caps[0]
    tau = r.value * c.value
    pin = pins[0]
    return Calculation(
        id="",
        kind="rc_delay",
        ic=pin.ref,
        pins=[pin.pin_ref, *_pins_of(r, c)],
        value=round(tau * 1e3, 3),
        unit="ms",
        expected=None,
        flagged=False,
        text=(
            f"{pin.pin_ref} ({pin.function}) has {r.ref} ({format_ohms(r.value)}) to {r.other} "
            f"and {c.ref} ({format_farads(c.value)}) to ground: an RC delay of "
            f"R×C = {format_seconds(tau)} before it rises to about 63% of {r.other}."
        ),
    )


@dataclass(frozen=True)
class RcLine:
    """The RC an enable or reset pin rises through, for ``spice/rc.py``.
    ``rail`` is the pull-up's net, where a regulator may feed it."""

    net: str
    r_ohm: float
    v_rail: float
    c_farad: float
    r_ref: str | None = None
    c_ref: str | None = None
    rail: str | None = None


def rc_line(design: Design, calc: Calculation) -> RcLine | None:
    """The circuit behind an ``rc_delay``, or None (another kind, or a
    pull-up rail without a named voltage)."""
    if calc.kind != "rc_delay" or not calc.pins:
        return None
    net = design.net_of(calc.pins[0])
    if net is None:
        return None
    ups = [r for r in _resistors(design, net) if not is_ground(r.other) and r.value > 0]
    caps = [c for c in _capacitors(design, net) if is_ground(c.other)]
    if len(ups) != 1 or len(caps) != 1 or (v := named_voltage(ups[0].other)) is None:
        return None
    return RcLine(net, ups[0].value, v, caps[0].value, ups[0].ref, caps[0].ref, ups[0].other)


def _divider(design: Design, net: str) -> Calculation | None:
    ics = _ic_nodes(design, net)
    if not ics:
        return None
    resistors = _resistors(design, net)
    if len(resistors) != 2 or len(design.nets[net]) != len(ics) + 2:
        return None  # anything else on the net (a filter cap, a pull-up) isn't a plain divider
    top = [r for r in resistors if not is_ground(r.other)]
    bottom = [r for r in resistors if is_ground(r.other)]
    if len(top) != 1 or len(bottom) != 1 or top[0].value + bottom[0].value == 0:
        return None
    t, b = top[0], bottom[0]
    ratio = b.value / (t.value + b.value)
    source_v = named_voltage(t.other)
    pins = ", ".join(n.pin_ref + (f"({n.function})" if n.function else "") for n in ics)
    head = (
        f"{t.ref} ({format_ohms(t.value)}) from {t.other} and {b.ref} ({format_ohms(b.value)}) "
        f"to ground divide by {format_ohms(b.value)}/({format_ohms(t.value)} + "
        f"{format_ohms(b.value)}) = {ratio:.3f} into {pins}"
    )
    if source_v is None:
        return Calculation(
            id="",
            kind="divider",
            ic=ics[0].ref,
            pins=[n.pin_ref for n in ics] + _pins_of(t, b),
            value=round(ratio, 3),
            unit="×",
            expected=None,
            flagged=False,
            text=f"{head}: the pin sees {ratio:.3f} × {t.other}.",
        )
    return Calculation(
        id="",
        kind="divider",
        ic=ics[0].ref,
        pins=[n.pin_ref for n in ics] + _pins_of(t, b),
        value=round(source_v * ratio, 3),
        unit="V",
        expected=None,
        flagged=False,
        text=f"{head}: {source_v:g} V × {ratio:.3f} = {source_v * ratio:.2f} V at the pin.",
    )
