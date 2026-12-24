"""``evals/agent_input.py`` and ``evals/scorecard.py --agent``: an eval case's
input for a coding agent, and its answers scored. The datasheet lookup is
faked, and no test calls the model."""

import asyncio
import json
import re
import sys
from pathlib import Path

import pytest

from app.core.ai import cache
from app.features.debug.datasheets import pdf
from app.features.debug.schemas import DatasheetFacts, DatasheetStatus, LimitFact
from scripts import review
from tests.debug.fakes import _analysis, _tiny_pdf

# /evals in the backend container, <repo>/evals in a checkout. Its scripts
# import each other by bare name, as they do when one is run.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "evals"))

import agent_input  # noqa: E402
import app_prompts  # noqa: E402
import scorecard  # noqa: E402

# Two cases of one board, so their LDO's datasheet is read once for both.
CASES = ["rp-micro-ldo-en", "rp-micro-no-fault"]


@pytest.fixture(autouse=True)
def no_model(monkeypatch, tmp_path):
    """The LDO's datasheet found on disk, and every way to the model refused."""

    def refuse(*args: object, **kwargs: object):
        raise AssertionError("the model or its cache was called")

    path = tmp_path / "ldo.pdf"
    path.write_bytes(_tiny_pdf(["RT9013 absolute maximum VIN 6 V " * 5]))

    class Finder:
        def __init__(self, *args: object) -> None: ...

        async def find(self, parts):
            return [
                DatasheetStatus(ref=p.ref, value=p.value, status="found", url="u", path=str(path))
                if p.ref == "U3"
                else DatasheetStatus(ref=p.ref, value=p.value, status="not_found", reason="no")
                for p in parts
            ]

    monkeypatch.setattr(agent_input, "Datasheets", Finder)
    monkeypatch.setattr(app_prompts, "complete_text", refuse)
    monkeypatch.setattr(app_prompts, "complete_structured", refuse)
    monkeypatch.setattr(cache, "get", refuse)
    monkeypatch.setattr(cache, "put", refuse)


def _prepare(out_dir: Path) -> Path:
    """The folder of the one datasheet to read, after ``prepare``."""
    asyncio.run(agent_input.prepare(out_dir, CASES, "Claude Code 1.0", "m"))
    [sheet] = (out_dir / "prepared" / "datasheets").iterdir()
    return sheet


def _facts() -> DatasheetFacts:
    limit = LimitFact(
        parameter="VIN",
        kind="absolute_maximum",
        pins=[],
        all_pins=False,
        min=None,
        typ=None,
        max=6,
        unit="V",
        conditions="",
        page=1,
    )
    invented = limit.model_copy(update={"parameter": "INVENTED", "page": 9})
    return DatasheetFacts(
        pins=[], limits=[limit, invented], application=[], pin_rules=[], sequencing=[]
    )


def test_a_shared_datasheet_is_read_once(tmp_path):
    sheet = _prepare(tmp_path)
    assert (sheet / "instructions.md").read_text() == review.DATASHEET_INSTRUCTIONS
    assert json.loads((sheet / "schema.json").read_text()) == DatasheetFacts.model_json_schema()
    assert pdf.read(tmp_path / "ldo.pdf")[0].text in (sheet / "datasheet.md").read_text()


def test_the_input_is_the_apps_with_the_agents_checked_facts(tmp_path):
    sheet = _prepare(tmp_path)
    (sheet / "facts.json").write_text(_facts().model_dump_json())
    asyncio.run(agent_input.context(tmp_path))
    for name in CASES:
        folder = tmp_path / "prepared" / "cases" / name
        # Nothing but the input: no expected.md, judged.md or earlier answer.
        assert {p.name for p in folder.iterdir()} == {"instructions.md", "input.md", "schema.json"}
        assert (folder / "instructions.md").read_text() == review.INSTRUCTIONS
        text = (folder / "input.md").read_text()
        assert re.search(r"^ *ds1 p\.1 .*VIN", text, re.M) and "INVENTED" not in text


@pytest.mark.parametrize("facts", [None, "{"])
def test_a_case_is_reviewed_without_facts_the_agent_didnt_give(tmp_path, capsys, facts):
    sheet = _prepare(tmp_path)
    if facts is not None:
        (sheet / "facts.json").write_text(facts)
    asyncio.run(agent_input.context(tmp_path))
    assert "no facts for U3" in capsys.readouterr().out
    assert (tmp_path / "prepared" / "cases" / CASES[0] / "input.md").exists()


def _answer(title: str) -> str:
    """The fakes' answer, cut to one issue with this title."""
    analysis = _analysis()
    issue = analysis.hypotheses[0].model_copy(update={"title": title, "severity": "will_fail"})
    return analysis.model_copy(update={"hypotheses": [issue]}).model_dump_json()


def test_an_agents_answers_are_scored_and_a_bad_one_is_a_failed_run(tmp_path, monkeypatch):
    _prepare(tmp_path)
    for name, text in zip(CASES, [_answer("U3 EN tied to its own output, +3V3"), "{"], strict=True):
        (tmp_path / name).mkdir()
        (tmp_path / name / "run-1-answer.json").write_text(text)
        (tmp_path / name / "run-1-seconds.txt").write_text("61\n")
    scorecard.score_agent(tmp_path, 2)
    card = json.loads((tmp_path / "scorecard.json").read_text())
    assert (card["agent"], card["model"], card["n"]) == ("Claude Code 1.0", "m", 2)
    good, bad = card["cases"]
    assert good["runs"][0]["rank"] == 1 and good["runs"][0]["seconds"] == 61
    assert good["runs"][1]["error"] == "no answer"
    assert "doesn't fit the schema" in bad["runs"][0]["error"]
    # A saved sweep scores again without losing who wrote it.
    scorecard.rescore(tmp_path)
    assert json.loads((tmp_path / "scorecard.json").read_text()) == card
    assert "Claude Code 1.0" in (tmp_path / "scorecard.md").read_text()
