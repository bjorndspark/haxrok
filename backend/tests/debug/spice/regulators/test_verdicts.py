"""The regulator verdicts: the waveform against the datasheet limits, and
reading ngspice's samples and ammeter peaks."""

import dataclasses

import pytest

from app.features.debug.spice.regulators.types import Skip
from app.features.debug.spice.regulators.verdicts import (
    parse_columns,
    parse_peaks,
    result,
    skipped,
    verdict,
)
from app.features.debug.spice.runner import Run
from tests.debug.spice.regulators.fakes import ORBIT_SETUP, _jobs, _ramp, _rows, _wrdata


def test_a_clean_startup_passes():
    (job,) = _jobs()
    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6))
    got, text, _ = verdict("startup", job.limits, rows)
    assert got == "passed"
    assert text.startswith("Reaches 3.267 V at ")
    assert "settles at 3.300 V" in text and "ceiling 3.600 V (U16 supply max)" in text
    assert text.endswith(" U15.8 (PG) stays low." + ORBIT_SETUP)

    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6), pg=lambda t: _ramp(t, 400e-6))
    _, text, _ = verdict("startup", job.limits, rows)
    assert "U15.8 (PG) rises at 200 µs." in text  # half its 3.3 V peak


def test_a_burst_into_a_switch_pin_above_the_limit_is_flagged():
    (job,) = _jobs()
    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6))
    peaks = {"in": (1.2, 60e-6), "l1": (0.9, 300e-6), "l2": (12.5, 80e-6)}
    got, text, _ = verdict("startup", job.limits, rows, peaks)
    assert got == "flagged"
    assert text.startswith(
        "U15 draws 12.50 A into U15.6 (L2) on /L2 at 80 µs, above 4.00 A "
        "(2× the rated 2 A, not cited). Reaches 3.267 V at "
    )
    assert text.endswith(
        " Peak currents: into U15.5 (L1) on /L1 0.90 A at 300 µs; "
        "into U15.6 (L2) on /L2 12.50 A at 80 µs; from the input 1.20 A at 60 µs." + ORBIT_SETUP
    )

    got, text, _ = verdict("startup", job.limits, rows, {**peaks, "l2": (1.8, 80e-6)})
    assert got == "passed" and "into U15.6 (L2) on /L2 1.80 A at 80 µs" in text

    # A wrong output and a burst are both said.
    low = _rows(649.5e-6, lambda t: _ramp(t, top=3.1))
    got, text, _ = verdict("startup", job.limits, low, peaks)
    assert got == "flagged" and text.startswith("U15's output never reaches 3.267 V")
    assert ". U15 draws 12.50 A into U15.6 (L2)" in text


def test_startup_flags_overshoot_a_missed_band_and_an_early_reset():
    (job,) = _jobs()

    def overshoot(t: float) -> float:
        return 3.8 if 200e-6 <= t <= 220e-6 else _ramp(t)

    got, text, _ = verdict("startup", job.limits, _rows(649.5e-6, overshoot, rst=lambda t: 0.0))
    assert got == "flagged"
    assert "peaks at 3.800 V, above 3.600 V (U16 supply max)" in text

    got, text, _ = verdict("startup", job.limits, _rows(649.5e-6, lambda t: _ramp(t, top=3.1)))
    assert got == "flagged" and "never reaches 3.267 V" in text
    assert "settles at 3.100 V, outside 3.267 V–3.333 V (±1 %)" in text

    early = _rows(649.5e-6, lambda t: _ramp(t, 400e-6), rst=lambda t: _ramp(t, 100e-6))
    got, text, _ = verdict("startup", job.limits, early)
    assert got == "flagged"
    assert "releases U16.7 (NRST) at " in text and "before the rail reaches 3.267 V" in text


def test_load_step_flags_a_droop_below_the_downstream_minimum():
    _, step = _jobs(("startup", "load_step"))
    t1 = step.limits.t_event

    def dip(depth: float):
        return lambda t: depth if t1 <= t <= t1 + 10e-6 else _ramp(t)

    got, text, _ = verdict("load_step", step.limits, _rows(step.limits.stop, dip(3.1)))
    assert got == "passed"
    assert text.startswith("Droops to 3.100 V at the step, back in band ")

    got, text, _ = verdict("load_step", step.limits, _rows(step.limits.stop, dip(1.5)))
    assert got == "flagged"
    assert "droops to 1.500 V, below 1.700 V (U16 supply min)" in text


def test_dropout_flags_regulation_lost_close_to_the_nominal_input():
    (drop,) = _jobs(("dropout",), dropout=True)
    lim = drop.limits
    t1, stop = lim.t_event, lim.stop

    def vin(t: float) -> float:
        return 3.6 if t <= t1 else 3.6 - (3.6 - lim.vin_end) * (t - t1) / (stop - t1)

    def follows(margin: float):
        return lambda t: min(_ramp(t), vin(t) - margin)

    got, text, _ = verdict("dropout", lim, _rows(stop, _ramp, vin))  # a buck-boost holds on
    assert got == "passed"
    assert text == (
        "Stays in band (3.267 V–3.333 V (±1 %)) down to 2.940 V in. "
        "The datasheet's dropout puts it near 3.500 V." + ORBIT_SETUP
    )

    got, text, _ = verdict("dropout", lim, _rows(stop, follows(0.2), vin))
    assert got == "flagged"
    assert "leaves its band at 3.461 V in, only 0.139 V below the nominal 3.600 V" in text

    got, text, _ = verdict(
        "dropout", dataclasses.replace(lim, vin=4.0), _rows(stop, follows(0.2), vin)
    )
    assert got == "passed" and text.startswith(
        "Leaves its band (3.267 V–3.333 V (±1 %)) at 3.461 V"
    )


def test_parse_columns_takes_one_time_column():
    text = " 0.0 1.0 0.0 3.6\n 1e-6 1.5 1e-6 3.6\n"
    assert parse_columns(text, 2) == [(0.0, 1.0, 3.6), (1e-6, 1.5, 3.6)]
    with pytest.raises(ValueError, match="no samples"):
        parse_columns("No. of Data Rows : 0\n", 2)


def test_parse_peaks_reads_the_meas_lines():
    log = (
        "pk_in               =  2.880005e+00 at=  5.000000e-05\n"
        "pk_l2               =  1.772828e+00 at=  3.747500e-04\n"
        "pk_l1 = nan at= nan\n"
        "nk_in               = -3.000000e-01 at=  1.000000e-05\n"
        "nk_l2               = -2.500000e+00 at=  2.000000e-04\n"
        "Error: measure  pk_x  (MAX) : out of interval\n"
    )
    peaks = parse_peaks(log)
    assert peaks["in"] == (2.880005, 5e-5) and peaks["l2"] == (-2.5, 2e-4)
    assert "x" not in peaks


def test_result_says_passed_timed_out_or_failed():
    (job,) = _jobs()
    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6), step=0.25e-6)
    sim = result("vm1", job, Run(0, _wrdata(rows), ""))
    assert (sim.id, sim.ref, sim.analysis, sim.verdict) == ("vm1", "U15", "startup", "passed")
    assert sim.calc_id is None and sim.t_unit == "µs"
    assert len(sim.t) <= 240 and sim.t[-1] == pytest.approx(649.5)
    assert max(sim.v) == pytest.approx(3.3)
    assert [lv.label for lv in sim.levels] == [
        "band low (±1 %)",
        "band high (±1 %)",
        "U16 supply max",
    ]
    assert [lv.band for lv in sim.levels] == ["low", "high", None]

    sim = result("vm1", job, Run(None, None, "partial"))
    assert sim.verdict == "timed_out" and sim.text.startswith("ngspice was stopped after ")
    assert sim.t == [] and sim.v == []

    sim = result("vm1", job, Run(1, None, "Error: unknown subckt: TPS63802\n"))
    assert sim.verdict == "failed" and "unknown subckt" in sim.text

    sim = result("vm1", job, Run(0, "garbage\n", ""))
    assert sim.verdict == "failed"
    assert sim.text == "The run failed: its output was unreadable (no samples)"


def test_result_reads_the_ammeters_peaks_from_the_log():
    (job,) = _jobs()
    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6), step=0.25e-6)
    sim = result("vm1", job, Run(0, _wrdata(rows), "pk_l2 = 1.25e+01 at= 8.0e-05\n"))
    assert sim.verdict == "flagged" and sim.text.startswith("U15 draws 12.50 A into U15.6 (L2)")
    assert [(p.name, p.label, p.a, p.t_s) for p in sim.peaks] == [
        ("l2", "into U15.6 (L2) on /L2", 12.5, 8e-5)
    ]
    assert sim.fix_of is None and sim.finding is None


def test_a_burst_out_of_a_switch_pin_counts_too():
    # L1 sources its inductor's current: the burst is the MIN, negative.
    (job,) = _jobs()
    rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6), step=0.25e-6)
    log = "pk_l2 = 1.0e-03 at= 3.0e-04\nnk_l2 = -1.25e+01 at= 8.0e-05\n"
    sim = result("vm1", job, Run(0, _wrdata(rows), log))
    assert sim.verdict == "flagged"
    assert sim.text.startswith("U15 draws 12.50 A out of U15.6 (L2)")
    assert [(p.label, p.a) for p in sim.peaks] == [("out of U15.6 (L2) on /L2", -12.5)]


def test_a_skip_becomes_a_simulation_without_samples():
    sim = skipped("vm3", Skip("U17", "U17 (LDO)", "it has no rated current"))
    assert (sim.id, sim.verdict, sim.deck, sim.t, sim.levels) == ("vm3", "skipped", "", [], [])
    assert sim.title == "U17 (LDO), vendor model"
    assert sim.text == "Not simulated: it has no rated current."
