"""Prepare a review for a coding agent, and check the agent's answer.

Run via `scripts/agent/review.sh` (which runs it inside the backend
container). The coding agent takes the place of the review's two model calls;
no command here calls a model.

- ``prepare`` reads the project's files as a tar on stdin, starts a run record
  and writes ``<DEBUG_AGENT_DIR>/<run id>/``: ``instructions.md`` (the review's
  prompts), ``input.md`` (the user message the model would get) and
  ``schema.json`` (the answer's JSON schema).
- ``check <run id>`` reads the answer on stdin, checks it against the recorded
  context, appends it and the result to the run's record, and prints each
  claim's label and why a claim was downgraded.

Exits 2 when the project can't be read, the run wasn't prepared here, the
answer doesn't fit the schema or the record can't be written, else 0, whatever was downgraded.
"""

import argparse
import asyncio
import json
import sys
import tarfile
from pathlib import Path
from typing import IO

from pydantic import ValidationError

# The script lives in backend/scripts/ — put the backend dir on sys.path so
# `import app.*` works regardless of the invocation cwd.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import settings  # noqa: E402
from app.core.errors import AppError  # noqa: E402
from app.features.debug import service  # noqa: E402
from app.features.debug.analysis import answer, prompt, record, replay  # noqa: E402
from app.features.debug.kicad.cli import KicadCli  # noqa: E402
from app.features.debug.kicad.project import check_upload_size  # noqa: E402
from app.features.debug.schemas import Analysis, CheckedAnalysis, Claim  # noqa: E402

INSTRUCTIONS = f"""\
# 1. Review the schematic

The input is `input.md`.

{prompt.REVIEW_DIAGNOSE}
# 2. Write the review up

The input is the review from part 1, then `input.md`. The answer is one JSON \
object that fits `schema.json`.

{prompt.REVIEW_STRUCTURE}"""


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
    try:
        ctx = asyncio.run(service.prepare_review(read_project(stdin), KicadCli(), recorder))
    except tarfile.TarError as e:
        print(f"no project on stdin: {e}", file=sys.stderr)
        return 2
    except AppError as e:
        print(e.detail, file=sys.stderr)
        return 2
    # Recording fails open for the web page, but `check` needs the record.
    if recorder.failed:
        print(f"couldn't write the run's record, {recorder.path}", file=sys.stderr)
        return 2
    folder = Path(settings.DEBUG_AGENT_DIR) / recorder.run_id
    folder.mkdir(parents=True)
    (folder / "instructions.md").write_text(INSTRUCTIONS, encoding="utf-8")
    (folder / "input.md").write_text(ctx.user, encoding="utf-8")
    schema = json.dumps(Analysis[Claim].model_json_schema(), indent=2, ensure_ascii=False)
    (folder / "schema.json").write_text(schema + "\n", encoding="utf-8")
    print(f"run {recorder.run_id}")
    for name in ("instructions.md", "input.md", "schema.json"):
        print(folder / name)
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
    if not record.RUN_ID.fullmatch(run_id):
        print(f"not a run id: {run_id!r}", file=sys.stderr)
        return 2
    recorder = record.FileRecorder(Path(settings.DEBUG_RUN_DIR), run_id)
    if not (Path(settings.DEBUG_AGENT_DIR) / run_id).is_dir() or not recorder.path.is_file():
        print(f"no prepared review {run_id}; run prepare first", file=sys.stderr)
        return 2
    try:
        analysis = Analysis[Claim].model_validate_json(stdin.read())
    except ValidationError as e:
        print("the answer doesn't fit schema.json:", file=sys.stderr)
        for error in e.errors():
            where = ".".join(str(part) for part in error["loc"]) or "answer"
            print(f"{where}: {error['msg']}", file=sys.stderr)
        return 2
    try:
        result = answer.check(record.load(recorder.path), analysis, recorder)
    except ValueError as e:
        print(f"can't check {run_id}: {e}", file=sys.stderr)
        return 2
    if recorder.failed:
        print(f"couldn't write the result to the run's record, {recorder.path}", file=sys.stderr)
        return 2
    print(report(result))
    return 0


def main(argv: list[str], stdin: IO[bytes]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = ap.add_subparsers(dest="command", required=True)
    commands.add_parser("prepare", help="write a review's input; the project is a tar on stdin")
    checking = commands.add_parser("check", help="check an answer, read on stdin")
    checking.add_argument("run", help="the run id prepare printed")
    args = ap.parse_args(argv)
    return prepare(stdin) if args.command == "prepare" else check(args.run, stdin)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin.buffer))
