"""The UART direction calculation.

- **uart**: always flagged. A net joining two IC transmit outputs, or IC
  receive inputs and nothing that transmits; both lines of one link wrong
  is reported once, as swapped. Direction comes from the pin's name or,
  for MCU pins named by port (PA9, GPIO0), from ``UART_PINS``.
"""

import re
from dataclasses import dataclass

from app.features.debug.circuit.calculations.nodes import _head, _ic_nodes
from app.features.debug.kicad.design import Design, Node
from app.features.debug.schemas import Calculation


@dataclass(frozen=True)
class UartPins:
    """The UART direction of MCU pins named only by port (PA9, GPIO0), for
    a part family. ``pins`` maps the symbol's pin name to its UART signal."""

    value_prefix: str
    pins: dict[str, str]
    source: str


_STM32_F0_G0 = {
    "PA2": "USART2_TX",
    "PA3": "USART2_RX",
    "PA9": "USART1_TX",
    "PA10": "USART1_RX",
    "PA14": "USART2_TX",
    "PA15": "USART2_RX",
    "PB6": "USART1_TX",
    "PB7": "USART1_RX",
}
# The small F030s have one USART: USART1 on all of these pins.
_STM32_F030_SMALL = {pin: "USART1_" + sig.rsplit("_", 1)[1] for pin, sig in _STM32_F0_G0.items()}
_ST_PIN_DATA = "ST STM32_open_pin_data (github.com/STMicroelectronics), mcu/"

UART_PINS: tuple[UartPins, ...] = (
    # Most specific prefix first: the first match wins.
    UartPins("STM32F030F4", _STM32_F030_SMALL, _ST_PIN_DATA + "STM32F030F4Px"),
    UartPins("STM32F030K6", _STM32_F030_SMALL, _ST_PIN_DATA + "STM32F030K6Tx"),
    UartPins("STM32F030", _STM32_F0_G0, _ST_PIN_DATA + "STM32F030C8Tx"),
    UartPins("STM32G030", _STM32_F0_G0, _ST_PIN_DATA + "STM32G030F6Px, G030K(6-8)Tx"),
    UartPins(
        "STM32F103",
        {
            "PA2": "USART2_TX",
            "PA3": "USART2_RX",
            "PA9": "USART1_TX",
            "PA10": "USART1_RX",
            "PB6": "USART1_TX",
            "PB7": "USART1_RX",
            "PB10": "USART3_TX",
            "PB11": "USART3_RX",
        },
        _ST_PIN_DATA + "STM32F103C(8-B)Tx",
    ),
    # Table 279: UART TX on GPIO 0, 4, 8, … and RX on GPIO 1, 5, 9, … (function F2).
    UartPins(
        "RP2040",
        {
            f"GPIO{n + k}": f"UART{0 if n in (0, 12, 16, 28) else 1}_{'TX' if k == 0 else 'RX'}"
            for n in range(0, 29, 4)
            for k in (0, 1)
        },
        "RP2040 Datasheet (build 2025-02-20), 2.19.2 Function Select, Table 279",
    ),
)

# Families whose USART has a TX/RX swap bit (ST's CMSIS device headers).
_SWAP_BIT = ("STM32F030", "STM32G030")

# A whole token of a pin name: TX, TXD, TXD0, U0TXD, U1RXD, … USART1_TX is
# split into USART1 and TX before matching.
_UART_TOKEN = re.compile(r"^(?:U\d)?(TX|RX)D?\d?$", re.IGNORECASE)
# Pins whose TX/RX names a status, not the data line (TX_LED, RXEN).
_NOT_DATA = {"LED", "EN", "ACT", "IND"}
# CAN and LIN transceivers name their input TXD (it takes the controller's
# TX), so an MCU TX on a transceiver's TXD is correct.
_TRANSCEIVER = re.compile(r"^(CAN[HL]?|LIN)$", re.IGNORECASE)


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[_/\-. ]", name.upper()) if t]


def _uart_dir(design: Design, node: Node) -> tuple[str, str, str] | None:
    """("TX" | "RX", why, source) for an IC pin, or None; source is "" when
    the pin's name says it. From the
    pin's own name, else from a ``UART_PINS`` table; never from the net's
    name, which is written from one end's point of view."""
    tokens = _tokens(node.function)
    if _NOT_DATA & set(tokens):
        return None
    found = {m.group(1).upper() for t in tokens if (m := _UART_TOKEN.match(t))}
    if len(found) == 1:
        return found.pop(), node.function, ""
    if found:
        return None  # both TX and RX in one name
    value = design.parts[node.ref].value.upper() if node.ref in design.parts else ""
    for table in UART_PINS:
        if value.startswith(table.value_prefix) and (sig := table.pins.get(node.function)):
            return sig.rsplit("_", 1)[1], f"{node.function} = {sig}", table.source
    return None


def _is_transceiver(design: Design, ref: str) -> bool:
    return any(
        n.ref == ref and _TRANSCEIVER.match(n.function)
        for nodes in design.nets.values()
        for n in nodes
    )


@dataclass(frozen=True)
class _UartEnd:
    node: Node
    direction: str
    why: str
    source: str


def _uart_net(design: Design, net: str) -> list[_UartEnd] | None:
    """The UART ends on a net when they can't work: two transmit outputs,
    or receive inputs with nothing transmitting. None when the net is fine
    or isn't a UART line between ICs."""
    ends = [
        _UartEnd(n, *d)
        for n in _ic_nodes(design, net)
        if not _is_transceiver(design, n.ref) and (d := _uart_dir(design, n))
    ]
    if len({e.node.ref for e in ends}) < 2:
        return None
    # A pass-through symbol (a board outline, a module footprint) names its
    # pin after the chip's own signal: RXD/GPIO20 on GPIO20/U0RXD. A shared
    # non-direction token means the same signal, not two ends of a link.
    for a in ends:
        for b in ends:
            if a.node.ref != b.node.ref:
                shared = set(_tokens(a.node.function)) & set(_tokens(b.node.function))
                if any(not _UART_TOKEN.match(t) for t in shared):
                    return None
    tx = [e for e in ends if e.direction == "TX"]
    if len(tx) >= 2:
        return ends
    # Receivers only: a header on the net may bring the transmitter in.
    if not tx and not any(_head(n.ref) in {"J", "P", "CN"} for n in design.nets[net]):
        return ends
    return None


def _uart(design: Design) -> list[Calculation]:
    """Flagged UART links: TX wired to TX, RX to RX. When both lines of one
    link are wrong between the same ICs, that's one swap, reported once."""
    bad = [(net, ends) for net in sorted(design.nets) if (ends := _uart_net(design, net))]
    by_pair: dict[frozenset[str], list[tuple[str, list[_UartEnd]]]] = {}
    for net, ends in bad:
        by_pair.setdefault(frozenset(e.node.ref for e in ends), []).append((net, ends))
    calcs = []
    for group in by_pair.values():
        lines = []
        for net, ends in group:
            kind = "two transmit outputs" if ends[0].direction == "TX" else "only receive inputs"
            listed = ", ".join(f"{e.node.pin_ref} ({e.why})" for e in ends)
            lines.append(f"{net} joins {kind}: {listed}")
        both = {ends[0].direction for _, ends in group} == {"TX", "RX"}
        text = f"UART: {'; '.join(lines)}. " + (
            "TX and RX are swapped: each TX must go to the other side's RX. Both outputs "
            "idle high, so the fight is silent until one transmits, and nothing gets through "
            "in either direction."
            if both
            else "Each TX must go to the other side's RX; as drawn nothing drives the "
            "receive side of this line."
        )
        text += " Fix: cross the lines (bodge wires on the bench)."
        sources = sorted({e.source for _, ends in group for e in ends if e.source})
        if sources:
            text += f" Pin functions: {'; '.join(sources)}."
        if any(
            design.parts[e.node.ref].value.upper().startswith(_SWAP_BIT)
            for _, ends in group
            for e in ends
            if e.node.ref in design.parts
        ):
            text += (
                " In firmware, the STM32's USART_CR2 SWAP bit (bit 15) swaps TX and RX "
                "(ST CMSIS headers stm32f030x8.h, stm32g030xx.h)."
            )
        nodes = [e.node for _, ends in group for e in ends]
        calcs.append(
            Calculation(
                id="",
                kind="uart",
                ic=nodes[0].ref,
                pins=[n.pin_ref for n in nodes],
                value=None,
                unit="",
                expected=None,
                flagged=True,
                text=text,
            )
        )
    return calcs
