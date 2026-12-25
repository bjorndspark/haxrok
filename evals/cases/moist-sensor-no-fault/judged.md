# Judged issues: moist-sensor-no-fault

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5; `make eval-score` matches each review issue against
these (format in `evals/judged.py`).
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## MCP1702 has no voltage suffix
Verdict: wrong
Cites: u2
Match: variant|suffix|not specified|voltage version
Why: The value field reads `MCP1702` from a rescued symbol, and the rail is named `+3V3`. A missing BOM suffix is a documentation nit, not a board that fails on first power; the board is sold built.

## C6 1u on RESET slows ISP and blocks debugWIRE
Verdict: real
Cites: c6|/reset
Match: debugwire|isp|programming
Why: Microchip's AVR042 suggests at most 100nF on RESET with the 10k pull-up, and none at all for debugWIRE, which the ATtiny441 uses on this pin. `C6` is 1uF, ten times that.

## 16 MHz crystal at 3.3 V is out of spec
Verdict: real
Cites: x1
Match: 16 mhz|16mhz|out of spec|speed grade
Why: The ATtiny441 is rated to 16 MHz only from 4.5 V; at 3.3 V its safe clock is about 12 MHz. It holds only if the firmware sets the clock prescaler.

## I2C lines have no pull-ups
Verdict: wrong (draft)
Match: i²c|i2c; pull-up|pullup
Why: The board has no I2C. `/SCK` and `/MOSI` are the ATtiny441's ISP pins, reused for DE and for the sensor's bias, and SCL and SDA are only other functions in the pin names.

## RS485 DE shares ISP SCK
Verdict: wrong
Cites: /sck|u1.3
Match: isp|programming|program
Why: The ISP header shares the SPI pins on purpose. `R9` holds DE low in normal use, so the driver toggles only while programming on a live bus, which a sensor is not meant to be.

## D4 shorts a reversed supply ahead of Q1
Verdict: wrong (draft)
Cites: d4; q1
Match: revers; tvs array d4 sits|d4 sits before
Why: `D4` is on `VCC` ahead of `Q1`, but the NUP4004M5 is a bidirectional array with a 5 V working voltage. A reversed 5 V supply doesn't make it conduct.

## D4 conducts on the supply or the RS-485 bus
Verdict: wrong (draft)
Cites: d4; /rs485a
Why: The NUP4004M5 has a 5 V working voltage in both directions, which suits the 5 V supply, and RS-485 levels from a 3.3 V driver stay inside it. It isn't a one-direction part, so a small ground shift doesn't clip the bus.

## VCC input range never defined
Verdict: wrong
Cites: vcc|p2.1
Match: input range|voltage range|range never|range is never|never defined|not defined
Why: The issue asks a question and names no flaw. The TVS array `D4` (NUP4004, 5 V) on `VCC` already sets a 5 V bus.

## Q1 has no part number, and its gate sees the full supply
Verdict: wrong (draft)
Cites: q1.1
Match: gate
Why: `D4` sets a 5 V supply, and small P-FETs take at least 8 V from gate to source. A generic symbol is a documentation nit, as for "MCP1702 has no voltage suffix".

## RX floats while the receiver is off
Verdict: real (draft)
Cites: /rx
Match: float
Why: `R3` holds the SN65HVD72's RE high by default, and its receiver output is high-impedance then. `/RX` has no resistor, so the ATtiny441's input floats unless the firmware turns on its internal pull-up. Fair as an improvement.
