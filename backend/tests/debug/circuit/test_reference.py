"""The reference design notes (``reference``)."""

from tests.debug.fakes import _design


def test_ch340_notes_are_found():
    from app.features.debug.circuit import reference

    design = _design({"U1": ("CH340C", "Interface_USB:CH340C")}, {"+5V": ["U1.16(VCC)"]})
    notes = reference.lookup(design)
    assert len(notes) >= 4 and any("no series" in n.text for n in notes)
