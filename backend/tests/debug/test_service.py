"""The service below the model: preparing an upload, the event stream, the
datasheet facts, the board and the review file. kicad-cli, ngspice and the
model are faked."""

import dataclasses
import json
import pathlib
from collections.abc import Sequence

import pytest

from app.core.errors import BadRequestError, UpstreamError
from app.features.debug import service
from app.features.debug.analysis import prompt, record
from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.datasheets.facts import FactReader
from app.features.debug.datasheets.pdf import Page
from app.features.debug.kicad.design import Design
from app.features.debug.schemas import (
    Analysis,
    AppPart,
    BoardStatus,
    Cite,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    LimitFact,
    MeasurementInput,
    Mode,
    PinFact,
)
from app.features.debug.spice.runner import Log
from tests.debug.fakes import (
    FakeDatasheets,
    FakeKicad,
    FakeSpice,
    FakeSpiceModels,
    _analysis,
    _collect,
    _diagnose,
    _files,
    _ldo_reading,
    _rc_design,
    _record,
    _regulated_rc_design,
    _structure,
)


async def test_prepare_load_checks_each_found_model(tmp_path):
    """With ``ngspice``, each model the finder found is run once in a load
    deck and its status says whether it loaded."""
    lib = tmp_path / "tps63070.lib"
    lib.write_bytes(b".SUBCKT TPS63070 VIN VOUT GND\nR1 VIN VOUT 1\n.ENDS\n")

    class Found(FakeSpiceModels):
        async def find(self, parts, datasheets, files, root):
            found = await super().find(parts, datasheets, files, root)
            update = {"status": "pspice", "source": "web", "file": lib.name, "reason": ""}
            update |= {"subckt": "TPS63070", "path": str(lib)}
            found[0] = found[0].model_copy(update=update)
            return found

    decks: list[str] = []

    class Loader:
        async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
            decks.append(netlist)
            return Log(1, "Error on line 3 or its substitute:\nunknown parameter (rser)\n")

    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), Found(), ngspice=Loader()
    )
    u2, u9 = prepared.summary.spice_models
    assert u2.loads is False and "unknown parameter (rser)" in u2.reason
    assert u9.loads is None and u9.status == "none"
    assert len(decks) == 1 and "X1 p1 p2 p3 TPS63070" in decks[0]


async def test_stream_sends_summary_progress_then_checked_result():
    kicad = FakeKicad()
    datasheets = FakeDatasheets()
    models = FakeSpiceModels()
    prepared = await service.prepare(
        _files(),
        "Fails on battery\nWorks on USB",
        [MeasurementInput(step_id="h1-c1", context="Ohms L2 to VOUT", value="0.2 ohm")],
        kicad,
        datasheets,
        models,
    )
    assert kicad.projects[0].root == "board.kicad_sch"
    assert datasheets.asked == [["U2", "U9"]]
    assert [d.ref for d in prepared.summary.datasheets] == ["U2", "U9"]
    assert models.asked == [(["U2", "U9"], ["U2", "U9"], "board.kicad_sch")]
    assert [m.ref for m in prepared.summary.spice_models] == ["U2", "U9"]
    seen: list[str] = []
    structured: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        seen.append(user)
        return "1. L2 tied to VOUT."

    async def structure(system: str, user: str) -> Analysis[Claim]:
        structured.append(user)
        return _analysis()

    events = await _collect(prepared, service.Model(diagnose=diagnose, structure=structure))
    names = [name for name, _ in events]
    assert names == ["design_summary"] + ["progress"] * 4 + ["result"]
    stages = [data["stage"] for name, data in events if name == "progress"]
    assert stages == ["pin_lookup", "reasoning", "structuring", "checking"]

    summary = events[0][1]
    assert (summary["project"], summary["sheets"], summary["parts"]) == ("board", 2, 3)
    assert summary["erc"][0]["id"] == "erc-1"
    assert [f["pin"] for f in summary["wiring"]] == ["U2.9"]
    assert "1 pin wired against the datasheet" in events[1][1]["message"]

    # The model reads numbered symptoms, the measurement with its step, the
    # compact netlist, the ERC with ids and the pin table.
    assert "s1: Fails on battery" in seen[0]
    assert "m1: 0.2 ohm  (for the step: Ohms L2 to VOUT)" in seen[0]
    assert "+3V3: L1.2 U2.7(VOUT) U2.9(L2)" in seen[0]
    assert "erc-1 [multiple_net_names]" in seen[0]
    assert "U2.9 L2:" in seen[0]
    assert "## Verified findings" in seen[0]
    assert "wf1: U2.9 (L2) is an inductor connection" in seen[0]

    # The structuring call gets the diagnosis, then the same input to cite.
    assert structured[0].startswith("## Diagnosis\n1. L2 tied to VOUT.")
    assert seen[0] in structured[0]

    assert events[-1][1]["diagrams"]["h1"]["ic"] == "U2"
    claims = events[-1][1]["hypotheses"][0]["claims"]
    assert [c["evidence"] for c in claims] == ["schematic", "datasheet", "none"]
    assert claims[2]["downgraded"] and "m2" in claims[2]["reason"]


def _tps63070_facts() -> tuple[DatasheetStatus, FactReader]:
    """U2's datasheet, found, and a reader that gets one pin, one limit and
    one typical-application inductor (which L1 is outside: deviation dv1)
    from it, with no cache hit."""
    found = DatasheetStatus(
        ref="U2",
        value="TPS63070RNMR",
        status="found",
        url="https://example.com/tps63070.pdf",
        path="/app/data/datasheets/tps63070.pdf",
    )

    async def extract(system: str, user: str) -> DatasheetFacts:
        assert "9: L2" in user and "=== Page 4 ===" in user
        return DatasheetFacts(
            pins=[
                PinFact(
                    pin="9", name="L2", function="Output-side switch node.", role="switch", page=4
                )
            ],
            limits=[
                LimitFact(
                    parameter="VIN input voltage",
                    kind="characteristic",
                    pins=[],
                    all_pins=False,
                    min=2.0,
                    typ=None,
                    max=16.0,
                    unit="V",
                    conditions="",
                    page=5,
                )
            ],
            # L1 (1u5) is outside this range: one deviation, dv1.
            application=[
                AppPart(
                    role="inductor",
                    kind="inductor",
                    value="1 µH",
                    pins=["11", "9"],
                    page=4,
                    min=0.47,
                    max=1.0,
                    unit="µH",
                    range_page=5,
                    required=True,
                )
            ],
            pin_rules=[],
            sequencing=[],
        )

    class Cache:
        async def get(self, key: str) -> str | None:
            return None

        async def put(self, key: str, value: str) -> None:
            pass

    reader = FactReader(extract, Cache(), lambda path: [Page(4, "pins"), Page(5, "limits")])
    return found, reader


async def test_a_project_without_a_board_has_no_board_or_drc():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(drc="{}"), FakeDatasheets(), FakeSpiceModels()
    )
    assert prepared.summary.board is None
    assert prepared.summary.drc == []


async def test_a_sent_board_lists_its_drc_findings_in_the_summary():
    report = (pathlib.Path(__file__).parents[1] / "golden" / "drc_kicad9.json").read_text()
    files = [*_files(), ("board/board.kicad_pcb", b"(kicad_pcb)")]
    prepared = await service.prepare(
        files, "Dead", [], FakeKicad(drc=report), FakeDatasheets(), FakeSpiceModels()
    )
    assert prepared.summary.board == BoardStatus(file="board.kicad_pcb", skipped="")
    assert [e.id for e in prepared.summary.drc] == ["drc-1", "drc-2"]
    assert "board.kicad_pcb" in [f["name"] for f in record.file_digests(prepared.upload)]


async def test_a_board_drc_skipped_says_why_and_the_run_goes_on():
    files = [*_files(), ("board/board.kicad_pcb", b"(kicad_pcb)")]
    kicad = FakeKicad(skipped="The board was saved by KiCad 10.0, ...")
    prepared = await service.prepare(files, "Dead", [], kicad, FakeDatasheets(), FakeSpiceModels())
    assert prepared.summary.board is not None
    assert prepared.summary.board.skipped.startswith("The board was saved by KiCad 10.0")
    assert prepared.summary.drc == []
    assert prepared.summary.erc


async def test_a_sent_board_reaches_the_prompt_and_the_record_with_its_drc(tmp_path):
    report = (pathlib.Path(__file__).parents[1] / "golden" / "drc_kicad9.json").read_text()
    files = [*_files(), ("board/board.kicad_pcb", b"(kicad_pcb)")]
    prepared = await service.prepare(
        files, "Dead", [], FakeKicad(drc=report), FakeDatasheets(), FakeSpiceModels()
    )
    assert prepared.board is not None
    # No supply pin with a capacitor, no SW pin, no budget: no facts.
    assert prepared.summary.layout == []
    seen: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        seen.append(user)
        return "1. L2 tied to VOUT."

    structured: list[str] = []

    async def structure(system: str, user: str) -> Analysis[Claim]:
        structured.append(system)
        return await _structure(system, user)

    recorder = record.FileRecorder(tmp_path, record.new_run_id())
    model = service.Model(diagnose, structure)
    events = [e["event"] async for e in service.stream(prepared, model, recorder=recorder)]
    assert "## Board (the .kicad_pcb" in seen[0]
    # With a board the model may name rework on its tracks and vias.
    assert structured == [prompt.STRUCTURE_BOARD]
    assert "KiCad DRC:\ndrc-1 [" in seen[0]
    assert "Layout facts:\n(none: " in seen[0]
    # The layout didn't change from the summary's, so no facts event for it.
    assert "datasheet_facts" not in events

    ctx = next(line["data"] for line in _record(recorder.path) if line["kind"] == "context")
    back = record.evidence_context(ctx).evidence
    assert sorted(back.drc) == ["drc-1", "drc-2"]
    assert back.layout == {}
    # The record keeps that a board was sent, never its copper.
    assert back.board_sent and back.board is None
    models = [line["data"] for line in _record(recorder.path) if line["kind"] == "model"]
    assert models[-1]["prompt"] == "STRUCTURE_BOARD"
    # A run recorded before boards had none of these keys.
    old = {k: v for k, v in ctx.items() if k not in ("drc", "layout", "board_sent")}
    assert record.evidence_context(old).evidence.drc == {}
    assert not record.evidence_context(old).evidence.board_sent


async def test_a_board_that_doesnt_parse_costs_only_its_layout_facts(caplog):
    files = [*_files(), ("board/board.kicad_pcb", b"not a board")]
    prepared = await service.prepare(
        files, "Dead", [], FakeKicad(drc="{}"), FakeDatasheets(), FakeSpiceModels()
    )
    assert prepared.board is None
    assert prepared.summary.board == BoardStatus(file="board.kicad_pcb", skipped="")
    assert prepared.summary.layout == []
    assert "couldn't read board.kicad_pcb for layout facts" in caplog.text


async def test_stream_reads_found_datasheets_and_their_facts_back_claims():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    found, reader = _tps63070_facts()
    prepared = dataclasses.replace(prepared, datasheets=[found, prepared.datasheets[1]])
    seen: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        seen.append(user)
        return "1. L2 tied to VOUT."

    async def structure(system: str, user: str) -> Analysis[Claim]:
        analysis = _analysis()
        analysis.hypotheses[0].claims.append(
            Claim(
                text="VIN may be at most 16 V.",
                evidence="datasheet",
                cites=[Cite(kind="datasheet", pin=None, net=None, id="ds1")],
            )
        )
        analysis.hypotheses[0].claims.append(
            Claim(
                text="L1 is outside the datasheet's inductor range.",
                evidence="datasheet",
                cites=[Cite(kind="datasheet", pin=None, net=None, id="dv1")],
            )
        )
        return analysis

    model = service.Model(diagnose=diagnose, structure=structure)
    events = [
        (e["event"], json.loads(e["data"]))
        async for e in service.stream(prepared, model, facts=reader)
    ]
    progress = [data["message"] for name, data in events if name == "progress"]
    assert progress[0] == "Reading 1 datasheet (once per part, then cached)."
    assert (
        "1 datasheet read, 2 facts. 1 deviation from a datasheet's typical application."
        in (progress[1])
    )

    assert "U2 (TPS63070RNMR), from its datasheet:" in seen[0]
    assert "U2.9 L2: Output-side switch node. (p.4)" in seen[0]
    assert "ds1 p.5 VIN input voltage: min 2, max 16 V" in seen[0]
    assert "## Deviations from the datasheets' typical applications" in seen[0]
    assert (
        "dv1: U2 (TPS63070RNMR): inductor L1 1.5 µH is outside the datasheet's 0.47–1 µH"
        in (seen[0])
    )
    claims = events[-1][1]["hypotheses"][0]["claims"]
    assert [c["evidence"] for c in claims] == [
        "schematic",
        "datasheet",
        "none",
        "datasheet",
        "datasheet",
    ]

    # The facts and deviations reach the browser before the review ends, so
    # the UI can show what each datasheet claim cites, with its page.
    names = [name for name, _ in events]
    assert names.count("datasheet_facts") == 1
    assert names.index("datasheet_facts") < names.index("result")
    sheet = events[names.index("datasheet_facts")][1]
    assert sheet["datasheet_facts"][0] == {
        "id": "ds1",
        "ref": "U2",
        "page": 5,
        "text": "VIN input voltage: min 2, max 16 V",
    }
    assert [d["id"] for d in sheet["deviations"]] == ["dv1"]
    assert sheet["deviations"][0]["page"] == 5
    assert sheet["datasheet_failures"] == []


GOLDEN = pathlib.Path(__file__).parents[1] / "golden"


async def _first_user_message(prepared: service.Prepared, facts: FactReader | None) -> str:
    seen: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        seen.append(user)
        return "1. L2 tied to VOUT."

    model = service.Model(diagnose=diagnose, structure=_structure)
    _ = [e async for e in service.stream(prepared, model, facts=facts)]
    return seen[0]


@pytest.mark.parametrize("mode", ["debug", "review"])
async def test_the_review_input_is_pinned_byte_for_byte(mode: str):
    """The first call's user message, whole, for the fixture board: in debug
    mode with a measurement and U2's datasheet read, in review mode with no
    datasheet. It is the prompt's cache key, so a change here is a change to
    what every run sends; when one is meant, check the diff and write the new
    message to the golden file."""
    prepared = await service.prepare(
        _files(),
        "Dead\n3V3 rail at 0 V",
        [MeasurementInput(step_id="h1-c1", context="Ohms L2 to VOUT", value="0.2 ohm")],
        FakeKicad(),
        FakeDatasheets(),
        FakeSpiceModels(),
        mode=mode,
    )
    reader = None
    if mode == "debug":
        found, reader = _tps63070_facts()
        prepared = dataclasses.replace(prepared, datasheets=[found, prepared.datasheets[1]])
    user = await _first_user_message(prepared, reader)
    assert user == (GOLDEN / f"review_input_{mode}.txt").read_text()


async def test_datasheet_facts_names_a_datasheet_that_couldnt_be_read():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    found = DatasheetStatus(
        ref="U2", value="TPS63070RNMR", status="found", path="/app/data/datasheets/scan.pdf"
    )
    prepared = dataclasses.replace(prepared, datasheets=[found, prepared.datasheets[1]])

    async def extract(system: str, user: str) -> DatasheetFacts:
        raise AssertionError("a PDF with no text isn't sent to the model")

    class Cache:
        async def get(self, key: str) -> str | None:
            return None

        async def put(self, key: str, value: str) -> None:
            pass

    reader = FactReader(extract, Cache(), lambda path: [])
    events = [
        (e["event"], json.loads(e["data"]))
        async for e in service.stream(prepared, service.Model(_diagnose, _structure), facts=reader)
    ]
    sheet = next(data for name, data in events if name == "datasheet_facts")
    # With nothing read, the wiring findings are prepare()'s, sent again
    # because the browser's summary takes the event's list.
    assert sheet == {
        "datasheet_facts": [],
        "deviations": [],
        "datasheet_failures": [{"ref": "U2", "reason": "the PDF has no text (a scan?)"}],
        "power": {"rails": [], "parts": [], "battery_override": False, "states": []},
        "wiring": [f.model_dump() for f in prepared.pin_lookup.findings],
        "calculations": [c.model_dump() for c in prepared.calculations],
        "layout": [],
    }


async def test_model_failure_ends_the_stream_with_an_error_event():
    prepared = await service.prepare(
        _files(), "Dead board", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )

    async def failing_diagnose(system: str, user: str) -> str:
        raise UpstreamError("The model call failed: 503")

    async def failing_structure(system: str, user: str) -> Analysis[Claim]:
        raise UpstreamError("The model's answer didn't match the expected format.")

    events = await _collect(prepared, service.Model(failing_diagnose, _structure))
    assert events[-1] == ("error", {"message": "The model call failed: 503"})

    events = await _collect(prepared, service.Model(_diagnose, failing_structure))
    assert events[-1] == (
        "error",
        {"message": "The model's answer didn't match the expected format."},
    )


async def test_simulations_stream_alongside_the_model_and_the_result_comes_last():
    import asyncio

    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    prepared = dataclasses.replace(prepared, design=_rc_design())
    prepared = dataclasses.replace(prepared, calculations=calc_lookup(prepared.design))

    async def slow_diagnose(system: str, user: str) -> str:
        await asyncio.sleep(0.05)  # the simulation finishes while the model thinks
        return "1. L2 tied to VOUT."

    events = [
        (e["event"], json.loads(e["data"]))
        async for e in service.stream(
            prepared, service.Model(slow_diagnose, _structure), FakeSpice()
        )
    ]
    names = [n for n, _ in events]
    assert names.count("simulation") == 1 and names[-1] == "result"
    assert names.index("simulation") < names.index("result")
    # Sent before the model's write-up: it didn't wait for the model.
    structuring = next(
        i for i, (n, d) in enumerate(events) if n == "progress" and d["stage"] == "structuring"
    )
    assert names.index("simulation") < structuring
    sim = events[names.index("simulation")][1]
    assert sim["id"] == "sim1" and "Rpull rail pin 10000" in sim["deck"]
    # +3V3 comes from no regulator on this board: a plain step, no verdict.
    assert "Vpull rail 0 DC 3.3" in sim["deck"] and sim["verdict"] is None


async def test_a_regulator_fed_rc_runs_once_the_datasheets_are_read():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    found = DatasheetStatus(
        ref="U2", value="AP2112K-3.3", status="found", url="https://example.com/ap2112.pdf"
    )
    design = _regulated_rc_design("1n")
    prepared = dataclasses.replace(
        prepared, design=design, calculations=calc_lookup(design), datasheets=[found]
    )

    class Reader:
        async def read(self, design: Design, datasheets: Sequence[DatasheetStatus]):
            return _ldo_reading(1000)

    fake = FakeSpice()
    events = [
        (e["event"], json.loads(e["data"]))
        async for e in service.stream(
            prepared,
            service.Model(_diagnose, _structure),
            fake,
            Reader(),
        )
    ]
    names = [n for n, _ in events]
    assert names.count("simulation") == 1 and names[-1] == "result"
    sim = events[names.index("simulation")][1]
    assert sim["verdict"] == "flagged" and sim["circuit"]["ramp"]["regulator"] == "U2"
    assert "PWL(0 0 0.001 3.3)" in sim["deck"]


async def test_a_failed_model_still_ends_with_the_error_after_simulations():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    prepared = dataclasses.replace(prepared, design=_rc_design())
    prepared = dataclasses.replace(prepared, calculations=calc_lookup(prepared.design))

    async def failing(system: str, user: str) -> str:
        raise UpstreamError("The model call failed: 503")

    events = [
        e["event"]
        async for e in service.stream(prepared, service.Model(failing, _structure), FakeSpice())
    ]
    assert "simulation" in events and events[-1] == "error"


class FakeVendorSims:
    """Stands in for ``spice/regulators/run.py``'s ``simulate``: one skipped simulation
    after ``delay``, or an exception; records the analyses it was given."""

    def __init__(self, delay: float = 0.0, fail: bool = False) -> None:
        self.delay = delay
        self.fail = fail
        self.calls: list[tuple[str, ...]] = []

    async def __call__(self, statuses, upload, design, reading, analyses, runner, tree, fixes=()):
        import asyncio

        from app.features.debug.spice.regulators.types import Skip
        from app.features.debug.spice.regulators.verdicts import skipped

        self.calls.append(tuple(analyses))
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("model blew up")
        yield skipped("vm1", Skip("U15", "U15 (TPS63802)", "no rated current"))


async def test_vendor_simulations_come_after_the_result(monkeypatch):
    fake = FakeVendorSims(delay=0.05)
    monkeypatch.setattr(service, "simulate_regulators", fake)
    prepared = await service.prepare(
        _files(),
        "Dead",
        [],
        FakeKicad(),
        FakeDatasheets(),
        FakeSpiceModels(),
        analyses=["startup", "dropout"],
    )
    events = [
        (e["event"], json.loads(e["data"]))
        async for e in service.stream(
            prepared, service.Model(_diagnose, _structure), models=FakeSpice()
        )
    ]
    names = [n for n, _ in events]
    assert names[-2:] == ["result", "simulation"]
    assert events[-1][1]["id"] == "vm1" and events[-1][1]["verdict"] == "skipped"
    assert fake.calls == [("startup", "dropout")]


async def test_vendor_simulations_that_fail_or_arent_asked_for_dont_end_the_stream(
    monkeypatch, caplog
):
    fake = FakeVendorSims(fail=True)
    monkeypatch.setattr(service, "simulate_regulators", fake)
    model = service.Model(_diagnose, _structure)
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    names = [e["event"] async for e in service.stream(prepared, model, models=FakeSpice())]
    assert names[-1] == "result" and "simulation" not in names
    assert "vendor-model simulations of" in caplog.text and "model blew up" in caplog.text

    prepared = dataclasses.replace(prepared, analyses=())
    names = [e["event"] async for e in service.stream(prepared, model, models=FakeSpice())]
    assert names[-1] == "result" and len(fake.calls) == 1


async def test_blank_symptoms_are_refused_before_kicad_runs():
    kicad = FakeKicad()
    with pytest.raises(BadRequestError, match="bench"):
        await service.prepare(_files(), " \n ", [], kicad, FakeDatasheets(), FakeSpiceModels())
    assert kicad.projects == []


async def test_review_mode_needs_no_symptoms_and_uses_the_review_prompts():
    prepared = await service.prepare(
        _files(), "", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels(), "review"
    )
    systems: list[str] = []
    users: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        systems.append(system)
        users.append(user)
        return "No issues found."

    async def structure(system: str, user: str) -> Analysis[Claim]:
        systems.append(system)
        return Analysis[Claim](hypotheses=[], open_questions=[], glossary=[])

    events = await _collect(prepared, service.Model(diagnose=diagnose, structure=structure))
    assert events[0][1]["mode"] == "review"
    assert systems == [prompt.REVIEW_DIAGNOSE, prompt.REVIEW_STRUCTURE]
    assert "## Symptoms" not in users[0]
    assert "what the board is for\n(none given)" in users[0]
    assert events[-1][0] == "result" and events[-1][1]["hypotheses"] == []


async def _review_run(
    files: list[tuple[str, bytes]], mode: Mode = "review"
) -> tuple[list[str], dict | None]:
    """A run on ``files`` with ``_analysis``'s one issue (``issue:U2.9``): its
    event names, and the review_diff event's data if there is one."""
    prepared = await service.prepare(
        files, "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels(), mode
    )
    events = await _collect(prepared, service.Model(_diagnose, _structure))
    diffs = [data for name, data in events if name == "review_diff"]
    return [name for name, _ in events], diffs[0] if diffs else None


async def test_a_review_with_no_review_file_sends_the_next_one_and_marks_nothing():
    names, diff = await _review_run(_files())
    assert diff is not None
    assert names.index("review_diff") == names.index("result") - 1
    assert (diff["marks"], diff["fixed"], diff["note"]) == ([], [], None)
    found = {f["key"]: f for f in diff["next"]["findings"]}
    assert found["issue:U2.9"]["title"] == "L2 is on the output rail"
    assert found["wiring:U2.9"]["source"] == "wiring"
    assert (diff["next"]["project"], diff["next"]["version"]) == ("board", 2)


async def test_a_saved_review_file_is_the_next_reviews_baseline():
    _, first = await _review_run(_files())
    assert first is not None
    saved = json.dumps(first["next"]).encode()
    _, diff = await _review_run([*_files(), ("board/board.review.json", saved)])
    assert diff is not None
    assert [(m["id"], m["mark"], m["changed_pins"]) for m in diff["marks"]] == [
        ("h1", "unchanged", [])
    ]
    assert diff["fixed"] == []

    gone = {"key": "issue:J9.1", "source": "issue", "pins": {"J9.1": "x"}, "title": "J9 gone"}
    older = {**first["next"], "findings": [*first["next"]["findings"], gone]}
    _, diff = await _review_run(
        [*_files(), ("board/board.review.json", json.dumps(older).encode())]
    )
    assert diff is not None
    assert [f["title"] for f in diff["fixed"]] == ["J9 gone"]


async def test_a_waiver_in_the_review_file_finds_the_issue_and_is_carried_over():
    _, first = await _review_run(_files())
    assert first is not None
    issue = next(f for f in first["found"] if f["source"] == "issue")
    waiver = {
        "key": issue["key"],
        "source": "issue",
        "pins": issue["pins"],
        "title": "L2 is on the output rail",
        "reason": "intended",
        "by": "tm",
        "date": "2026-11-15T00:00:00Z",
    }
    saved = json.dumps({**first["next"], "waivers": [waiver]}).encode()
    _, diff = await _review_run([*_files(), ("board/board.review.json", saved)])
    assert diff is not None
    assert [(h["id"], h["index"], h["lapsed_pins"]) for h in diff["waived"]] == [("h1", 0, [])]
    assert [w["reason"] for w in diff["next"]["waivers"]] == ["intended"]


async def test_an_unreadable_review_file_is_a_note_not_an_error():
    names, diff = await _review_run([*_files(), ("board/board.review.json", b"{oops")])
    assert diff is not None
    assert names[-1] == "result" and diff["note"] == "unreadable"


async def test_a_debug_run_ignores_the_review_file():
    names, diff = await _review_run([*_files(), ("board/board.review.json", b"{}")], mode="debug")
    assert diff is None and names[-1] == "result"


async def test_japanese_changes_only_the_write_up_and_ask_prompts():
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels(), language="ja"
    )
    systems: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        systems.append(system)
        return "1. L2 tied to VOUT."

    async def structure(system: str, user: str) -> Analysis[Claim]:
        systems.append(system)
        return Analysis[Claim](hypotheses=[], open_questions=[], glossary=[])

    await _collect(prepared, service.Model(diagnose=diagnose, structure=structure))
    assert systems[0] == prompt.DIAGNOSE
    assert systems[1].startswith(prompt.STRUCTURE) and "Japanese" in systems[1]
    assert prompt.in_language(prompt.STRUCTURE, "en") == prompt.STRUCTURE


async def test_review_lists_the_power_tree_with_the_users_battery():
    prepared = await service.prepare(
        _files(),
        "",
        [],
        FakeKicad(),
        FakeDatasheets(),
        FakeSpiceModels(),
        "review",
        battery=(3.2, 3.6),
    )
    tree = prepared.summary.power
    assert tree is not None and tree.battery_override
    users: list[str] = []

    async def diagnose(system: str, user: str) -> str:
        users.append(user)
        return "No issues found."

    async def structure(system: str, user: str) -> Analysis[Claim]:
        return Analysis[Claim](hypotheses=[], open_questions=[], glossary=[])

    events = await _collect(prepared, service.Model(diagnose=diagnose, structure=structure))
    assert events[0][1]["power"]["battery_override"] is True
    assert "## Power tree (built from the netlist; inferred voltages marked)" in users[0]
