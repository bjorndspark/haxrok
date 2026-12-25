# Judged issues: enviro-node-usb-backfeed

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5; `make eval-score` matches each review issue against
these (format in `evals/judged.py`).
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## Solar buck freewheel diode D6 open
Verdict: wrong
Cites: d6
Why: `D6` (SS34) has its cathode on the LT3652 SW node and its anode on GND, the datasheet's catch diode. Nothing in it is open.

## ESP32 GPIO0 floating when idle
Verdict: wrong
Cites: gpio0
Why: GPIO0 has an internal pull-up in the ESP32, so it reads high at reset with `Q1` off and `SW1` open; boards like this rely on it.

## Modem's own I2C pins have no pull-ups
Verdict: wrong (draft)
Match: modem; i²c|i2c; pull-up|pullup
Why: The SARA-R5's SDA and SCL (`U12.26`, `U12.27`) connect to nothing. They are the port for an external u-blox GNSS receiver, which the board doesn't have. The ESP32's own I2C bus has `R16` and `R17`.

## USB-C B-side data left open, a flipped cable has no data
Verdict: real
Cites: j1.b6|j1.b7|unconnected-(j1-dp2-padb6)|unconnected-(j1-dn2-padb7)
Why: Only DP1/DN1 (`J1.A6`/`A7`) reach the CP2102N; DP2/DN2 are open. A USB 2.0 plug has one data pair, so flipped it lands on B6/B7 and the port doesn't enumerate. Power still works flipped: the plug buses its own VBUS and GND pins, so the open VBUS_B/GND_B pads don't matter.

## SARA-R5 VCC behind the ferrite with no local capacitor
Verdict: real
Match: modem|sara|cellular; vcc|supply; capacitor
Why: VCC (`U12.51`–`53`) connects only to `FB1`; all of `C23`–`C29` sit on the load switch's side. The SARA-R5 asks for capacitors at its VCC pins for transmit bursts.

## Power LEDs D3 and D10 reversed
Verdict: real
Cites: d3|d10
Why: Both LEDs have the anode on GND (`D3`) or on `R35` to GND (`D10`), and the cathode toward the solar or battery rail, so they're reverse-biased and never light.

## Solar and USB charger outputs paralleled on VBAT
Verdict: real
Cites: u5.9; u7.3
Why: The LT3652 BAT and the MCP73832 VBAT both sit on VBAT. With both sources present, each charger counts the other's current as battery current, so termination can come early. A may-fail, as raised.

## GPIO17 tied to +3.3V through R42 (0 Ω)
Verdict: real
Cites: r42
Why: `R42` (0) runs from +3.3V to GPIO17 with `R43` (10k) to GND, so the pin can't be driven low. The fix commit marks `R42`/`R43` not fitted (item 6) and moves GPIO17 back to the piezo (item 5).

## SARA-R5 PWR_ON has no pull-up
Verdict: wrong
Cites: u12.15|net-(q4-c)
Match: pull-up|pullup|float
Why: The SARA-R5's `PWR_ON` has an internal pull-up, and u-blox recommends driving it with an open-collector or open-drain switch to ground, which `Q4` is.

## +12V set to about 13.6 V
Verdict: real (draft)
Cites: +12v
Match: 13.6
Why: `R33` (47K) over `R34` (4.7K) gives 1.24 V x 11 = 13.6 V on `+12V`, which leaves the board at `J6`. The 1.24 V feedback voltage of the MIC2288 (`U9`) is recalled: the datasheet couldn't be downloaded, so it hasn't been checked.

## Modem TXD/RXD named from the host's side
Verdict: real (draft)
Cites: u12.12; u12.13
Match: swap
Why: The SARA-R5 datasheet makes RXD an output and TXD an input. `UART_TX1` reaches RXD (`U12.13`) and `UART_RX1` reaches TXD (`U12.12`), so the net names give the ESP32 the wrong directions. The ESP32 can put its UART on either pin, so firmware can swap them: a may-fail, as raised.

## LT3652 feedback has a third resistor
Verdict: wrong (draft)
Cites: r26
Match: vfb|feedback
Why: `R26` (180K) in series with `R27` (91K) and `R28` (330K) makes the VFB pin's source resistance 251k. The LT3652 datasheet asks for 250k there, to compensate for the pin's input bias current. The float voltage is 3.3 V x (1 + 91/330) = 4.21 V, right for one Li-ion cell.
