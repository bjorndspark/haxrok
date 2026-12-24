"""The LED current calculation.

- **led_current**: rail → resistor → LED → ground, as a range over typical
  forward voltages. Flagged when an LED sits across a rail with no resistor.
"""

from app.features.debug.circuit.calculations.nodes import _head, _pins_of, _resistors
from app.features.debug.circuit.values import format_ohms, is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation

# Forward voltages of indicator LEDs, red to white/blue. A range, because
# the netlist rarely says the colour; the text says to check the datasheet.
_VF_LOW, _VF_HIGH = 1.8, 3.2


def _is_led(design: Design, ref: str) -> bool:
    part = design.parts.get(ref)
    if part is None or _head(ref) not in {"D", "LED"}:
        return False
    lib = part.lib_part.rsplit(":", 1)[-1].upper()
    pins = sum(1 for nodes in design.nets.values() for n in nodes if n.ref == ref)
    return lib.startswith("LED") and pins == 2


def _led_pins(design: Design, ref: str) -> tuple[str, str] | None:
    """(anode net, cathode net) from the pin functions, A/K."""
    anode = cathode = None
    for net, nodes in design.nets.items():
        for n in nodes:
            if n.ref == ref:
                if n.function.upper() in {"A", "ANODE"}:
                    anode = net
                elif n.function.upper() in {"K", "CATHODE"}:
                    cathode = net
    return (anode, cathode) if anode and cathode else None


def _led(design: Design, ref: str) -> Calculation | None:
    nets = _led_pins(design, ref)
    if nets is None:
        return None
    anode, cathode = nets
    pins = [f"{ref}.1", f"{ref}.2"]
    rail_v = named_voltage(anode)
    if rail_v is not None and is_ground(cathode):
        return Calculation(
            id="",
            kind="led_current",
            ic=ref,
            pins=pins,
            value=None,
            unit="mA",
            expected=None,
            flagged=True,
            text=(
                f"LED {ref} sits directly between {anode} and ground with no resistor, so "
                "nothing limits its current: it will overheat or overload the rail."
            ),
        )
    # Resistor on either side: rail -> R -> LED -> GND, or rail -> LED -> R -> GND.
    if rail_v is not None:
        side, series = cathode, [r for r in _resistors(design, cathode) if is_ground(r.other)]
        source = anode
    else:
        side, series = anode, [r for r in _resistors(design, anode) if named_voltage(r.other)]
        source = series[0].other if series else ""
        rail_v = named_voltage(source) if series else None
        if not is_ground(cathode):
            return None
    if rail_v is None or len(series) != 1 or series[0].value <= 0:
        return None
    # Other parts on the middle net (a GPIO, a transistor) change the
    # circuit; only a plain series chain gets a number.
    if len(design.nets.get(side, [])) != 2:
        return None
    r = series[0]
    high = max(0.0, (rail_v - _VF_LOW) / r.value * 1e3)
    low = max(0.0, (rail_v - _VF_HIGH) / r.value * 1e3)
    return Calculation(
        id="",
        kind="led_current",
        ic=ref,
        pins=[*pins, *_pins_of(r)],
        value=round(high, 1),
        unit="mA",
        expected=None,
        flagged=False,
        text=(
            f"LED {ref} with {r.ref} ({format_ohms(r.value)}) from {source}: "
            f"({rail_v:g} V − Vf) / {format_ohms(r.value)} = {low:.1f} to {high:.1f} mA for a "
            f"forward voltage of {_VF_HIGH:g} V (white/blue) to {_VF_LOW:g} V (red). "
            "Check the LED's rated current in its datasheet."
        ),
    )
