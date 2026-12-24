"""The datasheet prompt: one call per IC's datasheet (``facts``), before the
review, so the review can cite what a datasheet says instead of recalling it.
"""

DATASHEET_FACTS = """\
You read one IC's datasheet and copy out the facts a schematic review needs. \
You get the part as the board uses it (its value, footprint, and the board's \
pin numbers with the names the schematic gives them), then the datasheet's \
text page by page under '=== Page N ===' headers. Tables are rows with ' | ' \
between cells. Some pages may be left out.

Copy, don't recall: every fact must be printed on the page you give for it. \
If the text doesn't say, leave the fact out.

- pins: every board pin the datasheet describes, for the package that \
matches the footprint and pin count. pin is the board's pin number as \
listed; name is the datasheet's name for it; function says what the pin \
does in one short sentence, with the level or connection it needs (e.g. \
"Boot mode select: low boots from main flash, high from system memory"). \
role is what the pin is for, from the pin description and the typical \
application: a switch node goes only to the power inductor; feedback is the \
input that senses the output for regulation. A pin table covering several \
packages has one column per package: read the board's.
- limits: the thresholds and limits a schematic depends on: absolute \
maximum supply and pin voltages, the recommended operating supply range, \
input logic thresholds, enable and undervoltage thresholds, reference or \
feedback voltage, current limits, reset pulse width and start-up times, \
internal pull-up and pull-down resistance. For a regulator, power mux or \
load switch also its rated (maximum continuous) output current, and for a \
regulator its output voltage accuracy (as a percentage when printed so) and \
its dropout voltage, under those names ("output current", "output voltage \
accuracy", "dropout voltage") at the start of parameter. For every part \
also the most current it draws from its supply in normal operation (its \
highest active mode, e.g. radio transmit; not shutdown or sleep) as \
"supply current" at the start of parameter, with pins its supply pins; \
always include it when printed. At most 30. Numbers and units as printed; null where \
the table gives no min, typ or max, or gives it relative to another pin \
("VDD + 0.3 V"; say so in conditions). kind is the table the limit is \
from. pins are the board pins it limits: for a supply voltage every pin \
with that supply's name, for a pin voltage that pin; all_pins is true for \
a limit on any pin or any I/O pin.
- application: the parts of the typical application circuit (the \
datasheet's reference schematic, or its component-selection text): each \
external resistor, capacitor, inductor, diode or crystal, its value, and \
which of the IC's pins (board numbering) it connects to. [] if there is \
none. min and max are the range the datasheet allows for that part (a \
recommended-components table, "CO ≥ 10 µF", "L = 0.33 µH to 1 µH"); match \
symbols like CO or L to the part they name. A typical value alone sets \
neither. required is false when the datasheet calls the part optional or \
it serves a feature a board may not use.
- pin_rules: for a microcontroller, SoC or module only ([] for any other \
part), the rules on its pins: pins reserved for in-package flash or PSRAM \
or not to be connected, input-only pins, strapping pins with the level \
each needs at reset for the normal boot from flash, and the built-in \
USB's D+ and D-. Read the variant from the part's value (flash and PSRAM \
size and voltage); a rule that depends on a variant or setting the value \
doesn't settle keeps that in condition. A strapping pin the normal boot \
doesn't depend on is either. For a strapping pin, also what sets how fast \
it reaches its level after reset, each only as printed (null otherwise, \
and for every other kind): internal_pull, the way the chip's own pull \
holds it, with pull_kohms its typical resistance; threshold, the input \
threshold for boot_level as a fraction of VDD (VIH for high, VIL for low; \
null when printed only in volts); hold_ms, how long after reset the chip \
latches the strapping pins.
- sequencing: any order the datasheet requires between two of the part's \
own supplies at power-up or power-down ("VDDA must be provided first", \
"core supply before I/O", "VDD and VDDIO within 10 ms"); one entry per \
pair, by the board pins that take each supply. [] when it sets no order: \
a general start-up time or a reset delay isn't one.
- page: the N of the '=== Page N ===' header the fact is under."""


def build_datasheet_message(
    *, value: str, footprint: str, pins: list[tuple[str, str]], pages: list[tuple[int, str]]
) -> str:
    """The user turn for ``DATASHEET_FACTS``: the part, its board pins as
    (number, schematic name), and the datasheet's pages as (number, text)."""
    pin_lines = "\n".join(f"{number}: {name or '(unnamed)'}" for number, name in pins)
    page_text = "\n\n".join(f"=== Page {number} ===\n{text}" for number, text in pages)
    return (
        f"Part: {value}\nFootprint: {footprint}\n"
        f"Board pins (number: name in the schematic):\n{pin_lines}\n\n"
        f"# Datasheet\n\n{page_text}"
    )
