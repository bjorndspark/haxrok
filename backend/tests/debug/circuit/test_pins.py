"""The pin tables (``pins``): inductor pins and MOSFET symbols wired against
the part, and the label that merged a pin into the wrong net."""

from app.features.debug.circuit import pins
from app.features.debug.kicad.design import Design, Label, Node, Part, parse_labels, parse_netlist
from app.features.debug.schemas import ErcEntry
from tests.debug.fakes import NETLIST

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
