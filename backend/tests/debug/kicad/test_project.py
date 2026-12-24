"""The uploaded KiCad project (``project``): which files are kept, the root
sheet, and the sub-sheets that are missing."""

import pytest

from app.core.errors import BadRequestError
from app.features.debug.kicad.project import load_project, missing_sheets, normalize_paths
from tests.debug.fakes import SUB_SCH, _files


def test_load_project_strips_the_folder_and_finds_the_root():
    project = load_project(_files())
    assert project.root == "board.kicad_sch"
    assert set(project.files) == {"board.kicad_pro", "board.kicad_sch", "power.kicad_sch"}
    assert project.name == "board"


def test_missing_sub_sheet_is_named():
    files = [f for f in _files() if "power" not in f[0]]
    with pytest.raises(BadRequestError, match="power.kicad_sch"):
        load_project(files)


def test_single_sheet_without_project_file_is_its_own_root():
    assert load_project([("flat.kicad_sch", SUB_SCH)]).root == "flat.kicad_sch"


def test_several_sheets_without_project_file_is_refused():
    with pytest.raises(BadRequestError, match="root sheet is unknown"):
        load_project([("a.kicad_sch", SUB_SCH), ("b.kicad_sch", SUB_SCH)])


def test_paths_that_escape_the_folder_are_refused():
    with pytest.raises(BadRequestError, match="Unsafe"):
        normalize_paths([("../etc/x.kicad_sch", SUB_SCH)])


def test_spice_model_files_and_the_board_are_kept_and_other_files_dropped():
    files = normalize_paths(
        [
            ("b/board.kicad_sch", SUB_SCH),
            ("b/spice/U1.LIB", b".subckt U1 1 2\n.ends"),
            ("b/board.kicad_pcb", b"(kicad_pcb)"),
            ("b/board.kicad_prl", b"{}"),
        ]
    )
    assert set(files) == {"board.kicad_sch", "spice/U1.LIB", "board.kicad_pcb"}


def test_the_board_is_the_one_named_after_the_root_sheet():
    assert load_project(_files()).board is None
    with_board = load_project([*_files(), ("board/board.kicad_pcb", b"(kicad_pcb)")])
    assert with_board.board == "board.kicad_pcb"
    other = load_project([*_files(), ("board/old.kicad_pcb", b"(kicad_pcb)")])
    assert other.board is None


def test_model_files_without_a_sheet_are_refused():
    with pytest.raises(BadRequestError, match="No .kicad_sch"):
        normalize_paths([("U1.lib", b".subckt U1 1 2\n.ends")])


def test_sub_sheets_in_subfolders_resolve_relative_to_their_parent():
    root = b'(kicad_sch (sheet (property "Sheetfile" "sub/a.kicad_sch")))'
    nested = b'(kicad_sch (sheet (property "Sheetfile" "b.kicad_sch")))'
    files = {"r.kicad_sch": root, "sub/a.kicad_sch": nested}
    assert missing_sheets(files, "r.kicad_sch") == ["sub/b.kicad_sch"]
