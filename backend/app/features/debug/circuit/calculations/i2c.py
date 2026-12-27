"""The I²C pull-up calculation, and the line behind a flagged one for a
simulation.

- **i2c_pullup**: the pull-up on each SDA/SCL net. Flagged when there is
  none on this board (it may sit on a connected module; the text says so).
"""

import re
from dataclasses import dataclass

from app.features.debug.circuit.calculations.nodes import (
    _head,
    _ic_nodes,
    _pins_of,
    _resistors,
    _supply,
)
from app.features.debug.circuit.values import _short, format_ohms, is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation

_I2C_TOKEN = re.compile(r"^(SDA|SCL)\d*$", re.IGNORECASE)


def _i2c_line(design: Design, net: str) -> str | None:
    """'SDA' or 'SCL' if ``net`` is an I²C line: by a whole token of its name
    (IO8_SCL, SDA1) or of a pin name on it. QSPI_SCLK and 22_SCLK are not."""
    tokens = re.split(r"[_/\-. ]", _short(net).upper())
    if "I2C" in "".join(tokens) or any(t.startswith("I2C") for t in tokens):
        tokens = [t.replace("SCLK", "SCL").replace("SDAT", "SDA") for t in tokens]
    for t in tokens:
        if _I2C_TOKEN.match(t):
            return t[:3]
    for n in design.nets.get(net, []):
        for t in re.split(r"[_/\-. ]", n.function.upper()):
            if _I2C_TOKEN.match(t):
                return t[:3]
    return None


def _maybe_connector(design: Design, ref: str) -> bool:
    """A U or IC part the schematic leaves out of the bill of materials: the
    symbol of the board's own headers, or a real IC bought separately. Its
    pins look the same either way, so it's checked as an IC and named as
    maybe a connector."""
    part = design.parts.get(ref)
    return _head(ref) in {"U", "IC"} and part is not None and part.exclude_from_bom


def _named(design: Design, ref: str) -> str:
    """How the calculation and the report name a part on the line."""
    note = " (excluded from the BOM, maybe a connector)" if _maybe_connector(design, ref) else ""
    return f"{ref}{note}"


def _i2c(design: Design, net: str, line: str) -> Calculation | None:
    ics = _ic_nodes(design, net)
    if not ics:
        return None
    ups = [r for r in _resistors(design, net) if not is_ground(r.other) and r.value > 0]
    ic_pins = [n.pin_ref for n in ics]
    ic = next((n.ref for n in ics if not _maybe_connector(design, n.ref)), ics[0].ref)
    if not ups:
        connectors = sorted(
            {
                _named(design, n.ref)
                for n in design.nets[net]
                if _head(n.ref) in {"J", "P", "CN"} or _maybe_connector(design, n.ref)
            }
        )
        where = (
            f" unless a module on {', '.join(connectors)} provides one"
            if connectors
            else ", and nothing else on the net could provide one"
        )
        return Calculation(
            id="",
            kind="i2c_pullup",
            ic=ic,
            pins=ic_pins,
            value=None,
            unit="Ω",
            expected=None,
            flagged=True,
            text=(
                f"I²C {line} net {net} has no pull-up resistor on this board{where}. I²C lines "
                "are open-drain and only go high through a pull-up; an IC's internal pull-up "
                "is usually too weak (check its datasheet)."
            ),
        )
    combined = 1 / sum(1 / r.value for r in ups)
    rails = sorted({r.other for r in ups})
    names = ", ".join(f"{r.ref} ({format_ohms(r.value)})" for r in ups)
    parallel = f", {format_ohms(round(combined))} in parallel" if len(ups) > 1 else ""
    text = f"I²C {line} net {net} is pulled up to {', '.join(rails)} by {names}{parallel}."
    # A pull-up rail above an IC's own supply drives its pin above VDD.
    pull_v = max((v for r in ups if (v := named_voltage(r.other)) is not None), default=None)
    refs = sorted({n.ref for n in ics})  # an IC can have two pins on one net
    supplies = [(ref, s) for ref in refs if (s := _supply(design, ref))]
    over = [(ref, s) for ref, s in supplies if pull_v is not None and pull_v > s[1] + 0.3]
    if over:
        listed = ", ".join(
            f"{_named(design, ref)} (supply {rail}, {v:g} V)" for ref, (rail, v) in over
        )
        text += (
            f" That rail is {pull_v:g} V, above the supply of {listed}, so the line idles at "
            f"{pull_v:g} V on pins powered from a lower rail."
        )
    return Calculation(
        id="",
        kind="i2c_pullup",
        ic=ic,
        pins=[*ic_pins, *_pins_of(*ups)],
        value=round(combined),
        unit="Ω",
        expected=None,
        flagged=bool(over),
        text=text,
    )


# I²C spec (UM10204, table 10): at most 10 pF per device pin. A connector's
# pin is taken to add the same. Wiring adds some; 10 pF is a short-trace
# guess. Only the simulation uses it.
_PIN_PF = 10.0
_TRACE_PF = 10.0


@dataclass(frozen=True)
class I2cLine:
    """The RC a flagged I²C line rises through, for ``spice/rc.py``. The bus
    capacitance is an estimate (10 pF per IC or connector pin + 10 pF of
    trace); the netlist doesn't carry it."""

    net: str
    r_ohm: float
    v_pull: float
    v_supply: float  # the lowest supply of a part on the line
    c_farad: float
    r_ref: str | None = None  # the pull-up, when there is just one
    supplied: str = ""  # the parts with that supply, as the report names them


def i2c_line(design: Design, calc: Calculation) -> I2cLine | None:
    """The circuit behind a flagged ``i2c_pullup`` with a pull-up, or None
    (unflagged, no pull-up, or a rail without a named voltage)."""
    if calc.kind != "i2c_pullup" or not calc.flagged or calc.value is None or not calc.pins:
        return None
    net = design.net_of(calc.pins[0])
    if net is None:
        return None
    ups = [r for r in _resistors(design, net) if not is_ground(r.other) and r.value > 0]
    pull_v = max((v for r in ups if (v := named_voltage(r.other)) is not None), default=None)
    ics = _ic_nodes(design, net)
    supplies = {ref: s[1] for ref in sorted({n.ref for n in ics}) if (s := _supply(design, ref))}
    if pull_v is None or not supplies:
        return None
    devices = sum(1 for n in design.nets[net] if _head(n.ref) in {"U", "IC", "J", "P", "CN"})
    c = (devices * _PIN_PF + _TRACE_PF) * 1e-12
    r_ref = ups[0].ref if len(ups) == 1 else None
    v_supply = min(supplies.values())
    supplied = ", ".join(_named(design, ref) for ref, v in supplies.items() if v == v_supply)
    return I2cLine(net, calc.value, pull_v, v_supply, c, r_ref, supplied)
