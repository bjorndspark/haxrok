"""The boards, datasheet facts, models and fake runners that the regulator
tests share."""

from app.features.debug.datasheets.facts import DatasheetReading
from app.features.debug.kicad.design import Design, Node, Part
from app.features.debug.schemas import (
    LimitFact,
    PowerPart,
    PowerRail,
    PowerTree,
    RailBudget,
    SpiceModelStatus,
)
from app.features.debug.spice.convert import ModelFiles
from app.features.debug.spice.regulators.decks import plan
from app.features.debug.spice.regulators.types import Job, Mux
from app.features.debug.spice.runner import Run

TPS_PINS = ["AGND", "EN", "FB", "GND", "L1", "L2", "MODE", "PG", "VIN", "VOUT"]
TPS_LIB = b".SUBCKT TPS63802 AGND EN FB GND L1 L2 MODE PG VIN VOUT\nR1 VIN VOUT 1\n.ENDS\n"


def _fact(parameter: str, mn=None, typ=None, mx=None, unit="V", conditions="") -> LimitFact:
    return LimitFact(
        parameter=parameter,
        kind="characteristic",
        pins=[],
        all_pins=False,
        min=mn,
        typ=typ,
        max=mx,
        unit=unit,
        conditions=conditions,
        page=1,
    )


def _design(parts: dict[str, str], nets: dict[str, list[str]]) -> Design:
    """parts: ref -> value. nets: name -> ["REF.PIN(FUNC)", ...]."""

    def node(token: str) -> Node:
        ref_pin, _, func = token.partition("(")
        ref, _, pin = ref_pin.partition(".")
        return Node(ref, pin, func.rstrip(")"))

    return Design(
        {r: Part(r, v, "", "") for r, v in parts.items()},
        {name: [node(t) for t in tokens] for name, tokens in nets.items()},
    )


def _orbit() -> Design:
    """A buck-boost (TPS63802) from a battery to +3.3V, feeding an MCU
    whose NRST has an RC from the rail."""
    return _design(
        {
            "U15": "TPS63802",
            "U16": "STM32",
            "L1": "0.47u",
            "R6": "100k",
            "R7": "1M",
            "R8": "100k",
            "R9": "10k",
            "C9": "100n",
            "C13": "22u",
            "C14": "10u",
        },
        {
            "+BATT": ["U15.1(VIN)", "U15.2(EN)", "C14.1"],
            "+3.3V": ["U15.9(VOUT)", "R7.1", "R6.1", "R9.1", "C13.1", "U16.1(VDD)"],
            "/FB": ["U15.3(FB)", "R7.2", "R8.1"],
            "/L1": ["U15.5(L1)", "L1.1"],
            "/L2": ["U15.6(L2)", "L1.2"],
            "/PG": ["U15.8(PG)", "R6.2"],
            "/NRST": ["U16.7(NRST)", "R9.2", "C9.1"],
            "GND": [
                "U15.4(GND)",
                "U15.10(AGND)",
                "U15.7(MODE)",
                "R8.2",
                "C9.2",
                "C13.2",
                "C14.2",
                "U16.2(VSS)",
            ],
        },
    )


def _tps_facts(dropout: bool = False) -> list[LimitFact]:
    facts = [
        _fact("Input voltage range", 1.3, None, 5.5),
        _fact("Output current", None, None, 2, "A", "VIN = 3.6 V"),
        _fact("Output voltage accuracy", -1, None, 1, "%", "VIN = 3.6 V"),
        _fact("Start-up time", None, 224, None, "µs"),
        _fact("Soft-start time", None, 321, None, "us"),
        _fact("Power-good delay", None, 50, None, "µs"),
    ]
    if dropout:
        facts.append(_fact("Dropout voltage", None, 200, 300, "mV"))
    return facts


def _reading(dropout: bool = False, **more: list[LimitFact]) -> DatasheetReading:
    return DatasheetReading(
        limits={
            "U15": _tps_facts(dropout),
            "U16": [_fact("Supply voltage VDD", 1.7, None, 3.6)],
            **more,
        }
    )


def _status(ref: str = "U15", subckt: str = "TPS63802", **kw) -> SpiceModelStatus:
    base = {
        "ref": ref,
        "value": "TPS63802",
        "status": "pspice",
        "source": "upload",
        "file": "tps63802.lib",
        "subckt": subckt,
        "loads": True,
    }
    return SpiceModelStatus(**{**base, **kw})


def _files(pins: list[str] = TPS_PINS) -> ModelFiles:
    return ModelFiles("tps63802.lib", "TPS63802", pins, {}, {"tps63802.lib": TPS_LIB})


# How the orbit decks' verdicts end when no power tree is given.
ORBIT_SETUP = (
    " From an ideal 3.600 V source on +BATT (the datasheet's typical input);"
    " load the rated 2000 mA, no budget for +3.3V."
)


def _jobs(
    analyses=("startup",), design: Design | None = None, corner: str | None = "nominal", **kw
) -> list[Job]:
    """The orbit's planned decks at ``corner`` (None: every corner's)."""
    got = plan(design or _orbit(), _status(), _files(), _reading(**kw), analyses)
    assert isinstance(got, list)
    return [j for j in got if corner is None or j.corner == corner]


def _muxed() -> Design:
    """The orbit board behind a fused battery and USB through a power mux
    (U3); U15's EN sits on the mux's battery input."""
    d = _orbit()
    nets = {
        **d.nets,
        "VBAT": [Node("J2", "1", ""), Node("F1", "1", "")],
        "/IN2": [
            Node("F1", "2", ""),
            Node("U3", "2", "IN2"),
            Node("C7", "1", ""),
            Node("U15", "2", "EN"),
        ],
        "VBUS": [Node("J1", "1", "VBUS"), Node("U3", "1", "IN1")],
        "+BATT": [Node("U3", "3", "OUT"), Node("U15", "1", "VIN"), Node("C14", "1", "")],
        "GND": [*d.nets["GND"], Node("C7", "2", ""), Node("U3", "4", "GND")],
    }
    parts = {
        **d.parts,
        "U3": Part("U3", "TPS2121", "", ""),
        "F1": Part("F1", "1A", "Device:Fuse", ""),
        "C7": Part("C7", "10u", "", ""),
        "J1": Part("J1", "USB_C", "", ""),
        "J2": Part("J2", "BATT", "", ""),
    }
    return Design(parts, nets)


def _rail(net: str, lo: float, hi: float, source=None, fed_by=(), budget=None) -> PowerRail:
    return PowerRail(
        net=net,
        source=source,
        min=lo,
        max=hi,
        basis="named",
        inferred=False,
        note="",
        fed_by=list(fed_by),
        loads=[],
        budget=budget,
    )


def _muxed_tree(battery=(3.0, 4.2), budget: RailBudget | None = None, **kw) -> PowerTree:
    return PowerTree(
        rails=[
            _rail("VBAT", *battery, source="battery"),
            _rail("VBUS", 5.0, 5.0, source="usb"),
            _rail("/IN2", *battery, fed_by=["F1"]),
            _rail("+BATT", battery[0], 5.0, fed_by=["U3"]),
            _rail("+3.3V", 3.3, 3.3, fed_by=["U15"], budget=budget),
        ],
        parts=[
            PowerPart(ref="F1", value="1A", kind="pass", inputs=["VBAT"], output="/IN2"),
            PowerPart(
                ref="U3", value="TPS2121", kind="switch", inputs=["VBUS", "/IN2"], output="+BATT"
            ),
            PowerPart(
                ref="U15", value="TPS63802", kind="regulator", inputs=["+BATT"], output="+3.3V"
            ),
        ],
        **kw,
    )


def _chain_jobs(
    tree: PowerTree,
    analyses=("startup",),
    design: Design | None = None,
    corner: str | None = "nominal",
) -> list[Job]:
    """The chain's planned decks at ``corner`` (None: every corner's)."""
    got = plan(design or _muxed(), _status(), _files(), _reading(), analyses, tree)
    assert isinstance(got, list), got
    return [j for j in got if corner is None or j.corner == corner]


def _rows(
    stop: float, out, vin=lambda t: 3.6, rst=lambda t: 0.0, pg=lambda t: 0.0, step: float = 5e-6
) -> list[tuple[float, ...]]:
    """(t, out, vin, rst, pg) samples: the orbit decks' probes."""
    n = round(stop / step)
    return [(t, out(t), vin(t), rst(t), pg(t)) for t in (i * step for i in range(n + 1))]


def _ramp(t: float, rise: float = 200e-6, top: float = 3.3) -> float:
    return min(t / rise, 1.0) * top


def _wrdata(rows: list[tuple[float, ...]]) -> str:
    return "\n".join(" ".join(f"{r[0]:.6e} {v:.6e}" for v in r[1:]) for r in rows) + "\n"


class FakeRunner:
    """Answers a start-up deck with a clean ramp, and a load-step deck with
    None (as if ngspice weren't installed)."""

    def __init__(self) -> None:
        self.decks: list[str] = []

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        self.decks.append(netlist)
        if "Istep" in netlist:
            return None
        rows = _rows(649.5e-6, _ramp, rst=lambda t: _ramp(t, 500e-6))
        return Run(0, _wrdata(rows), "")


MUX_LIB = b".SUBCKT TPS2121_TRANS IN1 IN2 VOUT_0 VOUT_1 GND\nR1 IN1 VOUT_0 1\n.ENDS\n"
MUX_PINS = ["IN1", "IN2", "VOUT_0", "VOUT_1", "GND"]


def _mux_files(pins: list[str] = MUX_PINS, spiceinit: bytes | None = None) -> ModelFiles:
    files = {"tps2121.lib": MUX_LIB}
    if spiceinit is not None:
        files[".spiceinit"] = spiceinit
    return ModelFiles("tps2121.lib", "TPS2121_TRANS", pins, {}, files)


def _muxed_job(mux: Mux | str) -> Job:
    got = plan(_muxed(), _status(), _files(), _reading(), ["startup"], _muxed_tree(), {"U3": mux})
    assert isinstance(got, list), got
    return next(j for j in got if j.corner == "nominal")


def _probe_log(iin: float, iout: float) -> str:
    return (
        f"iin                 =  {iin:e} from=  8.000000e-04 to=  1.000000e-03\n"
        f"iout                =  {iout:e} from=  8.000000e-04 to=  1.000000e-03\n"
    )


class ProbeRunner(FakeRunner):
    """Answers a mux's probe with an input drawing 1 % of the output."""

    async def transient(self, netlist: str, files: dict[str, bytes]) -> Run | None:
        if "model probe" in netlist.splitlines()[0]:
            self.decks.append(netlist)
            return Run(0, "", _probe_log(1e-3, 0.1))
        return await super().transient(netlist, files)


def _mux_status() -> SpiceModelStatus:
    return _status("U3", "TPS2121_TRANS", value="TPS2121", file="tps2121.lib")
