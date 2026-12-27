"""An ngspice simulation's result, RC or vendor model."""

from typing import Literal

from pydantic import BaseModel, Field

TimeUnit = Literal["ns", "µs", "ms"]


class SimLevel(BaseModel):
    """A horizontal reference line on a simulation plot."""

    v: float
    label: str
    danger: bool = Field(description="A limit the waveform shouldn't cross.")
    band: Literal["high", "low"] | None = Field(
        default=None, description="Which edge of a regulation band this line is, if one."
    )


class SimPeak(BaseModel):
    """An ammeter's peak in a vendor-model run (plan 006 step 1): the
    source's (``in``) or a switch-node pin's (``l2``). ``name`` is the same
    in an as-built run and its with-fix run, so the two line up."""

    name: str = Field(max_length=20)
    label: str = Field(max_length=200, description='"into U5.9 (L2) on +3V3", "from the input".')
    a: float = Field(
        description="The peak current, A: the larger of its maximum and minimum, signed; "
        "negative is current out of the pin (the label says so)."
    )
    t_s: float = Field(description="When it peaks, s.")


SimAnalysis = Literal["startup", "load_step", "dropout"]
"""What a vendor-model simulation checks (``spice.regulators``)."""

SimVerdict = Literal["passed", "flagged", "timed_out", "failed", "skipped"]
"""A vendor-model simulation's outcome: within the datasheet limits, outside
them, stopped at the timeout, ngspice failed, or not run (the text says why).
A ramped RC run is ``passed`` or ``flagged``; an RC run ngspice gave no
waveform for is ``failed``, and only a coding agent's review gets it."""


SimSource = Literal["schematic", "datasheet", "calculated", "assumption", "unknown"]
"""Where a simulated value comes from: a part or net of the schematic, a
datasheet page, other values, the app's own assumption, or nothing known."""


class SimValue(BaseModel):
    """One value a simulation used, and where it comes from."""

    name: str
    value: str
    source: SimSource
    where: str = Field(description='"R9", "U5\'s datasheet, p. 4", or what is assumed.')


class SimCheck(BaseModel):
    """One value measured on the waveform, beside its limit."""

    name: str
    measured: str
    limit: str = Field(description='"" when it has none.')
    within: bool | None = Field(description="None when nothing is checked.")


class SimGrounds(BaseModel):
    """What a simulation's report shows besides the waveform
    (``spice.report``): what it stands on, so a person can judge it."""

    why: str = Field(description="Why this circuit was picked.")
    corner: str
    model: str
    plotted: str = Field(description="What the waveform is the voltage of.")
    deck: str = Field(description="The whole deck; ``Simulation.deck`` may be cut.")
    values: list[SimValue]
    checks: list[SimCheck] = Field(default_factory=list)
    unmodelled: list[str] = Field(description="What the simulation leaves out, a sentence each.")


class SimRamp(BaseModel):
    """The regulator an enable/reset RC's rail comes from (plan 003 step
    4). With its datasheet start-up time the rail ramps up over it and the
    run checks that the pin releases only once the rail is in band; without
    one (``t_s`` None) the rail is a step at t = 0 and the caption says
    why."""

    regulator: str = Field(max_length=40)
    t_s: float | None = Field(
        default=None, gt=0, le=1.0, description="Start-up time from its datasheet facts."
    )
    accuracy: float = Field(gt=0, lt=0.5, description="Output accuracy, as a fraction.")
    accuracy_cited: bool = Field(description="False: ±5 % assumed, no datasheet value.")
    # The datasheet pages of both, for a report. Not sent to the browser.
    t_pages: list[int] = Field(default_factory=list, exclude=True)
    accuracy_page: int | None = Field(default=None, exclude=True)


class SimCircuit(BaseModel):
    """The RC behind an RC simulation, so a what-if can rebuild its deck
    (``RerunRequest``): a resistor from an ideal rail, a capacitor to
    ground. The refs are set where the netlist has a single part; an I²C
    line's capacitance is an estimate and has none. An enable/reset RC fed
    by a regulator carries its ``ramp``, so a what-if ramps the same way."""

    kind: Literal["i2c", "rc_delay"]
    net: str = Field(max_length=200)
    r_ohm: float
    c_farad: float
    v_rail: float
    v_supply: float | None = Field(
        default=None, description="I²C: the lowest supply of a part on the line."
    )
    r_ref: str | None = Field(default=None, max_length=40)
    c_ref: str | None = Field(default=None, max_length=40)
    ramp: SimRamp | None = None


class Simulation(BaseModel):
    """An ngspice transient, streamed as its own ``simulation`` event. The
    review never sees it, but the user can ask about it (``AskRequest``)
    and, for an RC run, re-run it with other values (``RerunRequest``).

    Two kinds: an RC node rising from 0 V (``spice/rc.py``: a flagged I²C line
    through its pull-up and estimated bus capacitance, or an enable/reset
    pin through its RC delay), with ``calc_id`` set; or a regulator's
    circuit run with its vendor model (``spice.regulators``), with ``ref``,
    ``analysis`` and ``verdict`` set, the backend's own finding checked
    against the datasheet limits. ``skipped`` says why a regulator whose
    model loads wasn't simulated (``text``); it has no samples. An RC run
    whose rail ramps up (``circuit.ramp.t_s``) has a ``verdict`` too:
    whether the pin releases after the rail is in band."""

    id: str = Field(max_length=20, description="sim1, … (RC); vm1, … (vendor model).")
    calc_id: str | None = Field(
        default=None, max_length=20, description="The Calculation it simulates."
    )
    ref: str | None = Field(default=None, max_length=40, description="The modelled IC.")
    analysis: SimAnalysis | None = None
    verdict: SimVerdict | None = None
    title: str = Field(max_length=200)
    deck: str = Field(max_length=4000, description="The ngspice netlist that was run.")
    t: list[float] = Field(max_length=500, description="Sample times, in t_unit.")
    t_unit: TimeUnit
    v: list[float] = Field(max_length=500)
    levels: list[SimLevel] = Field(max_length=10)
    text: str = Field(max_length=2000)
    circuit: SimCircuit | None = Field(
        default=None, description="RC runs only: what a what-if re-run rebuilds."
    )
    peaks: list[SimPeak] = Field(
        default_factory=list, max_length=10, description="Vendor-model runs: the ammeters' peaks."
    )
    fix_of: str | None = Field(
        default=None,
        max_length=20,
        description="A with-fix run: the as-built run it pairs with (plan 006 step 3).",
    )
    finding: str | None = Field(
        default=None, max_length=20, description="A with-fix run: the WiringFinding it fixes."
    )
    # For a report (``spice.report``). Not sent to the browser.
    grounds: SimGrounds | None = Field(default=None, exclude=True)
