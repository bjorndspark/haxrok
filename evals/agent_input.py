"""Write the eval cases as input for a coding agent (plan 015 step 4).

A case has a compact netlist, not a KiCad project, so ``review.py prepare``
can't read it. This builds each case's input as ``app_prompts.build_input``
does, and writes it in the files ``review.py prepare`` writes, with the same
prompts. No model is called here: the coding agent reads the datasheets and
writes the review, in sessions ``scripts/agent/eval.sh`` starts.

- ``prepare`` finds each case's datasheets and starts a sweep's folder,
  evals/results/scorecard/<agent>_<model>/<time>/: ``agent.json`` (who runs
  it, which cases) and ``prepared/datasheets/<key>/``, one folder per
  datasheet with ``instructions.md``, ``schema.json`` and ``datasheet.md``.
  Cases that send the same datasheet message share one read, as they share
  one answer in the app's cache. Prints the sweep's folder.
- ``context <folder>`` takes the ``facts.json`` the agent wrote beside each
  datasheet, checks it as the app checks a model's (``FactReader``), and
  writes ``prepared/cases/<case>/``: ``instructions.md``, ``input.md`` and
  ``schema.json``. A datasheet without valid facts leaves its IC without
  facts, and its line says why.

``scorecard.py --agent <folder>`` scores the answers. Runs inside the backend
container, which mounts evals/ at /evals; see evals/README.md.
"""

import argparse
import asyncio
import hashlib
import json
import pathlib

from pydantic import BaseModel, ValidationError

# app_prompts puts the backend (/app) on sys.path, so `app.*` imports below.
from app_prompts import ROOT, build_input, ic_parts, parse_compact

from app.core.clock import get_clock  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.errors import AppError  # noqa: E402
from app.features.debug.datasheets.datasheet import (  # noqa: E402
    Datasheets,
    DatasheetStore,
    HttpFetcher,
)
from app.features.debug.datasheets.facts import DatasheetReading, FactReader  # noqa: E402
from app.features.debug.schemas import (  # noqa: E402
    Analysis,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
)
from scripts.review import DATASHEET_INSTRUCTIONS, INSTRUCTIONS  # noqa: E402


class NoCache:
    """No answer cache: the web page's holds facts another model read."""

    async def get(self, key: str) -> str | None:
        return None

    async def put(self, key: str, value: str) -> None:
        return None


def _write(
    folder: pathlib.Path, instructions: str, schema: type[BaseModel], name: str, text: str
) -> None:
    """One session's input: the prompt, the answer's schema and the message."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "instructions.md").write_text(instructions)
    (folder / "schema.json").write_text(json.dumps(schema.model_json_schema(), indent=2) + "\n")
    (folder / name).write_text(text)


def _sheet_folder(out_dir: pathlib.Path, user: str) -> pathlib.Path:
    """The folder of the datasheet whose message is ``user``."""
    key = hashlib.sha256(user.encode()).hexdigest()[:12]
    return out_dir / "prepared" / "datasheets" / key


async def prepare(out_dir: pathlib.Path, names: list[str], agent: str, model: str) -> None:
    """Start a sweep of ``names`` in ``out_dir``, with the datasheets to read."""

    async def send(system: str, user: str) -> DatasheetFacts:
        _write(
            _sheet_folder(out_dir, user),
            DATASHEET_INSTRUCTIONS,
            DatasheetFacts,
            "datasheet.md",
            user,
        )
        raise AppError("the coding agent hasn't read it yet")

    finder = Datasheets(HttpFetcher(), DatasheetStore(pathlib.Path(settings.DATASHEET_DIR)))
    gate = asyncio.Semaphore(3)  # as many cases at once as scorecard.py reads

    async def find(name: str) -> list[dict[str, object]]:
        case_dir = ROOT / "cases" / name
        design = parse_compact((case_dir / "netlist.txt").read_text())
        async with gate:
            sheets = await finder.find(ic_parts(case_dir, design))
            await FactReader(send, NoCache()).read(design, sheets)
        # model_dump leaves out the path, which the browser must not see.
        return [s.model_dump() | {"path": s.path} for s in sheets]

    found = dict(zip(names, await asyncio.gather(*map(find, names)), strict=True))
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "agent.json").write_text(
        json.dumps({"time": out_dir.name, "agent": agent, "model": model, "cases": found}, indent=1)
        + "\n"
    )


async def context(out_dir: pathlib.Path) -> None:
    """Write each case's input with the facts the agent read."""

    async def read(system: str, user: str) -> DatasheetFacts:
        path = _sheet_folder(out_dir, user) / "facts.json"
        try:
            return DatasheetFacts.model_validate_json(path.read_text())
        except FileNotFoundError:
            raise AppError("the coding agent gave no facts") from None
        except ValidationError as e:
            raise AppError(f"its facts don't fit the schema: {e.error_count()} errors") from None

    for name, found in json.loads((out_dir / "agent.json").read_text())["cases"].items():
        case_dir = ROOT / "cases" / name
        design = parse_compact((case_dir / "netlist.txt").read_text())
        sheets = [DatasheetStatus.model_validate(s) for s in found]
        reading: DatasheetReading = await FactReader(read, NoCache()).read(design, sheets)
        _write(
            out_dir / "prepared" / "cases" / name,
            INSTRUCTIONS,
            Analysis[Claim],
            "input.md",
            build_input(case_dir, reading, "review").user,
        )
        print(f"{name}: datasheet facts for {', '.join(reading.sources) or 'no IC'}")
        for ref, why in reading.failed.items():
            print(f"  no facts for {ref}: {why}")


def main() -> None:
    ap = argparse.ArgumentParser()
    commands = ap.add_subparsers(dest="command", required=True)
    preparing = commands.add_parser("prepare", help="start a sweep's folder")
    preparing.add_argument("--agent", required=True, help="the coding agent and its version")
    preparing.add_argument("--slug", required=True, help="the coding agent in the folder's name")
    preparing.add_argument("--model", required=True)
    preparing.add_argument("--cases", default="", help="comma-separated case names; default all")
    building = commands.add_parser("context", help="write each case's input with the facts")
    building.add_argument("folder", type=pathlib.Path, help="from the repo root")
    args = ap.parse_args()
    if args.command == "context":
        asyncio.run(context(ROOT.parent / args.folder))
        return
    known = sorted(p.name for p in (ROOT / "cases").iterdir() if (p / "expected.md").exists())
    names = [c.strip() for c in args.cases.split(",") if c.strip()] or known
    if bad := [c for c in names if c not in known]:
        ap.error(f"--cases: unknown {', '.join(bad)}")
    stamp = get_clock().now().strftime("%Y%m%dT%H%M%SZ")
    sweep = f"{args.slug}_{args.model}".replace("/", "_")
    out_dir = ROOT / "results" / "scorecard" / sweep / stamp
    asyncio.run(prepare(out_dir, names, args.agent, args.model))
    print(out_dir.relative_to(ROOT.parent))


if __name__ == "__main__":
    main()
