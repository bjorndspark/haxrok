# Judged issues: usbc-buck-no-fault

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5, and from the 2026-11-17 sweep with the board's layout
facts, confirmed in plan 013 step 2; `make eval-score` matches each
review issue against these (format in `evals/judged.py`).
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## USB PD messages on CC switch the output off
Verdict: real (draft)
Match: usb pd|usb-pd|power delivery
Why: `CC1` and `CC2` reach the comparators in `U2` with no filter. As recalled, a USB PD message swings CC between 0 V and about 1.1 V for up to a millisecond, below the 1.22 V reference, so `U2` turns `Q2` off for that long. The USB PD numbers haven't been checked against the specification.

## CC thresholds move with the USB voltage
Verdict: real (draft)
Cites: cc ref
Match: thresholds move|reference shifts
Why: CC REF is divided from `+5V`, so it moves with it. At 5.5 V the 1.22 V reference becomes 1.34 V, and at 4.5 V 1.10 V. As recalled, a 3 A source may sit as low as 1.31 V and a 1.5 A source as high as 1.16 V, so both extremes can be misread. It needs two extremes at once.

## CC REF stuck at 5 V, buck never enables
Verdict: wrong
Cites: cc ref|/1.2v|/0.65v
Match: reference|cc ref|threshold
Why: `J2` and `J3` are one 2x3 jumper block. A jumper across them ties CC REF to a tap of the R4/R5/R6 divider, which `R10` then feeds from +5V: about 1.22 V or 0.64 V. The PCB's pad nets match the schematic.

## J5 "5V conn." carries BUCK-EN, not +5V
Verdict: wrong
Cites: j5
Why: BUCK-EN is the drain of the P-FET `Q2` (AO3401A), the +5V switched on once the source advertises enough current. It is the board's 5 V output, and it also drives `U1` EN (rated to 6 V). A load on `J5` draws through `Q2`, not through a weak enable line.

## Copper around J1 closer than the board's rules
Verdict: real (draft)
Match: clearance|spacing rules|board rules|too close|closer than|close together; cc2|cc track|cc pad|cc gap|hole
Why: KiCad's DRC reports clearances down to 0.12 mm around `J1` against the board's 0.2032 mm, one of them `+5V` to the CC2 pad at 0.1433 mm, and hole clearances of 0.17 mm against 0.25 mm. Many board makers can etch it, so it rates "may fail".

## CC1/CC2 into the LM358 with no ESD protection
Verdict: real
Cites: cc1|cc2|j1.a5|j1.b5
Match: esd|static
Why: `CC1` and `CC2` run from the USB-C socket `J1` to the LM358 inputs with only the 5.1k Rd to GND. No protection part is on them.

## USB-C shield left floating
Verdict: real
Cites: j1.s1|unconnected-(j1-shield-pads1)
Match: shield|shell
Why: The board works with the shell open, but tying it to GND (directly or through an RC) gives ESD and cable noise a path. Fair as an improvement, not as an error.

## Decoupling capacitors far from U1 VIN and U2 V+
Verdict: real
Cites: u1.2|u2.8
Match: decoupl|capacitor|cap
Why: The layout facts are true: `C3` is 5.5 mm of copper from `U1` VIN and `C1` 18 mm from the LM358's V+ (`pl1`, `pl2`). The board works, so it is a may-fail layout weakness, fair to raise, not a fault.

## Slow-start capacitor C4 over the TPS54331's limit
Verdict: real (draft)
Cites: c4
Why: `C4` is 0.1uF on SS (`U1.4`). The TPS54331 datasheet says that the capacitor must not exceed 27 nF and that the slow start must take 1 ms to 10 ms; 0.1uF gives about 40 ms.

## LM358 may not turn the 2N7002s fully on
Verdict: real (draft)
Cites: t1; t2
Match: 2n7002
Why: `T1` and `T2` drive the gates of `Q4` and `Q5`. The LM358 datasheet guarantees its high output only at a 30 V supply, 3 V below the supply; about 3.5 V is likely at 5 V. A 2N7002's threshold is up to 2.5 V, so the guaranteed numbers leave no margin, though a typical part has about 1 V.

## R12 clamps USB-OK to about 1 V
Verdict: wrong (draft)
Cites: r12
Match: 100 ohm
Why: `R12` is 5.1k, not 100 ohms. With `R21` (1.1k) from `+5V`, USB-OK sits near 4.2 V when high.
