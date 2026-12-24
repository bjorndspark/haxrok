"""The UART direction calculation."""

from app.features.debug.circuit.calculations.lookup import lookup as calc_lookup
from tests.debug.fakes import _uart


def test_uart_swapped_between_an_stm32_and_a_bridge_is_one_flag():
    (c,) = calc_lookup(_uart(["U1.30(PA9)", "U2.26(TXD)"], ["U1.31(PA10)", "U2.25(RXD)"]))
    assert c.kind == "uart" and c.flagged and "swapped" in c.text
    assert set(c.pins) == {"U1.30", "U2.26", "U1.31", "U2.25"}
    assert "PA9 = USART1_TX" in c.text and "STM32F030C8Tx" in c.text and "SWAP" in c.text

    # Correctly crossed: nothing to say.
    assert calc_lookup(_uart(["U1.30(PA9)", "U2.25(RXD)"], ["U1.31(PA10)", "U2.26(TXD)"])) == []


def test_uart_direction_comes_from_pin_names_or_the_rp2040_table():
    (c,) = calc_lookup(_uart(["U1.2(GPIO0)", "U2.26(TXD)"], [], mcu="RP2040"))
    assert c.flagged and "two transmit outputs" in c.text and "Table 279" in c.text
    assert "SWAP" not in c.text  # RP2040 has no such bit

    # An MCU not in the table, with a port-named pin, has no known direction.
    assert calc_lookup(_uart(["U1.2(PA9)", "U2.26(TXD)"], [], mcu="ATSAMD21")) == []
    # Named on both sides: TXD0 to TXD.
    (c,) = calc_lookup(_uart(["U1.2(TXD0)", "U2.26(TXD)"], [], mcu="ESP32"))
    assert c.flagged


def test_uart_check_stays_quiet_on_look_alikes():
    # A board-outline symbol naming its pin after the chip's own signal.
    passthrough = _uart(["U1.30(GPIO20/U0RXD)", "U2.15(RXD/GPIO20)"], [], mcu="ESP32-C3")
    assert calc_lookup(passthrough) == []
    # Two receivers listening to a header that brings the transmitter in.
    assert calc_lookup(_uart(["U1.31(PA10)", "U2.25(RXD)", "J1.1(Pin_1)"], [])) == []
    # A status pin, not the data line.
    assert calc_lookup(_uart(["U1.30(PA9)", "U2.12(TX_LED)"], [])) == []
    # A CAN transceiver's TXD is its input: MCU TX to it is correct.
    can = _uart(["U1.30(PA9)", "U2.1(TXD)"], ["U2.7(CANH)"])
    assert calc_lookup(can) == []
