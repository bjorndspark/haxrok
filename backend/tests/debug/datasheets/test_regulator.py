"""The regulator's ratings and the downstream supply range, read from the
datasheet facts."""

import pytest

from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.datasheets.regulator import SwitchLimit, ratings, supply_range
from app.features.debug.schemas import LimitFact
from tests.debug.spice.regulators.fakes import _fact, _tps_facts


def test_ratings_read_the_regulators_datasheet_facts():
    rate = ratings(_tps_facts(dropout=True))
    assert rate.current == 2
    assert rate.accuracy == pytest.approx(0.01) and rate.accuracy_cited
    assert rate.startup == pytest.approx(545e-6)  # both times; the PG delay isn't one
    assert rate.dropout == pytest.approx(0.2)
    assert rate.vin == pytest.approx(3.6)  # no typical input: the conditions' VIN


def test_ratings_fall_back_without_facts():
    rate = ratings([_fact("Output current limit", None, 3, None, "A")])
    assert rate.current is None  # a limit isn't a rating
    assert rate.accuracy == 0.05 and not rate.accuracy_cited
    assert rate.startup is None and rate.dropout is None and rate.vin is None
    assert ratings([_fact("Input voltage", 2.5, 3.3, 5.5)]).vin == pytest.approx(3.3)


def test_ratings_take_a_rated_current_given_only_as_a_minimum():
    # TPS63070: "output current: min 2 A (VIN >= 4.5 V ...)"
    assert ratings([_fact("output current", 2, None, None, "A")]).current == 2


def test_ratings_read_a_switch_current_limit_not_an_output_limit():
    rate = ratings(
        [
            _fact("Output current limit", None, 3, None, "A"),
            _fact("Switch current limit", 3.5, 4.0, 4.5, "A"),
        ]
    )
    assert rate.switch_limits == (SwitchLimit(4.5, frozenset(), 1),)  # the most it lets through
    assert ratings([_fact("Output current limit", None, 3, None, "A")]).switch_limits == ()
    (peak,) = ratings([_fact("Peak current limit", None, 1800, None, "mA")]).switch_limits
    assert peak.amps == 1.8


@pytest.mark.parametrize(
    ("parameter", "conditions", "modes"),
    [
        ("Peak current limit, boost mode", "VIN >= 2.5 V", {"boost"}),
        ("Buck switch current limit", "", {"buck"}),
        ("ILIM_BUCK", "", {"buck"}),
        ("Switch current limit, step-down mode", "", {"buck"}),
        ("Switch current limit, buck-boost mode", "", {"buck-boost"}),
        ("Switch current limit (buck/boost)", "", {"buck-boost"}),
        ("Switch current limit, buck and buck-boost mode", "", {"buck", "buck-boost"}),
        ("Peak current limit", "boost mode, VIN = 3 V", {"boost"}),
        ("Peak current limit", "boost operation", {"boost"}),
        ("Peak current limit", "buck-mode", {"buck"}),
        ("Peak current limit", "mode: buck", {"buck"}),
        ("Peak current limit", "buck-boost mode", {"buck-boost"}),
        ("Peak current limit", "boost capacitor charged", set()),  # not a mode
        ("Switch current limit, buck and boost", "", set()),  # one limit for both
        ("Peak current limit", "buck and boost mode", set()),
        ("Switch current limit", "", set()),
        # The converter's kind, then the mode.
        ("Buck-boost switch current limit, boost mode", "", {"boost"}),
        ("Buck-boost peak current limit", "buck mode", {"buck"}),
    ],
)
def test_a_switch_current_limit_keeps_the_modes_its_fact_names(
    parameter: str, conditions: str, modes: set[str]
):
    (limit,) = ratings([_fact(parameter, None, 4, None, "A", conditions)]).switch_limits
    assert limit.modes == modes


def test_a_valley_or_negative_limit_doesnt_stand_in_for_a_peak_limit():
    peak = _fact("Peak current limit", None, 4.5, None, "A")
    valley = _fact("Valley current limit, buck mode", None, 3, None, "A")
    negative = _fact("Negative inductor current limit, buck mode", None, 1, None, "A")
    assert [x.amps for x in ratings([valley, negative, peak]).switch_limits] == [4.5]
    assert [x.amps for x in ratings([valley, negative]).switch_limits] == [3]


def test_a_time_isnt_a_switch_current_limit():
    rate = ratings([_fact("Peak current limit ramp time", None, 224, None, "µs")])
    assert rate.switch_limits == () and rate.startup == pytest.approx(224e-6)


def test_supply_range_is_the_widest_that_holds_the_rail():
    facts = [
        _fact("Supply voltage VDD", 1.7, None, 3.6),
        _fact("Analog supply VDDA", 2.4, None, 3.6),
        _fact("VDD rising threshold", 1.6, None, 1.8),
        _fact("Supply voltage VBAT", 1.0, None, 1.8),
    ]
    assert supply_range(facts, 3.3) == (1.7, 3.6, 1)
    assert supply_range(facts[2:], 3.3) is None


def test_an_uncited_accuracy_is_assumed_and_an_absurd_start_up_time_dropped():
    from app.features.debug.datasheets.regulator import ramp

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
