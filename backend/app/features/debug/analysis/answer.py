"""What a coding agent wrote for a prepared review, checked from the run's record.

``service.prepare_review`` records the review's input in one process, and
``check`` reads the record in another. What follows is what the web page's
review does with the model's structured answer: ``diagram.checked``, the
findings' keys and the diff against the baseline, each recorded in the same
shape, so ``replay`` reads the run. No model call, no Redis.

Before the answer, the agent reads the datasheets: ``to_read`` records which
pages it gets, ``check_facts`` checks and records the facts it read from one
datasheet, and ``reading`` puts all of them together for
``service.rebuild_review``. The facts live in the run's record only, never in
the web page's cache (``facts.RedisFactsCache``), whose key names
``AI_CHAT_MODEL``.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.core.clock import get_clock
from app.features.debug.analysis import diagram, keys, record, review_file
from app.features.debug.datasheets import facts
from app.features.debug.datasheets.facts import DatasheetReading, PdfReader
from app.features.debug.kicad.design import Design, Part
from app.features.debug.schemas import (
    Analysis,
    CheckedAnalysis,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    ReviewDiff,
)


def check(
    lines: Sequence[dict[str, Any]], analysis: Analysis[Claim], recorder: record.Recorder
) -> tuple[CheckedAnalysis, ReviewDiff]:
    """Check ``analysis`` against the context in ``lines``, the run's record,
    and append the answer, the keys, the diff and the result to ``recorder``.
    Returns the result, and the diff against the project's review file.
    Each call adds its own lines; a reader takes the last. Raises
    ``ValueError`` for a record ``prepare_review`` didn't write."""
    given = record.last(lines, "input")
    baseline = record.baseline_from(record.last(lines, "baseline"))
    ctx = record.evidence_context(record.last(lines, "context"))
    recorder.append(
        "model",
        {
            "name": "debug_analysis",
            "prompt": "REVIEW_STRUCTURE",
            "language": given["language"],
            "answer": analysis,
            "by": "coding agent",
        },
    )
    checked = diagram.checked(analysis, ctx.evidence, ctx.findings, ctx.calculations)
    found = keys.build(ctx.evidence.design, checked, ctx.findings, ctx.warnings, ctx.calculations)
    recorder.append("keys", {"findings": found})
    diff = review_file.compare(
        baseline,
        given["project"],
        recorder.run_id,
        get_clock().now(),
        found,
        checked,
        ctx.findings,
        ctx.warnings,
        ctx.calculations,
    )
    recorder.append("event", {"event": "review_diff", "data": diff})
    recorder.append("event", {"event": "result", "data": checked})
    return checked, diff


@dataclass(frozen=True)
class SheetToRead:
    """A datasheet a coding agent reads for the ICs that share it."""

    refs: list[str]
    user: str  # the user message the model would get


@dataclass(frozen=True)
class ToRead:
    """The board's datasheets, as far as the agent can read them."""

    sheets: list[SheetToRead]
    missing: dict[str, str]  # ref -> why there is nothing to read


async def to_read(
    design: Design,
    statuses: Sequence[DatasheetStatus],
    recorder: record.Recorder,
    read_pdf: PdfReader,
) -> ToRead:
    """Read the found datasheets' pages for the agent, and append to
    ``recorder`` what ``check_facts`` holds its facts to."""
    sheets: list[SheetToRead] = []
    missing = {s.ref: s.reason for s in statuses if s.status != "found"}
    for sheet in facts.shared_sheets(design, statuses):
        pages = await facts.pages_to_send(sheet.path, read_pdf)
        recorder.append(
            "datasheet",
            {
                "refs": sheet.refs,
                "pins": [number for number, _ in sheet.board_pins],
                "pages": [] if isinstance(pages, str) else [p.number for p in pages],
                "failed": pages if isinstance(pages, str) else "",
            },
        )
        if isinstance(pages, str):
            missing |= dict.fromkeys(sheet.refs, pages)
        else:
            sheets.append(SheetToRead(sheet.refs, sheet.message(pages)))
    return ToRead(sheets, missing)


def check_facts(
    lines: Sequence[dict[str, Any]], ref: str, read: DatasheetFacts, recorder: record.Recorder
) -> DatasheetFacts:
    """Append the facts the agent read from ``ref``'s datasheet to
    ``recorder``, and return the ones ``facts.check`` keeps, as the web
    page's ``FactReader`` does. They hold for every IC that shares the
    datasheet; a later call for the same one replaces them. Raises
    ``ValueError`` when the run has no datasheet to read for ``ref``."""
    sheet = next((s for s in _datasheets(lines) if ref in s["refs"]), None)
    if sheet is None:
        refs = [r for s in _datasheets(lines) if not s["failed"] for r in s["refs"]]
        raise ValueError(f"no datasheet to read for {ref}; there is one for: {_names(refs)}")
    if sheet["failed"]:
        raise ValueError(f"{ref}'s datasheet wasn't sent: {sheet['failed']}")
    recorder.append(
        "model",
        {
            "name": "datasheet_facts",
            "prompt": "DATASHEET_FACTS",
            "refs": sheet["refs"],
            "answer": read,
            "by": "coding agent",
        },
    )
    return _kept(sheet, read)


def unread(lines: Sequence[dict[str, Any]]) -> list[str]:
    """The first IC of each datasheet that still has no facts."""
    return [
        s["refs"][0]
        for s in _datasheets(lines)
        if not s["failed"] and _read_facts(lines, s) is None
    ]


def uncited(lines: Sequence[dict[str, Any]], ref: str) -> list[int]:
    """The pages sent of ``ref``'s datasheet that no kept fact cites, in page
    order. The agent may have read them and found no fact, or not read them:
    the record can't tell. Empty when the datasheet has no facts yet."""
    for sheet in _datasheets(lines):
        if ref in sheet["refs"] and (read := _read_facts(lines, sheet)) is not None:
            return sorted(set(sheet["pages"]) - facts.cited_pages(_kept(sheet, read)))
    return []


def reading(lines: Sequence[dict[str, Any]]) -> DatasheetReading:
    """What the agent read from the board's datasheets, each one's last
    facts, checked."""
    got: dict[str, DatasheetFacts | str] = {}
    for sheet in _datasheets(lines):
        read = _read_facts(lines, sheet)
        result = sheet["failed"] or (
            "the coding agent gave no facts for it" if read is None else _kept(sheet, read)
        )
        got |= dict.fromkeys(sheet["refs"], result)
    return facts.assemble(_statuses(lines), got)


@dataclass(frozen=True)
class RecordedDatasheets:
    """The run's datasheets as ``service.prepare_review`` found them, for a
    later command that prepares the same project: nothing is looked up."""

    lines: Sequence[dict[str, Any]]

    async def find(self, parts: Sequence[Part]) -> list[DatasheetStatus]:
        found = {s.ref: s for s in _statuses(self.lines)}
        return [found[p.ref] for p in parts if p.ref in found]


def _statuses(lines: Sequence[dict[str, Any]]) -> list[DatasheetStatus]:
    summary = record.last(lines, "event", lambda d: d.get("event") == "design_summary")["data"]
    return [DatasheetStatus.model_validate(d) for d in summary["datasheets"]]


def _datasheets(lines: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    return [line["data"] for line in lines if line["kind"] == "datasheet"]


def _read_facts(lines: Sequence[dict[str, Any]], sheet: dict[str, Any]) -> DatasheetFacts | None:
    """The last facts recorded for ``sheet``, unchecked; None when there are none."""
    answers = [
        line["data"]["answer"]
        for line in lines
        if line["kind"] == "model"
        and line["data"]["name"] == "datasheet_facts"
        and line["data"]["refs"] == sheet["refs"]
    ]
    return DatasheetFacts.model_validate(answers[-1]) if answers else None


def _kept(sheet: dict[str, Any], read: DatasheetFacts) -> DatasheetFacts:
    return facts.check(read, set(sheet["pages"]), set(sheet["pins"]))


def _names(refs: Sequence[str]) -> str:
    return ", ".join(refs) or "no IC"
