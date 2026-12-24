"""A regulator's numbers from its datasheet facts: its ratings (``ratings``)
and how its rail comes up (``ramp``), and any IC's supply range
(``supply_range``). Pure functions over ``LimitFact``; no netlist.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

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


@dataclass(frozen=True)
class Ratings:
    """A regulator's numbers from its datasheet facts (SI units)."""

    current: float | None = None  # rated output current, A
    current_page: int | None = None  # the datasheet page it's on
    switch_limit: float | None = None  # switch current limit, A
    switch_page: int | None = None
    accuracy: float = _DEFAULT_ACCURACY  # output accuracy, as a fraction
    accuracy_cited: bool = False
    dropout: float | None = None  # V
    startup: float | None = None  # summed start-up times, s
    vin: float | None = None  # typical input, V


def scaled(value: float | None, unit: str, kind: str) -> float | None:
    """``value`` in SI units when ``unit`` is of ``kind`` ("A", "V", "s")."""
    u = unit.strip().replace("μ", "U").replace("µ", "U").upper()
    if value is None or not u.endswith(kind.upper()):
        return None
    scale = _SCALE.get(u[: -len(kind)])
    return None if scale is None else value * scale


def ratings(limits: Sequence[LimitFact]) -> Ratings:
    """The regulator's rated current, accuracy, dropout, start-up time and
    typical input, as its datasheet facts give them."""
    current = None
    current_page = None
    switch_limit = None
    switch_page = None
    accuracy = None
    dropout = None
    startup = 0.0
    timed = False
    vin = None
    conditions: Counter[float] = Counter()
    for lim in limits:
        p = lim.parameter
        for m in _VIN_CONDITION.finditer(lim.conditions):
            conditions[float(m.group(1))] += 1
        if current is None and _CURRENT.search(p) and not _NOT_RATED.search(p):
            # a rating may be only a guaranteed minimum ("min 2 A")
            rated = next((b for b in (lim.max, lim.typ, lim.min) if b is not None), None)
            current = scaled(rated, lim.unit, "A")
            current_page = lim.page
        elif switch_limit is None and _SWITCH_LIMIT.search(p):
            # the highest the part lets through: max, else typ, else min
            got = next((b for b in (lim.max, lim.typ, lim.min) if b is not None), None)
            switch_limit = scaled(got, lim.unit, "A")
            switch_page = lim.page if switch_limit else None
        elif accuracy is None and _ACCURACY.search(p) and lim.unit.strip() == "%":
            bounds = [abs(b) for b in (lim.min, lim.max) if b is not None]
            accuracy = max(bounds) / 100 if bounds else None
        elif dropout is None and _DROPOUT.search(p):
            dropout = scaled(lim.typ if lim.typ is not None else lim.max, lim.unit, "V")
        elif _STARTUP.search(p) and not _NOT_STARTUP.search(p):
            t = scaled(lim.typ if lim.typ is not None else lim.max, lim.unit, "s")
            if t is not None:
                startup += t
                timed = True
        elif vin is None and _INPUT.search(p):
            vin = scaled(lim.typ, lim.unit, "V")
    if vin is None and conditions:
        vin = conditions.most_common(1)[0][0]
    return Ratings(
        current=current if current and current > 0 else None,
        current_page=current_page if current and current > 0 else None,
        switch_limit=switch_limit if switch_limit and switch_limit > 0 else None,
        switch_page=switch_page if switch_limit and switch_limit > 0 else None,
        accuracy=accuracy or _DEFAULT_ACCURACY,
        accuracy_cited=accuracy is not None,
        dropout=dropout,
        startup=startup if timed else None,
        vin=vin,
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
    )


def supply_range(limits: Sequence[LimitFact], nominal: float) -> tuple[float, float] | None:
    """An IC's operating supply range (V) that contains ``nominal``, the
    widest when its facts give several (VDD, VDDA)."""
    best: tuple[float, float] | None = None
    for lim in limits:
        if not _SUPPLY.search(lim.parameter) or _NOT_SUPPLY.search(lim.parameter):
            continue
        lo, hi = scaled(lim.min, lim.unit, "V"), scaled(lim.max, lim.unit, "V")
        if lo is None or hi is None or lo <= 0 or not lo <= nominal <= hi:
            continue
        if best is None or hi - lo > best[1] - best[0]:
            best = (lo, hi)
    return best
