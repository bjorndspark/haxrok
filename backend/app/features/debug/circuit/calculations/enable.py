"""The enable and boot pin calculation.

- **enable_pin**: a pin that can't reach its working level. A regulator
  whose active-high enable is on its own output net, so it can never start;
  or an STM32F030/F070 BOOT0 that reaches a positive rail and never ground,
  so it boots the ROM bootloader (RM0360 Table 3). Flagged, except BOOT0 on
  an F030xC or F070x6, whose option bytes can override the pin: a hint there.
"""

import re

from app.features.debug.circuit.calculations.nodes import _ENABLE, _head
from app.features.debug.circuit.values import is_ground, named_voltage
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import Calculation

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
