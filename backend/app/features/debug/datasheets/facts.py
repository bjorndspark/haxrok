"""Facts read from each IC's datasheet by the model, for the review to cite.

One model call per datasheet (``prompt.DATASHEET_FACTS``) copies out the
pins, limits and typical application circuit, each with its page. What
comes back is checked before anything uses it: a fact on a page that wasn't
sent, or about a pin the board's part doesn't have, is dropped.

Pin facts replace the hand-written pin table's lines for that IC
(``pins.lookup``) and are cited as ``pin_function``. Limits, application
parts, a microcontroller's pin rules (``mcu.check``) and the order an IC's
supplies must come up in (``sequencing.check``) are numbered
``ds1``, ``ds2``, … across the board and cited as kind ``datasheet``.

Answers are cached per part (the PDF's key) and per everything that shapes
the answer (prompt, schema, board pins, model), so a part is read once, not
per run. A datasheet that can't be read (no text layer, a broken file, the
model failing) leaves its IC on the hand-written table; the review goes on.
"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from pydantic import ValidationError

from app.core.ai import cache as ai_cache
from app.core.config import settings
from app.core.errors import AppError
from app.core.logging import get_logger
from app.features.debug.circuit import pins
from app.features.debug.datasheets import pdf, prompt
from app.features.debug.kicad.design import Design, Part
from app.features.debug.schemas import (
    AppPart,
    DatasheetFacts,
    DatasheetStatus,
    LimitFact,
    PinFact,
    PinRole,
    PinRuleFact,
    SequencingFact,
)

logger = get_logger(__name__)

Extractor = Callable[[str, str], Awaitable[DatasheetFacts]]
"""(system prompt, user message) -> the facts the model read."""

PdfReader = Callable[[Path], list[pdf.Page]]
"""A PDF's pages to send; ``pdf.read`` outside tests."""

# Concurrent model calls for one board: enough that a first run of a typical
# board reads all its datasheets at once, few enough not to flood the gateway.
_PARALLEL = 4


class FactsCache(Protocol):
    async def get(self, key: str) -> str | None: ...
    async def put(self, key: str, value: str) -> None: ...


class RedisFactsCache:
    """The AI answer cache (Redis, ``AI_CACHE_TTL_S``, fails open)."""

    async def get(self, key: str) -> str | None:
        return await ai_cache.get(key)

    async def put(self, key: str, value: str) -> None:
        await ai_cache.put(key, value)


@dataclass(frozen=True)
class Fact:
    """A limit or typical-application part, numbered for citing."""

    id: str  # "ds3"
    ref: str
    page: int  # the datasheet page it was read from
    body: str  # "VDD supply voltage: min 2.4, max 3.6 V"

    @property
    def text(self) -> str:
        """The fact as the model reads it: "p.44 VDD supply voltage: …"."""
        return f"p.{self.page} {self.body}"


@dataclass(frozen=True)
class DatasheetReading:
    """What the board's datasheets said, ready for the prompt and the
    evidence check."""

    # ref -> pin number -> (datasheet name, "function (p.N)"), for pins.lookup
    pins: dict[str, dict[str, tuple[str, str]]] = field(default_factory=dict)
    # ref -> pin number -> its role, for the wiring rules (roles.check)
    roles: dict[str, dict[str, PinRole]] = field(default_factory=dict)
    facts: list[Fact] = field(default_factory=list)
    # ref -> its typical application circuit, for application.check
    application: dict[str, list[AppPart]] = field(default_factory=dict)
    # ref -> its limits as read, for the vendor-model simulations' ratings
    limits: dict[str, list[LimitFact]] = field(default_factory=dict)
    # ref -> a microcontroller's pin rules, for mcu.check
    rules: dict[str, list[PinRuleFact]] = field(default_factory=dict)
    # ref -> the order its supplies must come up in, for sequencing.check
    sequencing: dict[str, list[SequencingFact]] = field(default_factory=dict)
    sources: dict[str, str] = field(default_factory=dict)  # ref -> PDF URL
    failed: dict[str, str] = field(default_factory=dict)  # ref -> why

    @property
    def ids(self) -> frozenset[str]:
        return frozenset(f.id for f in self.facts)

    @property
    def text(self) -> str:
        """The prompt's "Datasheet facts" section; "" when there are none."""
        lines: list[str] = []
        for ref in self.sources:
            mine = [f for f in self.facts if f.ref == ref]
            if mine:
                lines.append(f"{ref}, from {self.sources[ref]}:")
                lines += [f"  {f.id} {f.text}" for f in mine]
        return "\n".join(lines) + "\n" if lines else ""


@dataclass(frozen=True)
class SharedSheet:
    """A found datasheet, and the ICs that share one read of it."""

    path: Path
    part: Part  # the first of the ICs; the others differ only in their ref
    board_pins: list[tuple[str, str]]  # (number, schematic name)
    key: str  # what its facts are cached under
    refs: list[str]

    def message(self, pages: Sequence[pdf.Page]) -> str:
        """The user turn for ``prompt.DATASHEET_FACTS``."""
        return prompt.build_datasheet_message(
            value=self.part.value,
            footprint=self.part.footprint,
            pins=self.board_pins,
            pages=[(p.number, p.text) for p in pages],
        )


def shared_sheets(design: Design, sheets: Sequence[DatasheetStatus]) -> list[SharedSheet]:
    """The found datasheets of the board's ICs. ICs that share a datasheet
    and pin names (two of the same LDO) share one read."""
    shared: dict[str, SharedSheet] = {}
    for sheet in sheets:
        if sheet.status != "found" or not sheet.path or sheet.ref not in design.parts:
            continue
        path, part = Path(sheet.path), design.parts[sheet.ref]
        board_pins = _board_pins(design, sheet.ref)
        key = _cache_key(path, part, board_pins)
        shared.setdefault(key, SharedSheet(path, part, board_pins, key, [])).refs.append(sheet.ref)
    return list(shared.values())


async def pages_to_send(path: Path, read_pdf: PdfReader = pdf.read) -> list[pdf.Page] | str:
    """The pages of one datasheet to send, or why there are none."""
    try:
        pages = await asyncio.to_thread(read_pdf, path)
    except Exception as e:  # noqa: BLE001 - any parser error on a downloaded file is "unreadable"
        return f"the PDF couldn't be read ({type(e).__name__})"
    return pages or "the PDF has no text (a scan?)"


def assemble(
    sheets: Sequence[DatasheetStatus], got: Mapping[str, DatasheetFacts | str]
) -> DatasheetReading:
    """The board's reading from each IC's checked facts, or why it has none.
    The facts are numbered in the order of ``sheets``."""
    reading = DatasheetReading()
    n = 0
    for sheet in sheets:
        if sheet.ref not in got:
            continue
        facts = got[sheet.ref]
        if isinstance(facts, str):
            reading.failed[sheet.ref] = facts
            logger.info("datasheet facts %s (%s): %s", sheet.ref, sheet.value, facts)
            continue
        reading.sources[sheet.ref] = sheet.url or "its datasheet"
        if facts.pins:
            reading.pins[sheet.ref] = {
                p.pin: (p.name, f"{p.function} (p.{p.page})") for p in facts.pins
            }
            reading.roles[sheet.ref] = {p.pin: p.role for p in facts.pins}
        if facts.application:
            reading.application[sheet.ref] = facts.application
        if facts.limits:
            reading.limits[sheet.ref] = facts.limits
        if facts.pin_rules:
            reading.rules[sheet.ref] = facts.pin_rules
        if facts.sequencing:
            reading.sequencing[sheet.ref] = facts.sequencing
        for page, body in _fact_lines(facts):
            n += 1
            reading.facts.append(Fact(f"ds{n}", sheet.ref, page, body))
        logger.info(
            "datasheet facts %s (%s): %d pins, %d limits, %d application parts, %d pin rules, "
            "%d sequencing",
            sheet.ref,
            sheet.value,
            len(facts.pins),
            len(facts.limits),
            len(facts.application),
            len(facts.pin_rules),
            len(facts.sequencing),
        )
    return reading


class FactReader:
    """Reads every found datasheet of a board; see the module docstring."""

    def __init__(
        self,
        extract: Extractor,
        cache: FactsCache,
        read_pdf: PdfReader = pdf.read,
        timeout_s: float | None = None,
    ) -> None:
        self.extract = extract
        self.cache = cache
        self.read_pdf = read_pdf
        self.timeout_s = timeout_s or settings.DEBUG_AI_TIMEOUT_S
        self._slots = asyncio.Semaphore(_PARALLEL)

    async def read(self, design: Design, sheets: Sequence[DatasheetStatus]) -> DatasheetReading:
        """Facts for every IC whose datasheet was found, in parallel."""
        tasks = [(s, asyncio.create_task(self._one(s))) for s in shared_sheets(design, sheets)]
        got: dict[str, DatasheetFacts | str] = {}
        for sheet, task in tasks:
            got |= dict.fromkeys(sheet.refs, await task)
        return assemble(sheets, got)

    async def _one(self, sheet: SharedSheet) -> DatasheetFacts | str:
        """The checked facts for one datasheet, or why there are none."""
        if hit := await self.cache.get(sheet.key):
            try:
                return DatasheetFacts.model_validate_json(hit)
            except ValidationError:
                logger.warning(
                    "datasheet facts cache entry %s didn't parse; reading again", sheet.key
                )
        pages = await pages_to_send(sheet.path, self.read_pdf)
        if isinstance(pages, str):
            return pages
        try:
            async with self._slots, asyncio.timeout(self.timeout_s):
                raw = await self.extract(prompt.DATASHEET_FACTS, sheet.message(pages))
        except AppError as e:
            return f"the model couldn't read it: {e.detail}"
        except TimeoutError:
            return f"reading it timed out after {self.timeout_s:g} s"
        facts = check(raw, {p.number for p in pages}, {number for number, _ in sheet.board_pins})
        await self.cache.put(sheet.key, facts.model_dump_json())
        return facts


def check(facts: DatasheetFacts, pages: set[int], board_pins: set[str]) -> DatasheetFacts:
    """Drop what the model couldn't have read: facts on pages it wasn't
    sent, pins the board's part doesn't have (and duplicates of a pin),
    application, limit, pin-rule and sequencing pins likewise; a pin rule
    left with no board pin goes too, as does a sequencing fact left with
    none on either side."""
    seen: set[str] = set()
    kept = []
    for p in facts.pins:
        if p.page in pages and p.pin in board_pins and p.pin not in seen:
            seen.add(p.pin)
            kept.append(p)
    limits = [
        lim.model_copy(update={"pins": [pin for pin in lim.pins if pin in board_pins]})
        for lim in facts.limits
        if lim.page in pages
    ]
    rules = [
        _sane_timing(rule.model_copy(update={"pins": on}))
        for rule in facts.pin_rules
        if rule.page in pages and (on := [pin for pin in rule.pins if pin in board_pins])
    ]
    sequencing = [
        s.model_copy(update={"first": first, "then": then})
        for s in facts.sequencing
        if s.page in pages
        and (first := [pin for pin in s.first if pin in board_pins])
        and (then := [pin for pin in s.then if pin in board_pins])
    ]
    application = [
        a.model_copy(
            update={"pins": [pin for pin in a.pins if pin in board_pins]}
            | ({} if a.range_page in pages else _NO_RANGE)
        )
        for a in facts.application
        if a.page in pages
    ]
    dropped = (
        len(facts.pins)
        - len(kept)
        + len(facts.limits)
        - len(limits)
        + len(facts.application)
        - len(application)
        + len(facts.pin_rules)
        - len(rules)
        + len(facts.sequencing)
        - len(sequencing)
    )
    if dropped:
        logger.info("datasheet facts: dropped %d not backed by a sent page or board pin", dropped)
    return DatasheetFacts(
        pins=kept, limits=limits, application=application, pin_rules=rules, sequencing=sequencing
    )


def cited_pages(facts: DatasheetFacts) -> set[int]:
    """The pages the facts were read from, a part's ``range_page`` included."""
    every: list[PinFact | LimitFact | AppPart | PinRuleFact | SequencingFact] = [
        *facts.pins,
        *facts.limits,
        *facts.application,
        *facts.pin_rules,
        *facts.sequencing,
    ]
    ranges = {a.range_page for a in facts.application if a.range_page is not None}
    return {fact.page for fact in every} | ranges


def _sane_timing(rule: PinRuleFact) -> PinRuleFact:
    """A pin rule with RC numbers no datasheet prints set to null: a pull or
    hold time that isn't positive, a threshold outside (0, 1) of VDD."""
    update: dict[str, None] = {}
    if rule.pull_kohms is not None and rule.pull_kohms <= 0:
        update["pull_kohms"] = None
    if rule.hold_ms is not None and rule.hold_ms <= 0:
        update["hold_ms"] = None
    if rule.threshold is not None and not 0 < rule.threshold < 1:
        update["threshold"] = None
    return rule.model_copy(update=update) if update else rule


# A range printed on a page the model wasn't sent isn't one it read.
_NO_RANGE = {"min": None, "max": None, "unit": "", "range_page": None}


def _fact_lines(facts: DatasheetFacts) -> list[tuple[int, str]]:
    """Each limit, typical-application part, pin rule and sequencing fact as
    (page, text)."""
    lines: list[tuple[int, str]] = []
    for lim in facts.limits:
        bounds = [
            f"{k} {_num(v)}"
            for k, v in (("min", lim.min), ("typ", lim.typ), ("max", lim.max))
            if v is not None
        ]
        cond = f" ({lim.conditions})" if lim.conditions else ""
        table = _LIMIT_TABLE[lim.kind]
        on = (
            " on every pin" if lim.all_pins else f", pins {', '.join(lim.pins)}" if lim.pins else ""
        )
        lines.append(
            (lim.page, f"{table}{lim.parameter}: {', '.join(bounds) or '?'} {lim.unit}{cond}{on}")
        )
    for a in facts.application:
        on = f", on pins {', '.join(a.pins)}" if a.pins else ""
        value = f" {a.value}" if a.value else ""
        bounds = [f"{k} {_num(v)}" for k, v in (("min", a.min), ("max", a.max)) if v is not None]
        allowed = f", allowed {', '.join(bounds)} {a.unit} (p.{a.range_page})" if bounds else ""
        optional = "" if a.required else ", optional"
        lines.append(
            (a.page, f"typical application: {a.role}, {a.kind}{value}{on}{allowed}{optional}")
        )
    for rule in facts.pin_rules:
        level = f", normal boot needs it {rule.boot_level}" if rule.boot_level != "either" else ""
        cond = f", {rule.condition}" if rule.condition else ""
        lines.append(
            (
                rule.page,
                f"pin rule: {_RULE_NAME[rule.kind]}, pins {', '.join(rule.pins)}{level}"
                f"{_timing_text(rule)}{cond}: {rule.text}",
            )
        )
    for seq in facts.sequencing:
        how = "up before or with" if seq.order == "first" else "up together with"
        limit = f", {seq.time_limit}" if seq.time_limit else ""
        lines.append(
            (
                seq.page,
                f"power sequencing: pins {', '.join(seq.first)} {how} pins "
                f"{', '.join(seq.then)}{limit}: {seq.text}",
            )
        )
    return lines


def _timing_text(rule: PinRuleFact) -> str:
    """A strapping rule's RC numbers, those it gave, as ", internal pull-up
    45 kΩ, threshold 0.75 × VDD, hold time 3 ms"; "" when none."""
    parts = []
    if rule.internal_pull is not None:
        ohms = f" {_num(rule.pull_kohms)} kΩ" if rule.pull_kohms is not None else ""
        parts.append(f"internal pull-{'up' if rule.internal_pull == 'high' else 'down'}{ohms}")
    if rule.threshold is not None:
        parts.append(f"threshold {_num(rule.threshold)} × VDD")
    if rule.hold_ms is not None:
        parts.append(f"hold time {_num(rule.hold_ms)} ms")
    return "".join(f", {p}" for p in parts)


_RULE_NAME = {
    "reserved": "reserved",
    "input_only": "input only",
    "strapping": "strapping",
    "usb_d_plus": "USB D+",
    "usb_d_minus": "USB D-",
}

_LIMIT_TABLE = {
    "absolute_maximum": "absolute maximum: ",
    "recommended": "recommended operating: ",
    "characteristic": "",
}


def _num(v: float) -> str:
    return f"{v:g}"


def _board_pins(design: Design, ref: str) -> list[tuple[str, str]]:
    """The part's pins on the board as (number, schematic name), in pin
    order (numbers first, then BGA-style names)."""
    numbers = {n.pin for nodes in design.nets.values() for n in nodes if n.ref == ref}
    return [(p, design.pin_name(f"{ref}.{p}")) for p in sorted(numbers, key=pins.pin_order)]


def _cache_key(path: Path, part: Part, board_pins: list[tuple[str, str]]) -> str:
    """Per datasheet (its stored file), and per everything that shapes the
    answer, so a prompt, schema or model change reads it again."""
    shape = json.dumps(
        {
            "value": part.value,
            "footprint": part.footprint,
            "pins": board_pins,
            "system": prompt.DATASHEET_FACTS,
            "schema": DatasheetFacts.model_json_schema(),
            "model": settings.AI_CHAT_MODEL,
            "budget": pdf.BUDGET_CHARS,
        },
        sort_keys=True,
    )
    digest = hashlib.sha256(shape.encode()).hexdigest()[:16]
    return f"datasheet:facts:{path.stem}:{digest}"
