"""Finding keys, the review file and how a review compares with its baseline."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.features.debug.schemas.vocabulary import Severity


class FindingKey(BaseModel):
    """What a finding is about, the same on two revisions of one circuit
    (``keys.build``, plan 011). ``id`` is the finding's id in this run only
    (cf3, wf1, pw1, h2). ``key`` is exact for the backend's findings
    (``part_rating:C12``, ``wiring:U2.9``); for a model issue it is
    ``issue:`` and the pins its verified cites name (``issue:U16.7,U22.25``),
    which two runs match only loosely. ``pins`` maps each pin the finding
    names (all its part's pins, for a finding about a whole part) to that
    pin's fingerprint, which changes when its part or anything on its net
    does."""

    source: Literal["calculation", "wiring", "pin_warning", "issue"]
    id: str
    key: str
    pins: dict[str, str]


class ReviewFinding(BaseModel):
    """One finding as the review file keeps it: its key, where it came from,
    its pins' fingerprints, and its title (a model issue's title, the
    backend finding's text) and severity (model issues only)."""

    key: str
    source: Literal["calculation", "wiring", "pin_warning", "issue"]
    pins: dict[str, str]
    title: str
    severity: Severity | None = None


class Waiver(BaseModel):
    """A finding the team accepted (plan 011 step 4): its key, source and
    title, and its pins' fingerprints when it was accepted, so a later review
    can tell when its circuit changed. The browser writes it; the server
    only reads it back from the review file."""

    key: str
    source: Literal["calculation", "wiring", "pin_warning", "issue"]
    pins: dict[str, str]
    title: str
    reason: str
    by: str = Field(description="The name the user typed; there is no auth.")
    date: datetime


class ReviewFile(BaseModel):
    """``<project>.review.json`` (plan 011): the last review's findings, the
    baseline the next review is compared with, and the waivers. The user
    keeps it next to the ``.kicad_pro``, so it travels with the project and
    git shows what a review changed. Version 2 keys and fingerprints pins
    (plan 011 step 3); version 1 keyed whole parts."""

    version: Literal[2] = 2
    project: str
    run_id: str
    date: datetime
    findings: list[ReviewFinding]
    waivers: list[Waiver] = Field(default_factory=list)


class IssueMark(BaseModel):
    """How a model issue compares with the baseline. ``unchanged`` is
    "likely the same" as the baseline issue titled ``earlier``: their cited
    pins mostly overlap. ``changed_pins`` names the pins both cite whose
    circuit changed since."""

    id: str = Field(description="The hypothesis id in this run (h1, …).")
    mark: Literal["new", "unchanged"]
    earlier: str | None = None
    changed_pins: list[str] = Field(default_factory=list)


class WaiverHit(BaseModel):
    """A waiver that found a finding of this run: a backend finding by its
    exact key, a model issue by the same loose match as ``IssueMark``.
    ``lapsed_pins`` names the pins both name whose circuit changed since the
    waiver; when it is empty the finding stays quiet."""

    id: str = Field(description="The finding's id in this run (h1, wf1, …).")
    index: int = Field(description="The waiver's place in the next file's waivers.")
    waiver: Waiver
    lapsed_pins: list[str] = Field(default_factory=list)


class ReviewDiff(BaseModel):
    """The ``review_diff`` event, review mode only, just before the result:
    each model issue against the baseline, the baseline's issues that are
    gone, the waivers that found a finding, this run's keyed findings (what
    the browser writes a new waiver from), and the review file to save for
    the next revision. With no baseline, ``marks``, ``fixed`` and ``waived``
    are empty; ``note`` says why a review file that was sent couldn't be
    used."""

    baseline_run_id: str = ""
    baseline_date: datetime | None = None
    note: Literal["unreadable", "unknown_version"] | None = None
    marks: list[IssueMark] = Field(default_factory=list)
    fixed: list[ReviewFinding] = Field(default_factory=list)
    waived: list[WaiverHit] = Field(default_factory=list)
    found: list[FindingKey] = Field(default_factory=list)
    next: ReviewFile
