"""The boards, project files, model answers and fake backends that several
test files share: kicad-cli, the datasheet and SPICE model finders, ngspice."""

import json
import pathlib
from collections.abc import Sequence

from app.features.debug import service
from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.datasheets import regulator
from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.kicad.cli import KicadOutput
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.kicad.project import Project
from app.features.debug.schemas import (
    Analysis,
    Calculation,
    Cite,
    Claim,
    DatasheetStatus,
    Fix,
    Hypothesis,
    LimitFact,
    SpiceModelStatus,
)
from app.features.debug.spice.runner import Log, Run

ROOT_SCH = b'(kicad_sch (version 20231120)\n (sheet (property "Sheetfile" "power.kicad_sch"))\n)'
SUB_SCH = b"(kicad_sch (version 20231120))"
NETLIST = """(export (version "E")
  (components
    (comp (ref "U2") (value "TPS63070RNMR") (footprint "VQFN-15")
      (libsource (lib "TPS63070RNMR") (part "TPS63070RNMR") (description "")))
    (comp (ref "U9") (value "LM358") (footprint "SOIC-8")
      (libsource (lib "Amplifier") (part "LM358") (description "")))
    (comp (ref "L1") (value "1u5") (footprint "L_1210")
      (libsource (lib "Device") (part "L") (description ""))))
  (nets
    (net (code "1") (name "+3V3")
      (node (ref "L1") (pin "2") (pintype "passive"))
      (node (ref "U2") (pin "7") (pinfunction "VOUT") (pintype "output"))
      (node (ref "U2") (pin "9") (pinfunction "L2") (pintype "passive")))
    (net (code "2") (name "/Power/SW1")
      (node (ref "L1") (pin "1") (pintype "passive"))
      (node (ref "U2") (pin "11") (pinfunction "L1") (pintype "passive")))))
"""


ERC = json.dumps(
    {
        "sheets": [
            {
                "path": "/Power/",
                "violations": [
                    {
                        "type": "multiple_net_names",
                        "severity": "warning",
                        "description": "Both +3V3 and SW2 are attached to the same items",
                        "items": [{"description": "Label 'SW2'"}],
                    }
                ],
            }
        ]
    }
)


class FakeKicad:
    """Returns the fixed netlist and ERC, and ``drc`` (with ``skipped``) as
    the DRC when the project has a board."""

    def __init__(self, drc: str = "", skipped: str = "") -> None:
        self.projects: list[Project] = []
        self.drc, self.skipped = drc, skipped

    async def export(self, project: Project) -> KicadOutput:
        self.projects.append(project)
        if not project.board:
            return KicadOutput(netlist=NETLIST, erc=ERC)
        return KicadOutput(netlist=NETLIST, erc=ERC, drc=self.drc, drc_skipped=self.skipped)


class FakeDatasheets:
    """Finds no datasheet and touches no network; records which parts it
    was asked about."""

    def __init__(self, *_: object) -> None:
        self.asked: list[list[str]] = []

    async def find(self, parts: Sequence[Part]) -> list[DatasheetStatus]:
        self.asked.append([p.ref for p in parts])
        return [
            DatasheetStatus(ref=p.ref, value=p.value, status="not_found", reason="faked")
            for p in parts
        ]


class FakeSpiceModels:
    """Finds no model and touches no network; records what it was given."""

    def __init__(self, *_: object) -> None:
        self.asked: list[tuple[list[str], list[str], str]] = []

    async def find(
        self,
        parts: Sequence[Part],
        datasheets: Sequence[DatasheetStatus],
        files: dict[str, bytes],
        root: str,
    ) -> list[SpiceModelStatus]:
        self.asked.append(([p.ref for p in parts], [d.ref for d in datasheets], root))
        return [
            SpiceModelStatus(ref=p.ref, value=p.value, status="none", reason="faked") for p in parts
        ]


def _tiny_pdf(pages: list[str]) -> bytes:
    """A valid PDF, one Helvetica line per page ("" = an empty page)."""
    n = len(pages)
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode(),
    ]
    font = 3 + 2 * n
    for i, text in enumerate(pages):
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode() if text else b""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {4 + 2 * i} 0 R "
            f"/Resources << /Font << /F1 {font} 0 R >> >> >>".encode()
        )
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def _files() -> list[tuple[str, bytes]]:
    return [
        ("board/board.kicad_pro", b"{}"),
        ("board/board.kicad_sch", ROOT_SCH),
        ("board/power.kicad_sch", SUB_SCH),
    ]


def _analysis() -> Analysis[Claim]:
    return Analysis[Claim](
        hypotheses=[
            Hypothesis[Claim](
                id="h1",
                rank=1,
                severity=None,
                title="L2 is on the output rail",
                summary="s",
                claims=[
                    Claim(
                        text="U2.9 (L2) is on +3V3.",
                        evidence="schematic",
                        cites=[Cite(kind="pin_on_net", pin="U2.9", net="+3V3", id=None)],
                    ),
                    Claim(
                        text="U2.9 is the output-side inductor connection.",
                        evidence="datasheet",
                        cites=[Cite(kind="pin_function", pin="U2.9", net=None, id=None)],
                    ),
                    Claim(
                        text="It reads 0 ohm.",
                        evidence="measurement",
                        cites=[Cite(kind="measurement", pin=None, net=None, id="m2")],
                    ),
                ],
                explains=["s1"],
                does_not_explain=[],
                confirm=[],
                fix=Fix(schematic=[], rework=[]),
            )
        ],
        open_questions=[],
        glossary=[],
    )


async def _collect(prepared: service.Prepared, model: service.Model) -> list[tuple[str, dict]]:
    return [(e["event"], json.loads(e["data"])) async for e in service.stream(prepared, model)]


async def _diagnose(system: str, user: str) -> str:
    return "1. L2 tied to VOUT."


async def _structure(system: str, user: str) -> Analysis[Claim]:
    return _analysis()


def _rc_wrdata(netlist: str) -> str:
    """What ngspice's wrdata writes for the deck: the node of an ideal RC,
    from a rail that steps on at t = 0 (``DC v``) or ramps linearly from
    0 V (``PWL(0 0 T v)``)."""
    import math

    values: dict[str, float] = {}
    ramp = 0.0
    for row in netlist.splitlines():
        cols = row.split()
        if cols and cols[0] == "Vpull" and cols[3].startswith("PWL("):
            ramp, values["Vpull"] = float(cols[5]), float(cols[6].rstrip(")"))
        elif cols and cols[0] in {"Vpull", "Rpull", "Cbus"}:
            values[cols[0]] = float(cols[3] if cols[0] != "Vpull" else cols[4])
    v, tau = values["Vpull"], values["Rpull"] * values["Cbus"]

    def node(t: float) -> float:
        if not ramp:
            return v * (1 - math.exp(-t / tau))
        # A ramp at slope v/T lags by tau; after T the node settles from there.
        lagging = (v / ramp) * (min(t, ramp) - tau * (1 - math.exp(-min(t, ramp) / tau)))
        return v - (v - lagging) * math.exp(-max(0.0, t - ramp) / tau)

    stop = ramp + 5 * tau
    return "\n".join(f" {t:.6e}  {node(t):.6e}" for t in (i * stop / 200 for i in range(201)))


class FakeSpice:
    """Answers like ngspice for an RC deck, or with ``reply`` when given."""

    def __init__(self, reply: str | None = "rc", timeout_s: float | None = None) -> None:
        self.reply = reply
        self.decks: list[str] = []

    async def run(self, netlist: str) -> str | None:
        self.decks.append(netlist)
        return _rc_wrdata(netlist) if self.reply == "rc" else self.reply

    async def load(self, netlist: str, files: dict[str, bytes]) -> Log | None:
        return None  # as if ngspice weren't installed

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        return None


def _vbus_i2c() -> Design:
    """SDA pulled up to VBUS (5 V) on an MCU and a sensor powered from +3V3;
    SCL pulled up to +3V3 as it should be."""
    return _design(
        {"U1": ("MCU", "x:y"), "U2": ("SENSOR", "x:y")}
        | {r: ("4k7", "Device:R") for r in ("R1", "R2")},
        {
            "VBUS": ["R1.1"],
            "+3V3": ["R2.1", "U1.1(VDD)", "U2.1(VDD)"],
            "SDA": ["R1.2", "U1.2(SDA)", "U2.2(SDA)"],
            "SCL": ["R2.2", "U1.3(SCL)", "U2.3(SCL)"],
        },
    )


async def _simulated(design: Design, fake: FakeSpice) -> tuple[list[Calculation], list]:
    from app.features.debug.spice import rc

    calcs = calc_lookup(design)
    return calcs, [s async for s in rc.simulate(rc.plan(calcs, design), fake)]


def _rc_design() -> Design:
    return _design(
        {"U1": ("ESP32-C3-MINI-1", "x:y"), "R1": ("10k", "Device:R"), "C1": ("1u", "Device:C")},
        {"+3V3": ["R1.1", "U1.1(VDD)"], "EN": ["R1.2", "C1.1", "U1.8(EN)"], "GND": ["C1.2"]},
    )


def _regulated_rc_design(c: str = "1u") -> Design:
    """The ESP32-C3's EN RC on +3V3, which an LDO (U2) makes from +5V."""
    return _design(
        {
            "U1": ("ESP32-C3-MINI-1", "x:y"),
            "U2": ("AP2112K-3.3", "x:y"),
            "R1": ("10k", "Device:R"),
            "C1": (c, "Device:C"),
        },
        {
            "+5V": ["U2.1(VIN)", "U2.3(EN)"],
            "+3V3": ["U2.5(VOUT)", "R1.1", "U1.1(VDD)"],
            "EN": ["R1.2", "C1.1", "U1.8(EN)"],
            "GND": ["C1.2", "U2.2(GND)"],
        },
    )


def _ldo_reading(startup_us: float | None = 1000) -> DatasheetReading:
    limits = [
        LimitFact(
            parameter="Output voltage accuracy",
            kind="characteristic",
            pins=[],
            all_pins=False,
            min=-2,
            typ=None,
            max=2,
            unit="%",
            conditions="",
            page=3,
        )
    ]
    if startup_us is not None:
        limits.append(
            LimitFact(
                parameter="Start-up time",
                kind="characteristic",
                pins=[],
                all_pins=False,
                min=None,
                typ=startup_us,
                max=None,
                unit="µs",
                conditions="",
                page=4,
            )
        )
    return DatasheetReading(limits={"U2": limits})


async def _ramped(design: Design, reading: DatasheetReading, fake: FakeSpice):
    """``design``'s one RC delay, simulated as the stream does once the
    datasheets are read."""
    from app.features.debug.circuit.calculations.rc import RcLine
    from app.features.debug.spice import rc
    from app.features.debug.spice.regulators.cut import regulator_of

    (job,) = rc.plan(calc_lookup(design), design)
    assert isinstance(job.line, RcLine) and job.line.rail == "+3V3"
    ref = regulator_of(design, job.line.rail)
    assert ref == "U2"
    (sim,) = [s async for s in rc.simulate([rc.with_ramp(job, regulator.ramp(ref, reading))], fake)]
    return sim


def _record(path: pathlib.Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines()]


async def _one_simulation():
    _, (sim,) = await _simulated(_rc_design(), FakeSpice())
    return sim


async def _finished_run() -> tuple[dict, dict]:
    """The design summary and checked result of a faked run, as the browser holds them."""
    prepared = await service.prepare(
        _files(), "Dead", [], FakeKicad(), FakeDatasheets(), FakeSpiceModels()
    )
    events = await _collect(prepared, service.Model(diagnose=_diagnose, structure=_structure))
    assert events[0][0] == "design_summary" and events[-1][0] == "result"
    return events[0][1], events[-1][1]


def _buck(top: str, bottom: str) -> Design:
    parts = {
        "U5": Part("U5", "SY8088", "Rust_Board:SY8088", ""),
        "R2": Part("R2", top, "Device:R", ""),
        "R3": Part("R3", bottom, "Device:R", ""),
    }
    nets = {
        "+3V3": [Node("R2", "1", "")],
        "Net-(U5-FB)": [Node("R2", "2", ""), Node("R3", "1", ""), Node("U5", "5", "FB")],
        "GND": [Node("R3", "2", "")],
    }
    return Design(parts, nets)


def _design(parts: dict[str, tuple[str, str]], nets: dict[str, list[str]]) -> Design:
    """parts: ref -> (value, lib). nets: name -> ["REF.PIN(FUNC)", ...]."""

    def node(token: str) -> Node:
        ref_pin, _, func = token.partition("(")
        ref, _, pin = ref_pin.partition(".")
        return Node(ref, pin, func.rstrip(")"))

    return Design(
        {r: Part(r, v, lib, "") for r, (v, lib) in parts.items()},
        {name: [node(t) for t in tokens] for name, tokens in nets.items()},
    )


def _uart(tx_net: list[str], rx_net: list[str], mcu: str = "STM32F030C8Tx") -> Design:
    """An MCU U1 and a CP2102 U2; each net holds the given nodes."""
    parts = {"U1": (mcu, "x:y"), "U2": ("CP2102-GMR", "x:y"), "J1": ("Conn", "x:y")}
    return _design(parts, {"USART1_TX": tx_net, "USART1_RX": rx_net})
