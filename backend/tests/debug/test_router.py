"""The /debug routes: the upload form, the event stream and the envelopes.
kicad-cli, ngspice and the model are faked."""

import json
import pathlib

import pytest

from app.core.config import settings
from app.core.errors import BadRequestError
from app.features.debug import router
from app.features.debug.analysis import record
from tests.debug.fakes import (
    FakeDatasheets,
    FakeKicad,
    FakeSpice,
    FakeSpiceModels,
    _diagnose,
    _files,
    _finished_run,
    _one_simulation,
    _record,
    _structure,
)


def test_parse_analyses_reads_the_form_field():
    assert router.parse_analyses("startup") == ["startup"]
    assert router.parse_analyses(" load_step, dropout,load_step ") == ["load_step", "dropout"]
    assert router.parse_analyses("") == []
    with pytest.raises(BadRequestError) as err:
        router.parse_analyses("startup,bode")
    assert err.value.field == "analyses"


async def test_analyze_rejects_an_unknown_analysis(client, fake_backends):
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post(
        "/api/v1/debug/analyze", files=files, data={"symptoms": "x", "analyses": "bode"}
    )
    assert res.status_code == 400
    assert res.json()["error"]["field"] == "analyses"


@pytest.fixture
def fake_backends(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DEBUG_RUN_DIR", str(tmp_path / "runs"))
    monkeypatch.setattr(router, "KicadCli", FakeKicad)
    monkeypatch.setattr(router, "Datasheets", FakeDatasheets)
    monkeypatch.setattr(router, "SpiceModels", FakeSpiceModels)
    monkeypatch.setattr(router, "Ngspice", FakeSpice)

    monkeypatch.setattr(router, "_diagnose", _diagnose)
    monkeypatch.setattr(router, "_structure", _structure)


async def test_analyze_streams_sse(client, fake_backends):
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post("/api/v1/debug/analyze", files=files, data={"symptoms": "Dead"})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/event-stream")
    assert "event: design_summary" in res.text
    assert "event: result" in res.text
    # The route records the run under the summary's run id.
    summary = json.loads(
        res.text.split("event: design_summary")[1].split("data: ")[1].split("\r\n")[0]
    )
    lines = _record(pathlib.Path(settings.DEBUG_RUN_DIR) / f"{summary['run_id']}.jsonl")
    assert lines[0]["kind"] == "input" and lines[-1]["data"]["event"] == "result"


async def test_analyze_bad_upload_returns_the_envelope(client, fake_backends):
    files = [("files", ("board/board.kicad_pro", b"{}"))]
    res = await client.post("/api/v1/debug/analyze", files=files, data={"symptoms": "Dead"})
    assert res.status_code == 400
    body = res.json()
    assert body["success"] is False
    assert "board.kicad_sch" in body["error"]["message"]


async def test_analyze_rejects_malformed_measurements(client, fake_backends):
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post(
        "/api/v1/debug/analyze", files=files, data={"symptoms": "x", "measurements": "{"}
    )
    assert res.status_code == 400
    assert res.json()["error"]["field"] == "measurements"


async def test_ask_answers_in_the_envelope(client, monkeypatch):
    async def answer(system: str, user: str) -> str:
        return "About 10 ms."

    monkeypatch.setattr(router, "_answer", answer)
    sim = await _one_simulation()
    body = {"simulation": sim.model_dump(), "question": "When?", "history": []}
    res = await client.post("/api/v1/debug/ask", json=body)
    assert res.status_code == 200
    assert res.json() == {"success": True, "data": {"answer": "About 10 ms."}}

    res = await client.post("/api/v1/debug/ask", json=body | {"question": ""})
    assert res.status_code == 422 and res.json()["success"] is False


async def test_rerun_answers_in_the_envelope(client, monkeypatch):
    monkeypatch.setattr(router, "Ngspice", FakeSpice)
    sim = await _one_simulation()
    body = {"simulation": sim.model_dump(), "r_ohm": 4700, "c_farad": 1e-6}
    res = await client.post("/api/v1/debug/rerun", json=body)
    assert res.status_code == 200 and res.json()["success"] is True
    assert res.json()["data"]["title"] == "EN rising through its RC delay, what-if"

    res = await client.post("/api/v1/debug/rerun", json=body | {"r_ohm": 0})
    assert res.status_code == 400
    assert res.json()["error"]["code"] == "BAD_REQUEST"
    assert res.json()["error"]["field"] == "r_ohm"


async def test_ask_result_answers_in_the_envelope(client, monkeypatch):
    async def answer(system: str, user: str) -> str:
        return "Rewire U2.9."

    monkeypatch.setattr(router, "_answer", answer)
    summary, result = await _finished_run()
    body = {"summary": summary, "result": result, "question": "Fix?", "history": []}
    res = await client.post("/api/v1/debug/ask-result", json=body)
    assert res.status_code == 200
    assert res.json() == {"success": True, "data": {"answer": "Rewire U2.9."}}

    # A run saved before datasheets were looked up still gets an answer.
    del summary["datasheets"]
    res = await client.post("/api/v1/debug/ask-result", json=body)
    assert res.status_code == 200


async def test_ask_result_with_a_run_id_records_the_turn(client, monkeypatch, fake_backends):
    async def answer(system: str, user: str) -> str:
        return "Rewire U2.9."

    monkeypatch.setattr(router, "_answer", answer)
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post("/api/v1/debug/analyze", files=files, data={"symptoms": "Dead"})
    summary = json.loads(
        res.text.split("event: design_summary")[1].split("data: ")[1].split("\r\n")[0]
    )
    result = json.loads(res.text.split("event: result")[1].split("data: ")[1].split("\r\n")[0])
    body = {"summary": summary, "result": result, "question": "Fix?", "run_id": summary["run_id"]}
    res = await client.post("/api/v1/debug/ask-result", json=body)
    assert res.status_code == 200
    path = pathlib.Path(settings.DEBUG_RUN_DIR) / f"{summary['run_id']}.jsonl"
    assert record.load(path)[-1]["kind"] == "ask"

    # An id that names no record answers all the same and writes nothing.
    body["run_id"] = "20261112-063000-ffffff"
    res = await client.post("/api/v1/debug/ask-result", json=body)
    assert res.status_code == 200
    assert sorted(p.name for p in path.parent.iterdir()) == [path.name]


async def test_analyze_rejects_a_bad_battery(client, fake_backends):
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post(
        "/api/v1/debug/analyze", files=files, data={"symptoms": "x", "battery": "abc"}
    )
    assert res.status_code == 400
    assert res.json()["error"]["field"] == "battery"
