"""The design summary (the first SSE event) and what it lists."""

from typing import Literal

from pydantic import BaseModel, Field

from app.features.debug.schemas.power import PowerTree
from app.features.debug.schemas.vocabulary import Mode


class IcSummary(BaseModel):
    ref: str
    value: str
    footprint: str
    pin_data: bool


class DatasheetStatus(BaseModel):
    """Whether one IC's datasheet PDF was found (``datasheet.find``). Found
    PDFs are kept on disk by part number, so a later run reads them from
    there."""

    ref: str
    value: str
    status: Literal["found", "not_found", "skipped"]
    source: Literal["schematic", "lcsc"] | None = Field(
        None, description="Where the PDF came from: the schematic's URL or LCSC's listing."
    )
    url: str | None = Field(None, description="The PDF's URL; None unless found.")
    part_number: str | None = Field(None, description="The LCSC number or MPN, if any.")
    reason: str = Field("", description="Why not found or skipped, in a few words.")
    # The PDF on the server, for the extraction step. Not sent to the browser.
    path: str = Field("", exclude=True)


class SpiceModelStatus(BaseModel):
    """One IC's SPICE model and which simulator it's written for
    (``spice/models.py``). ``ngspice`` is a guess from the text's syntax;
    ``none`` means no model was found, ``skipped`` that nothing could be
    looked up."""

    ref: str
    value: str
    status: Literal["ngspice", "pspice", "ltspice", "encrypted", "none", "skipped"]
    source: Literal["upload", "web"] | None = Field(
        None,
        description="Where the model came from: the uploaded file the symbol's Sim.Library "
        "names, or a model link on the part's product page.",
    )
    url: str | None = Field(None, description="The model's download URL; None unless from the web.")
    file: str | None = Field(None, description="The model file's name.")
    subckt: str | None = Field(None, description="The subcircuit or model name to use.")
    part_number: str | None = Field(None, description="The MPN looked up, if any.")
    reason: str = Field(
        "", description="Why none or skipped, or a note on the model used, in a few words."
    )
    loads: bool | None = Field(
        None,
        description="Whether the subcircuit loads in ngspice (in its PSpice or LTspice "
        "compatibility mode); None when nothing was checked or ngspice isn't installed. "
        "A failure's ngspice error is in reason.",
    )
    # The kept model file on the server, for the simulation step; "" for an
    # uploaded one, which isn't kept. Not sent to the browser.
    path: str = Field("", exclude=True)


class ErcEntry(BaseModel):
    """One KiCad ERC violation. ``id`` is what claims cite."""

    id: str
    sheet: str
    rule: str
    severity: str
    message: str
    items: list[str]
    # The items' schematic uuids, to find a label the entry names. Not sent
    # to the browser.
    uuids: list[str] = Field(default_factory=list, exclude=True)


class DrcEntry(BaseModel):
    """One KiCad DRC finding on the board: schematic parity, an unconnected
    item, or an electrical violation (``design.parse_drc``). Claims cite it
    by id (``drc-3``)."""

    id: str
    rule: str
    severity: str
    message: str
    items: list[str]


class BoardStatus(BaseModel):
    """The board the user sent (opt-in), and whether DRC ran on it."""

    file: str = Field(description="The .kicad_pcb, relative to the project folder.")
    skipped: str = Field(
        "", description="Why DRC didn't run (a board saved by a newer KiCad); empty when it ran."
    )


class LayoutFact(BaseModel):
    """A fact the backend computed from the ``.kicad_pcb`` (``layout.py``),
    judged against a fixed limit: a supply pin's copper path to its nearest
    decoupling capacitor (over 5 mm), a rail's narrowest track against
    IPC-2221's width for its known load at 10 °C rise, or the ground fill
    under a switching regulator and its inductor on the adjacent layer.
    Verified, not the model's; ``flagged`` means past the limit, which
    reads "may fail, not verified": the limit is a rule of thumb."""

    id: str = Field(description='"pl1", "pl2", …')
    kind: Literal["decoupling", "track_width", "ground_zone"]
    refs: list[str] = Field(description="The parts it is about.")
    pins: list[str] = Field(description="The pins it is about, as REF.PIN.")
    net: str
    value: float | None = Field(description="The number it found; None when unknown.")
    limit: float | None = Field(description="What ``value`` is judged against.")
    unit: str = Field(description='"mm" or "%".')
    flagged: bool
    text: str


class WiringFix(BaseModel):
    """The rewiring a wiring rule finds unambiguous (plan 006 step 3):
    ``pins`` leave ``leaves`` and join ``joins``, a net of their own when
    ``new_net``. The backend's, never the model's: the vendor-model
    simulations run the board with it as well as as built."""

    pins: list[str] = Field(description="REF.PIN refs that move, the finding's pin first.")
    leaves: str
    joins: str
    new_net: bool
    text: str


class WiringFinding(BaseModel):
    """A pin wired against its role, found by ``roles.check`` (or
    ``pins.check_pinout``) before the model runs. Verified: it follows from
    the netlist and the pins' roles (datasheet, pin table or pin name)
    alone. ``id`` (wf1, …) is how the model's input names it."""

    id: str
    pin: str = Field(description="REF.PIN, e.g. U2.9.")
    pin_name: str = Field(description="The datasheet's pin name, e.g. L2.")
    net: str
    conflicts: list[str] = Field(description="REF.PIN refs on the net that shouldn't be.")
    inductors: list[str] = Field(description="Inductor pins on the net, which belong there.")
    nets: list[str] = Field(description="Every net the text names, for the browser to mark.")
    text: str
    fix: WiringFix | None = Field(
        default=None, description="The unambiguous rewiring, when the rule gives one."
    )


class PinWarning(BaseModel):
    """A transistor whose symbol pin order breaks the common SOT-23 pinout,
    found by ``pins.check_convention``. Unverified: a convention, not the
    part's datasheet. ``id`` (pw1, …) is how the model's input names it."""

    id: str
    ref: str
    pins: list[str] = Field(description="REF.PIN refs whose net would land on another pad.")
    nets: list[str] = Field(description="Every net the text names, for the browser to mark.")
    text: str


class ReferenceNote(BaseModel):
    """A fact from a manufacturer's reference design, datasheet or app note
    (``reference.REFERENCES``). ``id`` (rd1, …) is what claims cite."""

    id: str
    part: str
    source: str
    text: str


class Calculation(BaseModel):
    """A value or wiring check the backend computed from the netlist
    (``circuit.calculations``): a regulator's output or headroom, a charge current, an LED
    current, an I²C pull-up, an RC delay, a divider, USB-C CC pull-downs,
    supply decoupling, a UART's TX/RX wiring, a regulator's enable or an
    STM32's BOOT0, a pull-up above an IC's supply, an IC pin's rail against
    its datasheet limits (``voltage.check``, once the datasheets are read), a
    microcontroller pin against its datasheet's pin rules (``mcu.check``), a
    capacitor's voltage or a resistor's power against its rating
    (``ratings.check``), the order an IC's supplies come up in against its
    datasheet's (``sequencing.check``), a connector's signal lines with no
    ESD part before an IC pin (``esd.check``, never flagged).
    Verified, not the model's.
    ``flagged`` means the netlist as drawn contradicts itself or misses what
    every such circuit needs (+3V3 set to 0.73 V, an I²C line with no
    pull-up, CC1 and CC2 sharing one resistor, a supply rail with no
    capacitor, TX wired to TX, an enable pin on its own output, a BOOT0 with
    no path to ground, a pin on a rail above its absolute maximum, a
    strapping pin tied to the wrong boot level, a capacitor on a rail above
    its rated voltage, a resistor dissipating above its rated power, a
    supply the wiring brings up after one the datasheet needs after it)."""

    id: str
    kind: Literal[
        "regulator_output",
        "charge_current",
        "led_current",
        "i2c_pullup",
        "rc_delay",
        "divider",
        "usb_cc",
        "decoupling",
        "dropout",
        "uart",
        "enable_pin",
        "overvoltage_pullup",
        "pin_voltage",
        "mcu_pin",
        "part_rating",
        "rail_order",
        "connector_esd",
    ]
    ic: str = Field(
        description="The IC, or the part a part_rating or the connector a connector_esd is about."
    )
    pins: list[str] = Field(description="REF.PIN of the IC pin and the resistors used.")
    value: float | None = Field(description="None when the thing to measure is missing.")
    unit: str
    expected: float | None = Field(description="The value the net name promises, if any.")
    flagged: bool
    text: str


class Symptom(BaseModel):
    id: str
    text: str


class Measurement(BaseModel):
    """A bench value the user entered. ``context`` is the confirm step it
    answers, as text, since the model doesn't see earlier runs."""

    id: str
    step_id: str | None
    context: str | None
    value: str


class DatasheetLine(BaseModel):
    """A fact read from a datasheet (ds1, …) or a deviation from its typical
    application (dv1, …), as cited by a claim with ``datasheet`` evidence."""

    id: str
    ref: str = Field(description="The IC whose datasheet it comes from.")
    page: int = Field(description="The datasheet page that says so.")
    text: str


class DatasheetReadFailure(BaseModel):
    """An IC whose datasheet was found but couldn't be read."""

    ref: str
    reason: str


class DesignSummary(BaseModel):
    """Parsed input, shown before the model call: lets the user check the
    parse, and shows which ICs have pin data."""

    mode: Mode
    project: str
    sheets: int
    parts: int
    nets: int
    ics: list[IcSummary]
    # Defaults to empty: /ask-result gets summaries back from the browser,
    # including runs from before datasheets were looked up.
    datasheets: list[DatasheetStatus] = Field(
        default_factory=list, description="One per IC, in the order of ``ics``."
    )
    spice_models: list[SpiceModelStatus] = Field(
        default_factory=list, description="One per IC, in the order of ``ics``."
    )
    erc: list[ErcEntry]
    # None when no board was sent; defaults so /ask-result takes summaries
    # from before the board could be sent.
    board: BoardStatus | None = None
    drc: list[DrcEntry] = Field(default_factory=list)
    layout: list[LayoutFact] = Field(
        default_factory=list,
        description="Layout facts from the board, before the datasheets' current budgets.",
    )
    wiring: list[WiringFinding]
    pin_warnings: list[PinWarning]
    references: list[ReferenceNote]
    calculations: list[Calculation]
    symptoms: list[Symptom] = Field(
        description="Bench symptoms; in review mode, the user's notes on what the board is for."
    )
    measurements: list[Measurement]
    # Filled from the datasheet_facts event once the datasheets are read;
    # the browser merges it into the summary, so /ask-result gets it back.
    datasheet_facts: list[DatasheetLine] = Field(default_factory=list)
    deviations: list[DatasheetLine] = Field(default_factory=list)
    run_id: str = Field(
        default="",
        description="The run's record (data/runs/<run_id>.jsonl); empty when it isn't recorded.",
    )
    datasheet_failures: list[DatasheetReadFailure] = Field(default_factory=list)
    # Built from the netlist; rebuilt with the datasheet facts and sent in
    # the datasheet_facts event. None in runs from before it existed.
    power: PowerTree | None = None
