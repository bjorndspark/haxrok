"""What the model reads from one datasheet (one call per datasheet)."""

from typing import Literal

from pydantic import Field

from app.features.debug.schemas.vocabulary import _Strict

PinRole = Literal[
    "supply_in", "supply_out", "ground", "switch", "feedback", "enable", "signal", "other"
]
"""What a pin is for, as ``roles`` checks it: power in or out, ground, a
switch node (connects only to the power inductor), the feedback input that
senses the output, an enable input, any other signal, or none of these."""


class PinFact(_Strict):
    """What one pin of the board's package does, per the datasheet."""

    pin: str = Field(description="The pin number on the board's package, as listed to you.")
    name: str = Field(description='The datasheet\'s name for the pin, e.g. "BOOT0".')
    function: str = Field(description="What the pin does, in one short sentence.")
    role: PinRole = Field(
        description="supply_in: power into the IC. supply_out: the power it puts out. "
        "ground. switch: a switch node, which the datasheet connects only to the power "
        "inductor (SW, LX, L1, L2, PH). feedback: the input that senses the output for "
        "regulation (FB), not a second divider pin. enable: an on/off input. signal: any "
        "other input or output. other: none of these (NC, a capacitor-only pin)."
    )
    page: int = Field(description="The page the pin is described on (=== Page N ===).")


LimitKind = Literal["absolute_maximum", "recommended", "characteristic"]
"""Which table a limit is from: absolute maximum ratings (exceeding them
damages the part), recommended operating conditions, or any other
characteristic (thresholds, timings, currents)."""


class LimitFact(_Strict):
    """One threshold or limit a schematic review needs: absolute maximums,
    operating ranges, thresholds, reset and start-up times. ``pins`` and
    ``all_pins`` say which board pins it applies to, so ``voltage.check``
    can compare each pin's rail with it without matching names in text."""

    parameter: str = Field(description='What is limited, e.g. "VDD supply voltage".')
    kind: LimitKind = Field(
        description="absolute_maximum: from the absolute maximum ratings. recommended: "
        "from the recommended operating conditions. characteristic: anything else."
    )
    pins: list[str] = Field(
        description="The board pin numbers, as listed to you, whose voltage or current "
        'this limits (every pin named VDD for "VDD supply voltage"); [] if it names no '
        "pin or applies to every pin."
    )
    all_pins: bool = Field(
        description='true when it applies to every pin or every I/O pin ("voltage on any '
        'pin"); false otherwise.'
    )
    min: float | None
    typ: float | None
    max: float | None
    unit: str = Field(description='"V", "mA", "ms", "kΩ", …')
    conditions: str = Field(description='Conditions as printed, e.g. "TA = 25 °C"; "" if none.')
    page: int


AppPartKind = Literal["resistor", "capacitor", "inductor", "diode", "crystal", "other"]


class AppPart(_Strict):
    """One part of the datasheet's typical application circuit."""

    role: str = Field(description='What the part is for, e.g. "input capacitor".')
    kind: AppPartKind
    value: str = Field(description='Value as printed, e.g. "10 µF", "100 kΩ"; "" if not given.')
    pins: list[str] = Field(
        description="The IC's pin numbers (board package) the part connects to, or [] if "
        "it connects to none directly."
    )
    page: int
    min: float | None = Field(
        description="The smallest value the datasheet allows for this part, in unit; null "
        "if it prints none (a typical value alone is not a minimum)."
    )
    max: float | None = Field(description="The largest value it allows, in unit; or null.")
    unit: str = Field(
        description='The unit of min and max as printed, e.g. "µF", "kΩ", "µH"; "" if both '
        "are null."
    )
    range_page: int | None = Field(
        description="The page min and max are printed on (it may be another page than the "
        "circuit, e.g. a recommended-components table); null if both are null."
    )
    required: bool = Field(
        description="false when the datasheet calls the part optional, or it only serves "
        "a feature a board may not use (a power-good pull-up, a low-speed crystal, a "
        "soft-start or feed-forward capacitor); true otherwise."
    )


PinRuleKind = Literal["reserved", "input_only", "strapping", "usb_d_plus", "usb_d_minus"]
"""A microcontroller pin's rule (``mcu.check``): reserved for in-package
flash or PSRAM, input only, a strapping pin sampled at reset, or the
built-in USB's D+ or D-."""

BootLevel = Literal["high", "low", "either"]


class PinRuleFact(_Strict):
    """A rule the datasheet sets on some of a microcontroller's pins:
    where the board may not use them, or the level they need at reset."""

    kind: PinRuleKind = Field(
        description="reserved: the datasheet says not to connect or use the pin (it is "
        "taken by in-package flash or PSRAM, or not available on this variant). "
        "input_only: the pin can't drive an output. strapping: the chip samples it at "
        "reset to choose its boot mode or a setting. usb_d_plus, usb_d_minus: the built-in "
        "USB's D+ or D- line."
    )
    pins: list[str] = Field(description="The board pin numbers it applies to, as listed to you.")
    boot_level: BootLevel = Field(
        description="strapping only: the level the pin must have at reset for the normal "
        "boot from flash with this part's settings (high, low), or either when that boot "
        "doesn't depend on it. either for every other kind."
    )
    internal_pull: Literal["high", "low"] | None = Field(
        description="strapping only: the way the chip's own pull holds the pin at reset "
        "(high for a pull-up, low for a pull-down); null when it has none, it isn't "
        "printed, or for every other kind."
    )
    pull_kohms: float | None = Field(
        description="strapping only: that internal pull's typical resistance in kΩ as "
        "printed; null when only a min-max range or no value is printed."
    )
    threshold: float | None = Field(
        description="strapping only: the input threshold the pin must pass to read as "
        "boot_level, as a fraction of VDD exactly as printed (VIH for high, VIL for low; "
        '0.75 for "0.75 × VDD"); null when printed only in volts, or not at all.'
    )
    hold_ms: float | None = Field(
        description="strapping only: how long after reset (EN or nRST rising) the chip "
        "latches the strapping pins (the hold time), in ms; null if not printed."
    )
    condition: str = Field(
        description="When the rule depends on a variant or setting the part's value doesn't "
        'settle, that condition as printed (e.g. "on modules with octal PSRAM"); "" when '
        "it applies to this part as named."
    )
    text: str = Field(
        description="The rule in one short sentence, with the internal pull at reset if printed."
    )
    page: int


SequenceOrder = Literal["first", "together"]
"""How two of an IC's supplies must come up (``sequencing.check``): one
no later than the other, or together."""


class SequencingFact(_Strict):
    """An order the datasheet requires between two of the IC's supplies at
    power-up, by the board pins that take them."""

    first: list[str] = Field(
        description="The board pin numbers, as listed to you, of the supply that must come "
        "up first (or, for together, one of the two)."
    )
    then: list[str] = Field(
        description="The board pin numbers of the supply that must come up after it, or at "
        "the same time (for together, the other one)."
    )
    order: SequenceOrder = Field(
        description="first: the first supply must be up before the other, or at the same "
        'time ("VDDA must be provided first", "core before I/O"). together: they must '
        'come up together or within a time of each other ("VDD and VDDIO within 10 ms").'
    )
    time_limit: str = Field(
        description='Any time printed between them, as printed (e.g. "within 10 ms"); "" if none.'
    )
    text: str = Field(description="The requirement in one short sentence, as printed.")
    page: int


class DatasheetFacts(_Strict):
    """Everything one model call reads from one datasheet."""

    pins: list[PinFact]
    limits: list[LimitFact]
    application: list[AppPart]
    pin_rules: list[PinRuleFact] = Field(
        description="The pin rules of a microcontroller, SoC or module; [] for any other part."
    )
    sequencing: list[SequencingFact] = Field(
        description="The order its supplies must come up in at power-up; [] if the datasheet "
        "sets none."
    )
