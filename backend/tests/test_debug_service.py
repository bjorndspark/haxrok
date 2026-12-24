"""Debug feature, end to end below the model: the upload checks, the pin
table, the service's event stream and the /debug/analyze route.

kicad-cli and the model are faked.
"""

import dataclasses
import hashlib
import json
import pathlib
from collections.abc import Sequence
from datetime import UTC, datetime

import pytest

from app.core.clock import FakeClock, SystemClock, set_clock
from app.core.config import settings
from app.core.errors import BadRequestError, UpstreamError
from app.features.debug import diagram, evidence, prompt, record, replay, router, service
from app.features.debug.calc import lookup as calc_lookup
from app.features.debug.circuit import pins
from app.features.debug.evidence import EvidenceContext
from app.features.debug.facts import DatasheetReading, FactReader
from app.features.debug.kicad.cli import KicadOutput
from app.features.debug.kicad.design import Design, Label, Node, Part, parse_labels, parse_netlist
from app.features.debug.kicad.project import Project, load_project, missing_sheets, normalize_paths
from app.features.debug.pdf import Page
from app.features.debug.prompt import number_symptoms
from app.features.debug.schemas import (
    Analysis,
    AppPart,
    BoardStatus,
    Calculation,
    CheckedClaim,
    Cite,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    ErcEntry,
    Fix,
    Hypothesis,
    LimitFact,
    MeasurementInput,
    Mode,
    PinFact,
    SpiceModelStatus,
)
from app.features.debug.spice import Log, Run

ROOT_SCH = b'(kicad_sch (version 20231120)\n (sheet (property "Sheetfile" "power.kicad_sch"))\n)'
SUB_SCH = b"(kicad_sch (version 20231120))"

NETLIST = """(export (version "E")
  (components
    (comp (ref "U2") (value "TPS63070RNMR") (footprint "VQFN-15")
      (libsource (lib "TPS63070RNMR") (part "TPS63070RNMR") (description "")))
    (comp (ref "U9") (value "LM358") (footprint "SOIC-8")
      (libsource (lib "Amplifier") (part "LM358") (description "")))
    (comp (ref "L1") (value "1u5") (footprint "L_1210")
      (libsource (lib "Device") (part "L") (description ""))))
  (nets
    (net (code "1") (name "+3V3")
      (node (ref "L1") (pin "2") (pintype "passive"))
      (node (ref "U2") (pin "7") (pinfunction "VOUT") (pintype "output"))
      (node (ref "U2") (pin "9") (pinfunction "L2") (pintype "passive")))
    (net (code "2") (name "/Power/SW1")
      (node (ref "L1") (pin "1") (pintype "passive"))
      (node (ref "U2") (pin "11") (pinfunction "L1") (pintype "passive")))))
"""

# The same power stage wired as intended: L2 on its own net with the
# inductor and a test point, VOUT on +3V3.
FIXED_NETLIST = """(export (version "E")
  (components
    (comp (ref "U2") (value "TPS63070RNMR") (footprint "VQFN-15")
      (libsource (lib "TPS63070RNMR") (part "TPS63070RNMR") (description "")))
    (comp (ref "L1") (value "1u5") (footprint "L_1210")
      (libsource (lib "Device") (part "L") (description ""))))
  (nets
    (net (code "1") (name "+3V3")
      (node (ref "U2") (pin "7") (pinfunction "VOUT") (pintype "output")))
    (net (code "2") (name "/Power/SW1")
      (node (ref "L1") (pin "1") (pintype "passive"))
      (node (ref "U2") (pin "11") (pinfunction "L1") (pintype "passive")))
    (net (code "3") (name "/Power/SW2")
      (node (ref "L1") (pin "2") (pintype "passive"))
      (node (ref "TP9") (pin "1") (pintype "passive"))
      (node (ref "U2") (pin "9") (pinfunction "L2") (pintype "passive")))))
"""

ERC = json.dumps(
    {
        "sheets": [
            {
                "path": "/Power/",
                "violations": [
                    {
                        "type": "multiple_net_names",
                        "severity": "warning",
                        "description": "Both +3V3 and SW2 are attached to the same items",
                        "items": [{"description": "Label 'SW2'"}],
                    }
                ],
            }
        ]
    }
)


class FakeKicad:
    """Returns the fixed netlist and ERC, and ``drc`` (with ``skipped``) as
    the DRC when the project has a board."""

    def __init__(self, drc: str = "", skipped: str = "") -> None:
        self.projects: list[Project] = []
        self.drc, self.skipped = drc, skipped

    async def export(self, project: Project) -> KicadOutput:
        self.projects.append(project)
        if not project.board:
            return KicadOutput(netlist=NETLIST, erc=ERC)
        return KicadOutput(netlist=NETLIST, erc=ERC, drc=self.drc, drc_skipped=self.skipped)


class FakeDatasheets:
    """Finds no datasheet and touches no network; records which parts it
    was asked about."""

    def __init__(self, *_: object) -> None:
        self.asked: list[list[str]] = []

    async def find(self, parts: Sequence[Part]) -> list[DatasheetStatus]:
        self.asked.append([p.ref for p in parts])
        return [
            DatasheetStatus(ref=p.ref, value=p.value, status="not_found", reason="faked")
            for p in parts
        ]


class FakeSpiceModels:
    """Finds no model and touches no network; records what it was given."""

    def __init__(self, *_: object) -> None:
        self.asked: list[tuple[list[str], list[str], str]] = []

    async def find(
        self,
        parts: Sequence[Part],
        datasheets: Sequence[DatasheetStatus],
        files: dict[str, bytes],
        root: str,
    ) -> list[SpiceModelStatus]:
        self.asked.append(([p.ref for p in parts], [d.ref for d in datasheets], root))
        return [
            SpiceModelStatus(ref=p.ref, value=p.value, status="none", reason="faked") for p in parts
        ]


def _files() -> list[tuple[str, bytes]]:
    return [
        ("board/board.kicad_pro", b"{}"),
        ("board/board.kicad_sch", ROOT_SCH),
        ("board/power.kicad_sch", SUB_SCH),
    ]


def _analysis() -> Analysis[Claim]:
    return Analysis[Claim](
        hypotheses=[
            Hypothesis[Claim](
                id="h1",
                rank=1,
                severity=None,
                title="L2 is on the output rail",
                summary="s",
                claims=[
                    Claim(
                        text="U2.9 (L2) is on +3V3.",
                        evidence="schematic",
                        cites=[Cite(kind="pin_on_net", pin="U2.9", net="+3V3", id=None)],
                    ),
                    Claim(
                        text="U2.9 is the output-side inductor connection.",
                        evidence="datasheet",
                        cites=[Cite(kind="pin_function", pin="U2.9", net=None, id=None)],
                    ),
                    Claim(
                        text="It reads 0 ohm.",
                        evidence="measurement",
                        cites=[Cite(kind="measurement", pin=None, net=None, id="m2")],
                    ),
                ],
                explains=["s1"],
                does_not_explain=[],
                confirm=[],
                fix=Fix(schematic=[], rework=[]),
            )
        ],
        open_questions=[],
        glossary=[],
    )


async def _collect(prepared: service.Prepared, model: service.Model) -> list[tuple[str, dict]]:
    return [(e["event"], json.loads(e["data"])) async for e in service.stream(prepared, model)]


async def _diagnose(system: str, user: str) -> str:
    return "1. L2 tied to VOUT."


async def _structure(system: str, user: str) -> Analysis[Claim]:
    return _analysis()


# --- upload -----------------------------------------------------------------------------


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


def test_symptoms_are_numbered_by_line():
    symptoms = number_symptoms("- Fails on battery\n\n* Works on USB 5 V \n")
    assert [(s.id, s.text) for s in symptoms] == [
        ("s1", "Fails on battery"),
        ("s2", "Works on USB 5 V"),
    ]


# --- pin table ----------------------------------------------------------------------------


def test_pin_lookup_covers_known_ics_and_names_the_rest():
    lookup = pins.lookup(parse_netlist(NETLIST))
    assert [(ic.ref, ic.pin_data) for ic in lookup.ics] == [("U2", True), ("U9", False)]
    assert lookup.pin_refs == {"U2.7", "U2.9", "U2.11"}
    assert "U2.9 L2: Inductor connection" in lookup.text
    assert "No pin table for: U9." in lookup.text


def test_inductor_pin_on_the_output_rail_is_a_finding():
    lookup = pins.lookup(parse_netlist(NETLIST))
    [finding] = lookup.findings
    assert (finding.id, finding.pin, finding.pin_name) == ("wf1", "U2.9", "L2")
    assert finding.net == "+3V3"
    assert finding.conflicts == ["U2.7"]
    assert finding.inductors == ["L1.2"]
    assert finding.nets == ["+3V3"]
    assert "U2.7(VOUT)" in finding.text
    assert "wf1: U2.9 (L2) is an inductor connection" in pins.format_findings(lookup.findings)


def test_inductor_pins_wired_to_their_inductor_are_quiet():
    lookup = pins.lookup(parse_netlist(FIXED_NETLIST))
    assert lookup.findings == []
    assert pins.format_findings([]).startswith("(none")


def test_inductor_pin_without_an_inductor_is_a_finding():
    no_inductor = NETLIST.replace('(node (ref "L1") (pin "1") (pintype "passive"))', "")
    findings = pins.lookup(parse_netlist(no_inductor)).findings
    assert [f.pin for f in findings] == ["U2.9", "U2.11"]
    assert "no inductor" in findings[1].text


# A second SW2 label dropped on VOUT: KiCad merges L2 into +3V3 and the
# netlist keeps only the power net's name. The ERC entry names the label.
POWER_SCH = b"""(kicad_sch (version 20231120)
  (label "SW2" (at 116.84 44.45 0) (uuid "aaaa"))
  (label "SW2" (at 116.84 48.26 0) (uuid "bbbb"))
  (global_label "SW2" (at 10 10 0) (uuid "cccc"))
)"""


def _merged(sheet: str, label: str, uuid: str) -> ErcEntry:
    return ErcEntry(
        id="erc-3",
        sheet=sheet,
        rule="multiple_net_names",
        severity="warning",
        message=f"Both +3V3 and {label} are attached to the same items; "
        "+3V3 will be used in the netlist",
        items=["Symbol #PWR35 Pin 1 [Power input, Line]", f"Label '{label}'"],
        uuids=["pwr", uuid],
    )


def _on_sheet(netlist: str, sheet: str) -> Design:
    design = parse_netlist(netlist)
    design.parts["U2"] = Part("U2", "TPS63070RNMR", "", "VQFN-15", sheet)
    return design


def test_parse_labels_reads_every_kind_with_position_and_uuid():
    labels = parse_labels({"power.kicad_sch": POWER_SCH, "board.kicad_pro": b"{}"})
    assert labels[0] == Label("SW2", "label", "power.kicad_sch", 116.84, 44.45, "aaaa")
    assert [(lb.kind, lb.uuid) for lb in labels] == [
        ("label", "aaaa"),
        ("label", "bbbb"),
        ("global_label", "cccc"),
    ]


def test_parse_netlist_keeps_the_sheet_path():
    netlist = NETLIST.replace(
        '(footprint "VQFN-15")', '(footprint "VQFN-15") (sheetpath (names "/Power/"))'
    )
    assert parse_netlist(netlist).parts["U2"].sheet == "/Power/"


def test_a_label_merged_into_the_shorted_net_is_named_as_the_cause():
    labels = parse_labels({"power.kicad_sch": POWER_SCH})
    erc = [_merged("/Power/", "SW2", "bbbb")]
    [finding] = pins.lookup(_on_sheet(NETLIST, "/Power/"), erc, labels).findings
    assert "erc-3 reports the SW2 label at (116.84, 48.26) mm on power.kicad_sch" in finding.text
    # Only the same-kind, same-sheet label joins it; the global one doesn't.
    assert "another SW2 label sits at (116.84, 44.45) mm" in finding.text
    assert "not the wiring" in finding.text


def test_label_causes_skip_other_sheets_and_unrelated_names():
    labels = parse_labels({"power.kicad_sch": POWER_SCH})
    elsewhere = [_merged("/IMU/", "SW2", "bbbb")]
    [finding] = pins.lookup(_on_sheet(NETLIST, "/Power/"), elsewhere, labels).findings
    assert "Likely cause" not in finding.text
    # Same sheet, but a label named after VDD rather than L2 is noise when
    # one named after the pin is there too.
    both = [_merged("/Power/", "IMU_VDD", "x"), _merged("/Power/", "SW_L2", "y")]
    [finding] = pins.lookup(_on_sheet(NETLIST, "/Power/"), both, labels).findings
    assert "SW_L2" in finding.text
    assert "IMU_VDD" not in finding.text


def test_erc_item_uuids_stay_on_the_server():
    assert "uuids" not in _merged("/Power/", "SW2", "bbbb").model_dump()


def test_diagram_shows_the_cited_ic_its_nets_and_the_flagged_pin():
    design = parse_netlist(NETLIST)
    findings = pins.lookup(design).findings
    [h] = [
        Hypothesis[CheckedClaim](
            **h.model_dump(exclude={"claims"}),
            claims=[CheckedClaim(**c.model_dump()) for c in h.claims],
        )
        for h in _analysis().hypotheses
    ]
    d = diagram.build(h, design, diagram.miswired_pins(findings, []))
    assert d is not None
    assert (d.ic, d.value) == ("U2", "TPS63070RNMR")
    # U2.7 isn't cited, but it is on the flagged pin's net, so it is shown.
    assert [(p.pin, p.name, p.flagged) for p in d.pins] == [
        ("U2.7", "VOUT", False),
        ("U2.9", "L2", True),
    ]
    [net] = d.nets
    assert net.name == "+3V3"
    assert [(m.pin, m.inductor) for m in net.members] == [("L1.2", True)]
    assert net.more == 0


def test_no_diagram_without_an_ic_pin():
    h = Hypothesis[CheckedClaim](
        id="h2",
        rank=2,
        severity=None,
        title="t",
        summary="s",
        claims=[CheckedClaim(text="The cable has no data wires.", evidence="none", cites=[])],
        explains=[],
        does_not_explain=[],
        confirm=[],
        fix=Fix(schematic=[], rework=[]),
    )
    assert diagram.build(h, parse_netlist(NETLIST), set()) is None


def test_pin_table_needs_the_right_package():
    entry = next(e for e in pins.PIN_TABLE if e.value_prefix == "TPS2121")
    assert entry.matches("TPS2121RUXR", "", "")
    assert not entry.matches("TPS2121YFP", "", "")


def _mosfet(
    names: tuple[str, str, str],
    footprint: str = "Package_TO_SOT_SMD:SOT-23",
    value: str = "AO3400A",
) -> Design:
    """A low-side switch whose symbol names pins 1-3 ``names``, wired by
    name: GATE to G, LOAD to D, GND to S."""
    by_name = {"G": "/GATE", "D": "/LOAD", "S": "GND"}
    return Design(
        parts={"Q1": Part("Q1", value, "Simulation_SPICE:NMOS", footprint)},
        nets={
            by_name[name[0]]: [Node("Q1", str(number), name)]
            for number, name in enumerate(names, start=1)
        },
    )


def test_mosfet_symbol_numbered_against_the_part_is_one_finding():
    lookup = pins.lookup(_mosfet(("D", "G", "S")))
    [finding] = lookup.findings
    assert (finding.pin, finding.pin_name, finding.net) == ("Q1.1", "G", "/LOAD")
    assert finding.conflicts == ["Q1.2", "Q1.3"]
    assert finding.nets == ["/LOAD", "/GATE", "GND"]
    assert "numbered 1=D, 2=G, 3=S, but the AO3400A is 1=G, 2=S, 3=D" in finding.text
    assert "net /GATE (drawn on G) lands on the S pad (Q1.2)" in finding.text
    assert {"Q1.1", "Q1.2", "Q1.3"} <= lookup.pin_refs
    assert lookup.ics == []  # a transistor isn't counted as an IC


def test_mosfet_check_is_quiet_on_a_matching_or_unnamed_symbol_or_other_package():
    assert pins.lookup(_mosfet(("G", "S", "D"))).findings == []
    assert pins.lookup(_mosfet(("GATE", "SOURCE", "DRAIN"))).findings == []
    unnamed = _mosfet(("D", "G", "S"))
    unnamed.nets = {net: [Node(n.ref, n.pin, "")] for net, [n] in unnamed.nets.items()}
    assert pins.lookup(Design(unnamed.parts, unnamed.nets)).findings == []
    assert pins.lookup(_mosfet(("D", "G", "S"), "SOT-23-6")).findings == []
    assert pins.lookup(_mosfet(("D", "G", "S"), "AO3400A:SOT95P280X125-3N")).findings


def test_every_sot23_mosfet_in_the_table_is_checked():
    for value in ("AO3400A", "AO3401A", "2N7002", "BSS138"):
        lookup = pins.lookup(_mosfet(("D", "G", "S"), value=value))
        assert [f.pin for f in lookup.findings] == ["Q1.1"], value
        assert lookup.warnings == [], value


def test_unknown_sot23_mosfet_in_another_order_is_an_unverified_warning():
    lookup = pins.lookup(_mosfet(("D", "G", "S"), value="SI2302"))
    assert lookup.findings == []
    [warning] = lookup.warnings
    assert (warning.id, warning.ref, warning.pins) == ("pw1", "Q1", ["Q1.1", "Q1.2", "Q1.3"])
    assert warning.nets == ["/LOAD", "/GATE", "GND"]
    assert "net /LOAD (drawn on D) would land on the G pad (Q1.1)" in warning.text
    assert "UNVERIFIED" in warning.text
    assert pins.format_warnings(lookup.warnings).startswith("pw1: Q1 (SI2302)")


def test_convention_warning_skips_the_usual_order_bipolars_and_other_packages():
    assert pins.lookup(_mosfet(("G", "S", "D"), value="SI2302")).warnings == []
    assert pins.lookup(_mosfet(("D", "G", "S"), "SOT-23-6", "SI2302")).warnings == []
    assert pins.lookup(_mosfet(("D", "G", "S"), "", "SI2302")).warnings == []
    bjt = Design(
        parts={"Q1": Part("Q1", "MMBT3904", "Device:Q_NPN_BEC", "SOT-23")},
        nets={f"/N{i}": [Node("Q1", str(i), name)] for i, name in enumerate("BEC", start=1)},
    )
    assert pins.lookup(bjt).warnings == []


def test_pin_warnings_reach_the_model_as_unverified():
    user = prompt.build_user_message(
        symptoms=[],
        measurements=[],
        netlist="",
        erc="",
        pin_table="",
        findings="",
        warnings="pw1: Q1 ...\n",
    )
    assert "## Pin warnings (UNVERIFIED" in user
    assert "pw1: Q1" in user


# --- spice ---------------------------------------------------------------------------------


def _rc_wrdata(netlist: str) -> str:
    """What ngspice's wrdata writes for the deck: the node of an ideal RC,
    from a rail that steps on at t = 0 (``DC v``) or ramps linearly from
    0 V (``PWL(0 0 T v)``)."""
    import math

    values: dict[str, float] = {}
    ramp = 0.0
    for row in netlist.splitlines():
        cols = row.split()
        if cols and cols[0] == "Vpull" and cols[3].startswith("PWL("):
            ramp, values["Vpull"] = float(cols[5]), float(cols[6].rstrip(")"))
        elif cols and cols[0] in {"Vpull", "Rpull", "Cbus"}:
            values[cols[0]] = float(cols[3] if cols[0] != "Vpull" else cols[4])
    v, tau = values["Vpull"], values["Rpull"] * values["Cbus"]

    def node(t: float) -> float:
        if not ramp:
            return v * (1 - math.exp(-t / tau))
        # A ramp at slope v/T lags by tau; after T the node settles from there.
        lagging = (v / ramp) * (min(t, ramp) - tau * (1 - math.exp(-min(t, ramp) / tau)))
        return v - (v - lagging) * math.exp(-max(0.0, t - ramp) / tau)

    stop = ramp + 5 * tau
    return "\n".join(f" {t:.6e}  {node(t):.6e}" for t in (i * stop / 200 for i in range(201)))


class FakeSpice:
    """Answers like ngspice for an RC deck, or with ``reply`` when given."""

    def __init__(self, reply: str | None = "rc", timeout_s: float | None = None) -> None:
        self.reply = reply
        self.decks: list[str] = []

    async def run(self, netlist: str) -> str | None:
        self.decks.append(netlist)
        return _rc_wrdata(netlist) if self.reply == "rc" else self.reply

    async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
        return None  # as if ngspice weren't installed

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        return None


def _vbus_i2c() -> Design:
    """SDA pulled up to VBUS (5 V) on an MCU and a sensor powered from +3V3;
    SCL pulled up to +3V3 as it should be."""
    return _design(
        {"U1": ("MCU", "x:y"), "U2": ("SENSOR", "x:y")}
        | {r: ("4k7", "Device:R") for r in ("R1", "R2")},
        {
            "VBUS": ["R1.1"],
            "+3V3": ["R2.1", "U1.1(VDD)", "U2.1(VDD)"],
            "SDA": ["R1.2", "U1.2(SDA)", "U2.2(SDA)"],
            "SCL": ["R2.2", "U1.3(SCL)", "U2.3(SCL)"],
        },
    )


async def _simulated(design: Design, fake: FakeSpice) -> tuple[list[Calculation], list]:
    from app.features.debug import calc, spice

    calcs = calc.lookup(design)
    return calcs, [s async for s in spice.simulate(spice.plan(calcs, design), fake)]


async def test_a_flagged_i2c_line_gets_a_simulated_rise():
    design = _vbus_i2c()
    fake = FakeSpice()
    calcs, sims = await _simulated(design, fake)
    sda = next(c for c in calcs if "SDA" in c.text)
    scl = next(c for c in calcs if "SCL" in c.text)
    assert sda.flagged and not scl.flagged
    assert len(fake.decks) == 1  # only the flagged line runs

    deck = fake.decks[0]
    assert "Vpull rail 0 DC 5" in deck and "Rpull rail sda 4700" in deck
    assert "Cbus sda 0 3e-11 IC=0" in deck  # 2 IC pins x 10 pF + 10 pF trace
    assert "tran " in deck and " uic" in deck and "wrdata out.txt v(sda)" in deck

    (sim,) = sims
    assert (sim.id, sim.calc_id, sim.deck) == ("sim1", sda.id, deck)
    assert sim.title == "I²C SDA rising after release" and sim.t_unit == "ns"
    assert [(lv.v, lv.danger) for lv in sim.levels] == [(5.0, False), (3.6, True)]
    assert len(sim.t) == len(sim.v) <= 202 and sim.v[0] == 0
    # 30→70 % of an RC is ln(7/3)·RC = 0.847 × 141 ns.
    assert "Rise time 30→70% is 119 ns" in sim.text
    assert "3.3 V supply + 0.3 V" in sim.text
    # What a what-if needs to rebuild the deck; the bus C is an estimate, no part.
    assert sim.circuit is not None
    assert sim.circuit.model_dump() == {
        "kind": "i2c",
        "net": "SDA",
        "r_ohm": 4700,
        "c_farad": pytest.approx(30e-12),
        "v_rail": 5.0,
        "v_supply": 3.3,
        "r_ref": "R1",
        "c_ref": None,
        "ramp": None,
    }


def _rc_design() -> Design:
    return _design(
        {"U1": ("ESP32-C3-MINI-1", "x:y"), "R1": ("10k", "Device:R"), "C1": ("1u", "Device:C")},
        {"+3V3": ["R1.1", "U1.1(VDD)"], "EN": ["R1.2", "C1.1", "U1.8(EN)"], "GND": ["C1.2"]},
    )


async def test_an_rc_delay_gets_a_simulated_rise_in_milliseconds():
    fake = FakeSpice()
    calcs, (sim,) = await _simulated(_rc_design(), fake)
    rc = next(c for c in calcs if c.kind == "rc_delay")
    (deck,) = fake.decks
    assert "Rpull rail pin 10000" in deck and "Cbus pin 0 1e-06 IC=0" in deck

    assert sim.calc_id == rc.id and sim.title == "EN rising through its RC delay"
    assert sim.t_unit == "ms" and sim.t[-1] == pytest.approx(50)
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "63% 2.09 V"]
    assert not any(lv.danger for lv in sim.levels)
    assert "after 10 ms" in sim.text and "R×C = 10 ms" in sim.text
    assert sim.circuit is not None
    assert (sim.circuit.kind, sim.circuit.r_ref, sim.circuit.c_ref) == ("rc_delay", "R1", "C1")
    assert (sim.circuit.r_ohm, sim.circuit.c_farad, sim.circuit.v_rail) == (10_000, 1e-6, 3.3)


def _regulated_rc_design(c: str = "1u") -> Design:
    """The ESP32-C3's EN RC on +3V3, which an LDO (U2) makes from +5V."""
    return _design(
        {
            "U1": ("ESP32-C3-MINI-1", "x:y"),
            "U2": ("AP2112K-3.3", "x:y"),
            "R1": ("10k", "Device:R"),
            "C1": (c, "Device:C"),
        },
        {
            "+5V": ["U2.1(VIN)", "U2.3(EN)"],
            "+3V3": ["U2.5(VOUT)", "R1.1", "U1.1(VDD)"],
            "EN": ["R1.2", "C1.1", "U1.8(EN)"],
            "GND": ["C1.2", "U2.2(GND)"],
        },
    )


def _ldo_reading(startup_us: float | None = 1000) -> DatasheetReading:
    limits = [
        LimitFact(
            parameter="Output voltage accuracy",
            kind="characteristic",
            pins=[],
            all_pins=False,
            min=-2,
            typ=None,
            max=2,
            unit="%",
            conditions="",
            page=3,
        )
    ]
    if startup_us is not None:
        limits.append(
            LimitFact(
                parameter="Start-up time",
                kind="characteristic",
                pins=[],
                all_pins=False,
                min=None,
                typ=startup_us,
                max=None,
                unit="µs",
                conditions="",
                page=4,
            )
        )
    return DatasheetReading(limits={"U2": limits})


async def _ramped(design: Design, reading: DatasheetReading, fake: FakeSpice):
    """``design``'s one RC delay, simulated as the stream does once the
    datasheets are read."""
    from app.features.debug import calc, spice, spice_circuits

    (job,) = spice.plan(calc.lookup(design), design)
    assert isinstance(job.line, calc.RcLine) and job.line.rail == "+3V3"
    ref = spice_circuits.regulator_of(design, job.line.rail)
    assert ref == "U2"
    (sim,) = [
        s
        async for s in spice.simulate(
            [spice.with_ramp(job, spice_circuits.ramp(ref, reading))], fake
        )
    ]
    return sim


def test_only_a_regulator_output_feeds_a_rail():
    from app.features.debug.spice_circuits import regulator_of

    assert regulator_of(_regulated_rc_design(), "+3V3") == "U2"
    # The ESP32's VDD pin is on +3V3 too, but it's no output; +5V has no regulator.
    assert regulator_of(_rc_design(), "+3V3") is None
    assert regulator_of(_regulated_rc_design(), "+5V") is None
    assert regulator_of(_regulated_rc_design(), "nowhere") is None
    # A buck's rail is past its inductor: LX -> L1 -> +3V3 (rust-board's SY8088).
    buck = _design(
        {"U2": ("SY8088", "x:y"), "L1": ("2.2u", "Device:L"), "R1": ("10k", "Device:R")},
        {
            "+5V": ["U2.4(IN)", "U2.1(EN)"],
            "SW": ["U2.3(LX)", "L1.1"],
            "+3V3": ["L1.2", "R1.1"],
            "GND": ["U2.2(GND)"],
        },
    )
    assert regulator_of(buck, "+3V3") == "U2"
    assert regulator_of(buck, "SW") is None


async def test_a_regulated_en_rc_ramps_its_rail_and_passes_when_it_releases_late():
    fake = FakeSpice()
    sim = await _ramped(_regulated_rc_design(), _ldo_reading(1000), fake)
    (deck,) = fake.decks
    # The rail rises linearly from 0 V over the 1 ms start-up time; the run
    # lasts the ramp plus 5 RC.
    assert "Vpull rail 0 PWL(0 0 0.001 3.3)" in deck and "DC" not in deck
    assert "rail ramping up over 1 ms" in deck.splitlines()[0]
    assert sim.title == "EN rising as U2's rail ramps up"
    assert sim.t_unit == "ms" and sim.t[-1] == pytest.approx(51)
    assert sim.verdict == "passed"
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "band 3.23 V", "release 2.31 V"]
    assert "ramps from 0 to 3.3 V over 1 ms (U2's start-up time)" in sim.text
    # R×C = 10 ms, ten times the ramp: EN lags the rail by far.
    assert "releases (0.7 × 3.3 = 2.31 V) at 12" in sim.text
    assert "the rail is in band (≥ 3.23 V, ±2 %) at 980 µs" in sim.text
    assert sim.text.endswith("The pin releases after the rail is in band.")
    assert sim.circuit is not None and sim.circuit.ramp is not None
    assert sim.circuit.ramp.model_dump() == {
        "regulator": "U2",
        "t_s": pytest.approx(1e-3),
        "accuracy": pytest.approx(0.02),
        "accuracy_cited": True,
    }


async def test_a_small_en_capacitor_releases_before_the_rail_is_in_band():
    sim = await _ramped(_regulated_rc_design("1n"), _ldo_reading(1000), FakeSpice())
    # R×C = 10 µs: EN follows the ramp and passes 2.31 V at about 0.71 ms,
    # while the rail is in band only at 0.98 ms.
    assert sim.verdict == "flagged"
    assert "releases (0.7 × 3.3 = 2.31 V) at 710 µs" in sim.text
    assert "before the rail is in band: the IC may start on a low supply" in sim.text


async def test_without_a_start_up_time_the_rail_stays_a_step_and_the_caption_says_why():
    fake = FakeSpice()
    sim = await _ramped(_regulated_rc_design(), _ldo_reading(None), fake)
    (deck,) = fake.decks
    assert "Vpull rail 0 DC 3.3" in deck and "PWL" not in deck
    assert sim.title == "EN rising through its RC delay" and sim.verdict is None
    assert "U2's datasheet facts give no start-up time" in sim.text
    assert [lv.label for lv in sim.levels] == ["rail 3.3 V", "63% 2.09 V"]
    assert sim.circuit is not None and sim.circuit.ramp is not None
    assert sim.circuit.ramp.t_s is None


def test_an_uncited_accuracy_is_assumed_and_an_absurd_start_up_time_dropped():
    from app.features.debug.spice_circuits import ramp

    assert ramp("U2", DatasheetReading()).model_dump() == {
        "regulator": "U2",
        "t_s": None,
        "accuracy": 0.05,
        "accuracy_cited": False,
    }
    slow = LimitFact(
        parameter="Soft-start time",
        kind="characteristic",
        pins=[],
        all_pins=False,
        min=None,
        typ=3,
        max=None,
        unit="s",
        conditions="",
        page=1,
    )
    assert ramp("U2", DatasheetReading(limits={"U2": [slow]})).t_s is None


async def test_a_what_if_on_a_ramped_rc_keeps_the_ramp_and_judges_again():
    from app.features.debug.schemas import RerunRequest

    sim = await _ramped(_regulated_rc_design(), _ldo_reading(1000), FakeSpice())
    fake = FakeSpice()
    new = await service.rerun(RerunRequest(simulation=sim, r_ohm=10_000, c_farad=1e-9), fake)
    (deck,) = fake.decks
    assert "Vpull rail 0 PWL(0 0 0.001 3.3)" in deck and "Cbus pin 0 1e-09 IC=0" in deck
    assert new.verdict == "flagged"
    assert new.circuit is not None and sim.circuit is not None
    assert new.circuit.ramp == sim.circuit.ramp
    head = new.text.split(" ngspice:")[0]
    assert head.startswith("What-if: R1 10 kΩ (unchanged), C1 1 µF → 1 nF. Release: 12")
    assert head.endswith("→ 710 µs.")


async def test_ask_names_a_ramped_rc_run_and_its_verdict():
    sim = await _ramped(_regulated_rc_design("1n"), _ldo_reading(1000), FakeSpice())
    user = prompt.build_ask_message(sim, [], "Is EN safe?")
    assert (
        "## Kind\nRC (an ideal model), rail ramped over U2's start-up time, verdict flagged" in user
    )


async def test_no_simulation_when_ngspice_fails_or_answers_garbage():
    for reply in (None, "", "No. of Data Rows : 0"):
        _, sims = await _simulated(_vbus_i2c(), FakeSpice(reply))
        assert sims == []


async def test_no_simulation_without_a_pullup_to_size():
    design = _design({"U1": ("MCU", "x:y")}, {"+3V3": ["U1.1(VDD)"], "SDA": ["U1.2(SDA)"]})
    fake = FakeSpice()
    (c,), sims = await _simulated(design, fake)
    assert c.flagged and sims == [] and fake.decks == []


class SlowSpice(FakeSpice):
    """Counts how many runs overlap."""

    def __init__(self) -> None:
        super().__init__()
        self.running = self.peak = 0

    async def run(self, netlist: str) -> str | None:
        import asyncio

        self.running += 1
        self.peak = max(self.peak, self.running)
        await asyncio.sleep(0.01)
        self.running -= 1
        return await super().run(netlist)


async def test_simulations_run_in_parallel_up_to_the_limit():
    from app.features.debug import spice

    # Six EN pins, each with its own RC: six jobs.
    parts = {"U1": ("MCU", "x:y")}
    nets: dict[str, list[str]] = {"+3V3": ["U1.1(VDD)"], "GND": []}
    for i in range(6):
        parts |= {f"U{i + 2}": ("LDO", "x:y")}
        parts |= {f"R{i}": ("10k", "Device:R"), f"C{i}": ("1u", "Device:C")}
        nets["+3V3"].append(f"R{i}.1")
        nets["GND"].append(f"C{i}.2")
        nets[f"EN{i}"] = [f"R{i}.2", f"C{i}.1", f"U{i + 2}.3(EN)"]
    design = _design(parts, nets)
    fake = SlowSpice()
    _, sims = await _simulated(design, fake)
    assert len(sims) == 6 and len({s.id for s in sims}) == 6
    assert fake.peak == spice._PARALLEL


def test_net_name_cannot_add_lines_to_the_deck():
    from app.features.debug.calc import I2cLine
    from app.features.debug.spice import netlist

    # A crafted label could smuggle a .control block (and its `shell`
    # command) into the deck through the title line.
    line = I2cLine(
        net="SDA\n.control\nshell touch pwned\n.endc",
        r_ohm=4700,
        v_pull=3.3,
        v_supply=3.3,
        c_farad=50e-12,
    )
    deck = netlist(line).splitlines()
    assert deck[0].startswith("I2C SDA .control shell touch pwned .endc")
    assert not any(row.startswith("shell") for row in deck)
    assert deck.count(".control") == 1


def _script(tmp_path, body: str) -> str:
    path = tmp_path / "ngspice"
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)
    return str(path)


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


async def test_ngspice_runner_reads_wrdata_and_falls_back_to_none(tmp_path):
    from app.features.debug.spice import Ngspice

    ok = _script(tmp_path, 'test "$1" = -b && test -f "$2" && echo " 0 0" > out.txt\n')
    assert await Ngspice(binary=ok).run("* deck\n") == " 0 0\n"
    failing = _script(tmp_path, "echo boom; exit 1\n")
    assert await Ngspice(binary=failing).run("* deck\n") is None
    assert await Ngspice(binary=str(tmp_path / "missing")).run("* deck\n") is None
    slow = _script(tmp_path, "exec sleep 5\n")
    assert await Ngspice(binary=slow, timeout_s=0.2).run("* deck\n") is None


# --- service ---------------------------------------------------------------------------------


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
    report = (pathlib.Path(__file__).parent / "golden" / "drc_kicad9.json").read_text()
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
    report = (pathlib.Path(__file__).parent / "golden" / "drc_kicad9.json").read_text()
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


GOLDEN = pathlib.Path(__file__).parent / "golden"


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


def _record(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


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
    """Stands in for ``spice_circuits.simulate``: one skipped simulation
    after ``delay``, or an exception; records the analyses it was given."""

    def __init__(self, delay: float = 0.0, fail: bool = False) -> None:
        self.delay = delay
        self.fail = fail
        self.calls: list[tuple[str, ...]] = []

    async def __call__(self, statuses, upload, design, reading, analyses, runner, tree, fixes=()):
        import asyncio

        from app.features.debug import spice_circuits as sc

        self.calls.append(tuple(analyses))
        await asyncio.sleep(self.delay)
        if self.fail:
            raise RuntimeError("model blew up")
        yield sc.skipped("vm1", sc.Skip("U15", "U15 (TPS63802)", "no rated current"))


async def test_vendor_simulations_come_after_the_result(monkeypatch):
    fake = FakeVendorSims(delay=0.05)
    monkeypatch.setattr(service.spice_circuits, "simulate", fake)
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
    monkeypatch.setattr(service.spice_circuits, "simulate", fake)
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


async def _one_simulation():
    _, (sim,) = await _simulated(_rc_design(), FakeSpice())
    return sim


async def test_ask_sends_the_deck_samples_and_conversation():
    from app.features.debug.schemas import AskRequest, AskTurn

    sim = await _one_simulation()
    seen: list[tuple[str, str]] = []

    async def answer(system: str, user: str) -> str:
        seen.append((system, user))
        return "  It crosses 2.09 V at about 10 ms.\n"

    req = AskRequest(
        simulation=sim,
        question="When does EN pass 63%?",
        history=[AskTurn(question="What is this?", answer="EN rising through R1 and C1.")],
    )
    assert await service.ask(req, answer) == "It crosses 2.09 V at about 10 ms."
    system, user = seen[0]
    assert system == prompt.ASK_SIMULATION

    seen.clear()
    await service.ask(req.model_copy(update={"language": "ja"}), answer)
    assert seen[0][0] == prompt.in_language(prompt.ASK_SIMULATION, "ja") != prompt.ASK_SIMULATION
    assert "Rpull rail pin 10000" in user and "63% 2.09 V" in user
    assert "50 ms\t3.278 V" in user  # the last sample is always in the table
    assert user.index("Q: What is this?") < user.index("## Question\nWhen does EN pass 63%?")


async def test_ask_names_the_kind_and_takes_a_vendor_model_run_without_samples():
    from app.features.debug.schemas import AskRequest, Simulation

    rc = prompt.build_ask_message(await _one_simulation(), [], "Why?")
    assert "## Kind\nRC (an ideal model)" in rc
    skipped = Simulation(
        id="vm1",
        ref="U17",
        verdict="skipped",
        title="U17 (AP2112K), vendor model",
        deck="",
        t=[],
        t_unit="µs",
        v=[],
        levels=[],
        text="Not simulated: its output net /VREG doesn't name a voltage.",
    )
    seen: list[str] = []

    async def answer(system: str, user: str) -> str:
        seen.append(user)
        return "It wasn't run."

    assert await service.ask(AskRequest(simulation=skipped, question="Why?"), answer)
    assert "## Kind\nvendor model of U17: not run, verdict skipped" in seen[0]
    assert "## Samples (time, voltage)\n(none)" in seen[0]


async def test_a_what_if_rebuilds_the_rc_deck_and_compares_both_runs():
    from app.features.debug.schemas import RerunRequest

    sim = await _one_simulation()
    fake = FakeSpice()
    new = await service.rerun(RerunRequest(simulation=sim, r_ohm=4700, c_farad=1e-6), fake)
    (deck,) = fake.decks
    assert "Rpull rail pin 4700" in deck and "Cbus pin 0 1e-06 IC=0" in deck
    assert (new.id, new.calc_id, new.deck) == (sim.id, sim.calc_id, deck)
    assert new.title == "EN rising through its RC delay, what-if"
    assert new.t_unit == "ms" and new.t[-1] == pytest.approx(23.5)
    assert new.levels == sim.levels  # the rail can't change
    assert new.text.startswith(
        "What-if: R1 10 kΩ → 4.7 kΩ, C1 1 µF (unchanged). Time to 63%: 10 ms → 4.72 ms. ngspice:"
    )
    assert new.circuit is not None and new.circuit.r_ohm == 4700


async def test_a_what_if_on_an_i2c_line_drops_the_estimate_once_c_is_typed():
    from app.features.debug.schemas import RerunRequest

    _, (sim,) = await _simulated(_vbus_i2c(), FakeSpice())
    same_c = await service.rerun(
        RerunRequest(simulation=sim, r_ohm=2200, c_farad=30e-12), FakeSpice()
    )
    assert same_c.text.startswith(
        "What-if: R1 4.7 kΩ → 2.2 kΩ, bus C 30 pF (unchanged). Rise time 30→70%: 119 ns → 55.9 ns."
    )
    assert "estimated" in same_c.text
    typed = await service.rerun(
        RerunRequest(simulation=sim, r_ohm=4700, c_farad=100e-12), FakeSpice()
    )
    assert "bus C 30 pF → 100 pF" in typed.text and "estimated" not in typed.text
    assert [lv.label for lv in typed.levels] == ["rail 5 V", "VDD+0.3 3.6 V"]


async def test_a_what_if_refuses_values_out_of_bounds_and_runs_that_arent_rc():
    from app.core.errors import AppError
    from app.features.debug.schemas import RerunRequest

    sim = await _one_simulation()
    for r, c, field in [
        (0.5, 1e-6, "r_ohm"),
        (101e6, 1e-6, "r_ohm"),
        (10e3, 0.05e-12, "c_farad"),
        (10e3, 0.2, "c_farad"),
        (float("nan"), 1e-6, "r_ohm"),
    ]:
        with pytest.raises(BadRequestError) as e:
            await service.rerun(RerunRequest(simulation=sim, r_ohm=r, c_farad=c), FakeSpice())
        assert e.value.field == field
    # The bounds themselves are accepted.
    await service.rerun(RerunRequest(simulation=sim, r_ohm=1, c_farad=0.1), FakeSpice())
    await service.rerun(RerunRequest(simulation=sim, r_ohm=100e6, c_farad=0.1e-12), FakeSpice())

    vendor = sim.model_copy(update={"circuit": None, "analysis": "startup"})
    with pytest.raises(BadRequestError) as e:
        await service.rerun(RerunRequest(simulation=vendor, r_ohm=1e3, c_farad=1e-6), FakeSpice())
    assert e.value.field == "simulation"
    with pytest.raises(AppError) as e:
        await service.rerun(RerunRequest(simulation=sim, r_ohm=1e3, c_farad=1e-6), FakeSpice(None))
    assert e.value.error_code == "SIMULATION_FAILED"


async def test_ask_after_a_what_if_sends_both_runs():
    from app.features.debug.schemas import AskRequest, RerunRequest

    sim = await _one_simulation()
    what_if = await service.rerun(
        RerunRequest(simulation=sim, r_ohm=4700, c_farad=1e-6), FakeSpice()
    )
    seen: list[str] = []

    async def answer(system: str, user: str) -> str:
        seen.append(user)
        return "Twice as fast."

    req = AskRequest(simulation=sim, what_if=what_if, question="Better?")
    assert await service.ask(req, answer) == "Twice as fast."
    user = seen[0]
    assert (
        user.index("50 ms\t3.278 V") < user.index("## What-if re-run") < user.index("## Question")
    )
    assert "Time to 63%: 10 ms → 4.72 ms" in user and "Rpull rail pin 4700" in user
    assert "23.5 ms\t3.278 V" in user  # the what-if's last sample
    assert "What-if" not in prompt.build_ask_message(sim, [], "Better?")


async def _finished_run() -> tuple[dict, dict]:
    """The design summary and checked result of a faked run, as the browser holds them."""
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    events = await _collect(prepared, service.Model(diagnose=_diagnose, structure=_structure))
    assert events[0][0] == "design_summary" and events[-1][0] == "result"
    return events[0][1], events[-1][1]


async def test_ask_result_sends_the_checks_findings_and_conversation():
    from app.features.debug.schemas import AskTurn, ResultAskRequest

    summary, result = await _finished_run()
    seen: list[tuple[str, str]] = []

    async def answer(system: str, user: str) -> str:
        seen.append((system, user))
        return " Move U2.9 to the switch node.\n"

    req = ResultAskRequest.model_validate(
        {
            "summary": summary,
            "result": result,
            "question": "How do I fix h1?",
            "history": [AskTurn(question="Is h1 real?", answer="Yes.").model_dump()],
        }
    )
    assert await service.ask_result(req, answer) == "Move U2.9 to the switch node."
    system, user = seen[0]
    assert system == prompt.ASK_RESULT
    assert "## Symptoms\n- s1: Dead" in user
    assert "### h1 (#1): L2 is on the output rail" in user
    assert "U2.9 (L2) is on +3V3." in user
    assert "downgraded; cites m2): It reads 0 ohm." in user  # m2 was never measured
    assert user.index("Q: Is h1 real?") < user.index("## Question\nHow do I fix h1?")

    seen.clear()
    await service.ask_result(req.model_copy(update={"language": "ja"}), answer)
    assert seen[0][0] == prompt.in_language(prompt.ASK_RESULT, "ja")


async def test_ask_result_sends_the_datasheet_facts_and_what_each_claim_cites():
    from app.features.debug.schemas import ResultAskRequest

    summary, result = await _finished_run()
    # As the browser holds it after merging the datasheet_facts event.
    summary |= {
        "datasheet_facts": [
            {"id": "ds1", "ref": "U2", "page": 5, "text": "VIN input voltage: min 2, max 16 V"}
        ],
        "deviations": [
            {"id": "dv1", "ref": "U2", "page": 5, "text": "U2: inductor L1 is out of range (p.5)."}
        ],
    }
    seen: list[str] = []

    async def answer(system: str, user: str) -> str:
        seen.append(user)
        return "16 V, ds1."

    req = ResultAskRequest.model_validate(
        {"summary": summary, "result": result, "question": "What's VIN's limit?"}
    )
    await service.ask_result(req, answer)
    assert (
        "## Read from the datasheets\n"
        "- ds1 U2 p.5: VIN input voltage: min 2, max 16 V\n"
        "- dv1 deviation: U2: inductor L1 is out of range (p.5)."
    ) in seen[0]
    assert "- claim (none, downgraded; cites m2): It reads 0 ohm." in seen[0]

    # A summary from before the datasheets were read has no such section.
    seen.clear()
    await service.ask_result(
        ResultAskRequest.model_validate(
            {"summary": (await _finished_run())[0], "result": result, "question": "Why?"}
        ),
        answer,
    )
    assert "## Read from the datasheets" not in seen[0]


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


# --- route ------------------------------------------------------------------------------------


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


# --- reference designs ------------------------------------------------------------------------


def test_resistor_values_parse_in_kicad_styles():
    from app.features.debug.circuit.values import named_voltage, parse_farads, parse_ohms

    assert parse_ohms("22k1R 1%") == 22100
    assert parse_ohms("4k7") == 4700
    assert parse_ohms("470R") == 470
    assert parse_ohms("1M") == 1e6
    assert parse_ohms("DNP") is None
    assert named_voltage("+3V3") == 3.3
    assert named_voltage("/5V") == 5
    assert named_voltage("VBUS") == 5
    assert named_voltage("VCC") is None
    assert parse_farads("4u7") == pytest.approx(4.7e-6)
    assert parse_farads("100nF") == pytest.approx(1e-7)
    assert parse_farads("1uF/16V") == pytest.approx(1e-6)


def _buck(top: str, bottom: str) -> Design:
    parts = {
        "U5": Part("U5", "SY8088", "Rust_Board:SY8088", ""),
        "R2": Part("R2", top, "Device:R", ""),
        "R3": Part("R3", bottom, "Device:R", ""),
    }
    nets = {
        "+3V3": [Node("R2", "1", "")],
        "Net-(U5-FB)": [Node("R2", "2", ""), Node("R3", "1", ""), Node("U5", "5", "FB")],
        "GND": [Node("R3", "2", "")],
    }
    return Design(parts, nets)


def test_a_swapped_feedback_divider_is_flagged():
    from app.features.debug import calc
    from app.features.debug.circuit import reference

    swapped = calc.lookup(_buck("22k1", "100k"))
    assert len(swapped) == 1 and swapped[0].flagged
    assert swapped[0].value == pytest.approx(0.733, abs=0.01)
    assert reference.lookup(_buck("22k1", "100k"))[0].part == "SY8088"

    right = calc.lookup(_buck("100k", "22k1"))
    assert not right[0].flagged
    assert right[0].value == pytest.approx(3.31, abs=0.01)


def test_a_reference_cite_must_name_a_known_id():
    from app.features.debug.evidence import check_claim

    ctx = EvidenceContext(
        design=_buck("100k", "22k1"),
        erc={},
        pin_data=frozenset(),
        symptom_ids=frozenset(),
        measurement_ids=frozenset(),
        reference_ids=frozenset({"rd1", "cf1"}),
    )
    good = Claim(
        text="The divider sets 3.31 V.",
        evidence="reference",
        cites=[Cite(kind="reference", pin=None, net=None, id="cf1")],
    )
    bad = good.model_copy(update={"cites": [Cite(kind="reference", pin=None, net=None, id="rd9")]})
    assert not check_claim(good, ctx).downgraded
    assert check_claim(bad, ctx).downgraded


def _design(parts: dict[str, tuple[str, str]], nets: dict[str, list[str]]) -> Design:
    """parts: ref -> (value, lib). nets: name -> ["REF.PIN(FUNC)", ...]."""

    def node(token: str) -> Node:
        ref_pin, _, func = token.partition("(")
        ref, _, pin = ref_pin.partition(".")
        return Node(ref, pin, func.rstrip(")"))

    return Design(
        {r: Part(r, v, lib, "") for r, (v, lib) in parts.items()},
        {name: [node(t) for t in tokens] for name, tokens in nets.items()},
    )


def test_led_current_and_a_missing_resistor():
    from app.features.debug import calc

    led = _design(
        {"D1": ("LED", "Device:LED"), "R1": ("1k", "Device:R")},
        {"+3V3": ["R1.1"], "Net-(D1-A)": ["R1.2", "D1.2(A)"], "GND": ["D1.1(K)"]},
    )
    (c,) = calc.lookup(led)
    assert c.kind == "led_current" and not c.flagged
    assert c.value == pytest.approx(1.5, abs=0.01)  # (3.3 - 1.8) / 1k

    bare = _design({"D1": ("LED", "Device:LED")}, {"+5V": ["D1.2(A)"], "GND": ["D1.1(K)"]})
    (c,) = calc.lookup(bare)
    assert c.flagged and "no resistor" in c.text


def test_i2c_pullups_are_found_or_flagged_and_qspi_clocks_ignored():
    from app.features.debug import calc

    parts = {"U1": ("MCU", "x:y"), "U2": ("SENSOR", "x:y"), "R1": ("4k7", "Device:R")}
    design = _design(
        parts,
        {
            "+3V3": ["R1.1"],
            "IO8_SCL": ["R1.2", "U1.2(GPIO8)", "U2.1(SCL)"],
            "IO10_SDA": ["U1.3(GPIO10)", "U2.2(SDA)"],
            "QSPI_SCLK": ["U1.4(QSPI_SCLK)", "U2.3(CLK)"],
        },
    )
    calcs = calc.lookup(design)
    by_net = {c.text.split(" net ")[1].split(" ")[0]: c for c in calcs}
    assert set(by_net) == {"IO8_SCL", "IO10_SDA"}
    assert by_net["IO10_SDA"].flagged and calcs[0] is by_net["IO10_SDA"]  # flagged first
    assert by_net["IO8_SCL"].value == 4700


def test_rc_delay_and_divider():
    from app.features.debug import calc

    design = _design(
        {
            "U1": ("ESP32-C3-MINI-1", "x:y"),
            "R1": ("10k", "Device:R"),
            "C1": ("1u", "Device:C"),
            "R2": ("100k", "Device:R"),
            "R3": ("100k", "Device:R"),
        },
        {
            "+3V3": ["R1.1"],
            "EN": ["R1.2", "C1.1", "U1.8(EN)"],
            "GND": ["C1.2", "R3.2"],
            "VBAT": ["R2.1"],
            "BAT_SENSE": ["R2.2", "R3.1", "U1.5(GPIO2)"],
        },
    )
    kinds = {c.kind: c for c in calc.lookup(design)}
    assert kinds["rc_delay"].value == pytest.approx(10.0)  # ms
    assert kinds["divider"].unit == "×" and kinds["divider"].value == pytest.approx(0.5)


def test_an_i2c_pullup_above_the_ic_supply_is_flagged():
    from app.features.debug import calc

    design = _design(
        {"U1": ("MCU", "x:y"), "R1": ("10k", "Device:R")},
        {"VBUS": ["R1.1"], "+3V3": ["U1.1(VDD)"], "SDA": ["R1.2", "U1.2(SDA)"]},
    )
    (c,) = calc.lookup(design)
    assert c.flagged and "5 V" in c.text and "+3V3" in c.text


def test_an_i2c_pullup_is_compared_with_the_io_supply_not_the_core():
    from app.features.debug import calc

    design = _design(
        {"U1": ("RP2040", "x:y"), "R1": ("4k7", "Device:R")},
        {
            "+3V3": ["U1.1(IOVDD)", "R1.1"],
            "+1V1": ["U1.23(DVDD)", "U1.45(VREG_VOUT)"],
            "SDA": ["U1.6(GPIO4)", "R1.2"],
        },
    )
    (c,) = [c for c in calc.lookup(design) if c.kind == "i2c_pullup"]
    assert not c.flagged


def _pulled(rail: str, pin: str, mcu: str = "ESP32-C3-MINI-1", extra: list[str] = ()) -> Design:
    """U1 on +3V3 with ``pin`` pulled up to ``rail`` through R1."""
    return _design(
        {"U1": (mcu, "x:y"), "R1": ("10k", "Device:R"), "R2": ("10k", "Device:R")},
        {
            "+3V3": ["U1.1(VDD)"],
            rail: ["R1.1"],
            "SIG": ["R1.2", f"U1.5({pin})", *extra],
            "GND": ["R2.2"],
        },
    )


def test_a_pullup_above_the_ic_supply_is_flagged_off_i2c_too():
    from app.features.debug import calc

    def over(d: Design) -> list[Calculation]:
        return [c for c in calc.lookup(d) if c.kind == "overvoltage_pullup"]

    (c,) = over(_pulled("+5V", "GPIO3"))
    assert c.flagged and c.value == 5 and c.expected == 3.3 and "protection diode" in c.text

    (c,) = over(_pulled("+5V", "PA8", mcu="STM32F030C8Tx"))
    assert not c.flagged and "FT" in c.text  # maybe 5 V tolerant: a hint

    assert over(_pulled("+3V3", "GPIO3")) == []  # its own supply
    assert over(_pulled("VBUS", "VBUS_DET")) == []  # a sense pin, by design
    assert over(_pulled("+5V", "EN")) == []  # an enable
    assert over(_pulled("+5V", "GPIO3", extra=["R2.1"])) == []  # a divider, not a pull-up


def _uart(tx_net: list[str], rx_net: list[str], mcu: str = "STM32F030C8Tx") -> Design:
    """An MCU U1 and a CP2102 U2; each net holds the given nodes."""
    parts = {"U1": (mcu, "x:y"), "U2": ("CP2102-GMR", "x:y"), "J1": ("Conn", "x:y")}
    return _design(parts, {"USART1_TX": tx_net, "USART1_RX": rx_net})


def test_uart_swapped_between_an_stm32_and_a_bridge_is_one_flag():
    from app.features.debug import calc

    (c,) = calc.lookup(_uart(["U1.30(PA9)", "U2.26(TXD)"], ["U1.31(PA10)", "U2.25(RXD)"]))
    assert c.kind == "uart" and c.flagged and "swapped" in c.text
    assert set(c.pins) == {"U1.30", "U2.26", "U1.31", "U2.25"}
    assert "PA9 = USART1_TX" in c.text and "STM32F030C8Tx" in c.text and "SWAP" in c.text

    # Correctly crossed: nothing to say.
    assert calc.lookup(_uart(["U1.30(PA9)", "U2.25(RXD)"], ["U1.31(PA10)", "U2.26(TXD)"])) == []


def test_a_uart_flag_draws_its_pins_red_in_the_diagram():
    design = _uart(["U1.30(PA9)", "U2.26(TXD)"], ["U1.31(PA10)", "U2.25(RXD)"])
    miswired = diagram.miswired_pins([], calc_lookup(design))
    h = Hypothesis[CheckedClaim](
        id="h1",
        rank=1,
        severity="will_fail",
        title="UART TX to TX",
        summary="s",
        claims=[
            CheckedClaim(
                text="U1.30 (PA9) drives USART1_TX, as does U2.26.", evidence="schematic", cites=[]
            )
        ],
        explains=[],
        does_not_explain=[],
        confirm=[],
        fix=Fix(schematic=[], rework=[]),
    )
    d = diagram.build(h, design, miswired)
    assert d is not None and d.ic == "U1"
    assert [(p.pin, p.flagged) for p in d.pins] == [("U1.30", True)]
    # A value calculation, flagged or not, isn't a miswired pin.
    value = Calculation(
        id="cf1",
        kind="i2c_pullup",
        ic="U1",
        pins=["U1.30"],
        value=1.0,
        unit="",
        expected=None,
        flagged=True,
        text="",
    )
    assert diagram.miswired_pins([], [value]) == set()


def test_uart_direction_comes_from_pin_names_or_the_rp2040_table():
    from app.features.debug import calc

    (c,) = calc.lookup(_uart(["U1.2(GPIO0)", "U2.26(TXD)"], [], mcu="RP2040"))
    assert c.flagged and "two transmit outputs" in c.text and "Table 279" in c.text
    assert "SWAP" not in c.text  # RP2040 has no such bit

    # An MCU not in the table, with a port-named pin, has no known direction.
    assert calc.lookup(_uart(["U1.2(PA9)", "U2.26(TXD)"], [], mcu="ATSAMD21")) == []
    # Named on both sides: TXD0 to TXD.
    (c,) = calc.lookup(_uart(["U1.2(TXD0)", "U2.26(TXD)"], [], mcu="ESP32"))
    assert c.flagged


def test_uart_check_stays_quiet_on_look_alikes():
    from app.features.debug import calc

    # A board-outline symbol naming its pin after the chip's own signal.
    passthrough = _uart(["U1.30(GPIO20/U0RXD)", "U2.15(RXD/GPIO20)"], [], mcu="ESP32-C3")
    assert calc.lookup(passthrough) == []
    # Two receivers listening to a header that brings the transmitter in.
    assert calc.lookup(_uart(["U1.31(PA10)", "U2.25(RXD)", "J1.1(Pin_1)"], [])) == []
    # A status pin, not the data line.
    assert calc.lookup(_uart(["U1.30(PA9)", "U2.12(TX_LED)"], [])) == []
    # A CAN transceiver's TXD is its input: MCU TX to it is correct.
    can = _uart(["U1.30(PA9)", "U2.1(TXD)"], ["U2.7(CANH)"])
    assert calc.lookup(can) == []


def _ldo(en_net: str, en_pin: str = "EN") -> Design:
    """An RT9013-style LDO U3: VIN on RAW, VOUT on +3V3, EN on ``en_net``."""
    nets = {"RAW": ["U3.1(VIN)"], "+3V3": ["U3.5(VOUT)"], "GND": ["U3.2(GND)"]}
    nets[en_net] = [*nets.get(en_net, []), f"U3.3({en_pin})"]
    return _design({"U3": ("RT9013-33GB", "x:y")}, nets)


def test_a_regulator_enabled_from_its_own_output_is_flagged():
    from app.features.debug import calc

    (c,) = calc.lookup(_ldo("+3V3"))
    assert c.kind == "enable_pin" and c.flagged and set(c.pins) == {"U3.3", "U3.5"}
    assert "never starts" in c.text and "tie U3.3 to RAW" in c.text

    def kinds(d: Design) -> set[str]:
        return {c.kind for c in calc.lookup(d)}

    assert "enable_pin" not in kinds(_ldo("RAW"))  # EN on the input: normal
    assert "enable_pin" not in kinds(_ldo("+3V3", en_pin="~{EN}"))  # active-low


def _boot0(
    nets: dict[str, list[str]], mcu: str = "STM32F030C8Tx", boot_net: str = "BOOT0"
) -> Design:
    """An STM32 U1 with BOOT0 on pin 44 (on ``boot_net``), a slide switch SW1,
    a resistor R1 and a MOSFET Q1. ``nets`` adds the other nodes."""
    parts = {
        "U1": (mcu, "MCU_ST_STM32F0:STM32F030C8Tx"),
        "SW1": ("BOOT0_SW", "Switch:SW_SPDT"),
        "R1": ("10k", "Device:R"),
        "Q1": ("2N7002", "Transistor_FET:2N7002"),
    }
    nets = {name: list(nodes) for name, nodes in nets.items()}
    nets[boot_net] = ["U1.44(BOOT0)", *nets.get(boot_net, [])]
    return _design(parts, nets)


def test_a_boot0_that_never_reaches_ground_is_flagged():
    from app.features.debug import calc

    def boot(d: Design) -> list[Calculation]:
        return [c for c in calc.lookup(d) if c.kind == "enable_pin"]

    # The switch picks +3V3 or R1, but R1 also goes to +3V3 (orbit-boot0-high).
    stuck = {"BOOT0": ["SW1.2"], "+3V3": ["SW1.3", "R1.1"], "Net-(SW1-1)": ["SW1.1", "R1.2"]}
    (c,) = boot(_boot0(stuck))
    assert c.flagged and c.pins == ["U1.44"]
    assert "R1 (10k)" in c.text and "SW1 (BOOT0_SW)" in c.text and "Table 3" in c.text
    # Tied straight to the rail.
    (c,) = boot(_boot0({"+3V3": ["C1.1"]}, boot_net="+3V3"))
    assert c.flagged and "through" not in c.text
    # F030xC: option bytes can override the pin, so it's a hint.
    (c,) = boot(_boot0(stuck, mcu="STM32F030CCT6"))
    assert not c.flagged and "nSWBOOT0" in c.text

    # The working switch: R1 is a pull-down (orbit-uart-swapped).
    ok = {"BOOT0": ["SW1.2"], "+3V3": ["SW1.3"], "GND": ["R1.1"], "Net-(SW1-1)": ["SW1.1", "R1.2"]}
    assert boot(_boot0(ok)) == []
    # Floating, or driven by a transistor: the netlist can't tell the level.
    assert boot(_boot0({})) == []
    assert boot(_boot0({"BOOT0": ["R1.1", "Q1.3"], "+3V3": ["R1.2"]})) == []
    # A family RM0360 doesn't cover.
    assert boot(_boot0(stuck, mcu="STM32G030K8Tx")) == []


def _usb_c(cc1: list[str], cc2: list[str], resistors: dict[str, str]) -> Design:
    """A USB-C receptacle J1 whose CC1/CC2 nets hold the given extra nodes."""
    parts = {"J1": ("USB_C_Receptacle_USB2.0", "Connector:USB_C_Receptacle_USB2.0")}
    parts |= {ref: (value, "Device:R") for ref, value in resistors.items()}
    nets = {"Net-(J1-CC1)": ["J1.A5(CC1)", *cc1], "GND": [f"{r}.2" for r in resistors]}
    if cc2 is cc1:
        nets["Net-(J1-CC1)"].append("J1.B5(CC2)")
    else:
        nets["Net-(J1-CC2)"] = ["J1.B5(CC2)", *cc2]
    return _design(parts, nets)


def test_usb_c_cc_pulldowns_are_checked():
    from app.features.debug import calc

    (good,) = calc.lookup(_usb_c(["R6.1"], ["R7.1"], {"R6": "5.1k", "R7": "5k1"}))
    assert good.kind == "usb_cc" and not good.flagged and "own 5.1 kΩ" in good.text

    shared = ["R6.1"]
    (c,) = calc.lookup(_usb_c(shared, shared, {"R6": "5.1k"}))
    assert c.flagged and "tied together" in c.text and "R6.1" in c.pins

    (c,) = calc.lookup(_usb_c(["R6.1"], [], {"R6": "5.1k"}))
    assert c.flagged and c.value is None and "CC2 (J1.B5) has no resistor" in c.text

    (c,) = calc.lookup(_usb_c(["R6.1"], ["R7.1"], {"R6": "5.1k", "R7": "56k"}))
    assert c.flagged and c.value == 56000 and "Rp" in c.text


def test_usb_c_cc_left_to_a_pd_controller_or_a_source_is_not_flagged():
    from app.features.debug import calc

    pd = _usb_c(["U1.1(CC1)"], ["U1.2(CC2)"], {})
    pd.parts["U1"] = Part("U1", "CH224K", "x:y", "")
    assert calc.lookup(pd) == []

    source = _design(
        {
            "J1": ("USB_C_Receptacle", "Connector:USB_C_Receptacle"),
            "R1": ("56k", "Device:R"),
            "R2": ("56k", "Device:R"),
        },
        {
            "VBUS": ["R1.1", "R2.1"],
            "CC1": ["J1.A5(CC1)", "R1.2"],
            "CC2": ["J1.B5(CC2)", "R2.2"],
        },
    )
    (c,) = calc.lookup(source)
    assert not c.flagged and "source port" in c.text


def test_a_supply_rail_with_no_capacitor_is_flagged():
    from app.features.debug import calc

    parts = {"U1": ("CH340C", "x:y"), "U2": ("AMS1117-3.3", "x:y"), "C1": ("100n", "Device:C")}
    bare = _design(
        parts,
        {"+5V": ["U1.16(VCC)", "U2.3(VIN)"], "+3V3": ["U2.2(VOUT)", "C1.1"], "GND": ["C1.2"]},
    )
    flagged = {c.ic: c for c in calc.lookup(bare) if c.kind == "decoupling"}
    assert set(flagged) == {"U1", "U2"} and all(c.flagged for c in flagged.values())
    assert "+5V" in flagged["U1"].text and "no capacitor" in flagged["U1"].text

    decoupled = _design(
        parts,
        {"+5V": ["U1.16(VCC)", "U2.3(VIN)", "C1.1"], "+3V3": ["U2.2(VOUT)"], "GND": ["C1.2"]},
    )
    assert not [c for c in calc.lookup(decoupled) if c.kind == "decoupling"]


def test_fewer_capacitors_than_power_pins_is_a_hint_not_a_flag():
    from app.features.debug import calc

    design = _design(
        {"U1": ("RP2040", "x:y"), "C1": ("100n", "Device:C")},
        {"+3V3": ["U1.1(IOVDD)", "U1.10(IOVDD)", "U1.48(USB_VDD)", "C1.1"], "GND": ["C1.2"]},
    )
    (c,) = calc.lookup(design)
    assert c.kind == "decoupling" and not c.flagged and "3 power pins" in c.text


def _ams1117(vin_net: str, value: str = "AMS1117-3.3") -> Design:
    return _design(
        {"U1": (value, "Regulator_Linear:AMS1117-3.3"), "C1": ("10u", "Device:C")},
        {
            vin_net: ["U1.3(VI)", "C1.1"],
            "+3V3": ["U1.2(VO)", "C1.2"],  # C1 isn't to ground: keeps decoupling out of it
            "GND": ["U1.1(GND)"],
        },
    )


def test_ams1117_dropout_is_calculated_and_flagged_below_the_typical_dropout():
    from app.features.debug import calc
    from app.features.debug.circuit import reference

    (ok,) = [c for c in calc.lookup(_ams1117("+5V")) if c.kind == "dropout"]
    assert not ok.flagged and ok.value == pytest.approx(1.7)

    (low,) = [c for c in calc.lookup(_ams1117("+3V7")) if c.kind == "dropout"]
    assert low.flagged and low.value == pytest.approx(0.4) and "below the dropout" in low.text

    (cell,) = [c for c in calc.lookup(_ams1117("+BATT")) if c.kind == "dropout"]
    assert not cell.flagged and "Li-ion" in cell.text and cell.value == pytest.approx(0.9)

    # The adjustable part has no voltage in its value; the output net's name gives it.
    (adj,) = [c for c in calc.lookup(_ams1117("+5V", "AMS1117")) if c.kind == "dropout"]
    assert adj.value == pytest.approx(1.7)
    notes = reference.lookup(_ams1117("+5V"))
    assert notes and all(n.part == "AMS1117-3.3" for n in notes)
    assert any("1.1 V typical" in n.text for n in notes)


def test_ch340_notes_are_found():
    from app.features.debug.circuit import reference

    design = _design({"U1": ("CH340C", "Interface_USB:CH340C")}, {"+5V": ["U1.16(VCC)"]})
    notes = reference.lookup(design)
    assert len(notes) >= 4 and any("no series" in n.text for n in notes)


async def test_analyze_rejects_a_bad_battery(client, fake_backends):
    files = [("files", (name, data)) for name, data in _files()]
    res = await client.post(
        "/api/v1/debug/analyze", files=files, data={"symptoms": "x", "battery": "abc"}
    )
    assert res.status_code == 400
    assert res.json()["error"]["field"] == "battery"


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
