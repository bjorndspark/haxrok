"""The KiCad import (``design``): the netlist, ERC and DRC parsers, and the
compact text the model reads."""

import json
import pathlib

import pytest

from app.features.debug.kicad.design import (
    compact,
    format_erc,
    parse_drc,
    parse_erc,
    parse_netlist,
)

NETLIST = """(export (version "E")
  (components
    (comp (ref "U2")
      (value "TPS63070")
      (footprint "Package_DFN_QFN:Texas_VQFN-15")
      (libsource (lib "Regulator_Switching") (part "TPS63070") (description "")))
    (comp (ref "L1")
      (value "1u5")
      (footprint "Inductor_SMD:L_1210")
      (libsource (lib "Device") (part "L_Small") (description ""))))
  (nets
    (net (code "1") (name "+3V3")
      (node (ref "L1") (pin "2") (pintype "passive"))
      (node (ref "U2") (pin "9") (pinfunction "L2") (pintype "passive")))
    (net (code "2") (name "/Power Management/SW1")
      (node (ref "L1") (pin "1") (pintype "passive"))
      (node (ref "U2") (pin "11") (pinfunction "L1") (pintype "passive")))))
"""


def test_parse_netlist_reads_parts_and_nets():
    design = parse_netlist(NETLIST)
    assert design.parts["U2"].footprint == "Package_DFN_QFN:Texas_VQFN-15"
    assert design.net_of("U2.9") == "+3V3"
    assert design.resolve_net("SW1") == "/Power Management/SW1"
    assert design.nets["+3V3"][1].function == "L2"


def test_parse_netlist_reads_which_parts_the_bom_excludes():
    # KiCad writes the property with a name and no value.
    excluded = '(value "1u5")\n      (property (name "exclude_from_bom"))'
    design = parse_netlist(NETLIST.replace('(value "1u5")', excluded))
    assert design.parts["L1"].exclude_from_bom
    assert not design.parts["U2"].exclude_from_bom


def test_compact_includes_footprints_and_pin_functions():
    text = compact(parse_netlist(NETLIST))
    assert "U2  TPS63070  (Regulator_Switching:TPS63070)  [Package_DFN_QFN:Texas_VQFN-15]" in text
    assert "+3V3: L1.2 U2.9(L2)" in text


@pytest.mark.parametrize("bad", ["", "(kicad_sch (version 1))", "(export (nets)"])
def test_parse_netlist_rejects_non_netlists(bad):
    with pytest.raises(ValueError):
        parse_netlist(bad)


def _violation(type_: str, desc: str) -> dict:
    return {
        "type": type_,
        "severity": "warning",
        "description": desc,
        "items": [{"description": "Label 'SW2'", "pos": {"x": 1, "y": 2}, "uuid": "u"}],
    }


def test_parse_erc_drops_library_noise_and_numbers_the_rest():
    report = {
        "sheets": [
            {"path": "/", "violations": [_violation("lib_symbol_issues", "Symbol 'GND' modified")]},
            {
                "path": "/Power Management/",
                "violations": [
                    _violation("multiple_net_names", "Both +3V3 and SW2 are attached"),
                    _violation("pin_not_driven", "Input pin not driven"),
                ],
            },
        ]
    }
    entries = parse_erc(json.dumps(report))
    assert [(e.id, e.rule) for e in entries] == [
        ("erc-1", "multiple_net_names"),
        ("erc-2", "pin_not_driven"),
    ]
    assert entries[0].items == ["Label 'SW2'"]
    assert "erc-1 [multiple_net_names]" in format_erc(entries)


def test_parse_drc_keeps_parity_unconnected_and_electrical_findings():
    # Recorded: kicad-cli 9.0.2 `pcb drc --schematic-parity --severity-all` on
    # KiCad's ecc83-pp demo board with footprint R1 deleted.
    report = (pathlib.Path(__file__).parents[2] / "golden" / "drc_kicad9.json").read_text()
    entries = parse_drc(report)
    # Dropped: 13 lib_footprint_issues, 2 silk_edge_clearance, and 5
    # footprint_symbol_mismatch that differ only in the library nickname.
    assert [(e.id, e.rule) for e in entries] == [
        ("drc-1", "missing_footprint"),
        ("drc-2", "track_dangling"),
    ]
    assert entries[0].message == "Missing footprint R1 (1.5K)"
    assert entries[1].items == ["Track [Net-(U1A-K)] on bottom_cu, length 0.8890 mm"]


def test_parse_drc_keeps_a_footprint_mismatch_that_names_another_footprint():
    def mismatch(board: str, symbol: str) -> dict[str, object]:
        return {
            "type": "footprint_symbol_mismatch",
            "severity": "warning",
            "description": f"{board} doesn't match footprint given by symbol ({symbol}).",
            "items": [{"description": "Footprint U1"}],
        }

    report = {
        "schematic_parity": [
            mismatch("Package_TO_SOT_SMD:SOT-23", "Package_TO_SOT_SMD:SOT-23-5"),
            mismatch("Lib:SOT-23-5", "Package_TO_SOT_SMD:SOT-23-5"),
        ],
        "unconnected_items": [],
        "violations": [_violation("shorting_items", "Items shorting two nets")],
    }
    entries = parse_drc(json.dumps(report))
    assert [(e.id, e.rule) for e in entries] == [
        ("drc-1", "footprint_symbol_mismatch"),
        ("drc-2", "shorting_items"),
    ]
    assert "SOT-23 doesn't match" in entries[0].message


def test_format_erc_says_when_clean():
    assert format_erc([]) == "(no ERC violations)\n"
