"""A simulation's report (``report``) for the RC simulations. The vendor-model
ones are in ``tests/scripts/test_review.py``. ngspice is faked."""

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.schemas import SimValue
from app.features.debug.spice import rc
from app.features.debug.spice.report import HEADINGS, report
from tests.debug.fakes import FakeSpice, _rc_design, _simulated, _vbus_i2c


async def test_an_i2c_report_says_what_is_outside_its_limit_without_a_verdict():
    _, (sim,) = await _simulated(_vbus_i2c(), FakeSpice())
    text = report(sim)
    assert "| Bus capacitance | 30 pF | Assumption: 10 pF per IC or connector pin" in text
    assert "| Lowest supply of a part on the line | 3.3 V |" in text
    assert "the supply pin of U1, U2 |" in text
    assert "| at most 3.6 V | **no** |" in text
    assert "No verdict is given for this kind of simulation, but a value is outside" in text


async def test_an_rc_report_without_a_regulator_judges_nothing():
    _, (sim,) = await _simulated(_rc_design(), FakeSpice())
    text = report(sim)
    assert "| Rail's rise | at once, at 0 s | Assumption: no regulator found" in text
    assert "| Time to 63 % | " in text and "| none | not checked |" in text
    assert "judges nothing" in text


async def test_a_failed_run_keeps_its_question():
    design = _vbus_i2c()
    jobs = rc.plan(calc_lookup(design), design)
    (sim,) = [s async for s in rc.simulate_or_fail(jobs, FakeSpice(reply=None))]
    assert sim.verdict == "failed"
    assert "How does the I²C line rise" in report(sim)


async def test_text_from_the_project_cant_add_a_line_a_column_or_html():
    _, (sim,) = await _simulated(_rc_design(), FakeSpice())
    assert sim.grounds is not None
    forged = SimValue(name="R1", value="1k | 2k\n## Verdict", source="unknown", where="<img src=x>")
    grounds = sim.grounds.model_copy(update={"values": [forged], "why": "a\n## Verdict"})
    text = report(sim.model_copy(update={"grounds": grounds, "title": "EN\n# x"}))
    assert [x[3:] for x in text.splitlines() if x.startswith("## ")] == list(HEADINGS)
    assert "| R1 | 1k \\| 2k ## Verdict | Not known: &lt;img src=x> |" in text
    assert "R1, 1k | 2k ## Verdict: its source is not known." in text
