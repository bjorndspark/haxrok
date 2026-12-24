"""What the other modules share: the evidence labels, modes, languages and
severities, and ``_Strict``, the base of the model-output types."""

from typing import Literal

from pydantic import BaseModel, ConfigDict

Evidence = Literal["schematic", "erc", "board", "datasheet", "reference", "measurement", "none"]
"""schematic: the netlist. erc: a KiCad ERC entry. board: a KiCad DRC entry or
a layout fact the backend computed from the ``.kicad_pcb`` (``layout.py``),
when the user sent the board. datasheet: a fact read from
the part's datasheet (a pin, a limit, its typical application), or the
hand-written pin table where there's none. reference: a manufacturer
reference note or a value the backend calculated with a datasheet formula
(``reference.py``). measurement: a value
the user entered. none: no direct evidence."""

Mode = Literal["debug", "review"]
"""debug: find the schematic cause of bench symptoms. review: look for design
mistakes before the board is ordered; there are no symptoms, only optional
notes on what the board is for."""

Language = Literal["en", "ja"]
"""The language the user reads the answer in. Only the model's prose
follows it; ids, refs, nets and the backend's own check text stay as they are."""

Severity = Literal["will_fail", "may_fail", "improve"]
"""Review mode only. will_fail: the board won't work as drawn. may_fail: it
fails under some conditions (a supply, a load, a tolerance). improve: works,
but a cheap change makes it more robust."""

CiteKind = Literal[
    "pin_on_net",
    "pin_name",
    "erc",
    "drc",
    "layout",
    "pin_function",
    "datasheet",
    "reference",
    "measurement",
]

# Which citation kinds back which evidence label. pin_name is the pin's name
# as the netlist gives it (U2.9 is "L2"); pin_function is what the pin does,
# from the datasheet or the hand-written pin table; datasheet is a limit or
# typical-application fact read from a datasheet ("ds3"); drc is a KiCad DRC
# entry ("drc-2") and layout a layout fact ("pl1").
EVIDENCE_CITE_KINDS: dict[Evidence, frozenset[CiteKind]] = {
    "schematic": frozenset({"pin_on_net", "pin_name"}),
    "erc": frozenset({"erc"}),
    "board": frozenset({"drc", "layout"}),
    "datasheet": frozenset({"pin_function", "datasheet"}),
    "reference": frozenset({"reference"}),
    "measurement": frozenset({"measurement"}),
    "none": frozenset(),
}


class _Strict(BaseModel):
    """Base for model-output types: unknown fields are an error, and the
    generated JSON schema says ``additionalProperties: false``."""

    model_config = ConfigDict(extra="forbid")
