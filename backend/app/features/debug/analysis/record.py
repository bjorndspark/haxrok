"""Each analysis run's record: one JSON line per thing the run did,
appended to ``<DEBUG_RUN_DIR>/<run id>.jsonl``.

A line is ``{"at": <ISO time>, "kind": <kind>, "data": {...}}``. The kinds,
roughly in the order a run writes them:

- ``input``: mode, language, symptoms, measurements, the vendor-model
  analyses, the battery, and each project file's name and SHA-256 (the
  files themselves aren't kept);
- ``context``: the first call's user message and everything the evidence
  check and the diagrams read (``context_data``), so a recorded answer can
  be checked again without a model call;
- ``baseline``: the project's review file as ``review_file.read`` read it,
  only in a run a coding agent answers (``service.prepare_review``);
- ``datasheet``: one per datasheet a coding agent is to read, only in a run
  a coding agent answers: the ICs that share it, the pages sent and the
  board pins, or why it can't be read;
- ``model``: one per model call: its name, which prompt, the answer, seconds.
  A coding agent's answer is a ``debug_analysis`` line with ``by`` in place of
  seconds, one per ``answer.check``. Its facts are ``datasheet_facts`` lines
  with ``by`` and the ICs' ``refs``, one per ``answer.check_facts``; the web
  page's reads of a datasheet are not recorded;
- ``keys``: each finding's key and its pins' fingerprints (``keys.build``),
  just before the result event;
- ``event``: each SSE event as sent, the result included;
- ``ask``: each follow-up question about the result and its answer
  (``/debug/ask-result`` with the run's id), after the run.

Events are written as the stream sends them; ``context`` and ``model`` lines
are written as the review makes them, which can be ahead of the events it
has queued. Each line's ``at`` is from ``get_clock()``.

Writing fails open, like the answer cache: an error is logged once and the
run goes on unrecorded. A line is a small blocking append, not worth a
thread. Records are kept until deleted by hand (see ``DECISIONS.md``,
"Runs are recorded as files"). ``load`` and ``evidence_context`` read one
back, for ``replay`` and ``answer``.
"""

import dataclasses
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel

from app.core.clock import get_clock
from app.core.logging import get_logger
from app.core.owner import make_folder, match_parent_owner
from app.features.debug.analysis.context import ReviewContext
from app.features.debug.analysis.evidence import EvidenceContext
from app.features.debug.analysis.review_file import Baseline
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.schemas import (
    Calculation,
    DrcEntry,
    ErcEntry,
    LayoutFact,
    PinWarning,
    ReviewFile,
    WiringFinding,
)

logger = get_logger(__name__)


class Recorder(Protocol):
    """Where one run's lines go. ``run_id`` names the run to the browser."""

    @property
    def run_id(self) -> str: ...

    def append(self, kind: str, data: object) -> None:
        """Add one line. Never raises."""
        ...


class NoRecorder:
    """Records nothing; the run id is empty. For tests and the evals."""

    run_id = ""

    def append(self, kind: str, data: object) -> None:
        pass


class FileRecorder:
    """Appends each line to ``<folder>/<run_id>.jsonl``, creating the folder."""

    def __init__(self, folder: Path, run_id: str) -> None:
        self._path = folder / f"{run_id}.jsonl"
        self._run_id = run_id
        self._failed = False

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def path(self) -> Path:
        return self._path

    @property
    def failed(self) -> bool:
        """Whether a line couldn't be written, for a caller that can't go on
        without the record."""
        return self._failed

    def append(self, kind: str, data: object) -> None:
        """Write one line; on any error log it (the first time only) and go on."""
        try:
            line = json.dumps(
                {"at": get_clock().now().isoformat(), "kind": kind, "data": data},
                ensure_ascii=False,
                default=_encode,
            )
            make_folder(self._path.parent)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            match_parent_owner(self._path)
        except Exception:
            if not self._failed:
                logger.warning(
                    "couldn't record run %s to %s; the run goes on unrecorded",
                    self._run_id,
                    self._path,
                    exc_info=True,
                )
            self._failed = True


# What ``new_run_id`` makes. A run id from the browser is checked against
# it before it names a file, so it can't point outside the runs folder.
RUN_ID = re.compile(r"\d{8}-\d{6}-[0-9a-f]{6}")


def existing(folder: Path, run_id: str) -> Recorder:
    """A recorder that appends to the run's record if it is there, else one
    that records nothing: an empty or malformed id, or a record deleted by
    hand. A follow-up never starts a record of its own."""
    if RUN_ID.fullmatch(run_id) and (folder / f"{run_id}.jsonl").is_file():
        return FileRecorder(folder, run_id)
    return NoRecorder()


def load(path: Path) -> list[dict[str, Any]]:
    """A record's lines, in order: ``{"at", "kind", "data"}`` each."""
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def last(
    lines: Sequence[dict[str, Any]],
    kind: str,
    match: Callable[[dict[str, Any]], bool] = lambda data: True,
) -> dict[str, Any]:
    """The data of the last line of ``kind`` that ``match`` accepts. Raises
    ``ValueError`` when there is none."""
    found = [line["data"] for line in lines if line["kind"] == kind and match(line["data"])]
    if not found:
        raise ValueError(f"the record has no {kind} line")
    data: dict[str, Any] = found[-1]
    return data


def new_run_id() -> str:
    """A run id that sorts by start time and is safe as a file name:
    ``20261112-153012-a1b2c3`` (UTC)."""
    return f"{get_clock().now():%Y%m%d-%H%M%S}-{secrets.token_hex(3)}"


def file_digests(files: Mapping[str, bytes]) -> list[dict[str, object]]:
    """Each file's name, size and SHA-256, in name order."""
    return [
        {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        for name, data in sorted(files.items())
    ]


def changed_files(recorded: Sequence[Mapping[str, Any]], files: Mapping[str, bytes]) -> list[str]:
    """How ``files`` differ from the ones an ``input`` line recorded, one
    phrase per file ("power.kicad_sch changed"); empty when they are the same."""
    before = {f["name"]: f["sha256"] for f in recorded}
    now = {f["name"]: f["sha256"] for f in file_digests(files)}
    changes = []
    for name in sorted({*before, *now}):
        if name not in now:
            changes.append(f"{name} is missing")
        elif name not in before:
            changes.append(f"{name} is new")
        elif before[name] != now[name]:
            changes.append(f"{name} changed")
    return changes


def design_data(design: Design) -> dict[str, object]:
    """The design's parts and nets as plain data; ``Design(parts, nets)``
    rebuilds it from the same fields."""
    return {
        "parts": {ref: dataclasses.asdict(p) for ref, p in design.parts.items()},
        "nets": {
            name: [dataclasses.asdict(n) for n in nodes] for name, nodes in design.nets.items()
        },
    }


def context_data(ctx: ReviewContext) -> dict[str, object]:
    """The ``context`` line: the user message, everything ``EvidenceContext``
    holds, the wiring findings and calculations ``diagram.miswired_pins``
    reads, and the pin warnings ``keys.build`` reads."""
    ev = ctx.evidence
    return {
        "user": ctx.user,
        "design": design_data(ev.design),
        "erc": list(ev.erc.values()),
        "pin_data": ev.pin_data,
        "symptom_ids": ev.symptom_ids,
        "measurement_ids": ev.measurement_ids,
        "reference_ids": ev.reference_ids,
        "datasheet_ids": ev.datasheet_ids,
        "drc": list(ev.drc.values()),
        "layout": list(ev.layout.values()),
        # Only whether a board was sent: the run never records its copper.
        "board_sent": ev.board_sent,
        "wiring": ctx.table.findings,
        "pin_warnings": ctx.table.warnings,
        "calculations": ctx.calculations,
    }


def design_from(data: Mapping[str, Any]) -> Design:
    """The design ``design_data`` wrote."""
    return Design(
        {ref: Part(**p) for ref, p in data["parts"].items()},
        {name: [Node(**n) for n in nodes] for name, nodes in data["nets"].items()},
    )


@dataclass(frozen=True)
class Recorded:
    """What a ``context`` line gives back: the evidence check's input, the
    wiring findings and calculations the diagrams read, and the pin warnings
    the keys read."""

    evidence: EvidenceContext
    findings: list[WiringFinding]
    calculations: list[Calculation]
    warnings: list[PinWarning]


def evidence_context(data: Mapping[str, Any]) -> Recorded:
    """The ``context`` line read back (``context_data`` wrote it)."""
    erc = [ErcEntry.model_validate(e) for e in data["erc"]]
    # Runs recorded before the board's DRC and layout facts have neither.
    drc = [DrcEntry.model_validate(e) for e in data.get("drc", [])]
    facts = [LayoutFact.model_validate(f) for f in data.get("layout", [])]
    return Recorded(
        evidence=EvidenceContext(
            design=design_from(data["design"]),
            erc={e.id: e for e in erc},
            pin_data=frozenset(data["pin_data"]),
            symptom_ids=frozenset(data["symptom_ids"]),
            measurement_ids=frozenset(data["measurement_ids"]),
            reference_ids=frozenset(data["reference_ids"]),
            datasheet_ids=frozenset(data["datasheet_ids"]),
            drc={e.id: e for e in drc},
            layout={f.id: f for f in facts},
            # The copper isn't recorded, so a replay rejects a board-linked
            # rework as "the board's copper isn't available".
            board_sent=data.get("board_sent", False),
        ),
        findings=[WiringFinding.model_validate(w) for w in data["wiring"]],
        calculations=[Calculation.model_validate(c) for c in data["calculations"]],
        # Runs recorded before plan 015 have no pin warnings here.
        warnings=[PinWarning.model_validate(w) for w in data.get("pin_warnings", [])],
    )


def baseline_data(baseline: Baseline) -> dict[str, object]:
    """The ``baseline`` line: the review file, or why there is none."""
    return {"file": baseline.file, "note": baseline.note}


def baseline_from(data: Mapping[str, Any]) -> Baseline:
    """The baseline ``baseline_data`` wrote."""
    file = data["file"]
    return Baseline(
        file=ReviewFile.model_validate(file) if file is not None else None, note=data["note"]
    )


def _encode(value: object) -> object:
    """JSON for what ``json`` can't write: Pydantic models and sets (sorted)."""
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, (set, frozenset)):
        return sorted(value)
    raise TypeError(f"can't record a {type(value).__name__}")
