"""Run eval cases through the app's own debug prompts, not gonogo.py's.

The app analyzes in two calls (see DECISIONS.md, "Debug analysis is two
model calls"): prompt.DIAGNOSE writes a free-text diagnosis, then
prompt.STRUCTURE turns it into the checked schema. gonogo.py tests neither,
so a green go/no-go says nothing about the app. This sends each case's
symptoms, netlist, ERC and (when it has a ``layout.txt``) KiCad DRC findings
and layout facts through both calls with the app's own gateway
client and AI_CHAT_MODEL, with what the app adds once the datasheets are
read: each IC's datasheet found from its value and the case's
``parts.txt`` (the datasheet URLs a compact netlist drops) and read
through the gateway, then the review's input built by the app's own
``context.build`` (pin table, wiring findings, datasheet facts,
deviations, limit checks, budgeted power tree).

Runs inside the backend container, which mounts evals/ at /evals:
  make eval-app case=rust-board-fb-swapped

Writes evals/results/<case>/<model>/app-diagnosis.md and app-analysis.json.
``--mode review`` sends the case with no symptoms through the review prompts
(pre-fab review) and writes app-review-diagnosis.md / app-review-analysis.json.
Prints where the Auto-check keywords (gonogo.py's rule) first match in the
structured hypotheses, and each rework step linked to the board with the
evidence check's verdict (ok or REJECTED); read the answer to judge it.
The gateway can't take much concurrency, so run at most ~3 at once.

``--sim startup[,load_step,dropout]`` also runs the vendor-model
simulations as the app streams them (plan 006 steps 1–2), alongside the
prompts: each IC's SPICE model found from the same parts and datasheets,
then ``spice.regulators`` runs them with the same reading. Writes
app-simulations.json and prints each verdict. Switching models take
minutes per run.
"""

import argparse
import asyncio
import dataclasses
import pathlib
import sys
import time

from gonogo import auto_check  # same directory: /evals
from judged import hypothesis_text, matches

# The backend lives at /app in the container; put it on sys.path so
# `import app.*` works from here.
sys.path.insert(0, "/app")

from app.core.ai.chat import complete_text  # noqa: E402
from app.core.ai.structured import complete_structured  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.features.debug.analysis import context, evidence, prompt  # noqa: E402
from app.features.debug.circuit import pins, reference  # noqa: E402
from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup  # noqa: E402
from app.features.debug.datasheets.datasheet import Datasheets, DatasheetStore, HttpFetcher  # noqa: E402
from app.features.debug.datasheets.facts import DatasheetReading, FactReader, RedisFactsCache  # noqa: E402
from app.features.debug.kicad.board import parse as parse_board  # noqa: E402
from app.features.debug.kicad.design import Design, Node, Part  # noqa: E402
from app.features.debug.schemas import (  # noqa: E402
    Analysis,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    SimAnalysis,
    Simulation,
)
from app.features.debug.spice import convert  # noqa: E402
from app.features.debug.spice.cache import CachedRunner  # noqa: E402
from app.features.debug.spice.models import SpiceModels, SpiceModelStore  # noqa: E402
from app.features.debug.spice.ngspice import Ngspice  # noqa: E402
from app.features.debug.spice.regulators.run import simulate as simulate_regulators  # noqa: E402

ROOT = pathlib.Path(__file__).resolve().parent


def parse_compact(text: str) -> Design:
    """Read compact_netlist.py's output back into the app's Design, so the
    pin table and wiring check run on eval cases as they do on uploads.
    A footprint is read when the case has one ("[Resistor_SMD:R_0402…]",
    the app's ``compact`` form); older cases have none."""
    parts: dict[str, Part] = {}
    nets: dict[str, list[Node]] = {}
    section = None
    for line in text.splitlines():
        if line.startswith("# "):
            section = line[2:].strip()
        elif not line.strip():
            continue
        elif section == "Components":
            # "REF  VALUE  (lib:part)  [footprint]"; a value may hold single spaces.
            ref, value, lib, fp = (line.split("  ") + ["", "", ""])[:4]
            parts[ref] = Part(ref, value, lib.strip("()"), fp.strip("[]"))
        elif section == "Nets":
            name, _, pins_text = line.partition(": ")
            nodes = []
            for token in pins_text.split():
                pin_ref, _, function = token.partition("(")
                ref, _, pin = pin_ref.partition(".")
                nodes.append(Node(ref, pin, function.removesuffix(")")))
            nets[name.removesuffix(":")] = nodes
    return Design(parts, nets)


def build_input(
    case_dir: pathlib.Path, reading: DatasheetReading, mode: str = "debug"
) -> context.ReviewContext:
    """The review's input for the case, built by ``context.build`` as the
    app builds it from the datasheets' ``reading``. Review mode drops the
    symptoms; the ERC goes in as the case's text report, and the board as
    its ``layout.txt`` (the DRC and layout facts text the prompt gets).
    A case that keeps its ``board.kicad_pcb`` also has the parsed board, so
    the evidence check can hold a board-linked rework to its copper."""
    erc = case_dir / "erc.txt"
    layout = case_dir / "layout.txt"
    pcb = case_dir / "board.kicad_pcb"
    design = parse_compact((case_dir / "netlist.txt").read_text())
    return context.build(
        mode="review" if mode == "review" else "debug",
        design=design,
        reading=reading,
        symptoms=[]
        if mode == "review"
        else prompt.number_symptoms((case_dir / "symptom.md").read_text()),
        measurements=[],
        references=reference.lookup(design),
        calculations=calc_lookup(design),
        erc_report=erc.read_text() if erc.exists() else "(none)",
        board=parse_board(pcb.read_text()) if pcb.exists() else None,
        board_report=layout.read_text() if layout.exists() else None,
    )


def match_rank(analysis: Analysis[Claim], groups: list[list[str]]) -> int | None:
    """Rank of the first hypothesis whose title, summary and claims match
    every keyword group (gonogo.py's Auto-check rule), or None if none do."""
    for h in analysis.hypotheses:
        if matches(hypothesis_text(h.model_dump()), groups):
            return h.rank
    return None


def keyword_rank(analysis: Analysis[Claim], groups: list[list[str]] | None) -> str:
    """``match_rank`` for printing: READ for cases without a check, MISS? if
    no hypothesis matches."""
    if groups is None:
        return "READ "
    rank = match_rank(analysis, groups)
    return "MISS?" if rank is None else f"#{rank}   "


def datasheet_urls(case_dir: pathlib.Path) -> dict[str, str]:
    """The case's ``parts.txt``: "REF URL" lines giving the datasheet URL
    the schematic's Datasheet field holds, which the compact netlist drops.
    The datasheet and model finders start from it, as they do on upload.
    No file, no URLs."""
    path = case_dir / "parts.txt"
    if not path.exists():
        return {}
    urls = {}
    for line in path.read_text().splitlines():
        ref, _, url = line.strip().partition(" ")
        if ref and not ref.startswith("#") and url.strip():
            urls[ref] = url.strip()
    return urls


async def _extract(system: str, user: str) -> DatasheetFacts:
    return await complete_structured(
        DatasheetFacts,
        [{"role": "system", "content": system}, {"role": "user", "content": user}],
        name="eval_datasheet_facts",
        timeout_s=settings.DEBUG_AI_TIMEOUT_S,
    )


def ic_parts(case_dir: pathlib.Path, design: Design) -> list[Part]:
    """The board's ICs as the datasheet and model finders get them on an
    upload. A compact netlist keeps no part-number fields; an IC's value is
    its part number when it has a digit ("TPS63802DLAR", not "~"), and the
    case's parts.txt gives the schematic's datasheet URL."""
    urls = datasheet_urls(case_dir)
    ics = [design.parts[ic.ref] for ic in pins.lookup(design).ics]
    return [
        dataclasses.replace(
            p,
            mpn=p.value if any(c.isdigit() for c in p.value) else "",
            datasheet=urls.get(p.ref, ""),
        )
        for p in ics
    ]


async def read_datasheets(
    design: Design, parts: list[Part], fetcher: HttpFetcher
) -> tuple[list[DatasheetStatus], DatasheetReading]:
    """Each IC's datasheet found and its facts read through the gateway with
    the app's finder and reader, as for an upload; read once per part, then
    cached in Redis."""
    sheets = await Datasheets(
        fetcher, DatasheetStore(pathlib.Path(settings.DATASHEET_DIR))
    ).find(parts)
    if not any(s.status == "found" for s in sheets):
        return sheets, DatasheetReading()
    return sheets, await FactReader(_extract, RedisFactsCache()).read(design, sheets)


async def simulate(
    design: Design,
    parts: list[Part],
    sheets: list[DatasheetStatus],
    reading: DatasheetReading,
    fetcher: HttpFetcher,
    analyses: list[SimAnalysis],
) -> list[Simulation]:
    """The case's vendor-model simulations, found, load-checked and run as
    service.prepare and service.stream do for an upload."""
    finder = SpiceModels(
        fetcher, SpiceModelStore(pathlib.Path(settings.SPICE_MODEL_DIR))
    )
    models = await convert.check(
        await finder.find(parts, sheets, {}, ""), {}, Ngspice()
    )
    calcs = calc_lookup(design)
    runner = CachedRunner(Ngspice(timeout_s=settings.NGSPICE_MODEL_TIMEOUT_S))
    return [
        sim
        async for sim in simulate_regulators(
            models,
            {},
            design,
            reading,
            analyses,
            runner,
            context.budgeted_tree(design, calcs, reading),
            # each wiring finding with a fix runs its chains again with it applied
            context.fixes(design, calcs, reading),
        )
    ]


@dataclasses.dataclass
class Answer:
    """One pass of a case through the app's two prompts."""

    ctx: context.ReviewContext
    diagnosis: str
    analysis: Analysis[Claim]
    diagnose_s: float
    total_s: float


async def answer(
    case_dir: pathlib.Path,
    reading: DatasheetReading,
    mode: str,
    timeout_s: float,
    diagnosis_path: pathlib.Path,
) -> Answer:
    """The case's input built from ``reading``, then the diagnose and
    structure calls as the app makes them (review prompts for ``review``).
    The diagnosis is written to ``diagnosis_path`` as soon as it arrives, so
    it's there to read when the structure call fails."""
    ctx = build_input(case_dir, reading, mode)
    review = mode == "review"
    diagnose_prompt = prompt.REVIEW_DIAGNOSE if review else prompt.DIAGNOSE
    structure_prompt, _ = prompt.structure_prompt(review=review, board=ctx.evidence.board_sent)
    start = time.monotonic()
    diagnosis = await complete_text(
        [
            {"role": "system", "content": diagnose_prompt},
            {"role": "user", "content": ctx.user},
        ],
        name="eval_diagnosis",
        timeout_s=timeout_s,
    )
    diagnosed = time.monotonic() - start
    diagnosis_path.write_text(diagnosis)
    analysis = await complete_structured(
        Analysis[Claim],
        [
            {"role": "system", "content": structure_prompt},
            {
                "role": "user",
                "content": prompt.build_structure_message(
                    diagnosis=diagnosis, user=ctx.user
                ),
            },
        ],
        name="eval_analysis",
        timeout_s=timeout_s,
    )
    return Answer(ctx, diagnosis, analysis, diagnosed, time.monotonic() - start)


async def run(
    case: str,
    timeout_s: float,
    mode: str = "debug",
    sim: list[SimAnalysis] | None = None,
) -> None:
    case_dir = ROOT / "cases" / case
    out_dir = ROOT / "results" / case / settings.AI_CHAT_MODEL.replace("/", "_")
    out_dir.mkdir(parents=True, exist_ok=True)
    design = parse_compact((case_dir / "netlist.txt").read_text())
    parts = ic_parts(case_dir, design)
    fetcher = HttpFetcher()
    sheets, reading = await read_datasheets(design, parts, fetcher)
    sims = (
        asyncio.create_task(simulate(design, parts, sheets, reading, fetcher, sim))
        if sim
        else None
    )
    stem = "app-review" if mode == "review" else "app"
    result = await answer(case_dir, reading, mode, timeout_s, out_dir / f"{stem}-diagnosis.md")
    ctx, analysis = result.ctx, result.analysis
    (out_dir / f"{stem}-analysis.json").write_text(analysis.model_dump_json(indent=1))

    mark = keyword_rank(analysis, auto_check(case_dir))
    titles = (
        " | ".join(
            f"#{h.rank}{f' [{h.severity}]' if h.severity else ''} {h.title}"
            for h in analysis.hypotheses
        )
        or "(no issues)"
    )
    findings = ",".join(f.pin for f in ctx.table.findings) or "-"
    read = ",".join(reading.sources) or "-"
    print(
        f"{case:22} {mark}  datasheets {read}  findings {findings}  "
        f"diagnose {result.diagnose_s:4.0f}s  total {result.total_s:4.0f}s  {titles}"
    )
    checked = evidence.check(analysis, ctx.evidence)
    rejected = {(p.where, p.rework) for p in checked.problems if p.rework is not None}
    for h in analysis.hypotheses:
        for i, step in enumerate(h.fix.rework):
            if step.board is not None:
                b = step.board
                verdict = "REJECTED" if (h.id, i) in rejected else "ok"
                print(f"  {h.id} rework {b.action} {b.net} {b.from_pad}-{b.to_pad}: {verdict}")
    if sims is not None:
        done = await sims
        (out_dir / f"{stem}-simulations.json").write_text(
            "[" + ",\n".join(s.model_dump_json() for s in done) + "]\n"
        )
        for s in done:
            print(f"  {s.id} {s.ref} {s.analysis} {s.verdict}: {s.text}")
        if not done:
            print("  no vendor-model simulation (no IC with a loading model)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="rust-board-fb-swapped")
    ap.add_argument("--timeout", type=float, default=settings.DEBUG_AI_TIMEOUT_S)
    ap.add_argument("--mode", choices=["debug", "review"], default="debug")
    ap.add_argument(
        "--sim",
        default="",
        help="vendor-model simulations to run too, comma-separated: startup,load_step,dropout",
    )
    args = ap.parse_args()
    names = [a.strip() for a in args.sim.split(",") if a.strip()]
    allowed: tuple[SimAnalysis, ...] = ("startup", "load_step", "dropout")
    if bad := [a for a in names if a not in allowed]:
        ap.error(f"--sim: unknown {', '.join(bad)}; pick from {', '.join(allowed)}")
    picked = [a for a in allowed if a in names]
    asyncio.run(run(args.case, args.timeout, args.mode, picked))


if __name__ == "__main__":
    main()
