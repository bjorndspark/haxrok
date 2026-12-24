"""The record of a run (``record``): what the service writes to it, and when
it writes nothing. kicad-cli and the model are faked."""

import hashlib
import json
from datetime import UTC, datetime

from app.core.clock import FakeClock, SystemClock, set_clock
from app.features.debug import service
from app.features.debug.analysis import record
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.schemas import Analysis, Claim, MeasurementInput
from tests.debug.fakes import (
    ROOT_SCH,
    FakeDatasheets,
    FakeKicad,
    FakeSpiceModels,
    _analysis,
    _collect,
    _diagnose,
    _files,
    _finished_run,
    _record,
    _structure,
)


async def test_a_run_records_its_input_context_model_answers_and_events(tmp_path):
    set_clock(FakeClock(datetime(2026, 11, 12, 6, 30, tzinfo=UTC)))
    try:
        run_id = record.new_run_id()
        recorder = record.FileRecorder(tmp_path / "runs", run_id)
        prepared = await service.prepare(
            _files(),
            "Fails on battery",
            [MeasurementInput(step_id="h1-c1", context="Ohms L2 to VOUT", value="0.2 ohm")],
            FakeKicad(),
            FakeDatasheets(),
            FakeSpiceModels(),
        )
        model = service.Model(_diagnose, _structure)
        sent = [
            (e["event"], json.loads(e["data"]))
            async for e in service.stream(prepared, model, recorder=recorder)
        ]
    finally:
        set_clock(SystemClock())
    assert run_id.startswith("20261112-063000-")
    assert sent[0][1]["run_id"] == run_id

    lines = _record(tmp_path / "runs" / f"{run_id}.jsonl")
    kinds = [line["kind"] for line in lines]
    assert lines[0]["at"] == "2026-11-12T06:30:00+00:00"
    # The input first; the events exactly as sent; the context before the
    # two model calls, diagnosis first; the result last.
    assert kinds[0] == "input"
    assert [(e["data"]["event"], e["data"]["data"]) for e in lines if e["kind"] == "event"] == sent
    assert [k for k in kinds if k in ("context", "model")] == ["context", "model", "model"]
    assert kinds[-1] == "event" and lines[-1]["data"]["event"] == "result"
    # Each finding's key, recorded before the result.
    assert kinds.index("keys") < len(kinds) - 1
    found = lines[kinds.index("keys")]["data"]["findings"]
    by_id = {f["id"]: (f["key"], sorted(f["pins"])) for f in found}
    assert by_id["wf1"] == ("wiring:U2.9", ["U2.9"])
    assert by_id["h1"] == ("issue:U2.9", ["U2.9"])

    given = lines[0]["data"]
    assert (given["mode"], given["language"], given["analyses"]) == ("debug", "en", ["startup"])
    assert given["symptoms"] == [{"id": "s1", "text": "Fails on battery"}]
    assert given["measurements"][0]["id"] == "m1"
    assert [f["name"] for f in given["files"]] == [
        "board.kicad_pro",
        "board.kicad_sch",
        "power.kicad_sch",
    ]
    assert given["files"][1]["sha256"] == hashlib.sha256(ROOT_SCH).hexdigest()

    ctx = next(line["data"] for line in lines if line["kind"] == "context")
    model_lines = [line["data"] for line in lines if line["kind"] == "model"]
    assert "+3V3: L1.2 U2.7(VOUT) U2.9(L2)" in ctx["user"]
    assert ctx["symptom_ids"] == ["s1"] and ctx["measurement_ids"] == ["m1"]
    assert "U2.9" in ctx["pin_data"]
    assert ctx["erc"][0]["id"] == "erc-1"
    assert [w["pin"] for w in ctx["wiring"]] == ["U2.9"]
    # The design comes back whole from its record.
    rebuilt = Design(
        {ref: Part(**p) for ref, p in ctx["design"]["parts"].items()},
        {name: [Node(**n) for n in nodes] for name, nodes in ctx["design"]["nets"].items()},
    )
    assert rebuilt.parts == prepared.design.parts and rebuilt.nets == prepared.design.nets

    assert [(m["name"], m["prompt"]) for m in model_lines] == [
        ("debug_diagnosis", "DIAGNOSE"),
        ("debug_analysis", "STRUCTURE"),
    ]
    assert model_lines[0]["answer"] == "1. L2 tied to VOUT."
    assert Analysis[Claim].model_validate(model_lines[1]["answer"]) == _analysis()


async def test_a_failing_recorder_doesnt_fail_the_run(tmp_path, caplog):
    blocked = tmp_path / "not-a-folder"
    blocked.write_text("a file where the runs folder should be")
    recorder = record.FileRecorder(blocked, "r1")
    prepared = await service.prepare(
        _files(), "Dead board", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    names = [
        e["event"]
        async for e in service.stream(
            prepared, service.Model(_diagnose, _structure), recorder=recorder
        )
    ]
    assert names[-1] == "result"
    warnings = [r for r in caplog.records if "couldn't record run r1" in r.getMessage()]
    assert len(warnings) == 1


async def test_an_unrecorded_run_has_no_run_id():
    prepared = await service.prepare(
        _files(), "Dead board", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    events = await _collect(prepared, service.Model(_diagnose, _structure))
    assert events[0][1]["run_id"] == ""


def test_a_follow_up_appends_only_to_a_record_that_exists(tmp_path):
    (tmp_path / "20261112-063000-a1b2c3.jsonl").write_text("")
    assert isinstance(record.existing(tmp_path, "20261112-063000-a1b2c3"), record.FileRecorder)
    for run_id in ("", "20261112-063000-ffffff", "../20261112-063000-a1b2c3", "x"):
        assert isinstance(record.existing(tmp_path, run_id), record.NoRecorder)


async def test_ask_result_appends_the_turn_to_the_record(tmp_path):
    from app.features.debug.schemas import ResultAskRequest

    summary, result = await _finished_run()
    recorder = record.FileRecorder(tmp_path, "20261112-063000-a1b2c3")

    async def answer(system: str, user: str) -> str:
        return " Rewire U2.9.\n"

    req = ResultAskRequest.model_validate(
        {"summary": summary, "result": result, "question": "Fix?", "language": "ja"}
    )
    await service.ask_result(req, answer, recorder)
    [line] = record.load(recorder.path)
    assert line["kind"] == "ask"
    assert {k: line["data"][k] for k in ("question", "language", "answer")} == {
        "question": "Fix?",
        "language": "ja",
        "answer": "Rewire U2.9.",
    }
