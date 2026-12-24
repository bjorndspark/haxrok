"""Values the backend calculates from the netlist, before the model runs.

Each is exact arithmetic on part values in the netlist, so the model and
the UI can treat it as verified (``Calculation``, ids cf1, …). A few are
flagged, when the netlist as drawn contradicts itself or misses something
every such circuit needs. Each kind is described in the module that
calculates it.
"""

from app.features.debug.circuit.calculations.decoupling import _decoupling
from app.features.debug.circuit.calculations.enable import _boot_pin, _enable_loop
from app.features.debug.circuit.calculations.i2c import _i2c, _i2c_line
from app.features.debug.circuit.calculations.led import _is_led, _led
from app.features.debug.circuit.calculations.nodes import _head
from app.features.debug.circuit.calculations.overvoltage import _overvoltage
from app.features.debug.circuit.calculations.rc import _divider, _rc
from app.features.debug.circuit.calculations.regulator import (
    DROPOUT_RULES,
    FEEDBACK_RULES,
    PROGRAM_RULES,
    _dropout,
    _feedback,
    _program,
)
from app.features.debug.circuit.calculations.uart import _uart
from app.features.debug.circuit.calculations.usb_cc import _usb_cc
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation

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
