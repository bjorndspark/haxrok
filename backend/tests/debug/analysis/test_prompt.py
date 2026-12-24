"""The messages the model reads (``prompt``): numbered symptoms, pin warnings
and the ask about a simulation."""

from app.features.debug.analysis import prompt
from app.features.debug.analysis.prompt import number_symptoms
from tests.debug.fakes import FakeSpice, _ldo_reading, _ramped, _regulated_rc_design


def test_symptoms_are_numbered_by_line():
    symptoms = number_symptoms("- Fails on battery\n\n* Works on USB 5 V \n")
    assert [(s.id, s.text) for s in symptoms] == [
        ("s1", "Fails on battery"),
        ("s2", "Works on USB 5 V"),
    ]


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


async def test_ask_names_a_ramped_rc_run_and_its_verdict():
    sim = await _ramped(_regulated_rc_design("1n"), _ldo_reading(1000), FakeSpice())
    user = prompt.build_ask_message(sim, [], "Is EN safe?")
    assert (
        "## Kind\nRC (an ideal model), rail ramped over U2's start-up time, verdict flagged" in user
    )
