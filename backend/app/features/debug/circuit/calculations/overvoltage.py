"""The over-voltage pull-up calculation.

- **overvoltage_pullup**: a pull-up from an IC signal pin (not I²C, which
  has its own check) to a named rail more than 0.3 V above the IC's I/O
  supply. Flagged, except on STM32 parts, whose 5 V tolerant (FT) pins the
  netlist can't tell apart: there it's a hint.
"""

import re

from app.features.debug.circuit.calculations.nodes import (
    _DELAY_PIN,
    _ENABLE,
    _POWER_IN,
    _SUPPLY_PIN,
    _ic_nodes,
    _pins_of,
    _resistors,
    _supply,
)
from app.features.debug.circuit.values import format_ohms, is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation

# Pins that sense or take a higher rail by design: VBUS detect, battery
# sense, a regulator's input. Not signal pins.
_SENSE_PIN = re.compile(r"VBUS|VBAT|VIN|SENSE|VSYS|^IN$|^VI$", re.IGNORECASE)
# Families with many 5 V tolerant pins ("FT" in the datasheet pin table)
# that the netlist can't tell apart: hinted, not flagged.
_FIVE_V_TOLERANT = ("STM32",)


def _overvoltage(design: Design, net: str) -> Calculation | None:
    """A pull-up from an IC signal pin to a named rail more than 0.3 V above
    the IC's I/O supply. I²C nets have their own check; a resistor to ground
    on the net makes it a divider, which ``_divider`` reports."""
    if is_ground(net) or named_voltage(net) is not None:
        return None  # a rail, not a signal
    resistors = [r for r in _resistors(design, net) if r.value > 0]
    if any(is_ground(r.other) for r in resistors):
        return None
    ups = [(r, v) for r in resistors if (v := named_voltage(r.other)) is not None]
    if not ups:
        return None
    pull, pull_v = max(ups, key=lambda u: u[1])
    over = []
    for n in _ic_nodes(design, net):
        if (
            _POWER_IN.match(n.function)
            or _SUPPLY_PIN.match(n.function)
            or _ENABLE.match(n.function)
            or _DELAY_PIN.match(n.function)
            or _SENSE_PIN.search(n.function)
        ):
            continue
        supply = _supply(design, n.ref)
        if supply and pull_v > supply[1] + 0.3:
            over.append((n, supply))
    if not over:
        return None
    hinted = all(design.parts[n.ref].value.upper().startswith(_FIVE_V_TOLERANT) for n, _ in over)
    listed = ", ".join(
        f"{n.pin_ref} ({n.function}, I/O supply {s[0]} = {s[1]:g} V)" for n, s in over
    )
    text = (
        f"{net} is pulled up to {pull.other} ({pull_v:g} V) by {pull.ref} "
        f"({format_ohms(pull.value)}), above the supply of {listed}. A pin driven above its "
        "supply conducts through its protection diode into that rail, back-powering it."
    )
    text += (
        " Not flagged: STM32 pins marked FT in the datasheet's pin table tolerate 5 V; "
        "check this pin's column."
        if hinted
        else " Unless the datasheet says the pin is 5 V tolerant, pull it up to its own "
        "supply instead."
    )
    return Calculation(
        id="",
        kind="overvoltage_pullup",
        ic=over[0][0].ref,
        pins=[*(n.pin_ref for n, _ in over), *_pins_of(pull)],
        value=pull_v,
        unit="V",
        expected=max(s[1] for _, s in over),
        flagged=not hinted,
        text=text,
    )
