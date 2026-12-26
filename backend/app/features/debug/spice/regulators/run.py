"""Simulates each regulator's circuit with its vendor SPICE model, and
checks the waveform against the datasheet limits (plan 004 step 6).

For each IC whose model loads (``convert.check``), ``cut`` cuts its circuit
out of the netlist, ``mux`` probes the muxes on its chain, ``decks`` plans
the decks and ``verdicts`` checks the waveforms.

``simulate`` runs the decks (two at once; nominal, bench, min, max, each
as built before its fix) and yields each verdict as it finishes. A run
that times out or fails never fails the request. A run still queued when
the request's ``SPICE_BUDGET_S`` is spent is ``skipped``. A mux's model goes
in the nominal and bench runs; the min and max runs get it only when the
measured run times still fit the budget (plan 008 step 2), else an ideal
switch, saying why, as does a model's run that timed out and ran again
without it.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import replace

from app.core.config import settings
from app.core.logging import get_logger
from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import (
    PowerTree,
    SimAnalysis,
    Simulation,
    SpiceModelStatus,
    WiringFix,
)
from app.features.debug.spice.convert import ModelFiles, model_files
from app.features.debug.spice.regulators.decks import _because, plan
from app.features.debug.spice.regulators.mux import _runnable, probe_muxes
from app.features.debug.spice.regulators.types import Fixed, Job, Skip
from app.features.debug.spice.regulators.verdicts import over_budget, result, skipped
from app.features.debug.spice.runner import ModelRunner

logger = get_logger(__name__)

_PARALLEL = 2  # vendor-model runs at once, per request: each takes minutes
# The corners whose runs take a mux's model only when the runs with it so
# far, measured, say it still fits the time budget (plan 008 step 2);
# nominal and bench take it whenever it's planned.
_MEASURED = ("min", "max")
# Start-up corners (plan 006 step 4), in the order they're run.
_CORNER_ORDER = {"nominal": 0, "bench": 1, "min": 2, "max": 3}


def _touches(fix: WiringFix, job: Job) -> bool:
    """Whether ``fix`` changes ``job``'s circuit: a pin of its IC moves, or
    the net the pins leave is one of its deck's."""
    return fix.leaves in job.nets or any(p.split(".", 1)[0] == job.ref for p in fix.pins)


def _fixed(job: Job, title: str, of: str, finding: str) -> Job:
    """``job``, planned on the board with ``finding``'s fix, paired with the
    as-built run ``of``; so is the twin that may run in its place."""
    said = job.grounds
    if said is not None:
        why = f"{said.why} The board here has {finding}'s fix; {of} is the run as built."
        said = said.model_copy(update={"why": why})
    ideal = _fixed(job.ideal, title, of, finding) if job.ideal is not None else None
    return replace(job, title=title, fix_of=of, finding=finding, grounds=said, ideal=ideal)


def _queued(jobs: list[tuple[str, Job]]) -> list[tuple[str, Job]]:
    """The runs in the order they go to ngspice: by corner (nominal, bench,
    min, max), each as-built run right before its fixes. Stable, so a
    corner's runs keep the order they were planned in."""
    ids = {i: k for k, (i, _) in enumerate(jobs)}

    def rank(item: tuple[str, Job]) -> tuple[int, int, int]:
        sim_id, job = item
        anchor = ids[job.fix_of] if job.fix_of else ids[sim_id]
        return (_CORNER_ORDER.get(job.corner, len(_CORNER_ORDER)), anchor, job.fix_of is not None)

    return sorted(jobs, key=rank)


class _Took:
    """The measured run times of a request's runs, to judge whether the
    min/max runs can have a mux's model (plan 008 step 2)."""

    def __init__(self) -> None:
        self._s: dict[bool, float] = {True: 0.0, False: 0.0}
        self._stop: dict[bool, float] = {True: 0.0, False: 0.0}
        self.timed_out: float | None = None  # a model's run stopped after this long

    def add(self, job: Job, seconds: float) -> None:
        """Count ``job``'s run, ``seconds`` long."""
        model = job.ideal is not None
        self._s[model] += seconds
        self._stop[model] += job.limits.stop

    def rate(self, model: bool) -> float | None:
        """Seconds per simulated second of the runs with (or without) a
        mux's model; None before one finished."""
        return self._s[model] / self._stop[model] if self._stop[model] else None

    def cost(self, job: Job) -> float:
        """``job``'s expected run time: its own kind's rate, else the
        model's (the slower), else nothing measured yet."""
        model = job.ideal is not None
        rate = self.rate(model)
        if rate is None:
            rate = self.rate(model=True) or 0.0
        return rate * job.limits.stop


def _cheapest(job: Job) -> Job:
    """The run ``job`` becomes at the least: a min/max run's ideal twin."""
    return job.ideal if job.ideal is not None and job.corner in _MEASURED else job


async def simulate(
    statuses: Sequence[SpiceModelStatus],
    upload: dict[str, bytes],
    design: Design,
    reading: DatasheetReading,
    analyses: Sequence[SimAnalysis],
    runner: ModelRunner,
    tree: PowerTree | None = None,
    fixes: Sequence[Fixed] = (),
    budget_s: float | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[Simulation]:
    """Plan each loading model's decks and run them (``_PARALLEL`` at once),
    yielding the skipped ones first, then each verdict as it finishes.
    ``tree`` is the budgeted power tree each chain and load come from.
    Each deck a fix touches (its IC's pin moves, or the net it leaves is in
    the deck) runs again with the fix, naming the as-built run it pairs
    with (plan 006 step 3), at the same corner. Runs are queued by corner
    (nominal, bench, min, max), each as built before its fix; one still
    queued after ``budget_s`` (default ``SPICE_BUDGET_S``) of ``clock`` is
    skipped. Each mux on a chain is probed first (``probe_muxes``), inside
    the budget. A run with a mux's model that times out runs again with
    the mux as an ideal switch. The min and max runs get the model only
    when the measured run times say it still fits the budget (plan 008
    step 2); otherwise, or with nothing measured, the ideal switch, the
    setup saying why. Closing the iterator early cancels the runs still
    going."""
    if not analyses:
        return
    start = clock()
    muxes = await probe_muxes(statuses, upload, design, tree, runner) if tree is not None else {}
    jobs: list[tuple[str, Job]] = []
    n = 0
    for s in _runnable(statuses):
        m = await asyncio.to_thread(model_files, s, upload)
        if not isinstance(m, ModelFiles):
            logger.info("spice circuits: %s's model isn't ready: %s", s.ref, m[1])
            continue
        got = plan(design, s, m, reading, analyses, tree, muxes)
        if got is None:
            continue
        if isinstance(got, Skip):
            n += 1
            logger.info("spice circuits: %s skipped: %s", s.ref, got.reason)
            yield skipped(f"vm{n}", got)
            continue
        if "dropout" in analyses and not any(job.analysis == "dropout" for job in got):
            n += 1
            why = "its datasheet facts give no dropout voltage"
            yield skipped(f"vm{n}", Skip(s.ref, f"{s.ref} ({s.value[:60]}) dropout", why))
        built: list[tuple[str, Job]] = []
        for job in got:
            n += 1
            built.append((f"vm{n}", job))
        jobs.extend(built)
        for f in fixes:
            touched = {(j.analysis, j.corner): i for i, j in built if _touches(f.fix, j)}
            if not touched:
                continue
            again = plan(
                f.design, s, m, reading, list(dict.fromkeys(a for a, _ in touched)), f.tree, muxes
            )
            if not isinstance(again, list):
                logger.info(
                    "spice circuits: %s with %s's fix isn't planned: %s", s.ref, f.finding, again
                )
                continue
            for job in again:
                if (of := touched.get((job.analysis, job.corner))) is None:
                    continue  # this corner's as-built run doesn't touch it
                n += 1
                title = f"{job.title}, with {f.finding}'s fix"
                jobs.append((f"vm{n}", _fixed(job, title, of, f.finding)))
    jobs = _queued(jobs)
    budget = settings.SPICE_BUDGET_S if budget_s is None else budget_s
    gate = asyncio.Semaphore(_PARALLEL)
    took = _Took()
    measure = any(j.ideal is not None for _, j in jobs)  # only with a mux's model
    # A min or max run that could have a mux's model waits until a run with
    # it is measured: the event is set once one finishes, or none is left to.
    first = [i for i, j in jobs if j.ideal is not None and j.corner not in _MEASURED]
    measured = asyncio.Event()
    if not first:
        measured.set()
    unstarted = dict(jobs)
    running: dict[str, tuple[float, Job]] = {}
    decided: dict[str, str | None] = {}  # pair's anchor id -> why not the model

    def fits(key: str) -> str | None:
        """None when the pair ``key`` (an as-built run and its fixes) can
        have the mux's model within the budget, else why not."""
        if took.timed_out is not None:
            return f"its model's run at another corner timed out after {took.timed_out:.0f} s"
        rate = took.rate(model=True)
        if rate is None:
            return "no run with its model finished, to measure it against the time budget"
        pair = {i for i, j in unstarted.items() if key in (i, j.fix_of)}
        now = clock()
        own = sum(rate * unstarted[i].limits.stop for i in pair)
        rest = sum(took.cost(_cheapest(j)) for i, j in unstarted.items() if i not in pair)
        going = sum(max(0.0, took.cost(j) - (now - at)) for at, j in running.values())
        if now - start + (own + rest + going) / _PARALLEL <= budget:
            return None
        return (
            f"its model's runs take {rate * 1e-3:.0f} s per simulated ms, more than "
            f"what's left of the {budget / 60:g} min time budget"
        )

    def choose(sim_id: str, job: Job) -> Job:
        """The run to start for ``job``: itself, or its ideal twin when a
        min/max pair's model doesn't fit the budget."""
        if job.ideal is None or job.corner not in _MEASURED:
            return job
        key = job.fix_of or sim_id
        if key not in decided:
            decided[key] = fits(key)
        why = decided[key]
        return job if why is None else _because(job.ideal, why)

    async def one(sim_id: str, job: Job) -> Simulation | None:
        if job.ideal is not None and job.corner in _MEASURED:
            await measured.wait()
        try:
            async with gate:
                at = clock()
                if at - start >= budget:
                    logger.info("spice circuits: %s %s over the time budget", job.ref, job.title)
                    return over_budget(sim_id, job, budget)
                go = choose(sim_id, job)
                del unstarted[sim_id]
                running[sim_id] = (at, go)
                run = await runner.transient(go.deck, go.files)
                if measure:
                    spent = clock() - at
                    took.add(go, spent)
                if run is not None and run.code is None and go.ideal is not None:
                    # Its model's run timed out: the ideal switch, while the
                    # budget lasts.
                    logger.info(
                        "spice circuits: %s %s timed out with a mux's model", job.ref, job.title
                    )
                    took.timed_out = spent
                    if clock() - start < budget:
                        go = _because(go.ideal, f"its model's run timed out after {spent:.0f} s")
                        at = clock()
                        running[sim_id] = (at, go)
                        run = await runner.transient(go.deck, go.files)
                        took.add(go, clock() - at)  # measure is set: go had a twin
                del running[sim_id]
        finally:
            if sim_id in first:
                first.remove(sim_id)
                if not first or took.rate(model=True) is not None:
                    measured.set()
        if run is None:
            return None  # ngspice isn't installed
        sim = result(sim_id, go, run)
        logger.info("spice circuits: %s %s %s", job.ref, job.analysis, sim.verdict)
        return sim

    tasks = [asyncio.create_task(one(i, j)) for i, j in jobs]
    try:
        for done in asyncio.as_completed(tasks):
            if (sim := await done) is not None:
                yield sim
    finally:
        for t in tasks:
            t.cancel()
