"""Datasheet reading tests: the fact reader's checks, cache and failures, and
how its facts reach the pin table, the prompt and the evidence checker. The
model is a fake extractor; no network."""

from pathlib import Path

import pytest

from app.core.errors import UpstreamError
from app.features.debug.analysis import prompt
from app.features.debug.analysis.evidence import EvidenceContext, check_claim
from app.features.debug.circuit import pins
from app.features.debug.datasheets import facts, pdf
from app.features.debug.datasheets.facts import FactReader
from app.features.debug.datasheets.prompt import DATASHEET_FACTS
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.schemas import (
    AppPart,
    BootLevel,
    Cite,
    Claim,
    DatasheetFacts,
    DatasheetStatus,
    LimitFact,
    LimitKind,
    PinFact,
    PinRuleFact,
    PinRuleKind,
    SequencingFact,
)

# --- the fact reader -------------------------------------------------------------------


def _design() -> Design:
    """An MCU (U1) with BOOT0 and VDD wired, and two of the same LDO."""
    parts = {
        "U1": Part("U1", "STM32F030C8T6", "", "LQFP-48"),
        "U3": Part("U3", "RT9013-33", "", "SOT-23-5"),
        "U4": Part("U4", "RT9013-33", "", "SOT-23-5"),
    }
    nets = {
        "+3V3": [Node("U1", "1", "VDD"), Node("U3", "5", "VOUT"), Node("U4", "5", "VOUT")],
        "GND": [Node("U1", "47", "VSS"), Node("U3", "2", "GND"), Node("U4", "2", "GND")],
        "/BOOT0": [Node("U1", "44", "BOOT0")],
    }
    return Design(parts, nets)


def _sheet(ref: str, value: str, name: str) -> DatasheetStatus:
    return DatasheetStatus(
        ref=ref,
        value=value,
        status="found",
        url=f"https://example.com/{name}.pdf",
        path=f"/app/data/datasheets/{name}.pdf",
    )


def _limit(
    parameter: str,
    lo: float | None,
    hi: float | None,
    page: int,
    kind: LimitKind = "recommended",
    pins: tuple[str, ...] = (),
) -> LimitFact:
    return LimitFact(
        parameter=parameter,
        kind=kind,
        pins=list(pins),
        all_pins=False,
        min=lo,
        typ=None,
        max=hi,
        unit="V",
        conditions="",
        page=page,
    )


MCU_FACTS = DatasheetFacts(
    pins=[
        PinFact(
            pin="44", name="BOOT0", function="Selects the boot memory.", role="signal", page=33
        ),
        PinFact(pin="44", name="BOOT0", function="A duplicate.", role="signal", page=33),
        # not sent
        PinFact(pin="1", name="VDD", function="Digital supply.", role="supply_in", page=99),
        PinFact(pin="12", name="PA2", function="GPIO.", role="signal", page=33),  # not on the board
    ],
    limits=[
        _limit("VDD supply voltage", 2.4, 3.6, 44, pins=("1", "48")),  # 48 isn't wired
        _limit("VBAT supply voltage", 1.65, 3.6, 98),  # not sent
    ],
    application=[
        AppPart(
            role="decoupling capacitor",
            kind="capacitor",
            value="100 nF",
            pins=["1", "48"],  # 48 isn't wired on this board
            page=44,
            min=None,
            max=None,
            unit="",
            range_page=None,
            required=True,
        ),
    ],
    pin_rules=[],
    sequencing=[],
)

VDDA = AppPart(
    role="VDDA filter capacitor",
    kind="capacitor",
    value="1 µF",
    pins=["9"],
    page=44,
    min=0.1,
    max=None,
    unit="µF",
    range_page=99,
    required=False,
)

LDO_FACTS = DatasheetFacts(
    pins=[PinFact(pin="5", name="VOUT", function="Regulated output.", role="supply_out", page=2)],
    limits=[_limit("Input voltage", 2.2, 5.5, 3)],
    application=[],
    pin_rules=[],
    sequencing=[],
)


class FakeExtractor:
    """Answers by part from canned facts, recording each call."""

    def __init__(self, by_value: dict[str, DatasheetFacts | Exception]) -> None:
        self.by_value = by_value
        self.calls: list[str] = []

    async def __call__(self, system: str, user: str) -> DatasheetFacts:
        assert system == DATASHEET_FACTS
        value = user.splitlines()[0].removeprefix("Part: ")
        self.calls.append(value)
        answer = self.by_value[value]
        if isinstance(answer, Exception):
            raise answer
        return answer


class DictCache:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    async def get(self, key: str) -> str | None:
        return self.data.get(key)

    async def put(self, key: str, value: str) -> None:
        self.data[key] = value


def _pages(path: Path) -> list[pdf.Page]:
    if "stm32" in path.name:
        return [pdf.Page(1, "Features"), pdf.Page(33, "Pinout"), pdf.Page(44, "Limits")]
    return [pdf.Page(n, f"page {n}") for n in (1, 2, 3)]


SHEETS = [
    _sheet("U1", "STM32F030C8T6", "stm32f030"),
    _sheet("U3", "RT9013-33", "rt9013"),
    _sheet("U4", "RT9013-33", "rt9013"),
]


async def test_reader_keeps_only_facts_on_sent_pages_and_board_pins():
    extract = FakeExtractor({"STM32F030C8T6": MCU_FACTS, "RT9013-33": LDO_FACTS})
    reading = await FactReader(extract, DictCache(), _pages).read(_design(), SHEETS)

    assert reading.pins["U1"] == {"44": ("BOOT0", "Selects the boot memory. (p.33)")}
    assert [(f.id, f.ref) for f in reading.facts] == [
        ("ds1", "U1"),
        ("ds2", "U1"),
        ("ds3", "U3"),
        ("ds4", "U4"),
    ]
    assert reading.facts[0].text == (
        "p.44 recommended operating: VDD supply voltage: min 2.4, max 3.6 V, pins 1"
    )
    assert reading.facts[1].text == (
        "p.44 typical application: decoupling capacitor, capacitor 100 nF, on pins 1"
    )
    assert reading.ids == {"ds1", "ds2", "ds3", "ds4"}
    assert [a.role for a in reading.application["U1"]] == ["decoupling capacitor"]
    assert reading.text.startswith(
        "U1, from https://example.com/stm32f030.pdf:\n  ds1 p.44 recommended operating: VDD"
    )
    assert not reading.failed


async def test_two_of_the_same_part_share_one_read_and_a_cache_hit_reads_none():
    cache = DictCache()
    extract = FakeExtractor({"STM32F030C8T6": MCU_FACTS, "RT9013-33": LDO_FACTS})
    await FactReader(extract, cache, _pages).read(_design(), SHEETS)
    assert sorted(extract.calls) == ["RT9013-33", "STM32F030C8T6"]
    assert len(cache.data) == 2

    again = FakeExtractor({})
    reading = await FactReader(again, cache, _pages).read(_design(), SHEETS)
    assert again.calls == []
    assert set(reading.pins) == {"U1", "U3", "U4"}


async def test_a_corrupt_cache_entry_is_read_again():
    cache = DictCache()
    extract = FakeExtractor({"STM32F030C8T6": MCU_FACTS})
    reader = FactReader(extract, cache, _pages)
    await reader.read(_design(), SHEETS[:1])
    cache.data = dict.fromkeys(cache.data, "{not json")
    await reader.read(_design(), SHEETS[:1])
    assert extract.calls == ["STM32F030C8T6", "STM32F030C8T6"]


async def test_failures_leave_the_ic_out_and_the_others_read():
    def pages(path: Path) -> list[pdf.Page]:
        if "rt9013" in path.name:
            return []
        return _pages(path)

    extract = FakeExtractor({"STM32F030C8T6": UpstreamError("gateway down")})
    reading = await FactReader(extract, DictCache(), pages).read(_design(), SHEETS)
    assert reading.failed["U1"] == "the model couldn't read it: gateway down"
    assert reading.failed["U3"] == reading.failed["U4"] == "the PDF has no text (a scan?)"
    assert reading.pins == {} and reading.facts == [] and reading.text == ""


async def test_a_broken_pdf_is_a_failure_not_an_error():
    def broken(path: Path) -> list[pdf.Page]:
        raise ValueError("bad xref")

    reading = await FactReader(FakeExtractor({}), DictCache(), broken).read(_design(), SHEETS)
    assert reading.failed["U1"] == "the PDF couldn't be read (ValueError)"


async def test_sheets_not_found_or_off_the_board_are_not_read():
    sheets = [
        DatasheetStatus(ref="U1", value="STM32F030C8T6", status="not_found"),
        _sheet("U9", "LM358", "lm358"),
    ]
    extract = FakeExtractor({})
    reading = await FactReader(extract, DictCache(), _pages).read(_design(), sheets)
    assert extract.calls == [] and reading.failed == {}


def test_check_filters_application_pins_to_the_board():
    checked = facts.check(MCU_FACTS, {33, 44}, {"1", "44", "47"})
    assert [p.pin for p in checked.pins] == ["44"]
    assert checked.application[0].pins == ["1"]
    [vdd] = checked.limits
    assert vdd.pins == ["1"]


def test_check_keeps_a_part_but_drops_a_range_read_from_a_page_not_sent():
    with_vdda = DatasheetFacts(pins=[], limits=[], application=[VDDA], pin_rules=[], sequencing=[])
    [kept] = facts.check(with_vdda, {44, 45}, {"9"}).application
    assert (kept.role, kept.min, kept.unit, kept.range_page) == (
        "VDDA filter capacitor",
        None,
        "",
        None,
    )
    [ranged] = facts.check(with_vdda, {44, 99}, {"9"}).application
    assert (ranged.min, ranged.unit, ranged.range_page) == (0.1, "µF", 99)


def _pin_rule(
    pins: list[str],
    page: int,
    kind: PinRuleKind = "strapping",
    level: BootLevel = "high",
    condition: str = "",
    **timing: object,
) -> PinRuleFact:
    """A pin rule; ``timing`` sets its RC numbers (default null)."""
    fields: dict[str, object] = {
        "internal_pull": None,
        "pull_kohms": None,
        "threshold": None,
        "hold_ms": None,
    }
    return PinRuleFact.model_validate(
        {"kind": kind, "pins": pins, "boot_level": level, "condition": condition}
        | {"text": "Boot mode.", "page": page}
        | fields
        | timing
    )


def test_check_keeps_pin_rules_on_sent_pages_and_board_pins_only():
    rules = [
        _pin_rule(["44", "48"], 33),  # 48 isn't on the board
        _pin_rule(["48"], 33),  # no pin left on the board
        _pin_rule(["44"], 99),  # page not sent
    ]
    read = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=rules, sequencing=[])
    [kept] = facts.check(read, {33}, {"44"}).pin_rules
    assert kept.pins == ["44"] and kept.page == 33


def test_check_drops_rc_numbers_no_datasheet_prints():
    rules = [
        _pin_rule(["44"], 33, internal_pull="high", pull_kohms=45, threshold=0.75, hold_ms=3),
        _pin_rule(["44"], 33, internal_pull="high", pull_kohms=0, threshold=2.0, hold_ms=-1),
    ]
    read = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=rules, sequencing=[])
    sane, insane = facts.check(read, {33}, {"44"}).pin_rules
    assert (sane.pull_kohms, sane.threshold, sane.hold_ms) == (45, 0.75, 3)
    assert (insane.internal_pull, insane.pull_kohms, insane.threshold, insane.hold_ms) == (
        "high",
        None,
        None,
        None,
    )


def test_fact_line_gives_a_strapping_pins_rc_numbers():
    rules = [
        _pin_rule(["27"], 9, internal_pull="high", pull_kohms=45, threshold=0.75, hold_ms=3),
        _pin_rule(["26"], 9, level="low", internal_pull="low"),
    ]
    read = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=rules, sequencing=[])
    assert [line for _, line in facts._fact_lines(read)] == [
        "pin rule: strapping, pins 27, normal boot needs it high, internal pull-up 45 kΩ, "
        "threshold 0.75 × VDD, hold time 3 ms: Boot mode.",
        "pin rule: strapping, pins 26, normal boot needs it low, internal pull-down: Boot mode.",
    ]


def test_fact_line_names_a_pin_rule_with_its_boot_level_and_condition():
    rules = [
        _pin_rule(["27"], 9),
        _pin_rule(["28", "29"], 4, kind="reserved", level="either", condition="with octal PSRAM"),
    ]
    read = DatasheetFacts(pins=[], limits=[], application=[], pin_rules=rules, sequencing=[])
    assert facts._fact_lines(read) == [
        (9, "pin rule: strapping, pins 27, normal boot needs it high: Boot mode."),
        (4, "pin rule: reserved, pins 28, 29, with octal PSRAM: Boot mode."),
    ]


def _seq(first: list[str], then: list[str], page: int, time_limit: str = "") -> SequencingFact:
    return SequencingFact(
        first=first,
        then=then,
        order="first",
        time_limit=time_limit,
        text="VDDA must be provided first.",
        page=page,
    )


def test_check_keeps_sequencing_on_sent_pages_and_board_pins_only():
    read = DatasheetFacts(
        pins=[],
        limits=[],
        application=[],
        pin_rules=[],
        sequencing=[
            _seq(["9", "99"], ["1", "24"], 13),  # 99 isn't on the board
            _seq(["99"], ["1"], 13),  # nothing left on one side
            _seq(["9"], ["1"], 50),  # page not sent
        ],
    )
    [kept] = facts.check(read, {13}, {"1", "9", "24"}).sequencing
    assert (kept.first, kept.then, kept.page) == (["9"], ["1", "24"], 13)


def test_fact_line_gives_a_sequencing_requirement_and_its_time_limit():
    read = DatasheetFacts(
        pins=[],
        limits=[],
        application=[],
        pin_rules=[],
        sequencing=[_seq(["9"], ["1", "24"], 13, "within 1 ms")],
    )
    assert facts._fact_lines(read) == [
        (
            13,
            "power sequencing: pins 9 up before or with pins 1, 24, within 1 ms: "
            "VDDA must be provided first.",
        )
    ]


def test_fact_line_shows_the_allowed_range_and_optional_parts():
    vdda = VDDA.model_copy(update={"max": 22})
    lines = facts._fact_lines(
        DatasheetFacts(pins=[], limits=[], application=[vdda], pin_rules=[], sequencing=[])
    )
    assert lines == [
        (
            44,
            "typical application: VDDA filter capacitor, capacitor 1 µF, on pins 9, "
            "allowed min 0.1, max 22 µF (p.99), optional",
        )
    ]


# --- where the facts go --------------------------------------------------------------


def _buck_boost() -> Design:
    parts = {"U2": Part("U2", "TPS63070RNMR", "", "VQFN-15"), "L1": Part("L1", "1u5", "", "")}
    nets = {
        "+3V3": [Node("U2", "7", "VOUT"), Node("U2", "9", "L2"), Node("L1", "2", "")],
        "/SW1": [Node("U2", "11", "L1"), Node("L1", "1", "")],
    }
    return Design(parts, nets)


def test_datasheet_pins_replace_the_hand_written_lines_but_wiring_checks_stay():
    design = _buck_boost()
    table = pins.lookup(design)
    read = {"U2": {"9": ("L2", "Output-side switch node. (p.4)")}}
    lookup = pins.lookup(design, datasheet_pins=read)

    assert "U2 (TPS63070RNMR), from its datasheet:" in lookup.text
    assert "U2.9 L2: Output-side switch node. (p.4)" in lookup.text
    assert "U2.7" not in lookup.text  # only what the datasheet read covers
    assert lookup.pin_refs == {"U2.9"}
    assert [f.pin for f in lookup.findings] == [f.pin for f in table.findings] == ["U2.9"]


def test_pin_order_puts_numbers_first_then_ball_names():
    assert sorted(["10", "A2", "2", "B1", "1"], key=pins.pin_order) == ["1", "2", "10", "A2", "B1"]


def test_datasheet_facts_section_only_when_there_are_some():
    common = {
        "symptoms": [],
        "measurements": [],
        "netlist": "n",
        "erc": "e",
        "pin_table": "p",
        "findings": "f",
    }
    assert "## Datasheet facts" not in prompt.build_user_message(**common)
    with_facts = prompt.build_user_message(**common, datasheet_facts="U1, from x:\n  ds1 p.44 …\n")
    assert "## Datasheet facts" in with_facts and "ds1 p.44" in with_facts


@pytest.mark.parametrize(("cite_id", "kept"), [("ds1", True), ("ds9", False), (None, False)])
def test_a_datasheet_cite_needs_a_fact_that_was_read(cite_id: str | None, kept: bool):
    ctx = EvidenceContext(
        design=_buck_boost(),
        erc={},
        pin_data=frozenset(),
        symptom_ids=frozenset(),
        measurement_ids=frozenset(),
        datasheet_ids=frozenset({"ds1", "ds2"}),
    )
    claim = Claim(
        text="VDD may be at most 3.6 V.",
        evidence="datasheet",
        cites=[Cite(kind="datasheet", pin=None, net=None, id=cite_id)],
    )
    checked = check_claim(claim, ctx)
    assert (checked.evidence == "datasheet") is kept
    assert checked.downgraded is not kept
