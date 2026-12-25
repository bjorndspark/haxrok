# Judged issues: samd21-breakout-no-fault

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5; `make eval-score` matches each review issue against
these (format in `evals/judged.py`).
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## D1/D2 short +3.3V to GND
Verdict: wrong
Cites: d1|d2
Match: short|clamp|across|collapse
Why: The netlist's pin names (1 K, 2 A, 3 K) are the KiCad symbol's. On the BAV99, pin 3 is the common node, so `D1` and `D2` clamp `/USB+` and `/USB-` to +3.3V and GND, and neither conducts from +3.3V to GND.

## D3 backwards, VBUS can't power the board
Verdict: wrong
Cites: d3
Match: backward|block|cannot|back-feed|back-drive|revers
Why: Same BAV99 pinout: `D3` conducts from VBUS to +5V and blocks +5V from reaching the host.

## Secondary I2C pairs have no pull-ups
Verdict: wrong
Match: pull-up|pullup; sda2|sda3|scl2|scl3|pa08|pa16
Why: SDA2/SCL2 and SDA3/SCL3 are alternate functions of header GPIO pins (D2, D3, D11, D13 with the LED). Fixed pull-ups would load them as GPIO; a breakout leaves them to the attached device, as the Arduino MKR boards do.

## SWCLK has no pull-up
Verdict: real (draft)
Cites: swclk
Match: pull-up|pullup
Why: `SWCLK` goes only from `J2.4` to `U1.45`. The SAM D21 datasheet's checklist recommends a 10 kΩ pull-up on it for the 10-pin debug connector. The chip has an internal pull-up at startup, so it is an improvement. An issue about SWCLK and RESET together counts here, although its RESET half is wrong ("RESET has no pull-up").

## RESET has no pull-up
Verdict: wrong
Cites: ~{reset}|u1.40|sw1
Match: pull-up|pullup|float
Why: The SAMD21's RESET pin has an internal pull-up; with the 100nF and the button through 470R it needs no external one.

## AMS1117 output capacitor too small for stability
Verdict: real
Cites: c30|u2.2|u2
Match: output cap|compensation|oscillat|esr|stabil
Why: `C30` is a 10uF with no type. The AMS1117 datasheet asks for 22uF solid tantalum on the output for stability over all conditions, and a low-ESR ceramic can make this regulator ring. It runs on the bench, so it rates "may fail", not an error.

## Blue LEDs D4/D5 too dim
Verdict: wrong
Cites: d4|d5|r4|r5
Match: dim|light|headroom|current
Why: `D5` has 470 Ω from `+3.3V` and `D4` has 2k2 from `+5V`: about 1 mA each at a blue LED's low-current forward voltage (about 2.7 V), enough for an indicator. Neither is dead.

## D3's drop leaves the AMS1117 too little input
Verdict: real (draft)
Cites: d3; u2.3
Why: `D3` (BAV99) is a signal diode in the USB supply: 0.855 V at 10 mA and 1.0 V at 50 mA, and rated for 300 mA. `U2` gets about 4.0 V to 4.2 V, and the AMS1117's dropout is 1.1 V typical and 1.3 V at most, so `+3.3V` sags on USB power.

## One 100nF for three supply pins
Verdict: real (draft)
Cites: c11
Match: 100 nf|100nf
Why: `C11` is the only 100nF on `+3.3V`, which feeds `U1.17`, `U1.36` and `U1.44`. The SAM D21 datasheet's schematic checklist asks for a capacitor close to the device for each supply pin pair. Fair as an improvement.
