"""What several calculations share: the parts on a net (ICs, two-pin resistors
and capacitors), and the pin names of supplies, enables and resets.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.features.debug.circuit.values import named_voltage, parse_farads, parse_ohms
from app.features.debug.kicad.design import Design, Node


def _head(ref: str) -> str:
    return ref.rstrip("0123456789")


def _ic_nodes(design: Design, net: str) -> list[Node]:
    return [n for n in design.nets.get(net, []) if _head(n.ref) in {"U", "IC"}]


@dataclass(frozen=True)
class _Two:
    """A two-pin part on a net: its ref, the net at its other end, its value."""

    ref: str
    other: str
    value: float


def _two_pin_on(
    design: Design, net: str, head: str, parse: Callable[[str], float | None]
) -> list[_Two]:
    found = []
    for node in design.nets.get(net, []):
        part = design.parts.get(node.ref)
        if part is None or _head(node.ref) != head:
            continue
        value = parse(part.value)
        other_pin = "2" if node.pin == "1" else "1"
        other = design.net_of(f"{node.ref}.{other_pin}")
        if value is not None and other is not None and other != net:
            found.append(_Two(node.ref, other, value))
    return found


def _resistors(design: Design, net: str) -> list[_Two]:
    return _two_pin_on(design, net, "R", parse_ohms)


def _capacitors(design: Design, net: str) -> list[_Two]:
    return _two_pin_on(design, net, "C", parse_farads)


def _pins_of(*parts: _Two) -> list[str]:
    return [f"{p.ref}.{n}" for p in parts for n in ("1", "2")]


_SUPPLY_PIN = re.compile(r"^(VDD\w*|VCC\w*|IOVDD|VDDIO|DVDD|3V3|VIN)$", re.IGNORECASE)
# Core supplies power the logic inside, not the pins: the RP2040's DVDD is
# "Digital core power supply, nominal voltage 1.1V" (RP2040 Datasheet, pin
# descriptions), while its GPIOs run from IOVDD.
_CORE_PIN = re.compile(r"^(DVDD|VDD_?CORE|VCORE)$", re.IGNORECASE)


def _supply(design: Design, ref: str) -> tuple[str, float] | None:
    """The lowest named supply rail on an IC's I/O power pins, e.g.
    ("+3V3", 3.3). A core-only rail is skipped, unless it's all there is."""
    found = [
        (net, v, bool(_CORE_PIN.match(n.function)))
        for net, nodes in design.nets.items()
        for n in nodes
        if n.ref == ref and _SUPPLY_PIN.match(n.function) and (v := named_voltage(net))
    ]
    io = [(net, v) for net, v, core in found if not core]
    rails = io or [(net, v) for net, v, _ in found]
    return min(rails, key=lambda r: r[1]) if rails else None


_DELAY_PIN = re.compile(r"^~?\{?(EN|CHIP_EN|ENABLE|RUN|N?RST|RESET|N?RESET)\}?$", re.IGNORECASE)

# Power-input pin names: VDD, VCC, AVDD, IOVDD, VDDIO, USB_VDD, VIN, VI, VBAT, 3V3…
# Not VBUS or VS, which are often sense inputs.
# Not outputs (VOUT, VREG_VOUT) and not reserved or NC pins.
_POWER_IN = re.compile(
    r"^(?:\w+_)?(?:[ADP]|IO)?V(?:DD|CC)\w*$|^(?:VIN?|VBAT|VREG_IN|3V3|V\+)$",
    re.IGNORECASE,
)

# An active-high enable. Not ~{EN}, EN#, nSHDN: those are active-low.
_ENABLE = re.compile(r"^(EN|CE|ENABLE|CHIP_EN)$", re.IGNORECASE)
