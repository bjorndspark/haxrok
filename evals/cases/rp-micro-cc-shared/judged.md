# Judged issues: rp-micro-cc-shared

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5; `make eval-score` matches each review issue against
these (format in `evals/judged.py`). The three rp-micro cases share one
board, so their entries are the same.
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## SB1/SB2 short GPIO10/11 to ground
Verdict: wrong
Cites: sb1|sb2
Match: gnd|ground
Why: SB1 and SB2 are three-pad solder jumpers. The default bridge doesn't tie the GPIO to ground (plan 012 step 1).

## USB D+/D- with no ESD array
Verdict: real
Match: esd|static; usb; data line|data pin|data contact|d+|d-
Why: `USB_D+` and `USB_D-` run from the USB-C socket `J1` through 27R (`R1`, `R2`) to the RP2040. No protection part is on them.

## Crystal load caps 20pF vs 15pF
Verdict: wrong
Match: crystal; 20pf|20 pf|20p
Why: The schematic doesn't name Y1's part, so its CL is unknown. The reference design's 15pF caps belong to the ABM8-272-T3 (CL=10pF), and 20pF is right for a crystal with CL around 12-14pF.

## RAW header pin feeds the regulator with no limit
Verdict: real (draft)
Cites: raw
Match: regulator
Why: `J4.1` (`RAW`) goes straight to the RT9013's VIN and EN (`U3.1`, `U3.3`); `F1` and `D1` are on the USB side. The RT9013 datasheet gives 2.2 V to 5.5 V for VIN and 6 V as the absolute maximum, so a 9 V supply on `RAW` destroys it. It needs a user's mistake, so it rates "may fail" at most.

## ADC_AVDD has no filter of its own
Verdict: real (draft)
Cites: u1.43
Match: filter
Why: `U1.43` (ADC_AVDD) is on `+3V3` with the digital supplies. The RP2040 datasheet (2.9.5) allows that and asks for 100 nF at the pin. A separate filter lowers ADC noise on `A0`–`A3`, so it is fair as an improvement, not as an error.
