"""The replay of a recorded run (``replay``). kicad-cli and the model are
faked."""

import pathlib

import pytest

from app.features.debug import service
from app.features.debug.analysis import evidence, record, replay
from tests.debug.fakes import (
    FakeDatasheets,
    FakeKicad,
    FakeSpiceModels,
    _diagnose,
    _files,
    _structure,
)


async def _recorded_run(folder: pathlib.Path) -> pathlib.Path:
    """A faked run recorded to ``folder``; the record's path."""
    recorder = record.FileRecorder(folder, record.new_run_id())
    prepared = await service.prepare(
        _files(), "Dead board", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    async for _ in service.stream(
        prepared, service.Model(_diagnose, _structure), recorder=recorder
    ):
        pass
    return recorder.path


async def test_a_replayed_record_matches_its_result(tmp_path):
    lines = record.load(await _recorded_run(tmp_path))
    r = replay.replay(lines)
    assert r.unchanged
    sent = next(line["data"]["data"] for line in lines if line["data"].get("event") == "result")
    assert r.result.model_dump(mode="json") == sent
    # The fixture's result has a diagram and a downgraded claim (m2 was never
    # measured), so both made the round trip.
    assert r.result.diagrams and r.result.hypotheses[0].claims[2].downgraded


async def test_a_replay_names_the_claims_a_changed_checker_labels_differently(
    tmp_path, monkeypatch
):
    lines = record.load(await _recorded_run(tmp_path))
    # A stricter checker: no pin function resolves any more.
    real = evidence._cite_failure
    monkeypatch.setattr(
        evidence,
        "_cite_failure",
        lambda cite, ctx: (
            "pin functions are off" if cite.kind == "pin_function" else real(cite, ctx)
        ),
    )
    r = replay.replay(lines)
    assert [(c.where, c.before) for c in r.claims] == [("h1 claim 2", "datasheet")]
    assert r.claims[0].after == "none (downgraded from datasheet: pin functions are off)"
    assert not r.problems_added and not r.problems_removed


async def test_a_run_cut_off_before_its_result_cant_be_replayed(tmp_path):
    lines = [line for line in record.load(await _recorded_run(tmp_path)) if line["kind"] != "event"]
    with pytest.raises(ValueError, match="no event line"):
        replay.replay(lines)
