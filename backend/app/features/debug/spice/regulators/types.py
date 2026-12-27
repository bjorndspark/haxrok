"""What the modules of ``regulators`` share: the dataclasses, and the
constants and number formatting that several of them use."""

from dataclasses import dataclass, field

from app.features.debug.kicad.design import Design
from app.features.debug.schemas import (
    PowerPart,
    PowerTree,
    SimAnalysis,
    SimGrounds,
    SimSource,
    SimValue,
    WiringFix,
)
from app.features.debug.spice.convert import ModelFiles

_RAMP = 50e-6  # the input's power-on ramp
_STEP = 0.25e-6  # print step, and the grid ``linearize`` puts the samples on
# Switching models (a switch-node pin) need the hand-built study's settings
# (plan 006 step 1): gear integration and relaxed tolerances, or ngspice
# stops with "timestep too small" in the first switching cycles; ``interp``
# keeps the output on the print grid; ``uic`` skips the operating point,
# which the models' internal state rarely solves.
_SWITCHING_OPTIONS = ".options method=gear reltol=0.01 abstol=1e-9 vntol=1e-5 itl4=100 interp"


Origin = tuple[SimSource, str]
"""Where a value comes from, as ``SimValue`` says it: ``source``, ``where``."""


def pages(ref: str, *on: int | None) -> str:
    """The pages of ``ref``'s datasheet, said: "U5's datasheet, p. 3, 7"."""
    known = ", ".join(str(p) for p in on if p is not None)
    return f"{ref}'s datasheet" + (f", p. {known}" if known else "")


@dataclass(frozen=True)
class Supply:
    """The range the ICs on the output can take, and where each end is from."""

    over: float
    over_label: str
    over_from: Origin
    droop: float
    droop_label: str
    droop_from: Origin


@dataclass(frozen=True)
class Switch:
    """A switch-node pin routed through an ammeter, ``Vam_<name>``."""

    name: str  # the ammeter's suffix, "l2"
    label: str  # "U5.9 (L2) on +3V3"


@dataclass(frozen=True)
class Limits:
    """What one deck's waveform is checked against."""

    ref: str
    vout: float
    vin: float
    lo: float
    hi: float
    accuracy: str  # "±1 %", or "±5 %, not cited"
    over: float  # overshoot ceiling
    over_label: str
    droop: float  # load-step floor
    droop_label: str
    t_event: float  # the load step or the sweep's start; the start-up window
    stop: float
    dropout: float | None = None
    vin_end: float | None = None
    reset: str | None = None  # the reset pin the RC drives, "U16.7 (NRST)"
    probes: tuple[str, ...] = ("out", "vin")  # the wrdata columns, in order
    switches: tuple[Switch, ...] = ()  # the switch-node pins with an ammeter
    switch_limit: float = 0.0  # a burst into a switch pin above this is flagged
    switch_label: str = ""
    switch_from: Origin = ("unknown", "")  # for the report (``grounds``)
    pg: str | None = None  # the power-good pin probed, "U5.11 (PG)"
    setup: str = ""  # the source, the parts between, and the load, said


@dataclass(frozen=True)
class Job:
    """One deck to run, with what to check its waveform against."""

    ref: str
    analysis: SimAnalysis
    title: str
    deck: str
    limits: Limits
    files: dict[str, bytes] = field(default_factory=dict, repr=False)
    nets: frozenset[str] = frozenset()  # the board nets the deck holds
    corner: str = "nominal"  # Corner.name
    fix_of: str | None = None  # a with-fix run: the as-built run it pairs with
    finding: str | None = None  # and the WiringFinding whose fix it applies
    # The same run with each mux on its chain as an ideal switch, the reason
    # said as ``_FOR_TIME``: set when a mux's model is in this one (plan 008
    # step 2). ``simulate`` runs it instead when the model doesn't fit the
    # time budget or its run times out.
    ideal: "Job | None" = field(default=None, repr=False)
    grounds: SimGrounds | None = field(default=None, repr=False)  # for the report


@dataclass(frozen=True)
class Fixed:
    """A wiring finding's fix applied to the board (plan 006 step 3): each
    chain it touches runs again on ``design``, beside the as-built run."""

    finding: str  # the WiringFinding's id, "wf1"
    fix: WiringFix
    design: Design  # the board with the fix (``roles.apply_fix``)
    tree: PowerTree | None  # its budgeted power tree


@dataclass(frozen=True)
class Skip:
    """A regulator whose model loads but that isn't simulated, and why."""

    ref: str
    title: str
    reason: str


@dataclass(frozen=True)
class _Cut:
    """The regulator's circuit as deck lines, with the nodes named."""

    vin: float
    vout: float
    current: float  # the load: the output rail's budget, else the rated output current
    nodes: dict[str, str]  # board net -> deck node
    lines: list[str]  # the regulator instance and the kept passives
    reset: str | None  # "U16.7 (NRST)" when a reset RC is kept (node ``rst``)
    switches: tuple[Switch, ...] = ()
    pg: tuple[str, str] | None = None  # (node, "U5.11 (PG)") when PG is on its own net
    src: str = "vin"  # the node the source drives: the chain's top net
    setup: str = ""  # the source, the chain's parts and the load, said
    source_net: str | None = None  # the chain's top net, for the title
    span: tuple[float, float] | None = None  # the source's range, when it has two ends
    # A mux's model on the chain (plan 008 step 1): its files, merged into
    # the regulator's, and the file each one's deck line includes.
    files: dict[str, bytes] = field(default_factory=dict, repr=False)
    includes: tuple[str, ...] = ()
    stepped: bool = False  # a mux's model on it needs its source stepped on
    # For the report (``grounds``): where the source's voltage and the load
    # come from, the chain's parts as ``setup`` says them, and the ICs whose
    # current isn't in the load.
    vin_from: Origin = ("unknown", "")
    load: tuple[SimValue, ...] = ()
    via: tuple[str, ...] = ()
    unknown: tuple[str, ...] = ()


@dataclass(frozen=True)
class Mux:
    """A mux or load switch on a chain that goes in as its vendor model
    (plan 008 step 1). ``wrap`` when its probe run showed the model doesn't
    draw its load current from its input (TI's TPS2121): a sense source on
    its output and an F-source drawing the same current from the input.
    ``stepped`` when the model only came up from an input stepped on at
    0 s (TI's TPS2121 stays off from a ramp): the chain's source steps."""

    m: ModelFiles
    wrap: bool
    share: float  # the probe's input current over its output current
    stepped: bool = False


@dataclass(frozen=True)
class Chain:
    """The path from a source to a regulator's input (plan 006 step 2):
    the nets on it, source first, and the part between each two."""

    nets: tuple[str, ...]  # the source's net first, the regulator's input last
    parts: tuple[PowerPart, ...]  # parts[i] joins nets[i] to nets[i + 1]
    kind: str  # "battery", "usb", "input", or "rail" (an upstream regulator's)
    vin: float | None  # the source's nominal: the middle of its range
    lo: float | None = None  # its range, for the min and max corners
    hi: float | None = None


@dataclass(frozen=True)
class Corner:
    """Where a start-up run sits (plan 006 step 4): at the source's
    nominal, min or max, or at nominal from a current-limited bench
    supply. Min and max take the parts' tolerances too: ceramic C and L
    at ``derate`` of their value."""

    name: str  # "nominal", "bench", "min", "max"
    vin: float | None = None  # the source's voltage; None: its nominal
    derate: float = 1.0
    limit: float | None = None  # the bench supply's current limit, A


NOMINAL = Corner("nominal")


def _v(x: float) -> str:
    return f"{x:.3f} V"
