# Judged issues: rust-board-fb-swapped

Agent judgements from the 2026-11-14 sweep and plan 012 step 1,
confirmed by the user in plan 012 step 5; `make eval-score` matches each
review issue against these (format in `evals/judged.py`). The four
rust-board cases share one board, so their entries are the same.
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.
The two about `Q1`'s gate have other verdicts in `rust-board-part-ratings`,
where `R15` is planted at 100R.

## GPIO2 strap has no pull-up
Verdict: real
Cites: io2|u3.5|r11
Match: gpio2
Why: GPIO2 must read 1 at reset for SPI boot, and the ESP32-C3 hardware guide asks for an external pull-up. `IO2` goes only through `R11` (0R) to the WS2812's DIN and to header `U4.7`, and neither one drives it. Whether the board boots reliably on the bench hasn't been checked.

## GPIO8 strap shared with I2C SCL
Verdict: wrong
Cites: io8_scl|u3.22
Match: gpio8
Why: `R17` (10k) pulls `IO8_SCL` up to `+3V3`, which is the level the strap needs. A sensor doesn't hold SCL low at reset.

## ENABLE pulled up to 5V at a header pin
Verdict: wrong
Cites: enable|u4.27
Match: enable
Why: `U4` is the board's edge-header symbol, not a 3.3V chip. `R1` (10k) pulls `ENABLE` to `+5V` for the buck's EN (`U5.1`), and `U4.27` brings it out so a user can pull it low to switch the buck off.

## Q1 turns on slowly when USB is unplugged
Verdict: real (draft)
Cites: q1.1; r15
Match: unplugged|usb goes away|usb power goes away
Why: `Q1`'s gate is on `VBUS`, which `C15` (4.7uF) and `R15` (100kR) hold up with a 0.47 s time constant. Until the gate falls about 1 V below the source (DMG3415U V_GS(th) up to -1.0 V), the battery feeds `+5V` through `Q1`'s body diode, and a part-used battery leaves `U5` too little input for 3.3 V.

## D4's leakage lifts Q1's gate on battery
Verdict: real (draft)
Cites: q1.1; d4
Match: leak
Why: On battery only `R15` (100kR) holds `VBUS`, and so `Q1`'s gate, at 0 V, while `D4` (B5819W) leaks into it from `+5V`. The B5819W datasheet allows 50 µA at 4 V and 25 °C, and 1 mA at 100 °C; 20 µA already lifts the gate by 2 V.

## Buck can't hold 3.3V at low battery
Verdict: real
Cites: u5.4|q1|+batt
Match: buck; sag|drop out|dropout|low batt|cutoff
Why: On battery, `+5V` is VBATT through `Q1`, and `U5` is a buck. As a Li-ion battery runs down toward 3.3V, the buck drops out and `+3V3` sags.

## Charger supplied one diode drop below USB
Verdict: real (draft)
Cites: u6.4; d6
Match: charg
Why: `U6` (MCP73831, 4.2 V) takes VDD from `VBUS`, which is behind `D6`. Its datasheet specifies it from V_REG + 0.3 V, so 4.5 V: a good 5 V source leaves about 0.1 V to spare after `D6`, and a weak port or a long cable leaves none.

## Two Schottkys in series from VBUS
Verdict: real
Cites: d6|d4
Match: schottky|diode|drop
Why: USB VBUS passes through both `D6` and `D4` (B5819W) to reach `+5V`, so two diode drops come off the rail.

## R12 shorts the 32k crystal
Verdict: wrong (draft)
Cites: r12
Match: shorts
Why: `R12` is DNP, not a 0 ohm part, so nothing joins the crystal's two pins.

## 32k crystal fitted with load caps and R12 DNP
Verdict: real
Cites: y1|c12|c13|r12
Match: 32
Why: `Y1` is fitted, while `C12`, `C13` and `R12` are DNP. If firmware selects the external 32k clock, it may not start or may run off frequency.

## WS2812B on 3.3V, below its minimum supply
Verdict: real (draft)
Cites: d9.1
Match: ws2812|rgb led|addressable led; 3.3 v|3.3v; minimum|below|need|rated|suit
Why: `D9.1` (VDD) is on `+3V3`, and the WS2812B datasheet gives +3.5 V to +5.3 V. Many light at 3.3 V, so it rates "may fail". The footprint is an SK6812MINI's (3.5 x 3.5 mm), so the exact part has to be checked too.
