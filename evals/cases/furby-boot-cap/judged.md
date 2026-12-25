# Judged issues: furby-boot-cap

Agent judgements from the 2026-11-14 sweep, confirmed by the user in
plan 012 step 5; `make eval-score` matches each review issue against
these (format in `evals/judged.py`).
Entries from the coding agents' sweeps (plan 016 step 6) are marked `(draft)`.

## Microphone unwired
Verdict: wrong
Cites: j7|j8|j11
Match: mic
Why: The microphone is off-board. J7, J8 and J11 are solder-wire pads (`Adhoc_SolderWire`) that carry SCK, WS and SD to it, so the board has no MK1 part to power.

## TPS63070 PS/SYNC floats with J3 open
Verdict: real
Cites: u5.1|/power management/u_vr_ps
Match: ps/sync|ps |mode pin
Why: `U5.1` (PS/SYNC) goes only to `J3.2`. With no jumper to `J3.3` (GND) or another pull, the mode input has no defined level. The TPS63070 datasheet gives it no internal pull (0.2 µA input current) and says "Pull to low for forced PWM, pull high for PWM/PFM"; it never allows it open.

## GPIO3 strap floats at reset
Verdict: wrong
Cites: u1.15
Match: gpio3
Why: On the ESP32-S3, GPIO3 selects the JTAG source only when the `STRAP_JTAG_SEL` eFuse is burnt; it is unused by default, so its level at reset doesn't matter.

## TPS3839 holds EN low for minutes
Verdict: wrong
Cites: u4
Match: 136|137|minute
Why: The TPS3839G33 (`U4`) has a fixed reset delay of 200 ms typical (TI SBVS193); no part on the board sets a longer one.

## Motor current on +3V3 can reset the ESP32
Verdict: real (draft)
Cites: u7|u7.1
Match: motor
Why: The DRV8837's VM (`U7.1`) is on `+3V3` with the ESP32 and the TPS3839G33 (`U4`), which resets it when the rail falls to 3.08 V typical. Nothing gives the motor's stall current, so whether the rail dips that far is open: a may-fail, as raised.

## R18 leaves SD_MODE close to shutdown
Verdict: real (draft)
Cites: r18; u6.4
Why: `R18` (1M) from 3.3 V into the MAX98357A's 100k pull-down puts SD_MODE at 0.30 V. The datasheet's shutdown trip point is 0.16 V typical and up to 0.355 V, so some parts stay off. The datasheet's own resistor for 3.3 V logic is 634k.

## Head sensors on ADC2 pins
Verdict: real (draft)
Match: adc2
Why: `/IO16_HEAD_LDR_OUT` is on ADC2_CH5 and `/IO18_HEAD_IR_RECV_OUT` on ADC2_CH7. The ESP-IDF guide says that Wi-Fi uses the ESP32-S3's ADC2 too, so analog reads can fail while Wi-Fi is on. Digital reads aren't affected.

## No protection against a reversed battery
Verdict: real (draft)
Cites: j2.1|vbat
Match: revers
Why: `J2.1` goes straight to the TPS2121's IN2 (`U3.2`), whose absolute minimum is -0.3 V. The JST XH plug is keyed, but ready-made leads come in both polarities. Fair as an improvement.
