"""What the user reads when DRC was skipped (``cli.skip_reason``)."""

from app.features.debug.kicad.cli import skip_reason


def test_a_board_kicad_cant_load_names_the_kicad_that_saved_it():
    board = (
        b'(kicad_pcb\n\t(version 20260206)\n\t(generator "pcbnew")\n\t(generator_version "10.0")'
    )
    error = "kicad-cli couldn't read the board. If it was saved by a newer KiCad ..."
    assert skip_reason(board, error).startswith("The board was saved by KiCad 10.0, which")
    timeout = "kicad-cli took longer than 60 s on this project."
    assert (
        skip_reason(board, timeout) == f"DRC was skipped and the run is schematic-only: {timeout}"
    )
