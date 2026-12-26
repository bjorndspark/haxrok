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
  claim's label and why a claim was downgraded. When the project has a review
  file, it also prints which issues are new, likely the same, fixed and
  accepted since the last review.
- ``simulate <run id>`` reads the project's files again as a tar on stdin,
  refuses them when they aren't the ones ``prepare`` read, and runs the
  simulations the web page runs, with the recorded facts. It looks up each
  IC's SPICE model online. It writes a report per simulation to
  ``simulations/``, ``<sim id>.md`` and the waveform ``<sim id>.svg``, in place
  of an earlier ``simulate``'s, prints each one's verdict and path as it
  finishes, and appends it to the run's record.

Exits 2 when the project can't be read or isn't the prepared one, the run
wasn't prepared here, ngspice isn't installed, the ref has no datasheet to read, the answer or the
facts don't fit the schema or the record can't be written, else 0, whatever
was dropped or downgraded.
"""

import argparse
import asyncio
import json
import sys
import tarfile
from collections import Counter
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
from app.features.debug.router import parse_analyses  # noqa: E402
from app.features.debug.schemas import (  # noqa: E402
    Analysis,
    CheckedAnalysis,
    Claim,
    DatasheetFacts,
    IssueMark,
    ReviewDiff,
    SimAnalysis,
    Simulation,
    WaiverHit,
)
from app.features.debug.spice.cache import CachedRunner  # noqa: E402
from app.features.debug.spice.models import SpiceModels, SpiceModelStore  # noqa: E402
from app.features.debug.spice.ngspice import Ngspice  # noqa: E402
from app.features.debug.spice.rc import one_line  # noqa: E402
from app.features.debug.spice.report import report as simulation_report  # noqa: E402
from app.features.debug.spice.waveform import waveform  # noqa: E402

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


# Why a review file that was sent isn't compared with. These words and those
# of ``_mark``, ``_accepted`` and ``_compared`` are the web page's
# (``session.diff`` and ``hypothesis`` in features/debug/messages.ts).
NOTES = {
    "unreadable": "the review file couldn't be read, so nothing is compared",
    "unknown_version": (
        "the review file is from another version of the app, so nothing is compared"
    ),
}


def _mark(mark: IssueMark) -> str:
    """How an issue compares with the last review's issues. Text from the
    review file, which anyone can edit, goes through ``one_line`` here and
    below: a line break in it would print as a line of ``check``'s own."""
    if mark.mark == "new":
        return "new"
    changed = f" · circuit changed: {', '.join(mark.changed_pins)}" if mark.changed_pins else ""
    return f"likely the same as “{one_line(mark.earlier or '')}”{changed}"


def _accepted(hit: WaiverHit) -> str:
    """Who accepted an issue and why, and whether its circuit changed since."""
    lapsed = f"accepted earlier, back because its circuit changed ({', '.join(hit.lapsed_pins)})"
    w = hit.waiver
    # The web page shows the date in the browser's zone, so this one names its own.
    said = f"“{one_line(w.reason)}” {one_line(w.by)}, {w.date:%Y-%m-%d %H:%M %Z}"
    return f"{lapsed if hit.lapsed_pins else 'accepted'}: {said}"


def _compared(diff: ReviewDiff) -> list[str]:
    """The fixed issues and the counts, or why nothing is compared; nothing
    without a review file. An accepted issue is out of the other counts."""
    if diff.baseline_date is None:
        return [NOTES[diff.note]] if diff.note else []
    quiet = {hit.id for hit in diff.waived if not hit.lapsed_pins}
    marks = [m.mark for m in diff.marks if m.id not in quiet]
    counts = [
        f"{marks.count('new')} new",
        f"{marks.count('unchanged')} likely the same",
        f"{len(diff.fixed)} fixed",
    ]
    if quiet:
        counts.append(f"{len(quiet)} accepted")
    return [
        *(f"fixed since the last review: {one_line(f.title)}" for f in diff.fixed),
        f"compared with the review of {diff.baseline_date:%Y-%m-%d %H:%M %Z}: "
        + " · ".join(counts),
    ]


def report(result: CheckedAnalysis, diff: ReviewDiff) -> str:
    """Each issue with how it compares with the last review and each claim's
    label after the check, then the problems and the comparison's counts."""
    lines: list[str] = []
    ids = [h.id for h in result.hypotheses]
    # The diff names an issue by its id only, so issues that share one get no
    # comparison: one's acceptance would show on the other.
    shared = {id for id in ids if ids.count(id) > 1}
    diff = diff.model_copy(
        update={
            "marks": [m for m in diff.marks if m.id not in shared],
            "waived": [hit for hit in diff.waived if hit.id not in shared],
        }
    )
    marks = {m.id: m for m in diff.marks}
    waived = {hit.id: hit for hit in diff.waived}
    claims = [c for h in result.hypotheses for c in h.claims]
    for h in result.hypotheses:
        lines.append(f"{h.id} [{h.severity or 'no severity'}] {h.title}")
        hit = waived.get(h.id)
        # As on the web page, an accepted issue shows no mark until it lapses.
        if h.id in marks and (hit is None or hit.lapsed_pins):
            lines.append(f"{h.id}: {_mark(marks[h.id])}")
        if hit is not None:
            lines.append(f"{h.id}: {_accepted(hit)}")
        for i, c in enumerate(h.claims, start=1):
            lines += [f"{h.id} claim {i}: {replay.label(c)}", f"  {c.text}"]
    lines += [f"problem in {p.where}: {p.message}" for p in result.problems]
    downgraded = sum(c.downgraded for c in claims)
    lines.append(f"{len(claims)} claims, {downgraded} downgraded")
    lines += _compared(diff)
    return "\n".join(lines)


def check(run_id: str, stdin: IO[bytes]) -> int:
    """Check the answer on ``stdin`` against a prepared run, and print it."""
    recorder = _prepared(run_id)
    if recorder is None or (analysis := _parsed(Analysis[Claim], stdin, "answer")) is None:
        return 2
    try:
        result, diff = answer.check(record.load(recorder.path), analysis, recorder)
    except ValueError as e:
        print(f"can't check {run_id}: {e}", file=sys.stderr)
        return 2
    if recorder.failed:
        return _unwritten(recorder)
    print(report(result, diff))
    return 0


def simulate(run_id: str, analyses: str, stdin: IO[bytes]) -> int:
    """Run a prepared run's simulations, and write a report for each."""
    recorder = _prepared(run_id)
    if recorder is None:
        return 2
    try:
        return asyncio.run(_simulate(recorder, parse_analyses(analyses), read_project(stdin)))
    except OSError as e:
        print(f"couldn't read or write a file: {e}", file=sys.stderr)
        print(f"{settings.SPICE_MODEL_DIR} must be writable by your user", file=sys.stderr)
        return 2
    except tarfile.TarError as e:
        print(f"no project on stdin: {e}", file=sys.stderr)
        return 2
    except AppError as e:
        print(e.detail, file=sys.stderr)
        return 2
    except ValueError as e:
        print(f"can't simulate {run_id}: {e}", file=sys.stderr)
        return 2


async def _simulate(
    recorder: record.FileRecorder,
    analyses: Sequence[SimAnalysis],
    files: list[tuple[str, bytes]],
) -> int:
    ngspice = Ngspice()
    if await ngspice.version() is None:
        print("ngspice isn't installed in the backend container", file=sys.stderr)
        return 2
    got = await service.simulate_review(
        files,
        KicadCli(),
        record.load(recorder.path),
        recorder,
        SpiceModels(HttpFetcher(), SpiceModelStore(Path(settings.SPICE_MODEL_DIR))),
        ngspice,
        CachedRunner(Ngspice(timeout_s=settings.NGSPICE_MODEL_TIMEOUT_S)),
        analyses,
    )
    folder = Path(settings.DEBUG_AGENT_DIR) / recorder.run_id / "simulations"
    folder.mkdir(exist_ok=True)
    for old in (*folder.glob("*.md"), *folder.glob("*.svg")):
        old.unlink()
    refs: set[str | None] = set()
    verdicts: Counter[str] = Counter()
    async for sim in got.runs:
        if recorder.failed:
            return _unwritten(recorder)
        refs.add(sim.ref)
        verdict = (sim.verdict or "no verdict").replace("_", " ")
        verdicts[verdict] += 1
        print(f"{sim.id} {verdict}: {one_line(sim.title)}")
        # Flushed, as the next simulation can take minutes.
        print(f"  {_write_report(folder, sim)}", flush=True)
    counts = ", ".join(f"{n} {verdict}" for verdict, n in sorted(verdicts.items()))
    total = verdicts.total()
    print(f"{total} simulation{'' if total == 1 else 's'}" + (f": {counts}" if counts else ""))
    for model in got.models if analyses else []:
        if model.ref not in refs:
            why = "its model isn't a regulator's" if model.loads else model.reason
            print(f"no vendor-model simulation of {model.ref}: {one_line(why)}")
    return 0


def _write_report(folder: Path, sim: Simulation) -> Path:
    """The path of ``sim``'s report, written with its waveform beside it."""
    if sim.t and sim.grounds is not None:
        svg = waveform(sim, sim.grounds.plotted)
        (folder / f"{sim.id}.svg").write_text(svg, encoding="utf-8")
    path = folder / f"{sim.id}.md"
    path.write_text(simulation_report(sim), encoding="utf-8")
    return path


def main(argv: list[str], stdin: IO[bytes]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = ap.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="write a review's input; the project is a tar on stdin")
    reading = commands.add_parser("facts", help="check a datasheet's facts, read on stdin")
    rebuilding = commands.add_parser(
        "context", help="write the input again with the facts; the project is a tar on stdin"
    )
    checking = commands.add_parser("check", help="check an answer, read on stdin")
    simulating = commands.add_parser(
        "simulate", help="run the simulations; the project is a tar on stdin"
    )
    simulating.add_argument(
        "--analyses",
        default="startup",
        help="vendor-model simulations, comma-separated: startup, load_step, dropout",
    )
    for command in (reading, rebuilding, checking, simulating):
        command.add_argument("run", help="the run id prepare printed")
    reading.add_argument("ref", help="an IC the datasheet is for")
    args = ap.parse_args(argv)
    if args.command == "prepare":
        return prepare(stdin)
    if args.command == "facts":
        return facts(args.run, args.ref, stdin)
    if args.command == "context":
        return context(args.run, stdin)
    if args.command == "simulate":
        return simulate(args.run, args.analyses, stdin)
    return check(args.run, stdin)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
