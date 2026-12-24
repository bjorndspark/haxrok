"""The decoupling calculation.

- **decoupling**: the capacitors to ground on each IC's supply rails.
  Flagged when a rail has none at all; fewer capacitors than the IC has
  power pins on the rail is reported without a flag (one shared capacitor
  can be a deliberate trade-off, as in the RP2040 minimal design).
"""

from app.features.debug.circuit.calculations.nodes import _POWER_IN, _capacitors, _pins_of, _Two
from app.features.debug.circuit.values import is_ground
from app.features.debug.kicad.design import Design, Node
from app.features.debug.schemas import Calculation


def _decoupling(design: Design, ref: str) -> Calculation | None:
    """The capacitors to ground on an IC's supply rails. Flagged when a rail
    has none; a hint, unflagged, when it has fewer than the IC's power pins
    on it."""
    rails: dict[str, list[Node]] = {}
    for net, nodes in design.nets.items():
        if is_ground(net) or len(nodes) < 2:
            continue  # a supply pin alone on its net is unpowered, not undecoupled
        for n in nodes:
            if n.ref == ref and _POWER_IN.match(n.function):
                rails.setdefault(net, []).append(n)
    if not rails:
        return None
    bare: list[str] = []
    few: list[str] = []
    pins: list[str] = []
    caps_used: list[_Two] = []
    for net, nodes in sorted(rails.items()):
        caps = [c for c in _capacitors(design, net) if is_ground(c.other)]
        pins += [n.pin_ref for n in nodes]
        caps_used += caps
        names = ", ".join(f"{n.pin_ref} ({n.function})" for n in nodes)
        if not caps:
            bare.append(f"{net} (on {names}) has no capacitor to ground anywhere on the rail")
        elif len(caps) < len(nodes):
            few.append(
                f"{net} feeds {len(nodes)} power pins ({names}) and has {len(caps)} "
                f"capacitor{'s' if len(caps) > 1 else ''} to ground "
                f"({', '.join(c.ref for c in caps)})"
            )
    if not bare and not few:
        return None
    part = design.parts[ref].value
    if bare:
        text = (
            f"{ref} ({part}) supply: {'; '.join(bare)}. Every IC needs a bypass capacitor "
            "(typically 100 nF) from each supply pin to ground, close to the pin; without one "
            "the rail's noise and the IC's own switching current can make it reset or "
            "misbehave. Check the datasheet for the value."
        )
    else:
        text = (
            f"{ref} ({part}) supply: {'; '.join(few)}. Not flagged: a rail with fewer "
            "capacitors than power pins can be deliberate. Check the datasheet's decoupling "
            "recommendation, which is often one 100 nF per pin."
        )
    return Calculation(
        id="",
        kind="decoupling",
        ic=ref,
        pins=[*pins, *_pins_of(*caps_used)],
        value=float(len(caps_used)),
        unit="capacitors",
        expected=None,
        flagged=bool(bare),
        text=text,
    )
