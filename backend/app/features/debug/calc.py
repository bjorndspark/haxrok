"""Values the backend calculates from the netlist, before the model runs.

Each is exact arithmetic on part values in the netlist, so the model and
the UI can treat it as verified (``Calculation``, ids cf1, …). A few are
flagged, when the netlist as drawn contradicts itself or misses something
every such circuit needs:

- **regulator_output**: an adjustable regulator's output from its
  feedback divider, with the datasheet formula. Flagged when it is more
  than 8% from the voltage its output net is named for (+3V3 set to 0.73 V).
- **charge_current**: a charger's current from its program resistor.
- **dropout**: a fixed linear regulator's input minus its output, against
  the datasheet dropout. Flagged when the input rail's named voltage leaves
  less than the typical dropout (an AMS1117-3.3 on a 3.7 V rail).
- **led_current**: rail → resistor → LED → ground, as a range over typical
  forward voltages. Flagged when an LED sits across a rail with no resistor.
- **i2c_pullup**: the pull-up on each SDA/SCL net. Flagged when there is
  none on this board (it may sit on a connected module; the text says so).
- **rc_delay**: R×C on an enable or reset pin with a pull-up and a
  capacitor to ground.
- **divider**: a two-resistor divider into an IC pin: the voltage there, or
  the ratio when the rail's name carries no voltage.
- **decoupling**: the capacitors to ground on each IC's supply rails.
  Flagged when a rail has none at all; fewer capacitors than the IC has
  power pins on the rail is reported without a flag (one shared capacitor
  can be a deliberate trade-off, as in the RP2040 minimal design).
- **usb_cc**: the Rd pull-downs on a USB-C receptacle's CC1 and CC2. Flagged
  when the two pins share one resistor, a pin has none, or one isn't
  5.1 kΩ ±10% (USB Type-C Specification, Rd for a sink).
- **overvoltage_pullup**: a pull-up from an IC signal pin (not I²C, which
  has its own check) to a named rail more than 0.3 V above the IC's I/O
  supply. Flagged, except on STM32 parts, whose 5 V tolerant (FT) pins the
  netlist can't tell apart: there it's a hint.
- **enable_pin**: a pin that can't reach its working level. A regulator
  whose active-high enable is on its own output net, so it can never start;
  or an STM32F030/F070 BOOT0 that reaches a positive rail and never ground,
  so it boots the ROM bootloader (RM0360 Table 3). Flagged, except BOOT0 on
  an F030xC or F070x6, whose option bytes can override the pin: a hint there.
- **uart**: always flagged. A net joining two IC transmit outputs, or IC
  receive inputs and nothing that transmits; both lines of one link wrong
  is reported once, as swapped. Direction comes from the pin's name or,
  for MCU pins named by port (PA9, GPIO0), from ``UART_PINS``.

The formulas for specific parts (feedback, program resistor) were read in
the named document; see ``reference.py`` for the notes from the same
sources.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass

from app.features.debug.kicad.design import Design, Node
from app.features.debug.schemas import Calculation

# --- value parsing --------------------------------------------------------------

# "100k", "22k1", "4k7", "470R", "0R", "1M", "2.2k", optionally with R/Ω after.
_OHMS = re.compile(r"(\d+(?:\.\d+)?)([RKM]?)(\d*)(?:R|Ω|OHMS?)?", re.IGNORECASE)
_OHM_MULT = {"": 1.0, "R": 1.0, "K": 1e3, "M": 1e6}

# "100n", "100nF", "4u7", "4.7uF", "1µF", "10p", "1uF/16V".
_FARADS = re.compile(r"(\d+(?:\.\d+)?)([PNUµM])(\d*)F?", re.IGNORECASE)
_FARAD_MULT = {"P": 1e-12, "N": 1e-9, "U": 1e-6, "µ": 1e-6, "M": 1e-6}


def _first_token(value: str) -> str:
    return re.split(r"[\s/,]", value.strip(), maxsplit=1)[0] if value.strip() else ""


def parse_ohms(value: str) -> float | None:
    """A resistor's value in ohms, from KiCad's value field ("22k1R 1%").
    None for anything else (DNP, empty, a part number)."""
    m = _OHMS.fullmatch(_first_token(value))
    if not m:
        return None
    whole, mult, frac = m.groups()
    if frac and "." in whole:
        return None
    return float(f"{whole}.{frac}" if frac else whole) * _OHM_MULT[mult.upper()]


def parse_farads(value: str) -> float | None:
    """A capacitor's value in farads ("100n", "4u7", "1uF/16V")."""
    m = _FARADS.fullmatch(_first_token(value))
    if not m:
        return None
    whole, mult, frac = m.groups()
    if frac and "." in whole:
        return None
    key = mult if mult == "µ" else mult.upper()
    return float(f"{whole}.{frac}" if frac else whole) * _FARAD_MULT[key]


def named_voltage(net: str) -> float | None:
    """The voltage a net's name promises: "+3V3" → 3.3, "/5V" → 5, "1.8V" → 1.8,
    "VBUS" → 5 (USB fixes it)."""
    name = net.rstrip("/").split("/")[-1].lstrip("+")
    if name.upper() in {"VBUS", "USB_VBUS", "VUSB"}:
        return 5.0
    m = re.fullmatch(r"(?:V[A-Z_]*)?(\d+)V(\d+)", name, re.IGNORECASE) or re.fullmatch(
        r"(\d+(?:\.\d+)?)V", name, re.IGNORECASE
    )
    if not m:
        return None
    return float(".".join(g for g in m.groups() if g))


def format_ohms(ohms: float) -> str:
    if ohms >= 1e6:
        return f"{ohms / 1e6:g} MΩ"
    if ohms >= 1e3:
        return f"{ohms / 1e3:g} kΩ"
    return f"{ohms:g} Ω"


def format_farads(farads: float) -> str:
    for unit, scale in (("µF", 1e-6), ("nF", 1e-9)):
        if farads >= scale:
            return f"{farads / scale:g} {unit}"
    return f"{farads / 1e-12:g} pF"


def format_seconds(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.2g} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.3g} ms"
    return f"{seconds * 1e6:.3g} µs"


# --- netlist helpers --------------------------------------------------------------

_GROUND = re.compile(r"^(A|D|P)?GND|^VSS|^0V$", re.IGNORECASE)


def _short(net: str) -> str:
    return net.rstrip("/").split("/")[-1]


def is_ground(net: str) -> bool:
    return _GROUND.match(_short(net)) is not None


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


# --- part-specific formulas --------------------------------------------------------


@dataclass(frozen=True)
class FeedbackRule:
    """An adjustable regulator: VOUT = vref × (1 + R_top/R_bottom)."""

    value_prefix: str
    fb_pin: str
    vref: float
    source: str


@dataclass(frozen=True)
class ProgramRule:
    """A charger whose current is ``k / R`` with R in kΩ and the result in mA."""

    value_prefix: str
    prog_pin: str
    k: float
    source: str


@dataclass(frozen=True)
class DropoutRule:
    """A fixed linear regulator: it needs VIN − VOUT ≥ its dropout."""

    value_prefix: str
    vin_pin: str
    vout_pin: str
    typical: float
    maximum: float
    source: str


FEEDBACK_RULES: tuple[FeedbackRule, ...] = (
    FeedbackRule("SY8088", "5", 0.6, "Silergy AN_SY8088, FB pin: VOUT = 0.6 V × (1 + R1/R2)"),
)

PROGRAM_RULES: tuple[ProgramRule, ...] = (
    # SOT-23-5 numbering (the package hobby boards use): PROG is pin 5.
    ProgramRule(
        "MCP7383", "5", 1000.0, "Microchip DS20001984H 5.0: IREG (mA) = 1000 V / RPROG (kΩ)"
    ),
)

DROPOUT_RULES: tuple[DropoutRule, ...] = (
    # SOT-223 numbering: 1 GND/ADJ, 2 VOUT, 3 VIN.
    DropoutRule(
        "AMS1117",
        "3",
        "2",
        1.1,
        1.3,
        "AMS ds1117, Electrical Characteristics: dropout 1.1 V typical, 1.3 V max at 0.8 A",
    ),
)

# How far a computed output may sit from the net's named voltage before it
# is flagged. 1% resistors and a ±2% reference land well inside 8%.
_TOLERANCE = 0.08


def _feedback(design: Design, ref: str, rule: FeedbackRule) -> Calculation | None:
    fb_ref = f"{ref}.{rule.fb_pin}"
    fb_net = design.net_of(fb_ref)
    if fb_net is None:
        return None
    resistors = _resistors(design, fb_net)
    bottom = [r for r in resistors if is_ground(r.other)]
    top = [r for r in resistors if not is_ground(r.other)]
    if len(top) != 1 or len(bottom) != 1 or bottom[0].value == 0:
        return None  # not a plain two-resistor divider; leave it to the model
    t, b = top[0], bottom[0]
    vout = rule.vref * (1 + t.value / b.value)
    expected = named_voltage(t.other)
    flagged = expected is not None and abs(vout - expected) > _TOLERANCE * expected
    text = (
        f"{ref} feedback divider: {t.ref} ({format_ohms(t.value)}) from {t.other} to FB "
        f"and {b.ref} ({format_ohms(b.value)}) from FB to ground set the output to "
        f"{rule.vref:g} V × (1 + {format_ohms(t.value)}/{format_ohms(b.value)}) = {vout:.2f} V "
        f"({rule.source})."
    )
    if expected is not None:
        text += (
            f" The output net {t.other} is named for {expected:g} V, so the divider is wrong."
            if flagged
            else f" That matches the {expected:g} V the net {t.other} is named for."
        )
    return Calculation(
        id="",
        kind="regulator_output",
        ic=ref,
        pins=[fb_ref, *_pins_of(t, b)],
        value=round(vout, 3),
        unit="V",
        expected=expected,
        flagged=flagged,
        text=text,
    )


def _program(design: Design, ref: str, rule: ProgramRule) -> Calculation | None:
    prog_ref = f"{ref}.{rule.prog_pin}"
    prog_net = design.net_of(prog_ref)
    if prog_net is None:
        return None
    to_ground = [r for r in _resistors(design, prog_net) if is_ground(r.other) and r.value > 0]
    if len(to_ground) != 1:
        return None
    r = to_ground[0]
    current = rule.k / (r.value / 1e3)
    return Calculation(
        id="",
        kind="charge_current",
        ic=ref,
        pins=[prog_ref, *_pins_of(r)],
        value=round(current, 1),
        unit="mA",
        expected=None,
        flagged=False,
        text=(
            f"{ref} charge current: {r.ref} ({format_ohms(r.value)}) from PROG to ground sets "
            f"{rule.k:g} V / {r.value / 1e3:g} kΩ = {current:.0f} mA ({rule.source})."
        ),
    )


def _fixed_output(value: str, prefix: str) -> float | None:
    """The output voltage in a fixed regulator's value: "AMS1117-3.3" → 3.3,
    "AMS1117-3V3" → 3.3; None for the adjustable part."""
    suffix = value.upper().removeprefix(prefix).lstrip("-_ ").split()[0:1]
    if not suffix:
        return None
    try:
        return float(suffix[0])
    except ValueError:
        return named_voltage(suffix[0])


_BATTERY = re.compile(r"BAT", re.IGNORECASE)
_LIION_FULL = 4.2  # a single Li-ion/LiPo cell, fully charged


def _dropout(design: Design, ref: str, rule: DropoutRule) -> Calculation | None:
    vin_ref, vout_ref = f"{ref}.{rule.vin_pin}", f"{ref}.{rule.vout_pin}"
    vin_net, vout_net = design.net_of(vin_ref), design.net_of(vout_ref)
    if vin_net is None or vout_net is None:
        return None
    vout = _fixed_output(design.parts[ref].value, rule.value_prefix) or named_voltage(vout_net)
    if vout is None:
        return None
    vin = named_voltage(vin_net)
    battery = vin is None and _BATTERY.search(_short(vin_net)) is not None
    if battery:
        vin = _LIION_FULL
    if vin is None:
        return None
    headroom = vin - vout
    head = (
        f"{ref} ({design.parts[ref].value}) headroom: VIN on {vin_net} "
        f"({vin:g} V{' if it is one Li-ion cell, fully charged' if battery else ''}) − VOUT "
        f"{vout:g} V = {headroom:.2f} V, against a dropout of {rule.typical:g} V typical, "
        f"{rule.maximum:g} V maximum ({rule.source})."
    )
    if headroom < rule.typical:
        tail = (
            f" That is below the dropout, so the output sags below {vout:g} V and follows "
            "the input"
            + (" (and a cell spends most of its charge below 4.2 V)." if battery else ".")
            + " A low-dropout regulator suits this rail better."
        )
    elif headroom < rule.maximum:
        tail = " Within the maximum dropout: it may drop out near full load."
    else:
        tail = " Enough headroom."
    return Calculation(
        id="",
        kind="dropout",
        ic=ref,
        pins=[vin_ref, vout_ref],
        value=round(headroom, 2),
        unit="V",
        expected=rule.typical,
        flagged=headroom < rule.typical and not battery,
        text=head + tail,
    )


# --- generic circuits -------------------------------------------------------------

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


def _i2c(design: Design, net: str, line: str) -> Calculation | None:
    ics = _ic_nodes(design, net)
    if not ics:
        return None
    ups = [r for r in _resistors(design, net) if not is_ground(r.other) and r.value > 0]
    ic_pins = [n.pin_ref for n in ics]
    if not ups:
        connectors = sorted({n.ref for n in design.nets[net] if _head(n.ref) in {"J", "P", "CN"}})
        where = (
            f" unless a module on {', '.join(connectors)} provides one"
            if connectors
            else ", and nothing else on the net could provide one"
        )
        return Calculation(
            id="",
            kind="i2c_pullup",
            ic=ics[0].ref,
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
        listed = ", ".join(f"{ref} (supply {rail}, {v:g} V)" for ref, (rail, v) in over)
        text += (
            f" That rail is {pull_v:g} V, above the supply of {listed}, so the line idles at "
            f"{pull_v:g} V on pins powered from a lower rail."
        )
    return Calculation(
        id="",
        kind="i2c_pullup",
        ic=ics[0].ref,
        pins=[*ic_pins, *_pins_of(*ups)],
        value=round(combined),
        unit="Ω",
        expected=None,
        flagged=bool(over),
        text=text,
    )


# I²C spec (UM10204, table 10): at most 10 pF per device pin. Wiring adds
# some; 10 pF is a short-trace guess. Only the simulation uses it.
_PIN_PF = 10.0
_TRACE_PF = 10.0


@dataclass(frozen=True)
class I2cLine:
    """The RC a flagged I²C line rises through, for ``spice.py``. The bus
    capacitance is an estimate (10 pF per device pin + 10 pF of trace); the
    netlist doesn't carry it."""

    net: str
    r_ohm: float
    v_pull: float
    v_supply: float  # the lowest supply of an IC on the line
    c_farad: float
    r_ref: str | None = None  # the pull-up, when there is just one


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
    supplies = [
        s[1] for ref in {n.ref for n in _ic_nodes(design, net)} if (s := _supply(design, ref))
    ]
    if pull_v is None or not supplies:
        return None
    devices = sum(1 for n in design.nets[net] if _head(n.ref) in {"U", "IC", "J", "P", "CN"})
    c = (devices * _PIN_PF + _TRACE_PF) * 1e-12
    r_ref = ups[0].ref if len(ups) == 1 else None
    return I2cLine(net, calc.value, pull_v, min(supplies), c, r_ref)


_DELAY_PIN = re.compile(r"^~?\{?(EN|CHIP_EN|ENABLE|RUN|N?RST|RESET|N?RESET)\}?$", re.IGNORECASE)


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


@dataclass(frozen=True)
class RcLine:
    """The RC an enable or reset pin rises through, for ``spice.py``.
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


# Power-input pin names: VDD, VCC, AVDD, IOVDD, VDDIO, USB_VDD, VIN, VI, VBAT, 3V3…
# Not VBUS or VS, which are often sense inputs.
# Not outputs (VOUT, VREG_VOUT) and not reserved or NC pins.
_POWER_IN = re.compile(
    r"^(?:\w+_)?(?:[ADP]|IO)?V(?:DD|CC)\w*$|^(?:VIN?|VBAT|VREG_IN|3V3|V\+)$",
    re.IGNORECASE,
)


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


# USB Type-C Specification, sink pull-down Rd = 5.1 kΩ ±10% on each CC pin.
_RD, _RD_TOL = 5100.0, 0.10
_CC_PIN = re.compile(r"^CC([12])$", re.IGNORECASE)


def _cc_pins(design: Design, ref: str) -> dict[str, Node]:
    """{"CC1": node, "CC2": node} for a connector, from its pin names."""
    found: dict[str, Node] = {}
    for nodes in design.nets.values():
        for n in nodes:
            if n.ref == ref and (m := _CC_PIN.match(n.function)):
                found.setdefault(f"CC{m.group(1)}", n)
    return found


def _usb_cc(design: Design, ref: str) -> Calculation | None:
    """A USB-C receptacle's CC pull-downs (Rd). Pins with an IC on their net
    (a PD controller or a CC logic chip) are left to that IC; a CC pin pulled
    up instead of down is a source port (Rp), reported without a flag."""
    cc = _cc_pins(design, ref)
    if set(cc) != {"CC1", "CC2"}:
        return None
    nets = {name: design.net_of(n.pin_ref) or "" for name, n in cc.items()}
    if any(_ic_nodes(design, net) for net in nets.values()):
        return None
    pins = [cc["CC1"].pin_ref, cc["CC2"].pin_ref]
    rule = "each CC pin needs its own 5.1 kΩ ±10% pull-down (Rd) to ground"
    if nets["CC1"] == nets["CC2"]:
        downs = [r for r in _resistors(design, nets["CC1"]) if is_ground(r.other)]
        value = 1 / sum(1 / r.value for r in downs if r.value > 0) if downs else None
        by = f" through {', '.join(r.ref for r in downs)}" if downs else ""
        return Calculation(
            id="",
            kind="usb_cc",
            ic=ref,
            pins=[*pins, *_pins_of(*downs)],
            value=round(value) if value else None,
            unit="Ω",
            expected=_RD,
            flagged=True,
            text=(
                f"USB-C {ref}: CC1 ({pins[0]}) and CC2 ({pins[1]}) are tied together on "
                f"{nets['CC1']} and share one pull-down{by}, but {rule}. With them shared, an "
                "e-marked USB-C to USB-C cable (most 5 A and laptop-charger cables) puts its "
                "~1 kΩ Ra on the same node, so the charger sees Ra instead of a sink and keeps "
                "VBUS off. USB-A to USB-C and plain USB-C cables still work, which hides it."
            ),
        )
    parts: list[str] = []
    problems: list[str] = []
    used: list[_Two] = []
    worst: float | None = _RD
    source = False
    for name in ("CC1", "CC2"):
        net = nets[name]
        resistors = [r for r in _resistors(design, net) if r.value > 0]
        downs = [r for r in resistors if is_ground(r.other)]
        ups = [r for r in resistors if not is_ground(r.other)]
        used += downs + ups
        if ups and not downs:
            listed = ", ".join(f"{r.ref} ({format_ohms(r.value)}) to {r.other}" for r in ups)
            parts.append(f"{name} is pulled up by {listed} (Rp: a source port, not a sink)")
            source = True
            continue
        if not downs:
            problems.append(f"{name} ({cc[name].pin_ref}) has no resistor to ground")
            worst = None
            continue
        value = 1 / sum(1 / r.value for r in downs)
        listed = ", ".join(f"{r.ref} ({format_ohms(r.value)})" for r in downs)
        parts.append(f"{name} has {listed} to ground")
        if abs(value - _RD) > _RD_TOL * _RD:
            problems.append(
                f"{name} sees {format_ohms(round(value))}, outside 4.59–5.61 kΩ"
                + (
                    " (56 kΩ, 22 kΩ and 10 kΩ are Rp pull-up values for a source)"
                    if value > _RD
                    else ""
                )
            )
            if worst is not None:
                worst = value
    flagged = bool(problems)
    text = f"USB-C {ref}:" + (f" {'; '.join(parts)}." if parts else "")
    if flagged:
        text += (
            f" {'; '.join(problems)}, but {rule}. Without it a USB-C to USB-C "
            "charger doesn't see a sink and never turns on VBUS; a USB-A to USB-C cable "
            "still works, which hides the fault."
        )
    elif not source:
        text += " Each CC pin has its own 5.1 kΩ Rd, as a USB-C sink needs."
    return Calculation(
        id="",
        kind="usb_cc",
        ic=ref,
        pins=[*pins, *_pins_of(*used)],
        value=round(worst) if worst is not None else None,
        unit="Ω",
        expected=_RD,
        flagged=flagged,
        text=text,
    )


# An active-high enable. Not ~{EN}, EN#, nSHDN: those are active-low.
_ENABLE = re.compile(r"^(EN|CE|ENABLE|CHIP_EN)$", re.IGNORECASE)
_OUTPUT = re.compile(r"^(VOUT|OUT|VO)$", re.IGNORECASE)


def _enable_loop(design: Design, ref: str) -> Calculation | None:
    """A regulator whose enable pin sits on its own output net: the output
    is 0 V until EN goes high, and EN only goes high from the output, so it
    never starts. Logic, not a threshold: no datasheet value is needed."""
    pins = [n for nodes in design.nets.values() for n in nodes if n.ref == ref]
    for en in (n for n in pins if _ENABLE.match(n.function)):
        net = design.net_of(en.pin_ref)
        if net is None or is_ground(net):
            continue
        out = next(
            (n for n in pins if _OUTPUT.match(n.function) and design.net_of(n.pin_ref) == net), None
        )
        if out is None:
            continue
        vin = next(
            (
                design.net_of(n.pin_ref)
                for n in pins
                if re.match(r"^(VIN|IN|VI)$", n.function, re.IGNORECASE)
            ),
            None,
        )
        fix = (
            f" Fix: tie {en.pin_ref} to {vin} (the input), or to a pin that sets it high."
            if vin
            else ""
        )
        return Calculation(
            id="",
            kind="enable_pin",
            ic=ref,
            pins=[en.pin_ref, out.pin_ref],
            value=None,
            unit="",
            expected=None,
            flagged=True,
            text=(
                f"{ref} ({design.parts[ref].value}): its enable {en.pin_ref} ({en.function}) is on "
                f"{net}, the same net as its own output {out.pin_ref} ({out.function}). The output "
                "is 0 V until EN is high, and EN only rises from the output, so the regulator "
                "never starts. A bench supply on the output rail can latch it on, which hides "
                f"the fault.{fix}"
            ),
        )
    return None


# STM32 parts whose boot area BOOT0 selects, from RM0360 (STM32F030x4/x6/x8/xC,
# STM32F070x6/xB) 2.5 Boot configuration, Table 3: BOOT0 = 0 boots main flash;
# BOOT0 = 1 boots system memory (the ROM bootloader), or SRAM if nBOOT1 = 0.
_BOOT_PARTS = re.compile(r"^STM32F0[37]0", re.IGNORECASE)
# STM32F030xC and STM32F070x6 only: option bytes (nSWBOOT0 = 0, nBOOT0 = 1)
# can make the chip ignore the pin, so a stuck pin is a hint there, not a fault.
_BOOT_OPTION = re.compile(r"^STM32F0(30[A-Z]C|70[A-Z]6)", re.IGNORECASE)
_BOOT_PIN = re.compile(r"(^|/)BOOT0$", re.IGNORECASE)
_BOOT_SOURCE = "RM0360 2.5 Boot configuration, Table 3"
# Parts that join their pins at DC in some position: resistors, switches,
# jumpers. A switch is taken as joining all its pins (the netlist doesn't name
# the common pin), which can only hide a stuck pin, never invent one.
_SWITCH_LIB = re.compile(r"SW|SPDT|SPST|JUMPER", re.IGNORECASE)


def _passes_dc(design: Design, ref: str) -> bool:
    part = design.parts.get(ref)
    return _head(ref) in {"R", "SW", "JP"} or (
        part is not None and _SWITCH_LIB.search(part.lib_part) is not None
    )


def _reach(design: Design, start: str, pin_ref: str) -> tuple[set[str], list[str]] | None:
    """The rails ``start`` reaches through resistors, switches and jumpers,
    and the parts on the way. None when anything else is on the way (an IC, a
    transistor, a header, a rail without a voltage in its name): the pin may
    be driven, so its level can't be read from the netlist. Capacitors are
    ignored; they don't set a DC level."""
    rails: set[str] = set()
    via: list[str] = []
    seen, todo = {start}, [start]
    while todo:
        net = todo.pop()
        if is_ground(net) or (named_voltage(net) or 0) > 0:
            rails.add(net)
            continue
        for node in design.nets.get(net, []):
            if node.pin_ref == pin_ref or _head(node.ref) == "C":
                continue
            if not _passes_dc(design, node.ref):
                return None
            if node.ref in via:
                continue
            via.append(node.ref)
            for other in design.nets:
                if other not in seen and any(n.ref == node.ref for n in design.nets[other]):
                    seen.add(other)
                    todo.append(other)
    return rails, via


def _boot_pin(design: Design, ref: str) -> Calculation | None:
    """An STM32 BOOT0 that can never be low: every path from it leads to a
    positive rail and none to ground, so the chip boots its ROM bootloader at
    every reset. Logic, not a threshold."""
    value = design.parts[ref].value
    if not _BOOT_PARTS.match(value):
        return None
    pins = [n for nodes in design.nets.values() for n in nodes if n.ref == ref]
    boot = next((n for n in pins if _BOOT_PIN.search(n.function)), None)
    net = design.net_of(boot.pin_ref) if boot else None
    if boot is None or net is None or (found := _reach(design, net, boot.pin_ref)) is None:
        return None
    rails, via = found
    if not rails or any(is_ground(r) for r in rails):
        return None
    option = _BOOT_OPTION.match(value) is not None
    path = (
        f" through {', '.join(f'{r} ({design.parts[r].value})' for r in sorted(via))}"
        if via
        else ""
    )
    caveat = (
        " On this part option bytes (nSWBOOT0 = 0, nBOOT0 = 1) can make it ignore the pin; "
        "check them before calling this a fault."
        if option
        else ""
    )
    return Calculation(
        id="",
        kind="enable_pin",
        ic=ref,
        pins=[boot.pin_ref],
        value=None,
        unit="",
        expected=None,
        flagged=not option,
        text=(
            f"{ref} ({value}): BOOT0 {boot.pin_ref} reaches only {', '.join(sorted(rails))}"
            f"{path}, never ground, so it is high at every reset and the chip boots system "
            "memory (the ROM bootloader) instead of main flash. BOOT0 = 0 selects main "
            "flash; BOOT0 = 1 selects system memory, or SRAM if nBOOT1 = 0 "
            f"({_BOOT_SOURCE}). Flashing over SWD still verifies, and a debug session that "
            "sets the PC still runs main(), which hides it. Fix: give BOOT0 a path to GND, "
            f"such as a 10 kΩ pull-down.{caveat}"
        ),
    )


@dataclass(frozen=True)
class UartPins:
    """The UART direction of MCU pins named only by port (PA9, GPIO0), for
    a part family. ``pins`` maps the symbol's pin name to its UART signal."""

    value_prefix: str
    pins: dict[str, str]
    source: str


_STM32_F0_G0 = {
    "PA2": "USART2_TX",
    "PA3": "USART2_RX",
    "PA9": "USART1_TX",
    "PA10": "USART1_RX",
    "PA14": "USART2_TX",
    "PA15": "USART2_RX",
    "PB6": "USART1_TX",
    "PB7": "USART1_RX",
}
# The small F030s have one USART: USART1 on all of these pins.
_STM32_F030_SMALL = {pin: "USART1_" + sig.rsplit("_", 1)[1] for pin, sig in _STM32_F0_G0.items()}
_ST_PIN_DATA = "ST STM32_open_pin_data (github.com/STMicroelectronics), mcu/"

UART_PINS: tuple[UartPins, ...] = (
    # Most specific prefix first: the first match wins.
    UartPins("STM32F030F4", _STM32_F030_SMALL, _ST_PIN_DATA + "STM32F030F4Px"),
    UartPins("STM32F030K6", _STM32_F030_SMALL, _ST_PIN_DATA + "STM32F030K6Tx"),
    UartPins("STM32F030", _STM32_F0_G0, _ST_PIN_DATA + "STM32F030C8Tx"),
    UartPins("STM32G030", _STM32_F0_G0, _ST_PIN_DATA + "STM32G030F6Px, G030K(6-8)Tx"),
    UartPins(
        "STM32F103",
        {
            "PA2": "USART2_TX",
            "PA3": "USART2_RX",
            "PA9": "USART1_TX",
            "PA10": "USART1_RX",
            "PB6": "USART1_TX",
            "PB7": "USART1_RX",
            "PB10": "USART3_TX",
            "PB11": "USART3_RX",
        },
        _ST_PIN_DATA + "STM32F103C(8-B)Tx",
    ),
    # Table 279: UART TX on GPIO 0, 4, 8, … and RX on GPIO 1, 5, 9, … (function F2).
    UartPins(
        "RP2040",
        {
            f"GPIO{n + k}": f"UART{0 if n in (0, 12, 16, 28) else 1}_{'TX' if k == 0 else 'RX'}"
            for n in range(0, 29, 4)
            for k in (0, 1)
        },
        "RP2040 Datasheet (build 2025-02-20), 2.19.2 Function Select, Table 279",
    ),
)

# Families whose USART has a TX/RX swap bit (ST's CMSIS device headers).
_SWAP_BIT = ("STM32F030", "STM32G030")

# A whole token of a pin name: TX, TXD, TXD0, U0TXD, U1RXD, … USART1_TX is
# split into USART1 and TX before matching.
_UART_TOKEN = re.compile(r"^(?:U\d)?(TX|RX)D?\d?$", re.IGNORECASE)
# Pins whose TX/RX names a status, not the data line (TX_LED, RXEN).
_NOT_DATA = {"LED", "EN", "ACT", "IND"}
# CAN and LIN transceivers name their input TXD (it takes the controller's
# TX), so an MCU TX on a transceiver's TXD is correct.
_TRANSCEIVER = re.compile(r"^(CAN[HL]?|LIN)$", re.IGNORECASE)


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[_/\-. ]", name.upper()) if t]


def _uart_dir(design: Design, node: Node) -> tuple[str, str, str] | None:
    """("TX" | "RX", why, source) for an IC pin, or None; source is "" when
    the pin's name says it. From the
    pin's own name, else from a ``UART_PINS`` table; never from the net's
    name, which is written from one end's point of view."""
    tokens = _tokens(node.function)
    if _NOT_DATA & set(tokens):
        return None
    found = {m.group(1).upper() for t in tokens if (m := _UART_TOKEN.match(t))}
    if len(found) == 1:
        return found.pop(), node.function, ""
    if found:
        return None  # both TX and RX in one name
    value = design.parts[node.ref].value.upper() if node.ref in design.parts else ""
    for table in UART_PINS:
        if value.startswith(table.value_prefix) and (sig := table.pins.get(node.function)):
            return sig.rsplit("_", 1)[1], f"{node.function} = {sig}", table.source
    return None


def _is_transceiver(design: Design, ref: str) -> bool:
    return any(
        n.ref == ref and _TRANSCEIVER.match(n.function)
        for nodes in design.nets.values()
        for n in nodes
    )


@dataclass(frozen=True)
class _UartEnd:
    node: Node
    direction: str
    why: str
    source: str


def _uart_net(design: Design, net: str) -> list[_UartEnd] | None:
    """The UART ends on a net when they can't work: two transmit outputs,
    or receive inputs with nothing transmitting. None when the net is fine
    or isn't a UART line between ICs."""
    ends = [
        _UartEnd(n, *d)
        for n in _ic_nodes(design, net)
        if not _is_transceiver(design, n.ref) and (d := _uart_dir(design, n))
    ]
    if len({e.node.ref for e in ends}) < 2:
        return None
    # A pass-through symbol (a board outline, a module footprint) names its
    # pin after the chip's own signal: RXD/GPIO20 on GPIO20/U0RXD. A shared
    # non-direction token means the same signal, not two ends of a link.
    for a in ends:
        for b in ends:
            if a.node.ref != b.node.ref:
                shared = set(_tokens(a.node.function)) & set(_tokens(b.node.function))
                if any(not _UART_TOKEN.match(t) for t in shared):
                    return None
    tx = [e for e in ends if e.direction == "TX"]
    if len(tx) >= 2:
        return ends
    # Receivers only: a header on the net may bring the transmitter in.
    if not tx and not any(_head(n.ref) in {"J", "P", "CN"} for n in design.nets[net]):
        return ends
    return None


def _uart(design: Design) -> list[Calculation]:
    """Flagged UART links: TX wired to TX, RX to RX. When both lines of one
    link are wrong between the same ICs, that's one swap, reported once."""
    bad = [(net, ends) for net in sorted(design.nets) if (ends := _uart_net(design, net))]
    by_pair: dict[frozenset[str], list[tuple[str, list[_UartEnd]]]] = {}
    for net, ends in bad:
        by_pair.setdefault(frozenset(e.node.ref for e in ends), []).append((net, ends))
    calcs = []
    for group in by_pair.values():
        lines = []
        for net, ends in group:
            kind = "two transmit outputs" if ends[0].direction == "TX" else "only receive inputs"
            listed = ", ".join(f"{e.node.pin_ref} ({e.why})" for e in ends)
            lines.append(f"{net} joins {kind}: {listed}")
        both = {ends[0].direction for _, ends in group} == {"TX", "RX"}
        text = f"UART: {'; '.join(lines)}. " + (
            "TX and RX are swapped: each TX must go to the other side's RX. Both outputs "
            "idle high, so the fight is silent until one transmits, and nothing gets through "
            "in either direction."
            if both
            else "Each TX must go to the other side's RX; as drawn nothing drives the "
            "receive side of this line."
        )
        text += " Fix: cross the lines (bodge wires on the bench)."
        sources = sorted({e.source for _, ends in group for e in ends if e.source})
        if sources:
            text += f" Pin functions: {'; '.join(sources)}."
        if any(
            design.parts[e.node.ref].value.upper().startswith(_SWAP_BIT)
            for _, ends in group
            for e in ends
            if e.node.ref in design.parts
        ):
            text += (
                " In firmware, the STM32's USART_CR2 SWAP bit (bit 15) swaps TX and RX "
                "(ST CMSIS headers stm32f030x8.h, stm32g030xx.h)."
            )
        nodes = [e.node for _, ends in group for e in ends]
        calcs.append(
            Calculation(
                id="",
                kind="uart",
                ic=nodes[0].ref,
                pins=[n.pin_ref for n in nodes],
                value=None,
                unit="",
                expected=None,
                flagged=True,
                text=text,
            )
        )
    return calcs


# Enough to cover a board's regulators, chargers and buses without drowning
# the model's input in LED arithmetic.
_MAX = 16


def lookup(design: Design) -> list[Calculation]:
    """Every calculation the netlist supports, flagged ones first, ids cf1…"""
    calcs: list[Calculation] = []
    fb_nets: set[str] = set()
    for part in sorted(design.parts.values(), key=lambda p: p.ref):
        value = part.value.upper()
        for fb in FEEDBACK_RULES:
            if value.startswith(fb.value_prefix) and (c := _feedback(design, part.ref, fb)):
                calcs.append(c)
                fb_nets.add(design.net_of(f"{part.ref}.{fb.fb_pin}") or "")
        for prog in PROGRAM_RULES:
            if value.startswith(prog.value_prefix) and (c := _program(design, part.ref, prog)):
                calcs.append(c)
                fb_nets.add(design.net_of(f"{part.ref}.{prog.prog_pin}") or "")
        for drop in DROPOUT_RULES:
            if value.startswith(drop.value_prefix) and (c := _dropout(design, part.ref, drop)):
                calcs.append(c)
        if _is_led(design, part.ref) and (c := _led(design, part.ref)):
            calcs.append(c)
        if _head(part.ref) in {"J", "P", "CN", "USB"} and (c := _usb_cc(design, part.ref)):
            calcs.append(c)
        if _head(part.ref) in {"U", "IC"} and (c := _decoupling(design, part.ref)):
            calcs.append(c)
        if _head(part.ref) in {"U", "IC"} and (c := _enable_loop(design, part.ref)):
            calcs.append(c)
        if _head(part.ref) in {"U", "IC"} and (c := _boot_pin(design, part.ref)):
            calcs.append(c)
    for net in sorted(design.nets):
        if net in fb_nets:
            continue
        if line := _i2c_line(design, net):
            if c := _i2c(design, net, line):
                calcs.append(c)
        else:
            if c := _rc(design, net) or _divider(design, net):
                calcs.append(c)
            if c := _overvoltage(design, net):
                calcs.append(c)
    calcs += _uart(design)
    calcs.sort(key=lambda c: not c.flagged)
    return [c.model_copy(update={"id": f"cf{i}"}) for i, c in enumerate(calcs[:_MAX], start=1)]


def format_calculations(calcs: list[Calculation]) -> str:
    """The calculations as the model reads them."""
    if not calcs:
        return (
            "(none: no regulator divider or headroom, charger, LED, I²C, RC, divider, "
            "decoupling, USB-C CC, over-voltage pull-up, enable loop, stuck BOOT0 or "
            "miswired UART circuit recognised)\n"
        )
    return "\n".join(f"{c.id}{' FLAGGED' if c.flagged else ''}: {c.text}" for c in calcs) + "\n"
