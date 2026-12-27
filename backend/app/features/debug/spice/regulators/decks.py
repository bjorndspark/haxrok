"""Builds the decks for a regulator's circuit, and the limits each waveform
is checked against (plan 004 step 6).

The source ramps up at power-on, and the ICs on the output are replaced by
a resistor drawing the rail's budget (plan 005 step 5; the datasheet's
rated output current without one). Each analysis the user picked becomes
one deck:

- ``startup``: the load switches on once the rail passes the downstream
  ICs' minimum supply; the rail settles within the output accuracy,
  doesn't overshoot the downstream ICs' maximum supply, and a reset RC
  releases only after the rail is in band;
- ``load_step``: from 10 % to the load once the rail is up; the
  droop stays above the downstream ICs' minimum supply and the rail
  recovers into band;
- ``dropout``: the input swept down until the output leaves its band;
  flagged when that happens within 10 % of the nominal input. Only for a
  regulator whose datasheet gives a dropout voltage.

An ammeter sits on the source too, and every ammeter's peaks are measured
in every deck (MAX and MIN). A model with a switch-node pin gets the
switching solver settings (gear, relaxed tolerances, ``uic``).

The limits come from the datasheet facts (``facts.DatasheetReading.limits``):
the regulator's rated current, switch current limit (the one of the mode it
runs in), accuracy (±5 % without one), start-up time, dropout and typical
input; the downstream ICs' supply range (nominal ±10 % without one). A
regulator that can't be set up this way (no rated current, a model pin with
no board pin, an enable driven by another IC) yields a ``Skip`` that says why.

Start-up runs at corners (plan 006 step 4): the source's nominal, then
nominal from a current-limited bench supply (``BENCH_CURRENT_LIMIT_A``,
assumed), then the source's min and max when its range has two ends, with
ceramic capacitors and inductors at −20 % there. Each corner is its own
run, named in its title and setup sentence; load step and dropout run at
nominal only.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace

from app.core.config import settings
from app.core.logging import get_logger
from app.features.debug.circuit.values import format_seconds
from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.datasheets.regulator import (
    Ratings,
    RegulatorMode,
    SwitchLimit,
    ratings,
    supply_range,
)
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import PowerTree, SimAnalysis, SimValue, SpiceModelStatus
from app.features.debug.spice.convert import ModelFiles
from app.features.debug.spice.rc import one_line
from app.features.debug.spice.regulators.cut import _cut, _is_ic
from app.features.debug.spice.regulators.grounds import grounds
from app.features.debug.spice.regulators.types import (
    _RAMP,
    _STEP,
    _SWITCHING_OPTIONS,
    NOMINAL,
    Corner,
    Job,
    Limits,
    Mux,
    Origin,
    Skip,
    Supply,
    _Cut,
    _v,
    pages,
)

logger = get_logger(__name__)

_WINDOW_NO_FACTS = 1e-3  # start-up window when the datasheet gives no times
_WINDOW_MAX = 5e-3
_LOAD_STEP_AFTER = 150e-6  # simulated after the load step
_SWEEP = 500e-6  # the dropout sweep's length
_LIGHT = 0.1  # the load step's light load, as a share of the rated current
_DEFAULT_SUPPLY = 0.10  # downstream supply range without facts: nominal ±10 %
_LINEAR_OPTIONS = ".options klu reltol=0.003"
_UNCITED_SWITCH = 2.0  # without a switch current limit: this many times the rated current
_LOAD_HYSTERESIS = 0.02  # the start-up load's switch, as a share of the output voltage
# A mux's reason, in an ideal-switch twin's setup, until ``simulate`` says
# why it ran that one (``_because``).
_FOR_TIME = "its model is left out of this run for time"
_DERATE = 0.8  # ceramic C (DC bias) and L at the min and max corners
# The bench supply's current limit is smooth: a resistor this size at low
# current, saturating at the limit (a tanh), so ngspice sees no corner.
_BENCH_R = 0.05


def _window(rate: Ratings) -> float:
    """The start-up window: the ramp, then the datasheet's start-up time
    with a margin, so it ends soon after the rail settles."""
    if rate.startup is None:
        return _WINDOW_NO_FACTS
    return min(_RAMP + 1.1 * rate.startup, _WINDOW_MAX)


def _window_said(ref: str, rate: Ratings, cut: _Cut) -> SimValue:
    """The start-up window, and where it comes from. The window holds
    ``_RAMP`` even when ``cut`` steps its source on, which then has no rise."""
    rise = format_seconds(_RAMP)
    ramp = f"a fixed {rise}" if cut.stepped else f"the source's {rise} rise"
    source = "datasheet"
    where = f"{ramp} + 1.1 × the start-up time, {pages(ref, *rate.startup_pages)}"
    if rate.startup is None:
        source, where = "assumption", f"no start-up time among {ref}'s datasheet facts"
    elif _RAMP + 1.1 * rate.startup > _WINDOW_MAX:
        source = "assumption"
        where = (
            f"cut short: {pages(ref, *rate.startup_pages)} gives a start-up time of "
            f"{format_seconds(rate.startup)}"
        )
    return SimValue.model_validate(
        {
            "name": "Start-up window",
            "value": format_seconds(_window(rate)),
            "source": source,
            "where": where,
        }
    )


def _running_mode(vin: float, vout: float) -> tuple[RegulatorMode, str]:
    """The mode a regulator runs in from ``vin``, and how ``vin`` compares
    with ``vout``, said."""
    if math.isclose(vin, vout):
        return "buck-boost", "equal to"
    return ("buck", "above") if vin > vout else ("boost", "below")


def _switch_limit(
    ref: str, rate: Ratings, cut: _Cut, falls: bool = False
) -> tuple[float, str, Origin]:
    """The most current a switch pin may carry in ``cut``, its label, and
    where it comes from: the limit of the mode the regulator runs in, else
    one whose fact names no mode, else another mode's (an assumption). When
    the input ``falls`` from above the output to below it during the run, the
    regulator goes through every mode, and the highest limit counts. With no
    limit among the facts, ``_UNCITED_SWITCH`` times the rated current."""
    if not rate.switch_limits:
        rated = rate.current if rate.current is not None else cut.current
        what = "rated" if rate.current is not None else "load's"
        label = f"{_UNCITED_SWITCH:g}× the {what} {rated:g} A, not cited"
        return _UNCITED_SWITCH * rated, label, ("assumption", label)
    mode, compared = _running_mode(cut.vin, cut.vout)

    def rank(x: SwitchLimit) -> int:
        return 0 if mode in x.modes else 1 if not x.modes else 2

    # min() and max() keep the facts' order among limits that rank the same.
    limit = min(rate.switch_limits, key=rank)
    highest = max(rate.switch_limits, key=lambda x: x.amps)
    crossed = falls and mode != "boost" and highest.amps > limit.amps
    if crossed:
        limit = highest
    where = pages(ref, limit.page)
    named = " and ".join(sorted(limit.modes))
    label = f"the {named + ' ' if named else ''}switch current limit, p. {limit.page}"
    volts = f"the source ({_v(cut.vin)}) is {compared} the output ({_v(cut.vout)})"
    if crossed:
        why = f"the highest limit, as {volts} and the input can fall below the output in this run"
        return limit.amps, label, ("datasheet", f"{where}: {named + ', ' if named else ''}{why}")
    if not limit.modes:
        return limit.amps, label, ("datasheet", where)
    if mode in limit.modes:
        return limit.amps, label, ("datasheet", f"{where}: the {named} limit, as {volts}")
    return (
        limit.amps,
        f"{label}; no {mode} limit among the datasheet facts",
        (
            "assumption",
            f"{where}, gives the {named} limit; no {mode} limit among {ref}'s "
            f"datasheet facts, and {volts}",
        ),
    )


def _source(wave: str, node: str = "vin", limit: float | None = None) -> list[str]:
    """The source, ``wave`` from 0 V, through the input ammeter onto
    ``node`` (the chain's top net): i(vam_in) is the current it gives.
    With ``limit``, a bench supply: the ideal source behind a smooth
    current limit (a behavioural current source, ``_BENCH_R`` below it)."""
    if limit is None:
        return [f"Vsrc src 0 PWL({wave})", f"Vam_in src {node} 0"]
    return [
        f"Vsrc sup 0 PWL({wave})",
        f"Bbench sup src I={limit:g}*tanh((v(sup)-v(src))/{limit * _BENCH_R:g})",
        f"Vam_in src {node} 0",
    ]


def _switched_load(ohms: float, on: float, vout: float) -> list[str]:
    """The start-up load: ``ohms`` from the output, switched on once it
    rises past ``on`` (the downstream ICs' minimum supply), as those ICs
    start drawing only once their supply is up. Hysteresis keeps it on
    through the ripple."""
    vh = _LOAD_HYSTERESIS * vout
    return [
        f"Rload out lsw {ohms:g}",
        "Sload lsw 0 out 0 hx_load",
        f".model hx_load sw vt={on - vh:g} vh={vh:g} ron=0.01 roff=1e9",
    ]


def _deck(
    title: str, name: str, cut: _Cut, sources: list[str], stop: float, probes: Sequence[str]
) -> str:
    """The deck: the cut, ``sources``, and a transient to ``stop`` writing
    ``probes`` to out.txt; each ammeter's peak goes to run.log as ``pk_<x>``."""
    comments = [f"* {node}: {one_line(net)}" for net, node in cut.nodes.items() if node != "0"]
    comments += [f"* vam_{s.name}: into {one_line(s.label)}" for s in cut.switches]
    leaks = [
        f"Rleak_{node} {node} 0 1G"
        for node in sorted(
            {n for n in cut.nodes.values() if n not in ("0", "vin", cut.src)}
            | ({"rst"} if cut.reset else set())
        )
    ]
    ammeters = ["in", *(s.name for s in cut.switches)]
    # A mux's model on the chain takes the switching settings too: the
    # hand-built chain runs (plan 008) needed gear and ``uic`` to start.
    switching = bool(cut.switches) or bool(cut.files)
    return "\n".join(
        [
            one_line(title),
            *comments,
            *(f'.include "{n}"' for n in (name, *cut.includes)),
            _SWITCHING_OPTIONS if switching else _LINEAR_OPTIONS,
            *sources,
            *cut.lines,
            *leaks,
            ".control",
            f"save {' '.join(f'v({p})' for p in probes)} "
            + " ".join(f"i(vam_{a})" for a in ammeters),
            f"tran {_STEP:g} {stop:g}" + (" uic" if switching else ""),
            *(f"meas tran pk_{a} MAX i(vam_{a})" for a in ammeters),
            *(f"meas tran nk_{a} MIN i(vam_{a})" for a in ammeters),
            "linearize",
            f"wrdata out.txt {' '.join(f'v({p})' for p in probes)}",
            "quit",
            ".endc",
            ".end",
            "",
        ]
    )


def plan(
    design: Design,
    status: SpiceModelStatus,
    m: ModelFiles,
    reading: DatasheetReading,
    analyses: Sequence[SimAnalysis],
    tree: PowerTree | None = None,
    muxes: Mapping[str, Mux | str] | None = None,
) -> list[Job] | Skip | None:
    """The decks for one regulator, or why it's skipped; None when the
    model isn't a regulator's. ``tree`` (budgeted, ``budget.apply``) gives
    the chain from the source and the load; without it, the regulator
    alone from its input. Every analysis runs at the source's nominal;
    start-up also runs from the bench supply and at the source's min and
    max (``Corner``), in that order. ``muxes`` (``probe_muxes``) puts a
    mux on the chain in as its model. Pure; nothing runs yet."""
    ref = status.ref
    rate = ratings(reading.limits.get(ref, []))
    cut = _cut(design, ref, m, status, rate, tree, NOMINAL, muxes)
    title = f"{ref} ({status.value[:60]})"
    if cut is None:
        return None
    if isinstance(cut, str):
        return Skip(ref, title, cut)

    def twinned(at: _Cut, corner: Corner, what: Sequence[SimAnalysis]) -> list[Job]:
        """The corner's jobs, each with its ideal-switch twin when a mux's
        model is in its cut."""
        jobs = _jobs(status, design, m, reading, what, rate, at, title, corner)
        if not at.files:
            return jobs
        plain = _cut(design, ref, m, status, rate, tree, corner, _without_models(muxes))
        if not isinstance(plain, _Cut):
            return jobs
        twins = _jobs(status, design, m, reading, what, rate, plain, title, corner)
        return [replace(j, ideal=t) for j, t in zip(jobs, twins, strict=True)]

    jobs = twinned(cut, NOMINAL, analyses)
    if "startup" not in analyses:
        return jobs
    corners = [Corner("bench", limit=settings.BENCH_CURRENT_LIMIT_A)]
    if cut.span is not None:
        corners += [
            Corner("min", cut.span[0], _DERATE),
            Corner("max", cut.span[1], _DERATE),
        ]
    for corner in corners:
        at = _cut(design, ref, m, status, rate, tree, corner, muxes)
        if not isinstance(at, _Cut):
            logger.info("spice circuits: %s at %s isn't planned: %s", ref, corner.name, at)
            continue
        jobs += twinned(at, corner, ["startup"])
    return jobs


def _without_models(muxes: Mapping[str, Mux | str] | None) -> dict[str, Mux | str]:
    """``muxes`` with each model left out for time (``_FOR_TIME``)."""
    return {ref: _FOR_TIME if isinstance(m, Mux) else m for ref, m in (muxes or {}).items()}


def _because(job: Job, reason: str) -> Job:
    """An ideal-switch twin, its setup saying ``reason`` for leaving the
    mux's model out instead of ``_FOR_TIME``."""
    setup = job.limits.setup.replace(_FOR_TIME, reason)
    said = job.grounds
    if said is not None:
        values = [
            v.model_copy(update={"value": v.value.replace(_FOR_TIME, reason)}) for v in said.values
        ]
        unmodelled = [x.replace(_FOR_TIME, reason) for x in said.unmodelled]
        said = said.model_copy(update={"values": values, "unmodelled": unmodelled})
    return replace(job, limits=replace(job.limits, setup=setup), grounds=said)


def _jobs(
    status: SpiceModelStatus,
    design: Design,
    m: ModelFiles,
    reading: DatasheetReading,
    analyses: Sequence[SimAnalysis],
    rate: Ratings,
    cut: _Cut,
    title: str,
    corner: Corner,
) -> list[Job]:
    """One regulator's decks at one corner, an analysis each."""
    ref = status.ref
    vout, vin, current = cut.vout, cut.vin, cut.current
    lo, hi = vout * (1 - rate.accuracy), vout * (1 + rate.accuracy)
    pct = f"±{rate.accuracy * 100:g} %" + ("" if rate.accuracy_cited else ", not cited")
    supply = _supply_limits(design, ref, cut, reading)
    droop = supply.droop
    window = _window(rate)
    probes = ("out", "vin", *(["rst"] if cut.reset else []), *([cut.pg[0]] if cut.pg else []))
    limit, limit_label, limit_from = _switch_limit(
        # A bench supply at its current limit lets the input sag.
        ref,
        rate,
        cut,
        falls=corner.limit is not None,
    )
    base = Limits(
        ref,
        vout,
        vin,
        lo,
        hi,
        pct,
        supply.over,
        supply.over_label,
        droop,
        supply.droop_label,
        window,
        window,
        dropout=rate.dropout,
        reset=cut.reset,
        probes=probes,
        switches=cut.switches,
        switch_limit=limit,
        switch_label=limit_label,
        switch_from=limit_from,
        pg=cut.pg[1] if cut.pg else None,
        setup=cut.setup,
    )
    src = cut.src
    # The source's rise: a ramp from 0 V, or held at ``vin`` from 0 s when
    # a mux's model on the chain only starts from a step.
    rise = f"0 {vin if cut.stepped else 0:g} {_RAMP:g} {vin:g}"
    jobs: list[Job] = []
    for analysis in analyses:
        timing = [_window_said(ref, rate, cut)]
        if analysis == "startup":
            limits = base
            sources = [
                *_source(rise, src, corner.limit),
                *_switched_load(vout / current, droop, vout),
            ]
            what = "start-up"
        elif analysis == "load_step":
            t1 = window
            limits = replace(base, t_event=t1, stop=t1 + _LOAD_STEP_AFTER)
            sources = [
                *_source(rise, src),
                f"Rload out 0 {vout / (_LIGHT * current):g}",
                f"Istep out 0 PWL(0 0 {t1:g} 0 {t1 + 1e-6:g} {(1 - _LIGHT) * current:g})",
            ]
            what = f"load step to {current * 1e3:g} mA"
            timing.append(
                SimValue(
                    name="Load step",
                    value=f"{_LIGHT * 100:g} % to 100 % of the load in 1 µs, at "
                    f"{format_seconds(t1)}",
                    source="assumption",
                    where="a fixed step",
                )
            )
        else:
            if rate.dropout is None:
                continue
            t1 = window
            vend = vout * (1 - rate.accuracy) * 0.9
            limit, limit_label, limit_from = _switch_limit(ref, rate, cut, falls=True)
            limits = replace(
                base,
                t_event=t1,
                stop=t1 + _SWEEP,
                vin_end=vend,
                switch_limit=limit,
                switch_label=limit_label,
                switch_from=limit_from,
            )
            sources = [
                *_source(f"{rise} {t1:g} {vin:g} {t1 + _SWEEP:g} {vend:g}", src),
                f"Rload out 0 {vout / current:g}",
            ]
            what = "dropout"
            timing += [
                SimValue(
                    name="Input's sweep",
                    value=f"down to {_v(vend)} in {format_seconds(_SWEEP)}",
                    source="assumption",
                    where="a fixed sweep",
                ),
                SimValue(
                    name="Dropout voltage",
                    value=_v(rate.dropout),
                    source="datasheet",
                    where=pages(ref, rate.dropout_page),
                ),
            ]
        start = f" from {cut.source_net}" if cut.source_net else ""
        full = f"{title} {what}{start}{_corner_said(corner, vin)}, vendor model"
        deck = _deck(full, m.name, cut, sources, limits.stop, probes)
        jobs.append(
            Job(
                ref,
                analysis,
                full,
                deck,
                limits,
                {**m.files, **cut.files},
                frozenset(cut.nodes),
                corner=corner.name,
                grounds=grounds(
                    design, status, cut, rate, corner, analysis, limits, supply, timing, deck
                ),
            )
        )
    return jobs


def _corner_said(corner: Corner, vin: float) -> str:
    """The corner, for a run's title: "" at nominal."""
    if corner.limit is not None:
        return f" on a {corner.limit:g} A current-limited supply (assumed)"
    if corner.name in ("min", "max"):
        derated = f", C and L −{(1 - corner.derate) * 100:g} %" if corner.derate != 1 else ""
        return f" at {corner.name} {_v(vin)}{derated}"
    return ""


def _supply_limits(design: Design, ref: str, cut: _Cut, reading: DatasheetReading) -> Supply:
    """The overshoot ceiling and the droop floor: the tightest supply range
    of the ICs on the output, from their facts, else nominal ±10 %."""
    net_out = next(net for net, node in cut.nodes.items() if node == "out")
    ranges = []
    for other in sorted({n.ref for n in design.nets[net_out] if n.ref != ref and _is_ic(n.ref)}):
        got = supply_range(reading.limits.get(other, []), cut.vout)
        if got is not None:
            ranges.append((other, got))
    vout = cut.vout
    if not ranges:
        pct = f"{_DEFAULT_SUPPLY * 100:g} %"
        why = f"±{pct}: no supply range among the datasheet facts of the ICs on the output"
        return Supply(
            vout * (1 + _DEFAULT_SUPPLY),
            f"nominal +{pct}",
            ("assumption", why),
            vout * (1 - _DEFAULT_SUPPLY),
            f"nominal −{pct}",
            ("assumption", why),
        )
    top_ref, top = min(ranges, key=lambda r: r[1].hi)
    bottom_ref, bottom = max(ranges, key=lambda r: r[1].lo)
    return Supply(
        top.hi,
        f"{top_ref} supply max",
        ("datasheet", f"{pages(top_ref, top.page)}: the supply's maximum"),
        bottom.lo,
        f"{bottom_ref} supply min",
        ("datasheet", f"{pages(bottom_ref, bottom.page)}: the supply's minimum"),
    )
