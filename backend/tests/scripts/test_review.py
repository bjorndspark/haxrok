"""``scripts/review.py``, the container's side of ``scripts/agent/review.sh``:
``prepare`` writes a review's input for a coding agent and ``check`` checks its
answer. kicad-cli is faked, and a call to the model fails the test."""

import asyncio
import io
import json
import re
import tarfile
from pathlib import Path

import pytest

from app.core.ai import cache, client
from app.core.config import settings
from app.features.debug import service
from app.features.debug.analysis import prompt, record, replay
from app.features.debug.schemas import Analysis, Claim
from scripts import review
from tests.debug.fakes import (
    FakeDatasheets,
    FakeKicad,
    FakeSpiceModels,
    _analysis,
    _diagnose,
    _files,
    _structure,
)


@pytest.fixture(autouse=True)
def model_calls(monkeypatch):
    """Every way into ``app/core/ai/``, the answer cache included, noted in a
    list that must be empty when the test ends."""
    calls: list[str] = []

    def refuse(name: str):
        def call(*args: object, **kwargs: object):
            calls.append(name)
            raise AssertionError(f"{name} was called")

        return call

    client.get_ai_client.cache_clear()
    monkeypatch.setattr(client, "AsyncOpenAI", refuse("AsyncOpenAI"))
    monkeypatch.setattr(cache, "key", refuse("cache.key"))
    monkeypatch.setattr(cache, "get", refuse("cache.get"))
    yield calls
    assert calls == []


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DEBUG_RUN_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(settings, "DEBUG_AGENT_DIR", str(tmp_path / "agent"))
    monkeypatch.setattr(review, "KicadCli", FakeKicad)


def _tar(files: list[tuple[str, bytes]]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as tar:
        for name, data in files:
            info = tarfile.TarInfo(f"./{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return out.getvalue()


def _run(*args: str, stdin: bytes) -> int:
    return review.main(list(args), io.BytesIO(stdin))


def _prepare(files: list[tuple[str, bytes]], capsys) -> str:
    """The run id ``prepare`` prints for ``files``."""
    assert _run("prepare", stdin=_tar(files)) == 0
    found = re.search(record.RUN_ID, capsys.readouterr().out)
    assert found is not None
    return found.group()


def _lines(run_id: str) -> list[dict]:
    return record.load(Path(settings.DEBUG_RUN_DIR) / f"{run_id}.jsonl")


def _answer() -> bytes:
    return _analysis().model_dump_json().encode()


def _web_review(folder: Path, files: list[tuple[str, bytes]]) -> list[dict]:
    """The record of a review of ``files`` from the web page."""
    rec = record.FileRecorder(folder, record.new_run_id())

    async def run() -> None:
        prepared = await service.prepare(
            files, "", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels(), "review"
        )
        async for _ in service.stream(prepared, service.Model(_diagnose, _structure), recorder=rec):
            pass

    asyncio.run(run())
    return record.load(rec.path)


def test_prepare_writes_the_prompts_the_input_and_the_schema(capsys):
    run_id = _prepare(_files(), capsys)
    folder = Path(settings.DEBUG_AGENT_DIR) / run_id
    instructions = (folder / "instructions.md").read_text()
    assert prompt.REVIEW_DIAGNOSE in instructions and prompt.REVIEW_STRUCTURE in instructions
    assert (folder / "input.md").read_text() == record.last(_lines(run_id), "context")["user"]
    schema = json.loads((folder / "schema.json").read_text())
    assert schema == Analysis[Claim].model_json_schema()


def test_prepare_records_the_context_a_web_review_records(capsys, tmp_path):
    ours = _lines(_prepare(_files(), capsys))
    web = _web_review(tmp_path / "web", _files())
    assert record.last(ours, "context") == record.last(web, "context")


def test_check_prints_each_label_and_why_a_claim_was_downgraded(capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("check", run_id, stdin=_answer()) == 0
    out = capsys.readouterr().out
    assert "h1 claim 1: schematic\n  U2.9 (L2) is on +3V3." in out
    assert "h1 claim 3: none (downgraded from measurement: " in out
    assert "3 claims, 1 downgraded" in out


def test_a_checked_run_replays_and_the_last_answer_counts(capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("check", run_id, stdin=_answer()) == 0
    empty = Analysis[Claim](hypotheses=[], open_questions=[], glossary=[])
    assert _run("check", run_id, stdin=empty.model_dump_json().encode()) == 0
    lines = _lines(run_id)
    assert [line["kind"] for line in lines].count("model") == 2
    replayed = replay.replay(lines)
    assert replayed.unchanged and replayed.result.hypotheses == []


def test_check_records_the_keys_diff_and_result_a_web_review_records(capsys, tmp_path):
    first = _prepare(_files(), capsys)
    assert _run("check", first, stdin=_answer()) == 0
    diff = record.last(_lines(first), "event", lambda d: d["event"] == "review_diff")["data"]
    assert diff["marks"] == [] and diff["next"]["run_id"] == first

    # The saved review file is the next review's baseline, as on the web page.
    files = [*_files(), ("board/board.review.json", json.dumps(diff["next"]).encode())]
    second = _prepare(files, capsys)
    assert _run("check", second, stdin=_answer()) == 0
    ours, web = _lines(second), _web_review(tmp_path / "web", files)

    def sent(lines: list[dict], event: str) -> dict:
        return record.last(lines, "event", lambda d: d["event"] == event)["data"]

    assert [m["mark"] for m in sent(ours, "review_diff")["marks"]] == ["unchanged"]
    assert sent(ours, "review_diff")["marks"] == sent(web, "review_diff")["marks"]
    assert sent(ours, "result") == sent(web, "result")
    assert record.last(ours, "keys") == record.last(web, "keys")


def test_an_answer_that_doesnt_fit_the_schema_names_the_fields_and_records_nothing(capsys):
    run_id = _prepare(_files(), capsys)
    before = _lines(run_id)
    answer = json.loads(_answer())
    del answer["hypotheses"][0]["title"]
    answer["extra"] = 1
    assert _run("check", run_id, stdin=json.dumps(answer).encode()) == 2
    err = capsys.readouterr().err
    assert "hypotheses.0.title: " in err and "extra: " in err
    assert _run("check", run_id, stdin=b"{oops") == 2
    assert "Invalid JSON" in capsys.readouterr().err
    assert _lines(run_id) == before


def test_check_refuses_a_run_prepare_didnt_start():
    assert _run("check", "../../etc/passwd", stdin=_answer()) == 2
    assert _run("check", "20261224-000000-abcdef", stdin=_answer()) == 2
    # A web page's run stays as the web page recorded it.
    web = _web_review(Path(settings.DEBUG_RUN_DIR), _files())
    run_id = record.last(web, "event", lambda d: d["event"] == "design_summary")["data"]["run_id"]
    assert _run("check", run_id, stdin=_answer()) == 2
    assert _lines(run_id) == web


@pytest.mark.parametrize(
    ("stdin", "message"),
    [
        (b"", "no project"),
        (_tar([("board/board.kicad_pro", b"{}")]), "board.kicad_sch"),
    ],
)
def test_prepare_says_why_a_project_cant_be_read(stdin, message, capsys):
    assert _run("prepare", stdin=stdin) == 2
    assert message in capsys.readouterr().err
    assert not Path(settings.DEBUG_AGENT_DIR).exists()


def test_prepare_holds_the_web_pages_upload_limits(monkeypatch, capsys):
    monkeypatch.setattr(settings, "DEBUG_MAX_FILES", 2)
    assert _run("prepare", stdin=_tar(_files())) == 2
    assert "Too many files" in capsys.readouterr().err
    monkeypatch.setattr(settings, "DEBUG_MAX_FILES", 200)
    monkeypatch.setattr(settings, "DEBUG_MAX_UPLOAD_BYTES", 10)
    assert _run("prepare", stdin=_tar(_files())) == 2
    assert "add up to more than" in capsys.readouterr().err


def test_a_record_that_cant_be_written_fails_both_commands(monkeypatch, capsys):
    run_id = _prepare(_files(), capsys)

    def broken():
        raise OSError("disk full")

    monkeypatch.setattr(record, "get_clock", broken)
    assert _run("check", run_id, stdin=_answer()) == 2
    got = capsys.readouterr()
    assert "couldn't write" in got.err and got.out == ""
    monkeypatch.setattr(record, "new_run_id", lambda: "20261224-000000-abcdef")
    assert _run("prepare", stdin=_tar(_files())) == 2
    assert "couldn't write" in capsys.readouterr().err
    assert not (Path(settings.DEBUG_AGENT_DIR) / "20261224-000000-abcdef").exists()
