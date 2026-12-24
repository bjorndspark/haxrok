"""Regulator and charger calculations.

- **regulator_output**: an adjustable regulator's output from its
  feedback divider, with the datasheet formula. Flagged when it is more
  than 8% from the voltage its output net is named for (+3V3 set to 0.73 V).
- **charge_current**: a charger's current from its program resistor.
- **dropout**: a fixed linear regulator's input minus its output, against
  the datasheet dropout. Flagged when the input rail's named voltage leaves
  less than the typical dropout (an AMS1117-3.3 on a 3.7 V rail).

The formulas for specific parts (feedback, program resistor) were read in
the named document; see ``reference.py`` for the notes from the same
sources.
"""

import re
from dataclasses import dataclass

from app.features.debug.circuit.calculations.nodes import _pins_of, _resistors
from app.features.debug.circuit.values import _short, format_ohms, is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation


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
