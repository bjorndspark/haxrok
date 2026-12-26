"""Checks a regulator run's waveform against the datasheet limits, and makes
the ``Simulation`` the UI shows (plan 004 step 6).

``verdict`` checks what ``decks`` lists for each analysis. A burst into or
out of a switch-node pin (the larger of its ammeter's MAX and MIN by
magnitude) above the datasheet's switch current limit (2× the rated current
without one, labelled not cited) is flagged, whatever the voltages do. A PG
pin's rise is reported. A run that times out or fails is ``timed_out`` or
``failed``, with ngspice's error.
"""

import math
import re

from app.core.config import settings
from app.features.debug.circuit.values import format_seconds
from app.features.debug.schemas import (
    SimAnalysis,
    SimCheck,
    SimLevel,
    SimPeak,
    Simulation,
    SimVerdict,
)
from app.features.debug.spice.convert import ngspice_error
from app.features.debug.spice.rc import RESET_RELEASE, time_unit
from app.features.debug.spice.regulators.types import Job, Limits, Skip, _v
from app.features.debug.spice.runner import Run

_POINTS = 240  # samples sent to the UI (a min/max envelope)
_DECK_CHARS = 4000  # Simulation.deck's limit
_DROPOUT_HEADROOM = 0.10  # flagged when regulation is lost this close to nominal

Rows = list[tuple[float, ...]]
Peaks = dict[str, tuple[float, float]]  # ammeter -> (signed peak current, A; when, s)

# ``meas tran pk_l2 MAX i(vam_l2)`` prints "pk_l2 = 1.77e+00 at= 3.75e-04", and
# ``nk_l2 … MIN`` the most negative: a switch pin sources current as often as
# it sinks it (L1 into its inductor), so the peak is whichever is larger.
_PEAK = re.compile(r"^[pn]k_(\w+)\s*=\s*(\S+)\s+at=\s*(\S+)", re.MULTILINE | re.IGNORECASE)


def parse_columns(text: str, n: int) -> Rows:
    """``wrdata`` rows of ``n`` vectors as (t, v1, …, vn): ngspice writes a
    time column before each vector's. Lines that aren't numbers are
    skipped. Raises ValueError with fewer than two rows."""
    rows = []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 2 * n:
            continue
        try:
            rows.append((float(cols[0]), *(float(cols[2 * i + 1]) for i in range(n))))
        except ValueError:
            continue
    if len(rows) < 2:
        raise ValueError("no samples")
    return rows


def parse_peaks(log: str) -> Peaks:
    """Each ammeter's peak current and when, from the ``meas`` lines in
    ngspice's log: the larger of its MAX and MIN by magnitude, signed, so a
    negative peak is current out of the pin. An ammeter whose lines are
    missing, unreadable or not a number ("nan") is left out."""
    peaks: Peaks = {}
    for m in _PEAK.finditer(log):
        try:
            peak, at = float(m.group(2)), float(m.group(3))
        except ValueError:
            continue
        name = m.group(1).lower()
        bigger = name not in peaks or abs(peak) > abs(peaks[name][0])
        if math.isfinite(peak) and math.isfinite(at) and bigger:
            peaks[name] = (peak, at)
    return peaks


def _crossing(rows: Rows, col: int, level: float, after: float = 0.0) -> float | None:
    """First time column ``col`` rises to ``level`` after ``after``."""
    prev = None
    for row in rows:
        if row[0] < after:
            continue
        if row[col] >= level:
            if prev is None or prev[col] >= level:
                return row[0]
            t0, v0, t1, v1 = prev[0], prev[col], row[0], row[col]
            return t0 + (level - v0) * (t1 - t0) / (v1 - v0)
        prev = row
    return None


def _mean(rows: Rows, col: int, start: float, end: float) -> float | None:
    vals = [r[col] for r in rows if start <= r[0] <= end]
    return sum(vals) / len(vals) if vals else None


def _final(rows: Rows, start: float) -> float:
    """The mean output from ``start`` to the end (the last sample if none)."""
    got = _mean(rows, 1, start, rows[-1][0])
    return rows[-1][1] if got is None else got


def _t(seconds: float) -> str:
    return format_seconds(seconds)


def _a(amps: float) -> str:
    return f"{amps:.2f} A"


def _through(peak: float, label: str) -> str:
    """The peak's direction and pin: "into U5.9 (L2) on +3V3", or "out of
    U5.9 (L2) on +3V3" for a negative peak."""
    return f"{'into' if peak >= 0 else 'out of'} {label}"


def _currents(lim: Limits, peaks: Peaks) -> tuple[list[str], str, list[SimCheck]]:
    """(what's wrong, what's said, each pin's check) about the ammeters'
    peaks: a burst into or out of a switch-node pin above the switch current
    limit is flagged."""
    wrong = []
    said = []
    checks = []
    limit = f"at most {_a(lim.switch_limit)} ({lim.switch_label})"
    for sw in lim.switches:
        if sw.name not in peaks:
            checks.append(_check(f"Peak current at {sw.label}", "not measured", limit, None))
            continue
        peak, at = peaks[sw.name]
        said.append(f"{_through(peak, sw.label)} {_a(abs(peak))} at {_t(at)}")
        over = abs(peak) > lim.switch_limit
        checks.append(
            _check(f"Peak current {_through(peak, sw.label)}", _a(abs(peak)), limit, not over)
        )
        if over:
            wrong.append(
                f"draws {_a(abs(peak))} {_through(peak, sw.label)} at {_t(at)}, above "
                f"{_a(lim.switch_limit)} ({lim.switch_label})"
            )
    if "in" in peaks:
        said.append(f"from the input {_a(peaks['in'][0])} at {_t(peaks['in'][1])}")
    text = f" Peak currents: {'; '.join(said)}." if said else ""
    return wrong, text, checks


def _check(name: str, measured: str, limit: str, within: bool | None) -> SimCheck:
    return SimCheck(name=name, measured=measured, limit=limit, within=within)


def _pg(lim: Limits, rows: Rows) -> str:
    """When the power-good pin rises (half its peak), if it's probed."""
    if lim.pg is None:
        return ""
    col = len(lim.probes)  # PG is the last probe
    top = max(r[col] for r in rows)
    t_pg = _crossing(rows, col, top / 2) if top > 0.5 else None
    return f" {lim.pg} rises at {_t(t_pg)}." if t_pg is not None else f" {lim.pg} stays low."


def verdict(
    analysis: SimAnalysis, lim: Limits, rows: Rows, peaks: Peaks | None = None
) -> tuple[SimVerdict, str, list[SimCheck]]:
    """Whether the waveform (t, then a column per ``lim.probes``: v(out),
    v(vin)[, v(rst)][, v(PG)]) and the ammeters' ``peaks`` stay within
    ``lim``, a few sentences saying so with the numbers, and each measured
    value beside its limit: flagged when one is outside."""
    end = rows[-1][0]
    band = f"{_v(lim.lo)}–{_v(lim.hi)} ({lim.accuracy})"
    wrong: list[str] = []
    checks: list[SimCheck] = []
    if analysis == "startup":
        final = _final(rows, 0.9 * end)
        peak = max(r[1] for r in rows)
        t_band = _crossing(rows, 1, lim.lo)
        if t_band is None:
            wrong.append(f"never reaches {_v(lim.lo)} in {_t(end)}")
        checks += [
            _check(
                f"The output reaches {_v(lim.lo)}",
                f"at {_t(t_band)}" if t_band is not None else "never",
                f"within the run, {_t(end)}",
                t_band is not None,
            ),
            _check("The output settles at", _v(final), band, lim.lo <= final <= lim.hi),
            _check(
                "The output's peak",
                _v(peak),
                f"at most {_v(lim.over)} ({lim.over_label})",
                peak <= lim.over,
            ),
        ]
        if not lim.lo <= final <= lim.hi:
            wrong.append(f"settles at {_v(final)}, outside {band}")
        if peak > lim.over:
            wrong.append(f"peaks at {_v(peak)}, above {_v(lim.over)} ({lim.over_label})")
        if lim.reset and "rst" in lim.probes:
            t_rst = _crossing(rows, lim.probes.index("rst") + 1, RESET_RELEASE * lim.vout)
            early = t_rst is not None and (t_band is None or t_rst < t_band)
            checks.append(
                _check(
                    f"{lim.reset} releases",
                    f"at {_t(t_rst)}" if t_rst is not None else "not in the run",
                    f"after the output reaches {_v(lim.lo)}",
                    None if t_rst is None else not early,
                )
            )
            if t_rst is not None and early:
                when = f"before the rail reaches {_v(lim.lo)}" + (
                    f" at {_t(t_band)}" if t_band is not None else ""
                )
                wrong.append(f"releases {lim.reset} at {_t(t_rst)}, {when}")
        facts = f"Reaches {_v(lim.lo)} at {_t(t_band)}" if t_band is not None else "Rises"
        said = (
            f"{facts}, settles at {_v(final)} and peaks at {_v(peak)}; "
            f"band {band}, ceiling {_v(lim.over)} ({lim.over_label})."
        ) + _pg(lim, rows)
    elif analysis == "load_step":
        t1 = lim.t_event
        before = _mean(rows, 1, 0.9 * t1, t1)
        after = [r for r in rows if r[0] >= t1]
        vmin = min((r[1] for r in after), default=rows[-1][1])
        final = _final(rows, end - 0.1 * (end - t1))
        out_of_band = [r[0] for r in after if not lim.lo <= r[1] <= lim.hi]
        settled = before is not None and lim.lo <= before <= lim.hi
        checks += [
            _check(
                "The output before the step",
                _v(before) if before is not None else "no samples",
                band,
                settled,
            ),
            _check(
                "The output's lowest after the step",
                _v(vmin),
                f"at least {_v(lim.droop)} ({lim.droop_label})",
                vmin >= lim.droop,
            ),
            _check("The output at the end", _v(final), band, lim.lo <= final <= lim.hi),
        ]
        if before is None or not lim.lo <= before <= lim.hi:
            got = "no samples" if before is None else _v(before)
            wrong.append(f"isn't in band before the step ({got})")
        if vmin < lim.droop:
            wrong.append(f"droops to {_v(vmin)}, below {_v(lim.droop)} ({lim.droop_label})")
        if not lim.lo <= final <= lim.hi:
            wrong.append(f"ends at {_v(final)}, outside {band}")
        recovery = (
            f"back in band {_t(out_of_band[-1] - t1)} after the step"
            if out_of_band and lim.lo <= final <= lim.hi
            else "never leaves the band"
            if not out_of_band
            else "doesn't recover"
        )
        said = (
            f"Droops to {_v(vmin)} at the step, {recovery}, ends at {_v(final)}; "
            f"band {band}, floor {_v(lim.droop)} ({lim.droop_label})."
        )
    else:
        t1 = lim.t_event
        drop = next((r for r in rows if r[0] >= t1 and r[1] < lim.lo), None)
        datasheet = (
            f" The datasheet's dropout puts it near {_v(lim.vout + lim.dropout)}."
            if lim.dropout is not None
            else ""
        )
        held = drop is None or lim.vin - drop[2] >= _DROPOUT_HEADROOM * lim.vin
        checks.append(
            _check(
                "The input where the output leaves its band",
                _v(drop[2]) if drop is not None else "not in the sweep",
                f"at least {_DROPOUT_HEADROOM * 100:g} % below the nominal {_v(lim.vin)}",
                held,
            )
        )
        if drop is None:
            end_vin = lim.vin_end if lim.vin_end is not None else rows[-1][2]
            said = f"Stays in band ({band}) down to {_v(end_vin)} in.{datasheet}"
        else:
            headroom = lim.vin - drop[2]
            if not held:
                wrong.append(
                    f"leaves its band at {_v(drop[2])} in, only {_v(headroom)} below the "
                    f"nominal {_v(lim.vin)}"
                )
            said = (
                f"Leaves its band ({band}) at {_v(drop[2])} in, {_v(headroom)} below the "
                f"nominal {_v(lim.vin)}.{datasheet}"
            )
    burst, currents, pins = _currents(lim, peaks or {})
    checks += pins
    said += currents + (f" {lim.setup}" if lim.setup else "")
    if wrong or burst:
        parts = ([f"{lim.ref}'s output {'; '.join(wrong)}"] if wrong else []) + [
            f"{lim.ref} {b}" for b in burst
        ]
        return "flagged", f"{'. '.join(parts)}. {said}", checks
    return "passed", said, checks


def _envelope(rows: Rows, points: int = _POINTS) -> Rows:
    """At most ``points`` samples that keep each stretch's min and max, so
    an overshoot or a droop survives the thinning."""
    if len(rows) <= points:
        return rows
    size = len(rows) / (points // 2)
    kept: Rows = []
    for i in range(points // 2):
        chunk = rows[int(i * size) : int((i + 1) * size)]
        if not chunk:
            continue
        lo = min(chunk, key=lambda r: r[1])
        hi = max(chunk, key=lambda r: r[1])
        kept += sorted({lo, hi}, key=lambda r: r[0])
    if kept[-1] != rows[-1]:
        kept.append(rows[-1])
    return kept


def _levels(analysis: SimAnalysis, lim: Limits) -> list[SimLevel]:
    levels = [
        SimLevel(v=round(lim.lo, 4), label=f"band low ({lim.accuracy})", danger=False, band="low"),
        SimLevel(
            v=round(lim.hi, 4), label=f"band high ({lim.accuracy})", danger=False, band="high"
        ),
    ]
    if analysis == "startup":
        levels.append(SimLevel(v=round(lim.over, 4), label=lim.over_label, danger=True))
    elif analysis == "load_step":
        levels.append(SimLevel(v=round(lim.droop, 4), label=lim.droop_label, danger=True))
    return levels


def _short_deck(deck: str) -> str:
    return deck if len(deck) <= _DECK_CHARS else deck[: _DECK_CHARS - 12] + "\n* (cut)\n"


def result(sim_id: str, job: Job, run: Run) -> Simulation:
    """The Simulation for one finished (or stopped) run."""
    unit, scale = time_unit(job.limits.stop)
    got: SimVerdict
    rows: Rows = []
    peaks: list[SimPeak] = []
    checks: list[SimCheck] = []
    if run.code is None:
        minutes = settings.NGSPICE_MODEL_TIMEOUT_S / 60
        got, text = "timed_out", f"ngspice was stopped after {minutes:g} min, before it finished."
    else:
        error = ""
        if run.code == 0 and run.data:
            try:
                rows = parse_columns(run.data, len(job.limits.probes))
            except ValueError as e:
                error = f"its output was unreadable ({e})"
        parsed = parse_peaks(run.log)
        peaks = _peaks(job.limits, parsed)
        if rows:
            got, text, checks = verdict(job.analysis, job.limits, rows, parsed)
        else:
            error = error or ngspice_error(run.log) or f"ngspice exited with {run.code}"
            got, text = "failed", f"The run failed: {error}"
    thin = _envelope(rows) if rows else []
    return Simulation(
        id=sim_id,
        ref=job.ref,
        analysis=job.analysis,
        verdict=got,
        title=job.title[:200],
        deck=_short_deck(job.deck),
        t=[round(r[0] * scale, 3) for r in thin],
        t_unit=unit,
        v=[round(r[1], 4) for r in thin],
        levels=_levels(job.analysis, job.limits),
        text=text[:2000],
        peaks=peaks,
        fix_of=job.fix_of,
        finding=job.finding,
        grounds=job.grounds and job.grounds.model_copy(update={"checks": checks}),
    )


def _peaks(lim: Limits, peaks: Peaks) -> list[SimPeak]:
    """The ammeters' peaks as the UI lists them: each switch pin's, then
    the input's. Named by ammeter, so a with-fix run's rows line up with
    the as-built run's."""
    got = [
        SimPeak(
            name=sw.name,
            label=_through(peaks[sw.name][0], sw.label)[:200],
            a=peaks[sw.name][0],
            t_s=peaks[sw.name][1],
        )
        for sw in lim.switches
        if sw.name in peaks
    ]
    if "in" in peaks:
        got.append(SimPeak(name="in", label="from the input", a=peaks["in"][0], t_s=peaks["in"][1]))
    return got[:10]


def over_budget(sim_id: str, job: Job, budget_s: float) -> Simulation:
    """The Simulation for a run still queued when the request's time
    budget ran out; it keeps its pairing."""
    return Simulation(
        id=sim_id,
        ref=job.ref,
        analysis=job.analysis,
        verdict="skipped",
        title=job.title[:200],
        deck="",
        t=[],
        t_unit="µs",
        v=[],
        levels=[],
        text=(
            f"Not simulated: over the time budget ({budget_s / 60:g} min for all of a "
            "request's vendor-model runs)."
        ),
        fix_of=job.fix_of,
        finding=job.finding,
        grounds=job.grounds,
    )


def skipped(sim_id: str, skip: Skip) -> Simulation:
    """The Simulation for a regulator that isn't simulated, saying why."""
    return Simulation(
        id=sim_id,
        ref=skip.ref,
        verdict="skipped",
        title=f"{skip.title}, vendor model"[:200],
        deck="",
        t=[],
        t_unit="µs",
        v=[],
        levels=[],
        text=f"Not simulated: {skip.reason}."[:2000],
    )
