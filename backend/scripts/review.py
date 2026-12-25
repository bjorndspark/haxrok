"""Prepare a review for a coding agent, and check what the agent wrote.

Run via `scripts/agent/review.sh` (which runs it inside the backend
container). The coding agent takes the place of the review's model calls; no
command here calls a model.

- ``prepare`` reads the project's files as a tar on stdin, starts a run record
  and writes ``<DEBUG_AGENT_DIR>/<run id>/``: ``instructions.md`` (the review's
  prompts), ``input.md`` (the user message the model would get) and
  ``schema.json`` (the answer's JSON schema). It looks up each IC's datasheet
  as the web page does, and writes the found ones to ``datasheets/``:
  ``instructions.md``, ``schema.json`` and one ``<ref>.md`` per datasheet.
- ``facts <run id> <ref>`` reads the facts the agent read from the ref's
  datasheet on stdin, drops those on a page that wasn't sent or about a pin
  the part doesn't have, appends them to the run's record, and prints how many
  were kept, the pages sent that no kept fact cites, and which datasheets have
  no facts yet.
- ``context <run id>`` reads the project's files again as a tar on stdin,
  refuses them when they aren't the ones ``prepare`` read, and writes
  ``input.md`` again with the datasheets' facts.
- ``check <run id>`` reads the answer on stdin, checks it against the recorded
  context, appends it and the result to the run's record, and prints each
  claim's label and why a claim was downgraded.

Exits 2 when the project can't be read or isn't the prepared one, the run
wasn't prepared here, the ref has no datasheet to read, the answer or the
facts don't fit the schema or the record can't be written, else 0, whatever
was dropped or downgraded.
"""

import argparse
import asyncio
import json
import sys
import tarfile
from collections.abc import Sequence
from pathlib import Path
from typing import IO

from pydantic import BaseModel, ValidationError

# The script lives in backend/scripts/ — put the backend dir on sys.path so
# `import app.*` works regardless of the invocation cwd.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.errors import AppError  # noqa: E402
from app.features.debug import service  # noqa: E402
from app.features.debug.analysis import answer, prompt, record, replay  # noqa: E402
from app.features.debug.datasheets.datasheet import (  # noqa: E402
    Datasheets,
    DatasheetStore,
    HttpFetcher,
)
from app.features.debug.datasheets.prompt import DATASHEET_FACTS  # noqa: E402
from app.features.debug.kicad.cli import KicadCli  # noqa: E402
from app.features.debug.kicad.project import check_upload_size  # noqa: E402
from app.features.debug.schemas import (  # noqa: E402
    Analysis,
    CheckedAnalysis,
    Claim,
    DatasheetFacts,
)

INSTRUCTIONS = f"""\
# 1. Review the schematic

The input is `input.md`.

{prompt.REVIEW_DIAGNOSE}
# 2. Write the review up

The input is the review from part 1, then `input.md`. The answer is one JSON \
object that fits `schema.json`.

{prompt.REVIEW_STRUCTURE}"""

DATASHEET_INSTRUCTIONS = f"""\
# Read one datasheet

The input is the datasheet's file in this folder, `<ref>.md`. The answer is \
one JSON object that fits this folder's `schema.json`.

{DATASHEET_FACTS}
"""


def read_project(stdin: IO[bytes]) -> list[tuple[str, bytes]]:
    """The files in the tar on ``stdin``, within the web page's upload limits.
    Nothing is written to disk."""
    files: list[tuple[str, bytes]] = []
    size = 0
    with tarfile.open(fileobj=stdin, mode="r|") as tar:
        for member in tar:
            data = tar.extractfile(member) if member.isfile() else None
            if data is None:
                continue
            size += member.size
            check_upload_size(len(files) + 1, size)
            files.append((member.name, data.read()))
    return files


def prepare(stdin: IO[bytes]) -> int:
    """Write a review's input for a coding agent, and print where it is."""
    recorder = record.FileRecorder(Path(settings.DEBUG_RUN_DIR), record.new_run_id())
    finder = Datasheets(HttpFetcher(), DatasheetStore(Path(settings.DATASHEET_DIR)))
    try:
        review = asyncio.run(
            service.prepare_review(read_project(stdin), KicadCli(), finder, recorder)
        )
    except OSError as e:
        # On Linux the server, running as root, may own the datasheet folder.
        print(f"couldn't read or write a file: {e}", file=sys.stderr)
        print(f"{settings.DATASHEET_DIR} must be writable by your user", file=sys.stderr)
        return 2
    except tarfile.TarError as e:
        print(f"no project on stdin: {e}", file=sys.stderr)
        return 2
    except AppError as e:
        print(e.detail, file=sys.stderr)
        return 2
    # Recording fails open for the web page, but the other commands need the record.
    if recorder.failed:
        return _unwritten(recorder)
    folder = Path(settings.DEBUG_AGENT_DIR) / recorder.run_id
    folder.mkdir(parents=True)
    (folder / "instructions.md").write_text(INSTRUCTIONS, encoding="utf-8")
    (folder / "input.md").write_text(review.context.user, encoding="utf-8")
    (folder / "schema.json").write_text(_schema(Analysis[Claim]), encoding="utf-8")
    print(f"run {recorder.run_id}")
    for name in ("instructions.md", "input.md", "schema.json"):
        print(folder / name)
    if review.datasheets.sheets:
        sheets = folder / "datasheets"
        sheets.mkdir()
        (sheets / "instructions.md").write_text(DATASHEET_INSTRUCTIONS, encoding="utf-8")
        (sheets / "schema.json").write_text(_schema(DatasheetFacts), encoding="utf-8")
        print("datasheets to read:")
        for name in ("instructions.md", "schema.json"):
            print(sheets / name)
        for sheet in review.datasheets.sheets:
            # Only refs like U3 or IC12 get here (design.is_ic), so a ref from
            # the schematic is safe as a file name and in a shell command.
            path = sheets / f"{sheet.refs[0]}.md"
            path.write_text(sheet.user, encoding="utf-8")
            print(f"{', '.join(sheet.refs)}: {path}")
    for ref, why in review.datasheets.missing.items():
        print(f"no datasheet for {ref}: {why}")
    return 0


def _schema(model: type[BaseModel]) -> str:
    return json.dumps(model.model_json_schema(), indent=2, ensure_ascii=False) + "\n"


def _unwritten(recorder: record.FileRecorder) -> int:
    print(f"couldn't write to the run's record, {recorder.path}", file=sys.stderr)
    return 2


def _prepared(run_id: str) -> record.FileRecorder | None:
    """The recorder of a run ``prepare`` started; None, with the reason
    printed, for any other."""
    if not record.RUN_ID.fullmatch(run_id):
        print(f"not a run id: {run_id!r}", file=sys.stderr)
        return None
    recorder = record.FileRecorder(Path(settings.DEBUG_RUN_DIR), run_id)
    if not (Path(settings.DEBUG_AGENT_DIR) / run_id).is_dir() or not recorder.path.is_file():
        print(f"no prepared review {run_id}; run prepare first", file=sys.stderr)
        return None
    return recorder


def _parsed[M: BaseModel](model: type[M], stdin: IO[bytes], what: str) -> M | None:
    """The JSON on ``stdin`` as ``model``; None, with the fields that don't
    fit printed, when it isn't one."""
    try:
        return model.model_validate_json(stdin.read())
    except ValidationError as e:
        print(f"the {what} doesn't fit schema.json:", file=sys.stderr)
        for error in e.errors():
            where = ".".join(str(part) for part in error["loc"]) or what
            print(f"{where}: {error['msg']}", file=sys.stderr)
        return None


def facts(run_id: str, ref: str, stdin: IO[bytes]) -> int:
    """Check and record the facts on ``stdin``, read from ``ref``'s datasheet."""
    recorder = _prepared(run_id)
    if recorder is None or (read := _parsed(DatasheetFacts, stdin, "facts object")) is None:
        return 2
    try:
        kept = answer.check_facts(record.load(recorder.path), ref, read, recorder)
    except ValueError as e:
        print(f"can't check the facts: {e}", file=sys.stderr)
        return 2
    if recorder.failed:
        return _unwritten(recorder)
    for name in DatasheetFacts.model_fields:
        before, after = getattr(read, name), getattr(kept, name)
        print(f"{name}: {len(after)} of {len(before)} kept")
        for fact in after:
            if fact not in before:
                print(f"  kept without a wrong pin, range or value: {fact.model_dump_json()}")
    lines = record.load(recorder.path)
    print(f"pages no kept fact cites: {_page_ranges(answer.uncited(lines, ref)) or 'none'}")
    left = answer.unread(lines)
    print(f"left to read: {', '.join(left)}" if left else "every datasheet has facts; run context")
    return 0


def _page_ranges(pages: Sequence[int]) -> str:
    """Page numbers in order, runs joined: ``2-3, 5, 8``."""
    runs: list[list[int]] = []
    for page in pages:
        if runs and page == runs[-1][-1] + 1:
            runs[-1].append(page)
        else:
            runs.append([page])
    return ", ".join(f"{r[0]}-{r[-1]}" if len(r) > 1 else str(r[0]) for r in runs)


def context(run_id: str, stdin: IO[bytes]) -> int:
    """Write a prepared run's ``input.md`` again with the facts read so far."""
    recorder = _prepared(run_id)
    if recorder is None:
        return 2
    try:
        ctx = asyncio.run(
            service.rebuild_review(
                read_project(stdin), KicadCli(), record.load(recorder.path), recorder
            )
        )
    except tarfile.TarError as e:
        print(f"no project on stdin: {e}", file=sys.stderr)
        return 2
    except AppError as e:
        print(e.detail, file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"can't build the context of {run_id}: {e}", file=sys.stderr)
        return 2
    if recorder.failed:
        return _unwritten(recorder)
    path = Path(settings.DEBUG_AGENT_DIR) / run_id / "input.md"
    path.write_text(ctx.user, encoding="utf-8")
    print(path)
    reading = ctx.reading
    with_facts = {f.ref for f in reading.facts} | set(reading.pins)
    print(f"ICs with datasheet facts: {', '.join(sorted(with_facts)) or 'none'}")
    empty = {ref: "no fact was kept" for ref in reading.sources if ref not in with_facts}
    for ref, why in (reading.failed | empty).items():
        print(f"no datasheet facts for {ref}: {why}")
    return 0


def report(result: CheckedAnalysis) -> str:
    """Each claim with its label after the check, then the problems."""
    lines: list[str] = []
    claims = [c for h in result.hypotheses for c in h.claims]
    for h in result.hypotheses:
        lines.append(f"{h.id} [{h.severity or 'no severity'}] {h.title}")
        for i, c in enumerate(h.claims, start=1):
            lines += [f"{h.id} claim {i}: {replay.label(c)}", f"  {c.text}"]
    lines += [f"problem in {p.where}: {p.message}" for p in result.problems]
    downgraded = sum(c.downgraded for c in claims)
    lines.append(f"{len(claims)} claims, {downgraded} downgraded")
    return "\n".join(lines)


def check(run_id: str, stdin: IO[bytes]) -> int:
    """Check the answer on ``stdin`` against a prepared run, and print it."""
    recorder = _prepared(run_id)
    if recorder is None or (analysis := _parsed(Analysis[Claim], stdin, "answer")) is None:
        return 2
    try:
        result = answer.check(record.load(recorder.path), analysis, recorder)
    except ValueError as e:
        print(f"can't check {run_id}: {e}", file=sys.stderr)
        return 2
    if recorder.failed:
        return _unwritten(recorder)
    print(report(result))
    return 0


def main(argv: list[str], stdin: IO[bytes]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = ap.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="write a review's input; the project is a tar on stdin")
    reading = commands.add_parser("facts", help="check a datasheet's facts, read on stdin")
    rebuilding = commands.add_parser(
        "context", help="write the input again with the facts; the project is a tar on stdin"
    )
    checking = commands.add_parser("check", help="check an answer, read on stdin")
    for command in (reading, rebuilding, checking):
        command.add_argument("run", help="the run id prepare printed")
    reading.add_argument("ref", help="an IC the datasheet is for")
    args = ap.parse_args(argv)
    if args.command == "prepare":
        return prepare(stdin)
    if args.command == "facts":
        return facts(args.run, args.ref, stdin)
    if args.command == "context":
        return context(args.run, stdin)
    return check(args.run, stdin)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
