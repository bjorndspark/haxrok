"""What the model returns: ``Analysis`` and the models inside it."""

from typing import Literal

from pydantic import Field

from app.features.debug.schemas.vocabulary import CiteKind, Evidence, Severity, _Strict


class Cite(_Strict):
    """One reference a claim rests on. Flat rather than a tagged union: strict
    structured output handles flat objects more reliably."""

    kind: CiteKind = Field(
        description="pin_on_net: the pin is on that net in the netlist. pin_name: the pin's "
        "name as the netlist gives it, e.g. U2.9(L2). erc: an ERC entry. drc: a KiCad DRC "
        "entry (drc-1). layout: a layout fact (pl1). pin_function: what "
        "the pin does, from the pin table. datasheet: a datasheet fact (ds1) or a deviation "
        "from a typical application (dv1). reference: a "
        "reference note (rd1) or calculated value (cf1). measurement: a value the user entered."
    )
    pin: str | None = Field(
        description='Pin as REF.PIN, e.g. "U2.9". Required for pin_on_net, pin_name and '
        "pin_function."
    )
    net: str | None = Field(description="Net name exactly as in the netlist. For pin_on_net.")
    id: str | None = Field(
        description='ERC entry id ("erc-3"), DRC entry id ("drc-1"), layout fact id ("pl2"), '
        'datasheet fact or deviation id ("ds4", "dv2"), '
        'reference id ("rd2", "cf1") or measurement id ("m1").'
    )


class Claim(_Strict):
    """A single fact. One fact per claim, so each can be checked on its own."""

    text: str = Field(description="One fact, in plain words a hobbyist understands.")
    evidence: Evidence
    cites: list[Cite] = Field(
        description="Every pin, net, ERC or DRC entry, layout fact or measurement the text uses."
    )


class SetupChange(_Strict):
    """A connection change to make before a test is powered up."""

    action: Literal["disconnect", "connect"]
    pin: str = Field(description="REF.PIN being changed.")
    net: str | None = Field(description="disconnect: the net it leaves. connect: a net it joins.")
    to_pin: str | None = Field(description="connect: a REF.PIN it is wired to, instead of a net.")


class Reading(_Strict):
    """One possible outcome of a confirm step and what it would mean."""

    reading: str = Field(description='What the user sees, e.g. "Board boots, +3V3 ≈ 3.3 V".')
    establishes: str = Field(
        description="What this outcome shows, including when it shows nothing."
    )
    supports: list[str] = Field(description="Hypothesis ids this outcome supports.")
    rules_out: list[str] = Field(description="Hypothesis ids this outcome rules out.")


class ConfirmStep(_Strict):
    """A bench test. A step that changes the board must leave the circuit in a
    complete, intended configuration (``setup``), or its result means nothing."""

    id: str = Field(description='Unique, e.g. "h1-c1".')
    purpose: Literal["test_cause", "check_board_matches_schematic"]
    instruction: str
    setup: list[SetupChange] = Field(description="Changes to make before power. Empty if none.")
    tool: Literal["multimeter", "scope", "look", "other"]
    power: Literal["off", "on"]
    practical: bool = Field(description="False if a hobbyist can't do it by hand (e.g. QFN pins).")
    practical_note: str | None
    readings: list[Reading]


class BoardRework(_Strict):
    """A rework step's link to the board's copper, anchored by two pads.
    ``evidence.check`` accepts a cut or drill_via when a track (cut) or via
    (drill_via) of ``net`` lies on the copper path between the pads, and a
    jumper when both pads are on the board."""

    action: Literal["cut", "jumper", "drill_via"] = Field(
        description="cut: cut a track. jumper: a wire between two pads. drill_via: drill out a via."
    )
    net: str | None = Field(
        description="cut and drill_via: the net the track or via is on, as in the netlist. "
        "jumper: null."
    )
    from_pad: str = Field(description='A pad as REF.PIN, e.g. "U1.2".')
    to_pad: str = Field(
        description="cut and drill_via: the pad at the other end of the copper path the "
        "track or via is on. jumper: the pad the wire goes to."
    )


class ReworkStep(_Strict):
    """Physical rework on the bench. Always unverified. ``board`` ties it to
    the board's copper, when the user sent the board."""

    text: str
    practical: bool
    practical_note: str | None
    board: BoardRework | None = Field(
        description="The track, via or jumper on the board, when the step cuts a track, "
        "drills a via or adds a wire between pads. Null otherwise, and always null when no "
        "board was sent."
    )


class Fix(_Strict):
    """A part fact recalled from memory (a threshold, a reference voltage, a
    recommended circuit) is unverified and never alone makes a part wrong. When
    the cause depends on one, the hypothesis's first confirm step checks it, and
    every change here says to make it only after that check."""

    schematic: list[str] = Field(description="Changes for the next revision of the schematic.")
    rework: list[ReworkStep] = Field(description="Bodges for the board on the bench.")


class Hypothesis[C: Claim](_Strict):
    id: str = Field(description='Unique, e.g. "h1".')
    rank: int = Field(description="1 is the most likely cause (review: the most severe issue).")
    severity: Severity | None = Field(
        description="Review mode only: how badly the issue hurts the board. Null when debugging."
    )
    title: str
    summary: str = Field(description="The mechanism in plain words, 2-4 sentences.")
    claims: list[C]
    explains: list[str] = Field(description="Symptom ids this hypothesis explains.")
    does_not_explain: list[str] = Field(description="Symptom ids it can't explain.")
    confirm: list[ConfirmStep]
    fix: Fix


class OpenQuestion(_Strict):
    text: str
    suggested_check: str | None


class GlossaryEntry(_Strict):
    term: str
    definition: str


class Analysis[C: Claim](_Strict):
    """The full answer. ``Analysis[Claim]`` is the model's output schema."""

    hypotheses: list[Hypothesis[C]]
    open_questions: list[OpenQuestion] = Field(description="What the input can't answer.")
    glossary: list[GlossaryEntry] = Field(description="Jargon used above, defined plainly.")
