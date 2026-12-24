"""The board's power tree: rails, the parts between them and the operating states."""

from typing import Literal

from pydantic import BaseModel, Field

PowerSourceKind = Literal["usb", "battery", "input"]

PowerPartKind = Literal["regulator", "switch", "charger", "pass"]

# Where a rail's voltage comes from: its net's name, a feedback-divider
# calculation, the part's value (AMS1117-3.3), the datasheet's output
# voltage, the parts feeding it, USB's 5 V, a chemistry default, the user's
# value on the review form, or nothing found.
VoltageBasis = Literal[
    "named",
    "calculated",
    "fixed",
    "datasheet",
    "upstream",
    "usb",
    "charger",
    "default",
    "user",
    "unknown",
]


class PowerPart(BaseModel):
    """A part that makes a rail from other rails: a regulator, a power mux
    or load switch (more than one input), a battery charger, or a pass
    part (fuse, ferrite, 0 Ω, diode, slide switch)."""

    ref: str
    value: str
    kind: PowerPartKind
    inputs: list[str] = Field(description="The rails it takes power from.")
    output: str


class RailLoad(BaseModel):
    """One part drawing from a rail, and how much (``budget.apply``)."""

    ref: str
    ma: float | None = Field(description="Its most current from this rail; None when unknown.")
    note: str = Field(
        description='Where the figure comes from, e.g. "datasheet p.27" or "+3V3\'s load ×1.1".'
    )


class RailBudget(BaseModel):
    """A rail's load against what feeds it: the sum of its parts' maximum
    supply currents (a regulator or switch downstream counts its output's
    load), against the rated output current of the part that makes it."""

    load_ma: float = Field(description="The known part of the load: at least this much.")
    unknown: list[str] = Field(
        description="Parts with no supply-current figure, here or downstream."
    )
    loads: list[RailLoad]
    rated_ma: float | None = Field(description="What the parts making it are rated for.")
    rated_note: str = Field(description='Where the rating comes from, e.g. "U5 datasheet p.1".')
    over: bool = Field(
        description="The known load alone is above the rating: may fail, not verified, "
        "since peaks rarely coincide."
    )


class PowerRail(BaseModel):
    """A power net, its voltage range and where that comes from, the parts
    that make it and the ICs it supplies. A source (``source`` set) is a
    root: USB VBUS, a battery, or an input nothing on the board makes."""

    net: str
    source: PowerSourceKind | None = None
    min: float | None = Field(description="Volts; equal to max for a fixed rail.")
    max: float | None
    basis: VoltageBasis
    inferred: bool = Field(description="A guess the user should check, not a fact.")
    note: str = Field(description='Where the voltage comes from, e.g. "U5 feedback (cf1)".')
    fed_by: list[str] = Field(description="Refs of the parts that make it.")
    loads: list[str] = Field(description="ICs with a supply pin on it.")
    budget: RailBudget | None = Field(
        default=None, description="Its current budget, once the datasheets are read."
    )


class BackPower(BaseModel):
    """A rail that's down in an operating state but may be fed backwards
    from a live one: may fail, not verified."""

    rail: str
    via: list[str] = Field(description='The parts and pins it flows through, e.g. ["R17", "U2.5"].')
    text: str


class OperatingState(BaseModel):
    """Which rails are up from one combination of the power tree's sources
    (``states.walk``)."""

    sources: list[str]
    up: list[str]
    down: list[str]
    off: list[str] = Field(
        default_factory=list,
        description="Parts held off by their enable, or taken as on with nothing on it.",
    )
    back_powered: list[BackPower] = Field(default_factory=list)


class PowerTree(BaseModel):
    """The board's power tree, built from the netlist (``power.build``):
    rails roots first, the parts between them, and its operating states."""

    rails: list[PowerRail]
    parts: list[PowerPart]
    battery_override: bool = Field(
        default=False, description="The battery's range is the user's, from the review form."
    )
    states: list[OperatingState] = Field(default_factory=list)
