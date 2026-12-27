"""A regulator's numbers from its datasheet facts: its ratings (``ratings``)
and how its rail comes up (``ramp``), and any IC's supply range
(``supply_range``). Pure functions over ``LimitFact``; no netlist.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, NamedTuple

from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.schemas import LimitFact, SimRamp

_DEFAULT_ACCURACY = 0.05

# Facts, matched on LimitFact.parameter.
_CURRENT = re.compile(r"(output|load)\s+current|^I_?OUT\b|^IO\b", re.IGNORECASE)
_NOT_RATED = re.compile(r"sink|sourc|limit|short|leak|quiescent|shut|switch|protect", re.IGNORECASE)
_SWITCH_LIMIT = re.compile(
    r"(switch|inductor|peak|valley)\s+current\s+limit|current\s+limit.*switch|^I_?LIM",
    re.IGNORECASE,
)
_NOT_PEAK = re.compile(r"negative|reverse", re.IGNORECASE)
_VALLEY = re.compile(r"valley", re.IGNORECASE)
# The modes a switch current limit is for, once "step-down" and "step-up" read
# "buck" and "boost". "_" counts as a word's end ("ILIM_BUCK").
_STEP_DOWN = re.compile(r"step[\s-]?down", re.IGNORECASE)
_STEP_UP = re.compile(r"step[\s-]?up", re.IGNORECASE)
_BUCK_BOOST = re.compile(r"(?<![a-z])buck[\s/–-]*boost(?![a-z])", re.IGNORECASE)
_ONE_MODE = re.compile(r"(?<![a-z])(buck|boost)(?![a-z])", re.IGNORECASE)
# "buck-boost" joined to another mode is a mode too, not the converter's kind.
_JOINED = re.compile(
    r"(?<![a-z])(buck|boost)(\s+mode)?\s*(and|or|&|/)\s*buck[\s/–-]*boost(?![a-z])"
    r"|(?<![a-z])buck[\s/–-]*boost(\s+mode)?\s*(and|or|&|/)\s*(buck|boost)(?![a-z])",
    re.IGNORECASE,
)
# Conditions name other things too ("boost capacitor"), so there "mode" or
# "operation" stands beside the name.
_MODE_CONDITION = re.compile(
    r"(?<![a-z])(buck|boost)([\s,/&–-]|and|or|buck|boost)*[\s-]+(modes?|operation)\b"
    r"|\bmode\s*[:=]\s*(buck|boost)([\s/–-]*boost)?(?![a-z])",
    re.IGNORECASE,
)
_ACCURACY = re.compile(r"(output|feedback)\s+voltage.*(accura|toleran)", re.IGNORECASE)
_DROPOUT = re.compile(r"dropout", re.IGNORECASE)
_STARTUP = re.compile(
    r"start-?up|soft-?start|ramp\s+time|^t_?ramp|^tss|delay.*\b(en|enable)\b",
    re.IGNORECASE,
)
_NOT_STARTUP = re.compile(r"power[\s-]*good|\bPG\b", re.IGNORECASE)
_INPUT = re.compile(r"input\s+voltage|^V_?IN\b", re.IGNORECASE)
_VIN_CONDITION = re.compile(r"V_?IN\s*=\s*(\d+(?:\.\d+)?)\s*V\b", re.IGNORECASE)
_SUPPLY = re.compile(r"supply|\bV_?DD|\bV_?CC|IOVDD|operating\s+voltage", re.IGNORECASE)
_NOT_SUPPLY = re.compile(
    r"threshold|high|low|differ|variation|absolute|ripple|current|reset|\bPOR\b|\bBOR\b"
    r"|rejection",
    re.IGNORECASE,
)

# Units as LimitFact gives them, uppercased with µ as U.
_SCALE = {"": 1.0, "M": 1e-3, "U": 1e-6, "N": 1e-9}


RegulatorMode = Literal["buck", "boost", "buck-boost"]
"""How a switching regulator runs: its input above, below or near its output."""


class SwitchLimit(NamedTuple):
    """A switch current limit, A, the modes its fact names (none: every
    mode), and the datasheet page it's on."""

    amps: float
    modes: frozenset[RegulatorMode]
    page: int


@dataclass(frozen=True)
class Ratings:
    """A regulator's numbers from its datasheet facts (SI units)."""

    current: float | None = None  # rated output current, A
    current_page: int | None = None  # the datasheet page it's on
    switch_limits: tuple[SwitchLimit, ...] = ()  # as the facts list them
    accuracy: float = _DEFAULT_ACCURACY  # output accuracy, as a fraction
    accuracy_cited: bool = False
    accuracy_page: int | None = None
    dropout: float | None = None  # V
    dropout_page: int | None = None
    startup: float | None = None  # summed start-up times, s
    startup_pages: tuple[int, ...] = ()
    vin: float | None = None  # typical input, V
    vin_pages: tuple[int, ...] = ()


def scaled(value: float | None, unit: str, kind: str) -> float | None:
    """``value`` in SI units when ``unit`` is of ``kind`` ("A", "V", "s")."""
    u = unit.strip().replace("μ", "U").replace("µ", "U").upper()
    if value is None or not u.endswith(kind.upper()):
        return None
    scale = _SCALE.get(u[: -len(kind)])
    return None if scale is None else value * scale


def _named_modes(lim: LimitFact) -> frozenset[RegulatorMode]:
    """The modes a switch current limit's fact names, in its parameter, else
    in its conditions; empty when it names none, or both buck and boost. A
    "buck-boost" that isn't joined to another mode is the converter's kind
    when the fact names buck or boost somewhere."""
    texts = [
        _STEP_UP.sub("boost", _STEP_DOWN.sub("buck", t)) for t in (lim.parameter, lim.conditions)
    ]
    texts[1] = " ".join(m.group(0) for m in _MODE_CONDITION.finditer(texts[1]))
    for text in texts:
        alone = {m.group(1).lower() for m in _ONE_MODE.finditer(_BUCK_BOOST.sub(" ", text))}
        if len(alone) > 1:
            return frozenset()
        if alone:
            named: set[RegulatorMode] = {"buck" if "buck" in alone else "boost"}
            if _JOINED.search(text):
                named.add("buck-boost")
            return frozenset(named)
    return frozenset({"buck-boost"} if any(_BUCK_BOOST.search(t) for t in texts) else ())


def _read_switch_limit(lim: LimitFact) -> SwitchLimit | None:
    """The switch current limit ``lim`` gives, or None when it's another fact."""
    if not _SWITCH_LIMIT.search(lim.parameter) or _NOT_PEAK.search(lim.parameter):
        return None
    # the highest the part lets through: max, else typ, else min
    got = next((b for b in (lim.max, lim.typ, lim.min) if b is not None), None)
    amps = scaled(got, lim.unit, "A")
    return SwitchLimit(amps, _named_modes(lim), lim.page) if amps is not None and amps > 0 else None


def ratings(limits: Sequence[LimitFact]) -> Ratings:
    """The regulator's rated current, switch current limits, accuracy, dropout,
    start-up time and typical input, as its datasheet facts give them."""
    current = None
    current_page = None
    switch_limits: list[SwitchLimit] = []
    valley_limits: list[SwitchLimit] = []
    accuracy = None
    dropout = None
    startup = 0.0
    timed = False
    vin = None
    conditions: Counter[float] = Counter()
    accuracy_page = None
    dropout_page = None
    startup_pages: set[int] = set()
    vin_pages: set[int] = set()
    condition_pages: dict[float, set[int]] = {}
    for lim in limits:
        p = lim.parameter
        for m in _VIN_CONDITION.finditer(lim.conditions):
            conditions[float(m.group(1))] += 1
            condition_pages.setdefault(float(m.group(1)), set()).add(lim.page)
        if current is None and _CURRENT.search(p) and not _NOT_RATED.search(p):
            # a rating may be only a guaranteed minimum ("min 2 A")
            rated = next((b for b in (lim.max, lim.typ, lim.min) if b is not None), None)
            current = scaled(rated, lim.unit, "A")
            current_page = lim.page
        elif (switch_limit := _read_switch_limit(lim)) is not None:
            (valley_limits if _VALLEY.search(p) else switch_limits).append(switch_limit)
        elif accuracy is None and _ACCURACY.search(p) and lim.unit.strip() == "%":
            bounds = [abs(b) for b in (lim.min, lim.max) if b is not None]
            accuracy = max(bounds) / 100 if bounds else None
            accuracy_page = lim.page
        elif dropout is None and _DROPOUT.search(p):
            dropout = scaled(lim.typ if lim.typ is not None else lim.max, lim.unit, "V")
            dropout_page = lim.page
        elif _STARTUP.search(p) and not _NOT_STARTUP.search(p):
            t = scaled(lim.typ if lim.typ is not None else lim.max, lim.unit, "s")
            if t is not None:
                startup += t
                startup_pages.add(lim.page)
                timed = True
        elif vin is None and _INPUT.search(p):
            vin = scaled(lim.typ, lim.unit, "V")
            vin_pages = {lim.page}
    if vin is None and conditions:
        vin = conditions.most_common(1)[0][0]
        vin_pages = condition_pages[vin]
    return Ratings(
        current=current if current and current > 0 else None,
        current_page=current_page if current and current > 0 else None,
        # A run's peak is above a valley limit in normal running, so a
        # valley limit counts only when the facts give no other.
        switch_limits=tuple(switch_limits or valley_limits),
        accuracy=accuracy or _DEFAULT_ACCURACY,
        accuracy_cited=accuracy is not None,
        accuracy_page=accuracy_page if accuracy is not None else None,
        dropout=dropout,
        dropout_page=dropout_page if dropout is not None else None,
        startup=startup if timed else None,
        startup_pages=tuple(sorted(startup_pages)),
        vin=vin,
        vin_pages=tuple(sorted(vin_pages)) if vin is not None else (),
    )


def ramp(ref: str, reading: DatasheetReading) -> SimRamp:
    """How regulator ``ref``'s rail comes up, for plan 003's enable/reset
    RC run: its start-up time and output accuracy from the same datasheet
    facts the vendor-model run reads. No start-up time (or an implausible
    one, over 1 s) leaves ``t_s`` None and the run a step."""
    rate = ratings(reading.limits.get(ref, []))
    t_s = rate.startup if rate.startup is not None and 0 < rate.startup <= 1.0 else None
    cited = rate.accuracy_cited and rate.accuracy < 0.5
    return SimRamp(
        regulator=ref[:40],
        t_s=t_s,
        accuracy=rate.accuracy if cited else _DEFAULT_ACCURACY,
        accuracy_cited=cited,
        t_pages=list(rate.startup_pages) if t_s is not None else [],
        accuracy_page=rate.accuracy_page if cited else None,
    )


class SupplyRange(NamedTuple):
    """An IC's operating supply range, V, and the datasheet page it's on."""

    lo: float
    hi: float
    page: int


def supply_range(limits: Sequence[LimitFact], nominal: float) -> SupplyRange | None:
    """An IC's operating supply range that contains ``nominal``, the
    widest when its facts give several (VDD, VDDA)."""
    best: SupplyRange | None = None
    for lim in limits:
        if not _SUPPLY.search(lim.parameter) or _NOT_SUPPLY.search(lim.parameter):
            continue
        lo, hi = scaled(lim.min, lim.unit, "V"), scaled(lim.max, lim.unit, "V")
        if lo is None or hi is None or lo <= 0 or not lo <= nominal <= hi:
            continue
        if best is None or hi - lo > best.hi - best.lo:
            best = SupplyRange(lo, hi, lim.page)
    return best
