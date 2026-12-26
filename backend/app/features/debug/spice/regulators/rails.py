"""Which regulator feeds an enable or reset RC's rail, and the RC run with
that rail ramping up over the regulator's start-up time (``rc.with_ramp``).
"""

from app.features.debug.circuit.calculations.rc import RcLine
from app.features.debug.datasheets import regulator
from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.kicad.design import Design
from app.features.debug.spice import rc
from app.features.debug.spice.regulators.cut import regulator_of


def by_rail(jobs: list[rc.Job], design: Design) -> tuple[list[rc.Job], list[tuple[rc.Job, str]]]:
    """``jobs`` split into those that run now and the enable/reset RCs whose
    rail a regulator feeds, with that regulator's ref."""
    now: list[rc.Job] = []
    fed: list[tuple[rc.Job, str]] = []
    for job in jobs:
        rail = job.line.rail if isinstance(job.line, RcLine) else None
        ref = regulator_of(design, rail) if rail else None
        if ref is None:
            now.append(job)
        else:
            fed.append((job, ref))
    return now, fed


def ramped(fed: list[tuple[rc.Job, str]], reading: DatasheetReading) -> list[rc.Job]:
    """``fed``'s jobs, each on its regulator's rail."""
    return [rc.with_ramp(job, regulator.ramp(ref, reading)) for job, ref in fed]
