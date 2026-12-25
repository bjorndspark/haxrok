"""``scripts/review.py``, the container's side of ``scripts/agent/review.sh``:
``prepare`` writes a review's input for a coding agent, ``facts`` checks what
it read from a datasheet, ``context`` writes the input again with those facts
and ``check`` checks its answer. kicad-cli and the datasheet lookup are faked,
and a call to the model fails the test."""

import asyncio
import io
import json
import re
import tarfile
from collections.abc import Sequence
from pathlib import Path

import pytest

from app.core.ai import cache, client
from app.core.config import settings
from app.features.debug import service
from app.features.debug.analysis import prompt, record, replay
from app.features.debug.datasheets.facts import FactReader
from app.features.debug.datasheets.prompt import DATASHEET_FACTS
from app.features.debug.kicad.design import Part
from app.features.debug.schemas import (
    Analysis,
    AppPart,
    Cite,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    Hypothesis,
    LimitFact,
    PinFact,
)
from scripts import review
from tests.debug import fakes
from tests.debug.fakes import (
    FakeDatasheets,
    FakeKicad,
    FakeSpiceModels,
    _analysis,
    _diagnose,
    _files,
    _structure,
    _tiny_pdf,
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
    monkeypatch.setattr(cache, "put", refuse("cache.put"))
    yield calls
    assert calls == []


@pytest.fixture(autouse=True)
def folders(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DEBUG_RUN_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(settings, "DEBUG_AGENT_DIR", str(tmp_path / "agent"))
    monkeypatch.setattr(review, "KicadCli", FakeKicad)
    monkeypatch.setattr(review, "Datasheets", FakeDatasheets)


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


def _issue(id: str, pin: str, net: str, title: str) -> Hypothesis[Claim]:
    """An issue whose one claim cites that ``pin`` is on ``net``."""
    claim = Claim(
        text=f"{pin} is on {net}.",
        evidence="schematic",
        cites=[Cite(kind="pin_on_net", pin=pin, net=net, id=None)],
    )
    issue = _analysis().hypotheses[0]
    return issue.model_copy(update={"id": id, "title": title, "claims": [claim]})


def _with_review_file(review_file: bytes) -> list[tuple[str, bytes]]:
    return [*_files(), ("board/board.review.json", review_file)]


def test_check_prints_what_is_new_unchanged_fixed_and_accepted(capsys):
    def answer(*issues: Hypothesis[Claim]) -> bytes:
        found = Analysis[Claim](hypotheses=list(issues), open_questions=[], glossary=[])
        return found.model_dump_json().encode()

    same = _issue("h1", "U2.9", "+3V3", "L2 is on the output rail")
    accepted = _issue("h2", "U2.7", "+3V3", "VOUT has no test point")
    first = _prepare(_files(), capsys)
    assert _run("check", first, stdin=answer(same, accepted)) == 0
    assert "last review" not in capsys.readouterr().out
    diff = record.last(_lines(first), "event", lambda d: d["event"] == "review_diff")["data"]

    saved = diff["next"]
    pins = next(f["pins"] for f in saved["findings"] if f["key"] == "issue:U2.7")
    saved["date"] = "2026-12-01T09:30:00Z"
    saved["findings"].append(
        {"key": "issue:J9.1", "source": "issue", "pins": {"J9.1": "x"}, "title": "J9 gone"}
    )
    waiver = {
        "key": "issue:U2.7",
        "source": "issue",
        "pins": pins,
        "title": "VOUT has no test point",
        "reason": "probed at C3",
        "by": "tm",
        "date": "2026-12-02T00:00:00Z",
    }
    saved["waivers"] = [waiver]
    new = _issue("h3", "U2.11", "/Power/SW1", "The new one")
    second = _prepare(_with_review_file(json.dumps(saved).encode()), capsys)
    assert _run("check", second, stdin=answer(same, accepted, new)) == 0
    out = capsys.readouterr().out
    assert "h1: likely the same as “L2 is on the output rail”\n" in out
    assert "h2: accepted: “probed at C3” tm, 2026-12-02 00:00 UTC\n" in out
    assert "h3: new\n" in out
    assert "fixed since the last review: J9 gone\n" in out
    assert (
        "compared with the review of 2026-12-01 09:30 UTC: "
        "1 new · 1 likely the same · 1 fixed · 1 accepted\n"
    ) in out

    # The circuit at the accepted issue's pin changed since: the issue is back.
    waiver["pins"] = {"U2.7": "before"}
    saved["findings"] = [{**f, "pins": dict.fromkeys(f["pins"], "x")} for f in saved["findings"]]
    third = _prepare(_with_review_file(json.dumps(saved).encode()), capsys)
    assert _run("check", third, stdin=answer(same, accepted, new)) == 0
    out = capsys.readouterr().out
    assert "h1: likely the same as “L2 is on the output rail” · circuit changed: U2.9\n" in out
    assert (
        "h2: accepted earlier, back because its circuit changed (U2.7): "
        "“probed at C3” tm, 2026-12-02 00:00 UTC\n"
    ) in out
    assert "1 new · 2 likely the same · 1 fixed\n" in out


def test_check_keeps_the_review_files_text_on_one_line_and_compares_no_shared_id(capsys):
    first = _prepare(_files(), capsys)
    assert _run("check", first, stdin=_answer()) == 0
    diff = record.last(_lines(first), "event", lambda d: d["event"] == "review_diff")["data"]
    saved = diff["next"]
    issue = next(f for f in saved["findings"] if f["source"] == "issue")
    forged = "x\nh1 claim 1: schematic\x1b[2K"
    gone = {"key": "issue:J9.1", "source": "issue", "pins": {"J9.1": "x"}, "title": forged}
    saved["findings"].append(gone)
    date = "2026-12-02T23:00:00Z"
    saved["waivers"] = [{**issue, "reason": forged, "by": forged, "date": date}]
    files = _with_review_file(json.dumps(saved).encode())

    run_id = _prepare(files, capsys)
    answer = _analysis()
    assert _run("check", run_id, stdin=answer.model_dump_json().encode()) == 0
    out = capsys.readouterr().out
    text = "x h1 claim 1: schematic [2K"
    assert f"h1: accepted: “{text}” {text}, 2026-12-02 23:00 UTC\n" in out
    assert f"fixed since the last review: {text}\n" in out

    # Two issues with one id: neither is shown as accepted.
    answer.hypotheses.append(_issue("h1", "U2.11", "/Power/SW1", "Another one"))
    assert _run("check", run_id, stdin=answer.model_dump_json().encode()) == 0
    out = capsys.readouterr().out
    assert "accepted" not in out and "0 new · 0 likely the same · 1 fixed\n" in out


def test_check_says_when_the_review_file_couldnt_be_used(capsys):
    for data, message in (
        (b"{oops", "the review file couldn't be read, so nothing is compared"),
        (
            b'{"version": 1}',
            "the review file is from another version of the app, so nothing is compared",
        ),
    ):
        run_id = _prepare(_with_review_file(data), capsys)
        assert _run("check", run_id, stdin=_answer()) == 0
        assert message in capsys.readouterr().out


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


# --- the datasheets ---------------------------------------------------------------------


class OneDatasheet:
    """Finds U2's datasheet, a PDF with text on pages 1 and 3 only."""

    def __init__(self, path: Path) -> None:
        self.path = path

    async def find(self, parts: Sequence[Part]) -> list[DatasheetStatus]:
        return [
            DatasheetStatus(
                ref=p.ref,
                value=p.value,
                status="found",
                url="https://example.com/u2.pdf",
                path=str(self.path),
            )
            if p.ref == "U2"
            else DatasheetStatus(ref=p.ref, value=p.value, status="not_found", reason="faked")
            for p in parts
        ]


@pytest.fixture
def datasheet(monkeypatch, tmp_path) -> OneDatasheet:
    path = tmp_path / "u2.pdf"
    path.write_bytes(_tiny_pdf(["L2 is the switch node", "", "VOUT up to 9 V"]))
    finder = OneDatasheet(path)
    monkeypatch.setattr(review, "Datasheets", lambda *_: finder)
    return finder


def _pin(pin: str, page: int) -> PinFact:
    return PinFact(pin=pin, name="L2", function="Switch node.", role="switch", page=page)


def _limit(parameter: str, page: int) -> LimitFact:
    return LimitFact(
        parameter=parameter,
        kind="recommended",
        pins=["7"],
        all_pins=False,
        min=2.5,
        typ=None,
        max=9,
        unit="V",
        conditions="",
        page=page,
    )


def _facts() -> DatasheetFacts:
    """Two facts U2's datasheet holds, a pin U2 doesn't have on the board, a
    page without text and a page the PDF doesn't have."""
    return DatasheetFacts(
        pins=[_pin("9", 1), _pin("99", 1), _pin("11", 2)],
        limits=[_limit("Output voltage", 3), _limit("Invented voltage", 40)],
        application=[],
        pin_rules=[],
        sequencing=[],
    )


def _facts_json() -> bytes:
    return _facts().model_dump_json().encode()


def test_prepare_writes_each_found_datasheet_with_its_prompt_and_schema(datasheet, capsys):
    assert _run("prepare", stdin=_tar(_files())) == 0
    out = capsys.readouterr().out
    (folder,) = Path(settings.DEBUG_AGENT_DIR).glob("*/datasheets")
    assert f"U2: {folder / 'U2.md'}" in out and "no datasheet for U9: faked" in out
    assert sorted(p.name for p in folder.iterdir()) == ["U2.md", "instructions.md", "schema.json"]
    sheet = (folder / "U2.md").read_text()
    assert "Part: TPS63070RNMR" in sheet and "9: L2" in sheet
    assert "=== Page 1 ===\nL2 is" in sheet and "=== Page 3 ===\nVOUT" in sheet
    assert DATASHEET_FACTS in (folder / "instructions.md").read_text()
    schema = json.loads((folder / "schema.json").read_text())
    assert schema == DatasheetFacts.model_json_schema()


def test_facts_drops_an_invented_page_and_an_unknown_pin(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("facts", run_id, "U2", stdin=_facts_json()) == 0
    out = capsys.readouterr().out
    assert "pins: 1 of 3 kept" in out and "limits: 1 of 2 kept" in out
    assert "every datasheet has facts; run context" in out
    assert _run("context", run_id, stdin=_tar(_files())) == 0
    assert "ICs with datasheet facts: U2\n" in capsys.readouterr().out
    user = (Path(settings.DEBUG_AGENT_DIR) / run_id / "input.md").read_text()
    assert "ds1 p.3 recommended operating: Output voltage" in user
    assert "Invented voltage" not in user


def test_context_records_what_a_web_review_with_the_same_facts_records(datasheet, capsys, tmp_path):
    run_id = _prepare(_files(), capsys)
    assert _run("facts", run_id, "U2", stdin=_facts_json()) == 0
    assert _run("context", run_id, stdin=_tar(_files())) == 0

    class NoCache:
        async def get(self, key: str) -> str | None:
            return None

        async def put(self, key: str, value: str) -> None:
            pass

    async def extract(system: str, user: str) -> DatasheetFacts:
        assert user == (Path(settings.DEBUG_AGENT_DIR) / run_id / "datasheets/U2.md").read_text()
        return _facts()

    rec = record.FileRecorder(tmp_path / "web", record.new_run_id())

    async def web() -> None:
        prepared = await service.prepare(
            _files(), "", [], FakeKicad(), datasheet, FakeSpiceModels(), "review"
        )
        model = service.Model(_diagnose, _structure)
        reader = FactReader(extract, NoCache())
        async for _ in service.stream(prepared, model, facts=reader, recorder=rec):
            pass

    asyncio.run(web())
    ours, theirs = _lines(run_id), record.load(rec.path)
    assert record.last(ours, "context") == record.last(theirs, "context")

    def facts_event(lines: list[dict]) -> dict:
        return record.last(lines, "event", lambda d: d["event"] == "datasheet_facts")["data"]

    assert facts_event(ours) == facts_event(theirs)


def test_the_last_facts_of_a_datasheet_count(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("facts", run_id, "U2", stdin=_facts_json()) == 0
    none = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=[], sequencing=[])
    assert _run("facts", run_id, "U2", stdin=none.model_dump_json().encode()) == 0
    assert _run("context", run_id, stdin=_tar(_files())) == 0
    assert "no datasheet facts for U2: no fact was kept" in capsys.readouterr().out


def test_context_refuses_files_the_run_wasnt_prepared_from(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    before = _lines(run_id)
    pro, root, (sub, data) = _files()
    changed = [pro, root, (sub, data + b"\n"), ("board/board.kicad_pcb", b"(kicad_pcb)")]
    assert _run("context", run_id, stdin=_tar(changed)) == 2
    err = capsys.readouterr().err
    assert "power.kicad_sch changed" in err and "board.kicad_pcb is new" in err
    assert _lines(run_id) == before


def test_context_says_which_datasheets_gave_no_facts(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("context", run_id, stdin=_tar(_files())) == 0
    assert "no datasheet facts for U2: the coding agent gave no facts" in capsys.readouterr().out


def test_facts_refuses_a_ref_without_a_datasheet_and_facts_that_dont_fit(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    before = _lines(run_id)
    assert _run("facts", run_id, "U9", stdin=_facts_json()) == 2
    assert "no datasheet to read for U9; there is one for: U2" in capsys.readouterr().err
    assert _run("facts", run_id, "U2", stdin=b'{"pins": []}') == 2
    assert "limits: Field required" in capsys.readouterr().err
    assert _lines(run_id) == before


def test_a_scanned_datasheet_is_named_and_not_sent(datasheet, capsys):
    datasheet.path.write_bytes(_tiny_pdf([""]))
    assert _run("prepare", stdin=_tar(_files())) == 0
    assert "no datasheet for U2: the PDF has no text" in capsys.readouterr().out
    assert not list(Path(settings.DEBUG_AGENT_DIR).glob("*/datasheets"))


def test_facts_names_a_fact_it_kept_without_its_wrong_pin(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    read = _facts().model_copy(
        update={"limits": [_limit("Output voltage", 3).model_copy(update={"pins": ["99"]})]}
    )
    assert _run("facts", run_id, "U2", stdin=read.model_dump_json().encode()) == 0
    out = capsys.readouterr().out
    assert "limits: 1 of 1 kept\n  kept without a wrong pin" in out and "Output voltage" in out


def test_facts_names_the_pages_it_sent_that_no_kept_fact_cites(datasheet, capsys):
    """Page 4 has no text, so it isn't sent."""
    datasheet.path.write_bytes(_tiny_pdf(["L2", "a", "b", "", "c", "circuit", "table", "d"]))
    run_id = _prepare(_files(), capsys)
    inductor = AppPart(
        role="inductor",
        kind="inductor",
        value="1.5 µH",
        pins=["9"],
        page=6,
        min=1,
        max=2.2,
        unit="µH",
        range_page=7,
        required=True,
    )
    read = _facts().model_copy(
        update={
            "pins": [_pin("9", 1), _pin("99", 2)],  # U2 has no pin 99 on the board
            "limits": [],
            "application": [inductor],
        }
    )
    assert _run("facts", run_id, "U2", stdin=read.model_dump_json().encode()) == 0
    assert "pages no kept fact cites: 2-3, 5, 8\n" in capsys.readouterr().out
    every = read.model_copy(update={"limits": [_limit("Any", page) for page in (2, 3, 5, 8)]})
    assert _run("facts", run_id, "U2", stdin=every.model_dump_json().encode()) == 0
    assert "pages no kept fact cites: none\n" in capsys.readouterr().out


def test_a_run_replays_against_the_context_its_answer_was_checked_with(datasheet, capsys):
    run_id = _prepare(_files(), capsys)
    assert _run("facts", run_id, "U2", stdin=_facts_json()) == 0
    assert _run("context", run_id, stdin=_tar(_files())) == 0
    assert _run("check", run_id, stdin=_answer()) == 0
    none = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=[], sequencing=[])
    assert _run("facts", run_id, "U2", stdin=none.model_dump_json().encode()) == 0
    assert _run("context", run_id, stdin=_tar(_files())) == 0
    assert replay.replay(_lines(run_id)).unchanged


def test_prepare_sends_no_datasheet_for_a_ref_that_isnt_safe_in_a_command(
    datasheet, monkeypatch, capsys
):
    monkeypatch.setattr(fakes, "NETLIST", fakes.NETLIST.replace('"U2"', '"U2$(id)"'))

    async def find(parts: Sequence[Part]) -> list[DatasheetStatus]:
        path = str(datasheet.path)
        return [DatasheetStatus(ref=p.ref, value="", status="found", path=path) for p in parts]

    monkeypatch.setattr(datasheet, "find", find)
    assert _run("prepare", stdin=_tar(_files())) == 0
    assert "$(id)" not in capsys.readouterr().out
    assert not list(Path(settings.DEBUG_AGENT_DIR).glob("*/datasheets/U2*"))


def test_prepare_says_when_the_datasheet_folder_cant_be_written(datasheet, monkeypatch, capsys):
    async def find(parts: Sequence[Part]) -> list[DatasheetStatus]:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(datasheet, "find", find)
    assert _run("prepare", stdin=_tar(_files())) == 2
    assert "must be writable by your user" in capsys.readouterr().err
