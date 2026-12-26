"""Cutting a regulator's circuit out of the netlist: the chain from its source,
the pins its model needs, and a mux on the chain as its vendor model or an
ideal switch."""

import pytest

from app.features.debug.kicad.design import Design, Node
from app.features.debug.schemas import PowerPart, PowerTree, RailBudget
from app.features.debug.spice.regulators.cut import chain
from app.features.debug.spice.regulators.decks import plan
from app.features.debug.spice.regulators.types import _SWITCHING_OPTIONS, Chain, Mux, Skip
from app.features.debug.spice.regulators.verdicts import verdict
from tests.debug.spice.regulators.fakes import (
    MUX_LIB,
    MUX_PINS,
    TPS_LIB,
    TPS_PINS,
    _chain_jobs,
    _design,
    _files,
    _mux_files,
    _muxed,
    _muxed_job,
    _muxed_tree,
    _orbit,
    _rail,
    _ramp,
    _reading,
    _rows,
    _status,
)


def _budget(ma: float, unknown=()) -> RailBudget:
    return RailBudget(
        load_ma=ma, unknown=list(unknown), loads=[], rated_ma=2000, rated_note="", over=False
    )


def test_the_chain_runs_from_the_battery_through_the_fuse_and_mux():
    assert chain(_muxed_tree(), "+BATT") == Chain(
        ("VBAT", "/IN2", "+BATT"),
        tuple(_muxed_tree().parts[:2]),
        "battery",
        3.6,
        3.0,
        4.2,
    )
    (job,) = _chain_jobs(_muxed_tree(budget=_budget(150, ["U16"])))
    lines = job.deck.splitlines()
    assert job.title == "U15 (TPS63802) start-up from VBAT, vendor model"
    # The battery at the middle of its range, its ammeter at the source.
    assert "Vsrc src 0 PWL(0 0 5e-05 3.6)" in lines and "Vam_in src c0 0" in lines
    assert "V_sw_F1 c0 c1 0" in lines and "V_sw_U3 c1 vin 0" in lines
    assert "C7 0 c1 1e-05" in lines  # the mux input's capacitor stays
    assert not any(ln.startswith(("F1 ", "XU3")) for ln in lines)
    # EN on the chain's /IN2 is powered, not driven by U3.
    assert "XU15 0 c1 n1 0 sw_l1 sw_l2 0 n4 vin out TPS63802" in lines
    # 150 mA at 3.3 V from the budget.
    assert "Rload out lsw 22" in lines
    assert job.limits.setup == (
        "From the battery VBAT at 3.600 V (the middle of 3.000 V–4.200 V), as an ideal "
        "source through F1 (1A) as an ideal wire, U3 (TPS2121) as an ideal switch; "
        "load +3.3V's budget, 150 mA, without U16."
    )
    _, text, _ = verdict("startup", job.limits, _rows(649.5e-6, _ramp))
    assert text.endswith(" " + job.limits.setup)


def test_the_chain_takes_the_review_forms_battery_and_falls_back_to_the_rated_load():
    (job,) = _chain_jobs(_muxed_tree(battery=(4.8, 4.8), battery_override=True))
    assert "Vsrc src 0 PWL(0 0 5e-05 4.8)" in job.deck
    assert "Rload out lsw 1.65" in job.deck
    assert job.limits.setup.startswith("From the battery VBAT at 4.800 V (the review form's),")
    assert job.limits.setup.endswith("; load the rated 2000 mA, no budget for +3.3V.")


def test_without_a_battery_the_chain_runs_from_usb():
    tree = _muxed_tree()
    tree = tree.model_copy(update={"rails": [r for r in tree.rails if r.net != "VBAT"]})
    c = chain(tree, "+BATT")
    assert c is not None and (c.nets, c.kind, c.vin) == (("VBUS", "+BATT"), "usb", 5.0)
    # EN on /IN2 is off this chain now: U3 drives it, as far as the cut knows.
    got = plan(_muxed(), _status(), _files(), _reading(), ["startup"], tree)
    assert isinstance(got, Skip) and got.reason == "its EN is driven by U3"

    d = _muxed()
    d.nets["/IN2"].pop()
    d.nets["+BATT"].append(Node("U15", "2", "EN"))
    (job,) = _chain_jobs(tree, design=Design(d.parts, d.nets))
    assert "V_sw_U3 c0 vin 0" in job.deck.splitlines()
    assert job.limits.setup.startswith(
        "From USB VBUS at 5.000 V (USB's nominal, assumed; no min or max run), "
        "as an ideal source through U3"
    )


def test_the_chain_stops_at_an_upstream_regulators_rail():
    tree = PowerTree(
        rails=[
            _rail("VBUS", 5.0, 5.0, source="usb"),
            _rail("+5V", 5.0, 5.0, fed_by=["U2"]),
            _rail("+BATT", 5.0, 5.0, fed_by=["FB1"]),
            _rail("+3.3V", 3.3, 3.3, fed_by=["U15"], budget=_budget(330)),
        ],
        parts=[
            PowerPart(ref="U2", value="BOOST", kind="regulator", inputs=["VBUS"], output="+5V"),
            PowerPart(ref="FB1", value="600R", kind="pass", inputs=["+5V"], output="+BATT"),
            PowerPart(
                ref="U15", value="TPS63802", kind="regulator", inputs=["+BATT"], output="+3.3V"
            ),
        ],
    )
    c = chain(tree, "+BATT")
    assert c is not None and (c.nets, c.kind, c.vin) == (("+5V", "+BATT"), "rail", 5.0)
    got = plan(_orbit(), _status(), _files(), _reading(), ["startup"], tree)
    assert isinstance(got, list)
    assert "Rload out lsw 10" in got[0].deck
    assert got[0].limits.setup.startswith(
        "From U2's output +5V at 5.000 V (one value; no min or max run), as an ideal source"
    )


def test_a_model_without_input_and_output_pins_isnt_a_regulator():
    files = _files(["A", "B", "GND"])
    assert plan(_orbit(), _status(), files, _reading(), ["startup"]) is None


def test_numbered_model_pins_meet_the_boards_repeated_pin_names():
    # TPS63070's model has VIN_0, VIN_1, VOUT_0, VOUT_1; its symbol says VIN, VOUT.
    pins = [*TPS_PINS[:-2], "VIN_0", "VIN_1", "VOUT_0", "VOUT_1"]
    got = plan(_orbit(), _status(), _files(pins), _reading(), ["startup"])
    assert isinstance(got, list)
    lines = got[0].deck.splitlines()
    assert "XU15 0 vin n1 0 sw_l1 sw_l2 0 n4 vin vin out out TPS63802" in lines


def test_a_driver_with_inputs_on_several_nets_isnt_a_regulator():
    # DRV8837's IN1/IN2 and OUT1/OUT2 match the regulator pin names.
    design = _design(
        {"U7": "DRV8837", "U1": "ESP32"},
        {
            "+3V3": ["U7.1(VM)", "U7.8(VCC)", "U1.2(3V3)"],
            "/IN1": ["U7.6(IN1)", "U1.10(IO1)"],
            "/IN2": ["U7.5(IN2)", "U1.11(IO2)"],
            "/Motor/J_MOTOR_OUT_P": ["U7.2(OUT1)"],
            "/Motor/J_MOTOR_OUT_N": ["U7.3(OUT2)"],
            "GND": ["U7.4(GND)", "U1.1(GND)"],
        },
    )
    files = _files(["IN1", "IN2", "VCC", "VM", "GND", "OUT1", "OUT2"])
    status = _status("U7", "DRV8837", value="DRV8837")
    assert plan(design, status, files, _reading(), ["startup"]) is None


def test_a_mux_whose_model_draws_nothing_goes_in_wrapped():
    job = _muxed_job(Mux(_mux_files(), wrap=True, share=0.02))
    lines = job.deck.splitlines()
    # VOUT_0/VOUT_1 land on the board's OUT; the other input (VBUS) is its own node.
    assert "XU3 n1 c1 mx_u3 mx_u3 0 TPS2121_TRANS" in lines
    # The output through a sense source, the same current drawn from the input.
    assert "Vsense_U3 mx_u3 vin 0" in lines and "FU3 c1 0 Vsense_U3 1" in lines
    assert "Rleak_n1 n1 0 1G" in lines  # VBUS unpowered
    assert not any(ln.startswith("V_sw_U3") for ln in lines)
    assert '.include "tps63802.lib"' in lines and '.include "tps2121.lib"' in lines
    assert job.files["tps2121.lib"] == MUX_LIB and job.files["tps63802.lib"] == TPS_LIB
    assert _SWITCHING_OPTIONS in lines
    assert job.limits.setup.startswith(
        "From the battery VBAT at 3.600 V (the middle of 3.000 V–4.200 V), as an ideal "
        "source through F1 (1A) as an ideal wire, U3 (TPS2121) as its vendor model "
        "TPS2121_TRANS, its load current drawn from its input (the model draws 2 % of it "
        "there); load"
    )


def test_a_mux_whose_model_draws_its_load_goes_in_as_it_is():
    job = _muxed_job(Mux(_mux_files(), wrap=False, share=0.98))
    lines = job.deck.splitlines()
    assert "XU3 n1 c1 vin vin 0 TPS2121_TRANS" in lines
    assert not any(ln.startswith(("Vsense_", "FU3")) for ln in lines)
    assert "U3 (TPS2121) as its vendor model TPS2121_TRANS; load" in job.limits.setup


@pytest.mark.parametrize(
    ("mux", "reason"),
    [
        ("its model's probe run failed: boom", "its model's probe run failed: boom"),
        (
            Mux(_mux_files([*MUX_PINS, "ILIM"]), wrap=True, share=0.0),
            "its model's pin ILIM has no pin of that name on U3",
        ),
        (
            Mux(_mux_files(spiceinit=b"set ngbehavior=lt\n"), wrap=True, share=0.0),
            "its model's dialect differs from the regulator's",
        ),
    ],
)
def test_a_mux_falls_back_to_an_ideal_switch_saying_why(mux, reason):
    job = _muxed_job(mux)
    lines = job.deck.splitlines()
    assert "V_sw_U3 c1 vin 0" in lines and not any(ln.startswith("XU3") for ln in lines)
    assert "tps2121.lib" not in job.files
    assert f"U3 (TPS2121) as an ideal switch ({reason});" in job.limits.setup
