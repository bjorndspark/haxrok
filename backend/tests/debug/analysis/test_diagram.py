"""The diagram of a hypothesis (``diagram``): the cited IC, its nets and the
pins drawn as miswired."""

from app.features.debug.analysis import diagram
from app.features.debug.circuit import pins
from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from app.features.debug.kicad.design import parse_netlist
from app.features.debug.schemas import Calculation, CheckedClaim, Fix, Hypothesis
from tests.debug.fakes import NETLIST, _analysis, _uart


def test_diagram_shows_the_cited_ic_its_nets_and_the_flagged_pin():
    design = parse_netlist(NETLIST)
    findings = pins.lookup(design).findings
    [h] = [
        Hypothesis[CheckedClaim](
            **h.model_dump(exclude={"claims"}),
            claims=[CheckedClaim(**c.model_dump()) for c in h.claims],
        )
        for h in _analysis().hypotheses
    ]
    d = diagram.build(h, design, diagram.miswired_pins(findings, []))
    assert d is not None
    assert (d.ic, d.value) == ("U2", "TPS63070RNMR")
    # U2.7 isn't cited, but it is on the flagged pin's net, so it is shown.
    assert [(p.pin, p.name, p.flagged) for p in d.pins] == [
        ("U2.7", "VOUT", False),
        ("U2.9", "L2", True),
    ]
    [net] = d.nets
    assert net.name == "+3V3"
    assert [(m.pin, m.inductor) for m in net.members] == [("L1.2", True)]
    assert net.more == 0


def test_no_diagram_without_an_ic_pin():
    h = Hypothesis[CheckedClaim](
        id="h2",
        rank=2,
        severity=None,
        title="t",
        summary="s",
        claims=[CheckedClaim(text="The cable has no data wires.", evidence="none", cites=[])],
        explains=[],
        does_not_explain=[],
        confirm=[],
        fix=Fix(schematic=[], rework=[]),
    )
    assert diagram.build(h, parse_netlist(NETLIST), set()) is None


def test_a_uart_flag_draws_its_pins_red_in_the_diagram():
    design = _uart(["U1.30(PA9)", "U2.26(TXD)"], ["U1.31(PA10)", "U2.25(RXD)"])
    miswired = diagram.miswired_pins([], calc_lookup(design))
    h = Hypothesis[CheckedClaim](
        id="h1",
        rank=1,
        severity="will_fail",
        title="UART TX to TX",
        summary="s",
        claims=[
            CheckedClaim(
                text="U1.30 (PA9) drives USART1_TX, as does U2.26.", evidence="schematic", cites=[]
            )
        ],
        explains=[],
        does_not_explain=[],
        confirm=[],
        fix=Fix(schematic=[], rework=[]),
    )
    d = diagram.build(h, design, miswired)
    assert d is not None and d.ic == "U1"
    assert [(p.pin, p.flagged) for p in d.pins] == [("U1.30", True)]
    # A value calculation, flagged or not, isn't a miswired pin.
    value = Calculation(
        id="cf1",
        kind="i2c_pullup",
        ic="U1",
        pins=["U1.30"],
        value=1.0,
        unit="",
        expected=None,
        flagged=True,
        text="",
    )
    assert diagram.miswired_pins([], [value]) == set()
