"""What the server saves in data/ belongs to the owner of data/, not to root
(``app.core.owner``), and docker-entrypoint.sh hands over what an earlier
version left to root. Changing an owner takes root, which the backend
container has and CI doesn't."""

import os
import subprocess
from pathlib import Path

import pytest

from app.core.owner import match_parent_owner
from app.features.debug.analysis.record import FileRecorder
from app.features.debug.datasheets.datasheet import DatasheetStore
from app.features.debug.spice.models import SpiceModelStore

USER = (1234, 1235)
ENTRYPOINT = Path(__file__).resolve().parents[1] / "docker-entrypoint.sh"

needs_root = pytest.mark.skipif(os.geteuid() != 0, reason="only root can change an owner")


def _owners(folder: Path) -> dict[str, tuple[int, int]]:
    return {
        str(p.relative_to(folder)): (p.lstat().st_uid, p.lstat().st_gid) for p in folder.rglob("*")
    }


@pytest.fixture
def data(tmp_path: Path) -> Path:
    """A data/ folder that a user other than root owns."""
    folder = tmp_path / "data"
    folder.mkdir()
    os.chown(folder, *USER)
    return folder


@needs_root
def test_the_stores_and_the_record_save_as_the_owner_of_data(data):
    DatasheetStore(data / "datasheets").put("lcsc-C1", b"%PDF", "lcsc", "https://x/a.pdf")
    SpiceModelStore(data / "models").put("lcsc-C1", [("a.lib", b"* a")], "https://x/a.lib")
    FileRecorder(data / "runs", "r1").append("input", {})
    owners = _owners(data)
    assert set(owners) == {
        "datasheets",
        "datasheets/lcsc-C1.pdf",
        "datasheets/lcsc-C1.json",
        "models",
        "models/lcsc-C1",
        "models/lcsc-C1/a.lib",
        "models/lcsc-C1/record.json",
        "runs",
        "runs/r1.jsonl",
    }
    assert set(owners.values()) == {USER}


@needs_root
def test_the_entrypoint_hands_over_what_root_saved_earlier(data, tmp_path):
    outside = tmp_path / "outside"
    outside.write_text("")
    for name in ("datasheets", "models/lcsc-C1", "runs", "other"):
        (data / name).mkdir(parents=True)
    (data / "models/lcsc-C1/a.lib").write_text("")
    (data / "models/link").symlink_to(outside)
    subprocess.run(["sh", str(ENTRYPOINT), "true"], cwd=tmp_path, env={}, check=True)
    owners = _owners(data)
    assert owners.pop("other") == (0, 0)
    assert set(owners.values()) == {USER}
    assert outside.stat().st_uid == 0


@needs_root
def test_each_folder_made_on_the_way_gets_the_owner(data):
    DatasheetStore(data / "cache/sheets").put("lcsc-C1", b"%PDF", "lcsc", "https://x/a.pdf")
    assert set(_owners(data).values()) == {USER}


@needs_root
def test_the_entrypoint_follows_the_settings_inside_data_only(data, tmp_path):
    for folder in (data / "cache/sheets", data / "models", tmp_path / "elsewhere"):
        folder.mkdir(parents=True)
    env = {
        "DATASHEET_DIR": "data/cache/sheets",
        "SPICE_MODEL_DIR": str(data / "models"),
        "DEBUG_RUN_DIR": "data/../elsewhere",
    }
    subprocess.run(["sh", str(ENTRYPOINT), "true"], cwd=tmp_path, env=env, check=True)
    owners = _owners(data)
    assert (owners["cache/sheets"], owners["models"]) == (USER, USER)
    assert (tmp_path / "elsewhere").stat().st_uid == 0


def test_an_owner_that_cant_be_changed_is_no_error(tmp_path, monkeypatch):
    def refuse(*args: object, **kwargs: object) -> None:
        raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chown", refuse)
    match_parent_owner(tmp_path / "missing")
    (tmp_path / "a").write_text("")
    match_parent_owner(tmp_path / "a")
