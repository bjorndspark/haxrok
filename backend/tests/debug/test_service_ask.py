"""The service's follow-ups: questions about a simulation or a result, and
what-if runs. The model and ngspice are faked."""

import pytest

from app.core.errors import BadRequestError
from app.features.debug import service
from app.features.debug.analysis import prompt
from tests.debug.fakes import (
    FakeSpice,
    _finished_run,
    _ldo_reading,
    _one_simulation,
    _ramped,
    _regulated_rc_design,
    _simulated,
    _vbus_i2c,
)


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
