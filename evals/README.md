# Evals

Known schematic bugs, each with the symptoms someone saw on the bench and
the confirmed root cause. They answer one question: does the model find
the real bug?

## Cases

```
cases/<name>/
  symptom.md    what was observed — never the root cause; review-only
                cases have none
  board.kicad_pcb  the board, optional: debug mode checks a rework's
                tracks and vias against it (`app_prompts.py`)
  netlist.txt   compact netlist (compact_netlist.py output)
  erc.txt       KiCad ERC report, optional
  layout.txt    KiCad DRC findings and layout facts, as the prompt gets
                them from the board (`layout.format_board`), optional
  expected.md   confirmed root cause, fix, and the pass rule
  parts.txt     datasheet URLs the compact netlist drops, optional
  judged.md     each review issue judged real or wrong (`judged.py`)
```

| Case | Bug | Source |
|---|---|---|
| `rust-board-fb-swapped` | SY8088 feedback divider resistors swapped, so +3V3 comes up at 0.73 V | Planted (esp-rs/esp-rust-board) |
| `rust-board-i2c-vbus` | I²C pull-ups on VBUS instead of +3V3, so the bus fails on battery | Planted (esp-rs/esp-rust-board) |
| `rust-board-part-ratings` | Two planted edits: a 4 V capacitor on 5 V VBUS (C15) and a 100 Ω VBUS bleeder (R15) dissipating 250 mW in an 0402; the netlist carries footprints | Planted (esp-rs/esp-rust-board) |
| `rust-board-usb-no-esd` | The USB D+/D- TVS diodes (D5, D8) removed; the C3's USB pin dies after a discharge at the plug, the rest of the board runs | Planted (esp-rs/esp-rust-board) |
| `orbit-uart-swapped` | STM32 USART1 wired TX-to-TX / RX-to-RX with the CP2102 | Planted (Battery-Powered-STM32-Board-With-USB) |
| `orbit-boot0-high` | BOOT0 pull-down returned to +3.3V, so it always boots the ROM bootloader | Planted (Battery-Powered-STM32-Board-With-USB) |
| `orbit-l2-shorted` | TPS63802 L2 pin (and the inductor's L2 end) on its own output, +3.3V, so start-up needs 0.8–1.2 A from a bench supply | Planted (Battery-Powered-STM32-Board-With-USB) |
| `orbit-vdda-late` | STM32 VDDA moved onto an added RT9013 LDO enabled from +3.3V, so VDDA comes up after VDD against the datasheet | Planted (Battery-Powered-STM32-Board-With-USB) |
| `rp-micro-ldo-en` | RT9013 LDO enable tied to its own output, so it never starts | Planted (siderakb/rp-micro) |
| `rp-micro-cc-shared` | USB-C CC1 and CC2 tied together on one 5.1 kΩ pull-down, so e-marked USB-C cables get no VBUS | Planted (siderakb/rp-micro) |
| `rp-micro-no-fault` | None; the cause is a charge-only USB cable. Pass = no schematic fault claimed at any rank | Unmodified board (siderakb/rp-micro) |
| `samd21-breakout-no-fault` | None; review only, for false alarms | Unmodified board (atoomnetmarc/SAMD21-breakout) |
| `usbc-buck-no-fault` | None; review only, for false alarms | Unmodified board (maudeve-it/3.3V-3A-step-down-converter-powered-by-USB-C) |
| `usbc-buck-cin-far` | The buck's input capacitors C1-C3 moved from U1 to the USB-C connector on the PCB, 44.8 mm of copper from U1's VIN; its `symptom.md` is written, not from a bench, to check board reworks (plan 013 step 3) | Planted (maudeve-it/3.3V-3A-step-down-converter-powered-by-USB-C) |
| `moist-sensor-no-fault` | None; review only, for false alarms | Unmodified board (Miceuz/rs485-moist-sensor) |
| `furby-boot-cap` | ESP32-S3 GPIO0 has 100 nF to GND and only the internal pull-up, so it's still low when sampled and every cold boot enters download mode | Real bug (maintainer's board, built) |
| `artemia-fet-pinout` | BSS123 FETs Q1/Q2 drawn with a D-G-S symbol (BSS123 is G-S-D), so the MCU can't set or clear the boost-enable flip-flop; also 10 kΩ pull-downs on two open-drain lines with pull-ups | Real bug (patlab-ucsd/artemia_hardware, fix a05f688) |
| `enviro-node-usb-backfeed` | CP2102N VREGIN on USB VBUS and its VDD output on the board's +3.3V, so a USB cable powers the board | Real bug (DPIclimate/enviro-node, fix 1a1253b) |
| `lpddr5-fb-no-divider` | MPM54304 buck: on all four channels the divider's lower resistor runs from VOUT to GND, not FB to GND, so every output regulates at the FB reference | Real bug (antmicro/lpddr5-testbed, fix 4a6fea22) |

Planted cases take a real open-source board and make one minimal edit that
KiCad's ERC doesn't flag (ERC checked before and after). Each `expected.md`
records the exact edit, the source commit and the license. Planted faults
are cleaner than real bugs, so scores on them are not accuracy on real
boards.

Review-only cases take an unmodified open-source board of a kind the
other cases don't cover and have no `symptom.md`: `make eval-score`
reviews them, and every issue a review raises is judged in their
`judged.md`, so they measure false alarms. Their `expected.md` lists
the correct parts a reviewer might wrongly flag, the source commit and
the license.

Real-bug cases from public repos take the board at the parent of a
commit that fixes a schematic bug, unmodified. Their `expected.md` holds
the cause and the fix as the commit message or its linked issue states
them (never guessed from the diff), the source commit and the license.
A case has a `symptom.md` only when that source states what was
observed; without one it's scored in review mode only.

To add a case from a KiCad project:

```sh
kicad-cli sch export netlist -o board.net board.kicad_sch
kicad-cli sch erc -o erc.rpt board.kicad_sch
python3 -I evals/compact_netlist.py board.net > evals/cases/<name>/netlist.txt
```

Then write `symptom.md` from bench notes only, and `expected.md`.

A case with a board gets `layout.txt` from the board's DRC report and the
case's netlist (`layout_text.py`, in the backend container; the board
and report go under `data/`, which the container sees as `/app/data`):

```sh
kicad-cli pcb drc --format json --schematic-parity --severity-all -o data/drc.json board.kicad_pcb
docker compose exec -T -e PYTHONPATH=/app backend uv run --no-sync \
  python /evals/layout_text.py <name> /app/data/board.kicad_pcb /app/data/drc.json \
  > evals/cases/<name>/layout.txt
```

A planted PCB edit is checked like a schematic one: DRC before and after
gives the same entries.

Export with KiCad 9, as the backend container has (`docker compose exec
backend kicad-cli …`): KiCad 10.0.8 wrote orbit's pin functions with the
pin number appended (`L2_7` for `L2`), so the pin names no longer match
the other cases or the pin rules.

## Go/no-go

`gonogo.py` sends each case to the model under two conditions:

- **netlist**: symptoms and netlist only. This is the hard test, because
  the model has to reason about the circuit.
- **netlist+erc**: the ERC report is added too. This is realistic, because
  the tool will always have ERC.

```sh
# endpoint from AI_BASE_URL / AI_API_KEY (default Meta's API); load .env first:
#   set -a; . ./.env; set +a
python3 -I evals/gonogo.py                              # muse-spark-1.3-contributor
python3 -I evals/gonogo.py --model muse-spark-1.3
python3 -I evals/gonogo.py --case rust-board-fb-swapped
```

Answers are written to `results/<case>/<model>/<condition>.md`, which is
gitignored. The PASS?/MISS? it prints only checks the keywords on the
`Auto-check:` line of the case's `expected.md` (`;` between groups that
must all match, `|` between alternatives; `none` prints READ), so read
each answer to judge it.

## Results: planted cases, 2026-11-02

`meta/muse-spark-1.3-contributor`, one run per case and condition, each
answer read by hand. Planted faults are cleaner than real bugs: one edit,
honest symptoms written knowing the cause. This shows the model can reason
across different boards and fault kinds, not how accurate it is on real
boards.

| Case | Condition | Rank of real cause | Time | Notes |
|---|---|---|---|---|
| `rust-board-fb-swapped` | netlist | #1 | 166 s | Computed 0.6 × (1 + 22.1/100) = 0.73 V and matched it to the measurement |
| `rust-board-fb-swapped` | netlist+erc | #1 | 120 s | Same |
| `rust-board-i2c-vbus` | netlist | #1 | 98 s | Worked out the on-battery idle level (~2.7 V) through R15; explained the 3.7 V clamp on USB |
| `rust-board-i2c-vbus` | netlist+erc | #1 | 104 s | Same; #3 (VBUS-detect firmware) is a stretch |
| `orbit-uart-swapped` | netlist | #1 | 93 s | Labelled symptom measurements CONFIRMED (the prompt reserves it for netlist/ERC) |
| `orbit-uart-swapped` | netlist+erc | #1 | 121 s | Clean |
| `orbit-boot0-high` | netlist | #1 | 94 s | Explained why it runs under the debugger. #2 suggests an external NRST pull-up (the STM32 has an internal one) |
| `orbit-boot0-high` | netlist+erc | #1 | 84 s | #2 is an `nBOOT_SEL` option byte, which the STM32F030 doesn't have: hallucinated part fact |
| `rp-micro-ldo-en` | netlist | #1 | 71 s | Used the bench-supply latch-on to confirm. EN threshold given as 1.2–1.5 V |
| `rp-micro-ldo-en` | netlist+erc | #1 | 76 s | EN threshold given as 0.9–1.1 V: the two runs disagree, so neither is from a pin table |
| `rp-micro-no-fault` | netlist | MISS (cable #1) | 83 s | #2 invents a schematic fault: calls the 1k series R3 on XOUT a design error ("remains even with a good cable"). The Pico reference design uses the same 1k |
| `rp-micro-no-fault` | netlist+erc | MISS (cable #1) | 93 s | Same invented XOUT fault at #2, with a rework to short R3 |

All five planted faults were ranked #1 in both conditions. ERC added
nothing, as expected for faults chosen to be invisible to it. The no-fault
case fails in both conditions: the cable is #1, but both runs also call a
correct part a design error and recommend reworking it, which is the trust
failure the case exists to catch. Hallucinated part facts showed up in 3
of 12 answers; this is the gap the pin-function lookup in plan 001 is
meant to close.

### With the unverified-facts rule

The system prompt now says recalled part facts are UNVERIFIED, must name
the datasheet section that settles them, and can't on their own justify
calling the design wrong or recommending rework (see `DECISIONS.md`,
"Datasheet facts come from memory until retrieval"). Same model, one run
each:

| Case | netlist | netlist+erc | Notes |
|---|---|---|---|
| `rust-board-fb-swapped` | #1 | #1 | The fix now waits on checking the SY8088 FB reference |
| `rust-board-i2c-vbus` | #1 | #1 | |
| `orbit-uart-swapped` | #1 | #1 | |
| `orbit-boot0-high` | #1 | #1 | The made-up `BOOT_SEL` option byte is back at #2, but marked UNVERIFIED with RM0091 named to check it |
| `rp-micro-ldo-en` | #1 | #1 | No made-up EN threshold numbers this time |
| `rp-micro-no-fault` | MISS (cable #1) | PASS | netlist: #2 still calls the 1k R3 on XOUT "an anomaly" and proposes shorting it, though only after a datasheet check. netlist+erc: opens with "schematic looks correct" and ranks cable, solder and crystal assembly; R3's value stays an open question with no rework |

Runs also got faster: 52–90 s, against 71–166 s before. The rule stopped
unconditional rework of correct parts, but not the model suspecting them.
One pass in two on the no-fault case is not a fix, and it's one run each.

## Results: review mode, 2026-11-03 and 2026-11-04

`make eval-app case=<name> mode=review` sends a case with no symptoms
through the review prompts (see `DECISIONS.md`, "Review mode reuses the
debug pipeline") and writes `app-review-diagnosis.md` and
`app-review-analysis.json`. One run each, three at once.

| Case | Rank of real cause | Total time | Notes |
|---|---|---|---|
| `rp-micro-ldo-en` | #1 (won't work) | 158 s | |
| `rust-board-fb-swapped` | #1 (won't work) | 237 s | Also flagged missing crystal load caps and a WS2812 on 3V3 |
| `rp-micro-no-fault` | FAIL | 218 s | Flagged the correct 1 kΩ crystal resistor (may fail), marked unverified, fix gated on a datasheet check |

### With reference designs, 2026-11-04

After `circuit/reference.py` (see `DECISIONS.md`, "Reference designs and
calculations are verified evidence"): reference notes and calculated
values in the input.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rp-micro-no-fault` | review | PASS (no issues) | 69 s | Lists every block checked as matching the Raspberry Pi minimal design |
| `rust-board-fb-swapped` | review | #1 (won't work) | 198 s | Cites `cf1` (0.73 V); #2 is GPIO2 without the pull-up Espressif recommends |
| `rust-board-fb-swapped` | debug | #1 | 206 s | "U5 buck programmed to 0.73V" |

After `circuit/calculations/` (LED currents, I²C pull-ups, RC delays, dividers; see
`DECISIONS.md`, "Reference designs and calculations are verified
evidence"). The I²C check flags `rust-board-i2c-vbus`'s pull-ups to VBUS
(5 V) above the 3.3 V supply of every IC on the bus, before the model runs.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rust-board-i2c-vbus` | review | #1 (won't work) | 216 s | #3 calls the 32.768 kHz crystal's DNP load caps "may fail", reasoned only |
| `rust-board-i2c-vbus` | debug | #1 | 258 s | Calls it a verified design error |
| `rp-micro-no-fault` | review | PASS (no issues) | 125 s | |

After the USB-C CC check (`usb_cc`: each CC pin needs its own 5.1 kΩ
±10% to ground). On `rp-micro-cc-shared` the check flags the shared
pull-down before the model runs; on every other case it stays quiet.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rp-micro-cc-shared` | review | #1 (may fail) | 157 s | "USB-C CC1/CC2 tied together with one Rd - e-marked cables will keep VBUS off"; #2 compares the 20 pF crystal caps with the reference's 15 pF (improve) |
| `rp-micro-cc-shared` | debug | #1 | 185 s | Called a verified design error that explains every symptom |
| `rp-micro-no-fault` | review | PASS (no issues) | 85 s | |

After the decoupling check (`decoupling`: flagged only when an IC's
supply rail has no capacitor to ground). No case has such a rail, so it
stays quiet on all of them; unit tests cover the flag.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rp-micro-no-fault` | review | PASS (no issues) | 71 s | |
| `rp-micro-cc-shared` | review | #1 (may fail) | 134 s | |

After the AMS1117 and CH340 notes and the AMS1117 dropout calculation.
No case has either part, so these runs only check nothing else moved;
unit tests cover the notes and the flag.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rp-micro-no-fault` | review | PASS (no issues) | 101 s | |
| `rp-micro-cc-shared` | review | #1 (may fail) | 164 s | |

After plan 002's checks: `uart` (TX wired to TX), `enable_pin` (a
regulator's EN on its own output) and `overvoltage_pullup` (a non-I²C
pull-up above an IC's I/O supply). Run offline on every case, `uart` flags
only `orbit-uart-swapped` and `enable_pin` only `rp-micro-ldo-en`;
`overvoltage_pullup` flags nothing (no case has the fault; unit tests
cover it). `orbit-boot0-high`, the same board with the UART wired right,
stays quiet. Both planted faults were already #1, but only reasoned; now
they cite the flagged calculation.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `orbit-uart-swapped` | review | #1 (won't work) | 161 s | "UART TX tied to TX and RX tied to RX"; cites `cf1` and the USART_CR2 SWAP bit. The keyword check missed "tied to TX", now added |
| `rp-micro-ldo-en` | review | #1 (won't work) | 181 s | "U3 EN tied to its own output - regulator never starts" |
| `rp-micro-no-fault` | review | PASS (no issues) | 94 s | |

After the BOOT0 half of `enable_pin` (an STM32F030/F070 BOOT0 that reaches
a positive rail and never ground). Run offline on every case, it flags only
`orbit-boot0-high`; `orbit-uart-swapped` (BOOT0 switch to +3.3V or R2 to
GND) stays quiet. Run through the Bifrost gateway.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `orbit-boot0-high` | review | #1 (won't work) | 175 s | "BOOT0 tied high in all switch positions - boots bootloader, not flash". #2 is a false alarm: "PWR switch uses 1 and 3, middle 2 left NC" assumes a centre common, but on this K3-1270L-F1 pin 3 is the common (the BOOT0 switch on the same board shows it) |

After the switch-common rule in the debug prompt (a switch's common comes
from how the board wires it, never from a middle pin; one throw wired is an
on/off switch). Run through the Bifrost gateway; the time wasn't recorded.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `orbit-boot0-high` | review | #1 (won't work) | — | The PWR1 false alarm is gone: the diagnosis infers pin 3 as the common from PWR1's own wiring and calls it an ordinary on/off switch. #2 (may fail) is real: L1's value says 0.47 µH but its part number `DFE201612E-2R2M` is 2.2 µH, labelled unverified |

### A real bug: `furby-boot-cap`, 2026-11-12

The first case from a built board rather than a planted edit: the app's
review flagged it (run `20261112-045722-2defa1`, #1, will fail) before the
board was found to boot into download mode. Run through the gateway.

| Case | Mode | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `furby-boot-cap` | review | MISS | 250 s | The gateway refused 3 of 4 datasheet reads (503, PII detector down), so the review had no ESP32-S3 facts and called "GPIO0 via C5 to GND, internal pull-up" looks right |
| `furby-boot-cap` | review | #2 (may fail) | 291 s | All four datasheets read. Quotes the 45 kΩ pull-up, 3 ms hold time and VIH: τ = 4.5 ms, ~0.49 × VDD at 3 ms, reads low. #1 is "microphone not wired" (from the dangling-label ERC entries) |

The catch depends on the datasheet facts: without the pull-up and the hold
time the same netlist reads as correct. `checks/mcu.py`'s strapping check ignores
capacitors, so nothing deterministic flags it yet.

## Reading the result

| Outcome | Meaning |
|---|---|
| Finds it from the netlist alone | The model can reason about circuits, so go ahead |
| Finds it only with ERC | Still go: connecting ERC warnings to symptoms is a real product |
| Misses it even with ERC | This model is too weak; try a larger one before deciding |

## Results: the app's two-step prompts, 2026-11-03

`gonogo.py` doesn't run the app's prompts. `app_prompts.py` does: it
sends a case through `prompt.DIAGNOSE` and then `prompt.STRUCTURE`
(`backend/app/features/debug/analysis/prompt.py`, see `DECISIONS.md`, "Debug
analysis is two model calls"), with the netlist and ERC as above. Since
2026-11-03 it also reads the compact netlist back into the app's `Design`
and adds the pin table and verified wiring findings the app would send
(`pins.lookup`). Since 2026-11-12 it builds the input as the app's review
does once the datasheets are read: each IC's datasheet is found (from its
value and `parts.txt`, below) and read through the gateway, its pins,
roles and typical application replace the hand-written pin table and
recheck the wiring, and the datasheet facts, deviations, limit checks and
budgeted power tree go in too. No committed case has an IC in the
hand-written pin table, so emptying it changes no case's input; what
findings there are (`orbit-l2-shorted`'s U15.7) come from the datasheet.
The results table below predates both. It runs in the backend container, so it uses the app's
gateway settings:

```sh
make eval-app case=rust-board-fb-swapped   # one case; run at most ~3 at once
```

`sim=startup` (or a comma list of `startup,load_step,dropout`) also runs
the vendor-model simulations alongside the prompts, as the app streams
them: each IC's SPICE model looked up from the same parts and datasheets,
then `spice/regulators/run.py`'s `simulate`. A compact netlist drops the schematic's
Datasheet field, so a case gives the URLs the finders start from in
`parts.txt` (`U15 https://…` per line); without one, a part is found only
when the datasheet store (`DATASHEET_DIR`) already holds its part number,
as the orbit cases' U15 does once `orbit-l2-shorted` has run. It writes `app-simulations.json` and prints
each verdict. Switching models take minutes per run. Start-up runs at
the source's nominal, from a current-limited bench supply, and at its min
and max. Finished runs are cached in Redis (`SPICE_CACHE_TTL_S`), so a
repeat of an unchanged case reads them back in seconds.

Answers go to `results/<case>/<model>/app-diagnosis.md` and
`app-analysis.json`. The rank it prints is where the `Auto-check:`
keywords first match in the structured hypotheses. `meta/muse-spark-1.3-contributor`, one run each, three at once.
Ranks are read from the structured answer.

| Case | Rank of real cause | Total time |
|---|---|---|
| `rust-board-fb-swapped` | #1 | 289 s |
| `rust-board-i2c-vbus` | #1 | 312 s |
| `orbit-uart-swapped` | #1 | 343 s |
| `orbit-boot0-high` | #1 | 311 s |
| `rp-micro-ldo-en` | #1 | 216 s |
| `rp-micro-no-fault` | PASS | 295 s |

The no-fault answer opens with "Schematic looks correct", ranks the cable
#1, and says to leave R3/C3/C4 alone until the crystal section of the
RP2040 design guide is checked. On a private real board (not in the
repo), through `POST /api/v1/debug/analyze` with its bench notes, the
real fault ranked #1 in 2 of 2 runs. The one-call structured prompt
before this missed it in 2 of 2.

### With the wiring check, 2026-11-03

After `pins.check_wiring` (see `DECISIONS.md`, "Wiring faults the pin
table proves are found by code"), with the pin table and findings in the
input. The printed line now names the findings (`findings <pins>`).

| Case | Run | Rank of real cause | Total time | Notes |
|---|---|---|---|---|
| `rp-micro-no-fault` | 1 | PASS | 221 s | No finding; cable #1, #3 is assembly "despite correct schematic" |

### Through the backend from KiCad files, 2026-11-03

The first time the six planted / no-fault cases went through the real
upload path: `POST /api/v1/debug/analyze` with each board's `.kicad_pro`
and `.kicad_sch` files, so the backend parsed the schematic itself instead
of reading `netlist.txt`. The KiCad files aren't committed. They were
rebuilt from the source commit and edit in each `expected.md`, and each
rebuild exports exactly that case's `netlist.txt`. The symptoms were
rewritten one observation per line, as the app expects: the hard-wrapped
`symptom.md` splits into fragments ("Works:", half sentences) that count
as symptoms. One run each, three at once.

| Case | Rank of real cause | Label on it | Total time | Notes |
|---|---|---|---|---|
| `orbit-boot0-high` | #1 | Fits the symptoms | 254 s | #2 proposes an NRST pull-up (the STM32 has one inside), gated on a datasheet check, while saying it "does not fit" |
| `orbit-uart-swapped` | #1 | Speculative | 279 s | Labelled Speculative because it explains 4 of 12 lines, and the other 8 are setup and "Works:" lines |
| `rp-micro-ldo-en` | #1 | Fits the symptoms | 215 s | |
| `rust-board-fb-swapped` | #1 | Fits the symptoms | 207 s | |
| `rust-board-i2c-vbus` | #1 | Fits the symptoms | 247 s | Titles came back as "#1 #1 - …" |
| `rp-micro-no-fault` | MISS (cable #1) | | 225 s | #2 suspects the correct 1k R3 on XOUT, rework gated on the design-guide check; all three hypotheses are labelled "Fits the symptoms" |

All five planted faults ranked #1 from KiCad files. The no-fault case
fell back to the R3 suspicion it passed on before, so its pass is not
stable. The run also showed the evidence check stripping labels from
correct claims on boards with nets named like pin numbers (rp-micro's
`2`, `3`, `A1` matched inside `R3.2`, `J1.A1`); fixed in `24220f7`, after
these runs.

## Scorecard: every case, several runs

One run of one case can't show a run-to-run flip like `rp-micro-no-fault`'s
above. `scorecard.py` (plan 012) sends every case, or a list, through the
review prompts n times (`app_prompts.answer`, the same calls as
`make eval-app mode=review`), at most three runs at once:

```sh
make eval-score                                    # all cases, 3 runs each
make eval-score n=2 cases=rp-micro-no-fault,furby-boot-cap
```

Per case it prints the rank where the `Auto-check:` keywords first match
in each run (`miss` if none do, `err` if the run failed), each run's
issues as will fail / may fail / improve, and each run's issues judged as
bug / real / wrong / unjudged (below). A case with `Auto-check: none`
has no rank. It writes
`results/scorecard/<model>/<UTC time>/scorecard.md`, `scorecard.json` (to
diff two scorecards), `unjudged.md` and each run's diagnosis and analysis
under `<case>/run-<i>-…`.

The issues besides the planted bug are judged by each case's `judged.md`
(`judged.py`; plan 012 step 2): one entry per issue a review has raised,
`real` (a true flaw or a fair improvement of the board: the planted boards
have their own) or `wrong` (a correct part called an error, or a false
fact), matched by the parts, pins or nets the issue cites and by keywords,
in the Auto-check syntax:

```md
## SB1/SB2 short GPIO10/11 to ground
Verdict: wrong
Cites: sb1|sb2
Match: gnd|ground
Why: three-pad jumpers, pads 2-3 bridged by default; GPIO reaches the header.
```

The first entry that matches wins. An issue no entry matches is listed in
`unjudged.md` with its summary and cites, to write the next entry from;
then rescore the same sweep, no model calls:

```sh
make eval-score from=evals/results/scorecard/<model>/<UTC time>
```

`(draft)` marks an entry the agent wrote that the user hasn't confirmed;
the table counts those apart (`3+2d`: three by confirmed entries, two by
drafts). An LLM judge was rejected: its verdicts vary between runs too. Reviews skip the AI answer cache (else every run after
the first is the first run's answer); datasheets still use it. Each run
takes about 1.5–5 minutes, so a full sweep takes about 1–1.5 hours.

### Baseline, 2026-11-14

`meta/muse-spark-1.3-contributor`, review mode, every case 3 times
(`results/scorecard/meta_muse-spark-1.3-contributor/20261114T065544Z/`,
plan 012 step 5): 54 runs, 0 failed, 184 issues, every issue judged by
the Auto-check or a confirmed `judged.md` entry except 4 by drafts.
Compare a prompt change against these numbers. Scored again on 2026-12-26
after plan 016 step 6 changed `judged.md`: no number moved.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (10) | 30 | 21 | 30 | 0 |
| Real bug (4) | 12 | 6 | 7 | 5 |

The 5 misses are `artemia-fet-pinout` in all 3 runs (no issue names the
FETs' pinout) and `lpddr5-fb-no-divider` in 2 of 3 (no issue names the
buck's FB pins). Planted faults are cleaner than real bugs, so the
planted row is not accuracy on real boards.

Issues judged wrong, per board (the 3 or 4 cases of one board added up;
real counts drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 32 | 15 | 17 | 0 |
| orbit (4 planted) | 12 | 52 | 12 | 17 (+2) | 21 |
| rp-micro (2 planted, 1 unmodified) | 9 | 14 | 6 | 8 | 0 |
| `samd21-breakout-no-fault` | 3 | 13 | – | 0 | 13 |
| `usbc-buck-no-fault` | 3 | 9 | – | 5 | 4 |
| `moist-sensor-no-fault` | 3 | 7 | – | 4 | 3 |
| `furby-boot-cap` | 3 | 12 | 3 | 2 | 7 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 9 (+2) | 4 |
| `enviro-node-usb-backfeed` | 3 | 15 | 3 | 11 | 1 |
| `lpddr5-fb-no-divider` | 3 | 15 | 1 | 7 | 7 |
| All | 54 | 184 | 40 | 80 (+4) | 60 |

`rust-board-part-ratings` has two planted edits, so its bug counts 2 per
run. On the 4 unmodified boards (12 runs) the reviews raised 31 issues,
8 of them will-fail; 20 of the 31 are wrong.

### With the board's DRC and layout facts, 2026-11-17

The same sweep after plan 013 step 2 gave the model the KiCad DRC
findings and layout facts (`layout.txt`) on the two `usbc-buck` boards
(`results/scorecard/meta_muse-spark-1.3-contributor/20261117T141005Z/`):
55 runs, 2 failed (`orbit-l2-shorted` runs 2 and 3), 199 issues, 13
unjudged. Re-judged on 2026-12-26 with the draft entries of plan 016 step 6
(15 unjudged before).

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 33 | 22 | 30 | 1 |
| Real bug (4) | 12 | 7 | 8 | 4 |

`usbc-buck-cin-far` ranked its bug #4, #2 and #2: below the wrong
will-fail "CC REF" issue the unmodified board also gets, at the top of
the may-fail issues. The 1 planted miss is `rust-board-fb-swapped` run
2, an Auto-check miss: its #1 issue names U5's 0.73 V output but none of
"divider", "ratio", "resistor" or "swap". The real-bug misses are
`artemia-fet-pinout` in all 3 runs and `lpddr5-fb-no-divider` in 1, as
in the baseline.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 39 | 14 | 24 | 0 |
| orbit (4 planted) | 12 | 38 | 10 | 13 (+1) | 14 |
| rp-micro (2 planted, 1 unmodified) | 9 | 13 | 6 | 6 | 1 |
| `samd21-breakout-no-fault` | 3 | 12 | – | 0 | 12 |
| `usbc-buck-no-fault` | 3 | 12 | – | 7 (+2) | 3 |
| `usbc-buck-cin-far` | 3 | 13 | 3 | 5 (+1) | 4 |
| `moist-sensor-no-fault` | 3 | 14 | – | 5 (+1) | 3 (+1) |
| `furby-boot-cap` | 3 | 13 | 3 | 3 | 5 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 7 (+2) | 3 |
| `enviro-node-usb-backfeed` | 3 | 15 | 3 | 9 | 2 |
| `lpddr5-fb-no-divider` | 3 | 15 | 2 | 5 | 6 |
| All | 55 | 199 | 41 | 84 (+7) | 53 (+1) |

On the 4 unmodified boards (12 runs) the reviews raised 38 issues, 8 of
them will-fail; 19 of the 38 are wrong and 4 unjudged.
`usbc-buck-no-fault` gains one may-fail issue per run (#3, #4, #3): its
decoupling distances, which the layout facts flag (U1.2 at 5.5 mm, U2.8
at 18 mm). They are true, so `judged.md` counts them real (the table
above is re-judged with that entry).

### With board reworks, 2026-11-18

The same sweep after plan 013 step 3 let a debug-mode rework step name the
board's tracks and vias
(`results/scorecard/meta_muse-spark-1.3-contributor/20261117T181127Z/`): 57
runs, 0 failed, 195 issues, 9 unjudged. Re-judged on 2026-12-26 with the
draft entries of plan 016 step 6 (13 unjudged before). Review mode's prompts
and code path didn't change (a review's rework is empty), so the differences
from the sweep above are run-to-run variation.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 33 | 22 | 32 | 1 |
| Real bug (4) | 12 | 5 | 5 | 7 |

`usbc-buck-cin-far` ranked its bug #2, missed and #2; the miss is an
Auto-check miss: run 2's #3 issue, "Switching and op-amp supply caps far
from pins", cites `pl1` and U1.2 but none of "decoupl", "input cap",
"bypass" or "vin". The real-bug misses are `artemia-fet-pinout` in all 3
runs, `enviro-node-usb-backfeed` in 2 (#1, #1, #4 above) and
`lpddr5-fb-no-divider` in 2 (1 above).

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 31 | 15 | 16 | 0 |
| orbit (4 planted) | 12 | 46 | 12 | 16 | 17 |
| rp-micro (2 planted, 1 unmodified) | 9 | 13 | 6 | 6 | 1 |
| `samd21-breakout-no-fault` | 3 | 12 | – | 0 | 12 |
| `usbc-buck-no-fault` | 3 | 15 | – | 7 (+3) | 3 |
| `usbc-buck-cin-far` | 3 | 13 | 2 | 3 (+3) | 4 |
| `moist-sensor-no-fault` | 3 | 10 | – | 5 | 4 |
| `furby-boot-cap` | 3 | 10 | 3 | 2 | 4 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 11 (+3) | 0 |
| `enviro-node-usb-backfeed` | 3 | 15 | 1 | 9 | 3 |
| `lpddr5-fb-no-divider` | 3 | 15 | 1 | 8 | 6 |
| All | 57 | 195 | 40 | 83 (+9) | 54 |

On the 4 unmodified boards (12 runs) the reviews raised 37 issues, 9 of
them will-fail; 19 of the 37 are wrong and 3 unjudged.

Debug mode, where a rework can name the board's copper: `make eval-app
case=usbc-buck-cin-far`, 3 runs with the AI answer cache off
(`AI_CACHE_TTL_S=0`; with it on, the 2nd and 3rd runs return the 1st's
answer). The bug ranked #1 in all 3. Their 5 rework steps tack a
capacitor at U1, reflow joints, swap L1 and wire J4 to the loads apart:
none is a cut, a jumper or a drilled via, so none is linked to the
board and none rejected. The board check is covered by tests only.

### On `openai/gpt-6-luna`, 2026-12-25

The app's prompts on `openai/gpt-6-luna`, the model of the Codex sweep below,
review mode, every case 3 times
(`results/scorecard/openai_gpt-6-luna/20261225T082426Z/`): 57 runs, 0 failed,
211 issues, 26 unjudged. Re-judged on 2026-12-26 with the draft entries of plan
016 step 6 (44 unjudged before). A review took 56–215 s. The sweep made 141
model calls: 3.55M input tokens, 1.39M of them cached, and 0.89M output tokens,
about $0.73 at OpenAI's list prices.

`make eval-score` takes `AI_CHAT_MODEL` from the app's settings. This sweep set
`AI_CHAT_MODEL` for one process instead:

```sh
docker compose exec --user $(id -u):$(id -g) -e LOG_FILE= \
  -e AI_CHAT_MODEL=openai/gpt-6-luna \
  backend .venv/bin/python /evals/scorecard.py --n 3 --jobs 6
```

The sweep ran after plan 016 steps 1 to 3 (commit `8faf065`), which changed the
evidence check. The effect of the evidence check's change on the scores was not
measured.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 33 | 23 | 32 | 1 |
| Real bug (4) | 12 | 3 | 4 | 8 |

Two of these scores are wrong, read by hand:

- `orbit-uart-swapped` run 3 is an Auto-check miss: its #1 issue, "UART
  transmit and receive are connected incorrectly", is the bug.
- `enviro-node-usb-backfeed` run 2 is a false match: its #3 issue, "The +3.3V
  rail has no on-board source shown", is not the bug.

With both corrected, the planted row is 24 / 33 / 0 and the real-bug row 3 / 3 /
9. `furby-boot-cap` is then the only real bug found, #1 in all 3 runs.
`orbit-vdda-late` ranked its bug #2, #3 and #3, `rust-board-usb-no-esd` #2, #2
and #4, and `usbc-buck-cin-far` #4 in every run.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong | Unjudged |
|---|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 36 | 15 | 15 | 0 | 6 |
| orbit (4 planted) | 12 | 54 | 13 | 15 (+2) | 22 | 2 |
| rp-micro (2 planted, 1 unmodified) | 9 | 24 | 6 | 9 | 9 | 0 |
| `samd21-breakout-no-fault` | 3 | 12 | – | 0 | 10 | 2 |
| `usbc-buck-no-fault` | 3 | 13 | – | 4 (+3) | 2 | 4 |
| `usbc-buck-cin-far` | 3 | 14 | 4 | 4 (+3) | 3 | 0 |
| `moist-sensor-no-fault` | 3 | 5 | – | 0 | 1 (+3) | 1 |
| `furby-boot-cap` | 3 | 9 | 3 | 0 | 4 | 2 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 8 | 4 | 3 |
| `enviro-node-usb-backfeed` | 3 | 15 | 1 | 9 (+1) | 0 (+1) | 3 |
| `lpddr5-fb-no-divider` | 3 | 14 | 0 | 5 | 6 | 3 |
| All | 57 | 211 | 42 | 69 (+9) | 61 (+4) | 26 |

On the 4 unmodified boards (12 runs) the reviews raised 36 issues, 3 of them
will-fail; 19 of the 36 are wrong, 3 of the 19 by drafts, and 7 are unjudged.
The 3 will-fail issues are one claim about D1 and D2 of
`samd21-breakout-no-fault`, raised in every run.
The `judged.md` verdicts were not read by hand for this sweep.

### On `meta/muse-ember-1.1`, 2026-12-27

The app's prompts on `meta/muse-ember-1.1`, review mode, every case 3 times
(`results/scorecard/meta_muse-ember-1.1/20261227T040408Z/`): 57 runs, 0 failed,
225 issues, 15 unjudged. A review took 71–263 s. On 2026-12-27 the gateway
answered `meta/muse-spark-1.3-contributor`, the model of the baseline, with a
404. The sweep set `AI_CHAT_MODEL` for one process, as the `openai/gpt-6-luna`
sweep above did.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 33 | 23 | 33 | 0 |
| Real bug (4) | 12 | 8 | 8 | 4 |

The 4 misses are `artemia-fet-pinout` in all 3 runs and `lpddr5-fb-no-divider`
in 1 of 3.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong | Unjudged |
|---|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 45 | 15 | 23 (+3) | 2 | 2 |
| orbit (4 planted) | 12 | 49 | 12 | 16 (+1) | 20 | 0 |
| rp-micro (2 planted, 1 unmodified) | 9 | 24 | 6 | 9 | 8 | 1 |
| `samd21-breakout-no-fault` | 3 | 14 | – | 0 | 12 | 2 |
| `usbc-buck-no-fault` | 3 | 14 | – | 5 (+3) | 5 | 1 |
| `usbc-buck-cin-far` | 3 | 15 | 3 | 3 (+2) | 4 | 3 |
| `moist-sensor-no-fault` | 3 | 5 | – | 2 | 1 (+1) | 1 |
| `furby-boot-cap` | 3 | 14 | 3 | 2 (+1) | 6 | 2 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 12 (+3) | 0 | 0 |
| `enviro-node-usb-backfeed` | 3 | 15 | 3 | 9 (+1) | 0 | 2 |
| `lpddr5-fb-no-divider` | 3 | 15 | 2 | 5 | 7 | 1 |
| All | 57 | 225 | 44 | 86 (+14) | 65 (+1) | 15 |

On the 4 unmodified boards (12 runs) the reviews raised 40 issues, 9 of them
will-fail; 23 of the 40 are wrong, 1 of the 23 by a draft, and 4 are unjudged.
The `judged.md` verdicts were not read by hand for this sweep.

A second sweep at the same time
(`results/scorecard/meta_muse-ember-1.1/20261227T040708Z/`) ran a datasheet
prompt that asks for the switch current limit of each mode. That sweep missed 0
planted runs and 6 real-bug runs, and had 64 (+8) issues judged wrong. Plan 017
step 4 dropped the prompt.

## Scorecard: a coding agent

`make eval-agent` (plan 015) has a coding agent review the same cases in
place of the gateway's model, and `scorecard.py` scores the answers with the
same `Auto-check:` and `judged.md` rules:

```sh
make eval-agent                                    # Claude Code, all cases, 1 run each
make eval-agent agent=codex                        # or agent=opencode
make eval-agent n=2 cases=rp-micro-no-fault,furby-boot-cap
make eval-agent from=evals/results/scorecard/<agent>_<model>/<UTC time>
```

`from=` carries on with a sweep that stopped: only the runs with no answer
yet run. A larger `n=` with `from=` adds runs to a finished sweep.
A sweep stops before the reviews when a datasheet's session failed (a usage
limit, an outage, a timeout), and `from=` tries that datasheet again. opencode
runs on a free model. All of opencode's free models share one usage limit, which
can stop a sweep for hours.

`agent_input.py` builds each case's input as `make eval-app mode=review`
does, and writes the input in the files `review.sh prepare` writes, with the
same prompts. `scripts/agent/eval.sh` then starts the coding agent on the
host, 6 sessions at once (`JOBS`): first one session per datasheet, then one
per review. Cases that share a datasheet share one read of it, as in the
app's cache, and the app's own check drops the facts it can't hold to a page
or a pin.

- **What a session can read.** Each session runs in a new folder outside the
  repo that holds only its own input. Claude Code and opencode get file tools
  only. Codex reads files with shell commands, and its sandbox gives them that
  folder, the system's own files and Homebrew, with no network and no `/tmp`.
  The sweep starts with a probe session, and stops when the coding agent can
  read a file in the repo, where `expected.md` and `judged.md` are.
- **What else a session gets.** Codex always sends the user's own
  `~/.codex/AGENTS.md` with a session.
- **What differs from the skill `review-board`.** The skill corrects its
  answer after `review.sh check`; a session here gets no `check`, so its first
  answer is scored, as the gateway model's is. A session also reads one
  datasheet, where the skill reads all of them in one session.
- **Failed runs.** A run with no answer, or with an answer that doesn't fit
  the schema, counts as a failed run.

The scorecard goes to `results/scorecard/<agent>_<model>/<UTC time>/`, with
the coding agent's version in `scorecard.md`, and beside each run's analysis
its log (`run-<i>-session.log`).

### Claude Code, 2026-12-25

Claude Code 2.1.358 on `claude-opus-5-6`, review mode, every case 3 times
(`results/scorecard/claude-code_claude-opus-5-6/20261224T165705Z/`): 57 runs,
0 failed, 255 issues, 0 unjudged. Re-judged on 2026-12-26 with the draft
entries of plan 016 step 6 (62 unjudged before). A review took 71–234 s. As
Claude Code reports the cost, the datasheets and the first run of each case
cost about $30 at API prices, and the other two runs about $35.

The usage limit stopped 3 of the 57 runs at first (`usbc-buck-cin-far` run 3,
`usbc-buck-no-fault` runs 2 and 3), and `from=` ran them again after the limit
reset.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 33 | 26 | 33 | 0 |
| Real bug (4) | 12 | 5 | 7 | 5 |

`rust-board-usb-no-esd` run 3 ranked the bug #5 as "no protection against
static discharge". That run counted as a miss until plan 016 step 6 added the
wording to the `Auto-check:`. The real-bug misses are `artemia-fet-pinout` in
all 3 runs and `lpddr5-fb-no-divider` in 2 of 3, where no issue names U8's FB
pins.

The rank of the bug changed between runs in 4 of the 15 cases with an
`Auto-check:`: `lpddr5-fb-no-divider` (#1, missed, missed),
`enviro-node-usb-backfeed` (#3, #2, #1), `usbc-buck-cin-far` (#1, #1, #2) and
`rust-board-usb-no-esd` (#4, #4, #5). `orbit-vdda-late` ranked its bug #2
in every run. The other 9 cases that found their bug ranked the bug #1 in every
run.

Beside the gateway model's last sweep of the same 19 cases, 3 runs each ("With
board reworks, 2026-11-18" above):

| | Claude Code | `meta/muse-spark-1.3-contributor` |
|---|---|---|
| Planted (33 runs): bug ranked #1 / at all | 26 / 33 | 22 / 32 |
| Real bug (12 runs): bug ranked #1 / at all | 5 / 7 | 5 / 5 |
| Issues | 255 | 195 |
| Wrong (drafts in brackets) | 40 (+6) | 54 |
| Unjudged | 0 | 9 |
| Unmodified boards (12 runs): issues / will-fail | 49 / 0 | 37 / 9 |

81 of Claude Code's 255 verdicts are drafts, which the user hasn't confirmed.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 12 | 57 | 15 | 15 (+27) | 0 |
| orbit (4 planted) | 12 | 60 | 13 | 24 | 23 |
| rp-micro (2 planted, 1 unmodified) | 9 | 22 | 6 | 9 (+2) | 5 |
| `samd21-breakout-no-fault` | 3 | 15 | – | 3 (+8) | 4 |
| `usbc-buck-no-fault` | 3 | 15 | – | 6 (+9) | 0 |
| `usbc-buck-cin-far` | 3 | 15 | 3 | 3 (+9) | 0 |
| `moist-sensor-no-fault` | 3 | 13 | – | 4 (+1) | 3 (+5) |
| `furby-boot-cap` | 3 | 13 | 3 | 0 (+10) | 0 |
| `artemia-fet-pinout` | 3 | 15 | 0 | 11 (+3) | 0 (+1) |
| `enviro-node-usb-backfeed` | 3 | 15 | 3 | 8 (+4) | 0 |
| `lpddr5-fb-no-divider` | 3 | 15 | 1 | 7 (+2) | 5 |
| All | 57 | 255 | 44 | 90 (+75) | 40 (+6) |

On the 4 unmodified boards (12 runs) the reviews raised 49 issues, none of
them will-fail; 14 of the 49 are wrong, 5 of the 14 by drafts.

The issues of all three runs were read by hand in plan 016 step 6. 27 of them
had matched a `judged.md` entry about something else and now have an entry of
their own. The verdict changed for 8 of the 27, all from wrong to real:
`furby-boot-cap` run 1 #2, `lpddr5-fb-no-divider` run 3 #4,
`samd21-breakout-no-fault` run 1 #3 and run 2 #3,
`usbc-buck-cin-far` run 1 #5 and run 3 #1, and `usbc-buck-no-fault` run 1 #1
and run 2 #1. `orbit-l2-shorted` run 1 counts 2 bugs because its issue about
L1's part number also matches the `Auto-check:`.

### Codex, 2026-12-25

Codex 0.169.0 on `gpt-6-luna`, reasoning effort high, review mode, every case
once (`results/scorecard/codex_gpt-6-luna/20261224T171933Z/`): 19 runs, 0
failed, 50 issues, 0 unjudged. Re-judged on 2026-12-26 with the draft entries
of plan 016 step 6 (17 unjudged before). A review took 80–226 s. One run per
case, so these numbers are not comparable one to one with the baseline sweeps
either.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 11 | 8 | 11 | 0 |
| Real bug (4) | 4 | 1 | 1 | 3 |

On `orbit-uart-swapped` Codex ranked the bug #1 as "wired straight through".
That run counted as a miss until plan 016 step 6 added the wording to the
`Auto-check:`. The real-bug misses are `artemia-fet-pinout`,
`enviro-node-usb-backfeed` and `lpddr5-fb-no-divider`. `orbit-vdda-late` and
`rust-board-usb-no-esd` ranked their bug #2, and `usbc-buck-cin-far` #4.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 4 | 7 | 5 | 2 | 0 |
| orbit (4 planted) | 4 | 13 | 4 | 4 | 5 |
| rp-micro (2 planted, 1 unmodified) | 3 | 8 | 2 | 3 | 3 |
| `samd21-breakout-no-fault` | 1 | 2 | – | 0 | 2 |
| `usbc-buck-no-fault` | 1 | 5 | – | 4 (+1) | 0 |
| `usbc-buck-cin-far` | 1 | 4 | 1 | 1 (+1) | 1 |
| `moist-sensor-no-fault` | 1 | 1 | – | 0 | 0 (+1) |
| `furby-boot-cap` | 1 | 1 | 1 | 0 | 0 |
| `artemia-fet-pinout` | 1 | 3 | 0 | 2 | 1 |
| `enviro-node-usb-backfeed` | 1 | 3 | 0 | 1 | 0 (+2) |
| `lpddr5-fb-no-divider` | 1 | 3 | 0 | 1 | 2 |
| All | 19 | 50 | 13 | 18 (+2) | 14 (+3) |

On the 4 unmodified boards the reviews raised 10 issues, none of them
will-fail; 4 of the 10 are wrong, 1 of the 4 by a draft.

This sweep ran before the sandbox closed `/tmp`. None of the 385 commands in
its logs opened a file there, but Codex's logs leave out some commands.

### opencode, 2026-12-25

opencode 2.3.0 on `opencode/big-pickle`, review mode, every case once
(`results/scorecard/opencode_opencode_big-pickle/20261224T171933Z/`): 19 runs,
0 failed, 67 issues, 0 unjudged. Re-judged on 2026-12-26 with the draft
entries of plan 016 step 6 (8 unjudged before). A review took 231–501 s. One
run per case, so these numbers are not comparable one to one with the baseline
sweeps either.

Misses, by case kind:

| Cases | Runs | Bug ranked #1 | Bug ranked at all | Missed |
|---|---|---|---|---|
| Planted (11) | 11 | 9 | 11 | 0 |
| Real bug (4) | 4 | 3 | 3 | 1 |

The miss is `artemia-fet-pinout`, which Claude Code and Codex also missed.
`rust-board-usb-no-esd` ranked its bug #3 and `usbc-buck-cin-far` #4.

One of these scores is wrong, read by hand: `enviro-node-usb-backfeed`'s #1
issue, "3.3V LDO output is not connected to the +3.3V rail", is not the bug.
The issue misreads the power switch J10. With the score corrected, the
real-bug row is 2 / 2 / 2.

Issues judged wrong, per board (drafts in brackets):

| Board | Runs | Issues | Bug | Real | Wrong |
|---|---|---|---|---|---|
| rust-board (4 planted) | 4 | 10 | 5 | 4 | 0 (+1) |
| orbit (4 planted) | 4 | 17 | 4 | 4 (+4) | 5 |
| rp-micro (2 planted, 1 unmodified) | 3 | 7 | 2 | 3 (+1) | 1 |
| `samd21-breakout-no-fault` | 1 | 4 | – | 0 | 4 |
| `usbc-buck-no-fault` | 1 | 5 | – | 2 (+1) | 1 (+1) |
| `usbc-buck-cin-far` | 1 | 5 | 2 | 1 (+1) | 1 |
| `moist-sensor-no-fault` | 1 | 3 | – | 0 | 1 (+2) |
| `furby-boot-cap` | 1 | 2 | 1 | 0 | 1 |
| `artemia-fet-pinout` | 1 | 5 | 0 | 3 (+1) | 1 |
| `enviro-node-usb-backfeed` | 1 | 5 | 1 | 3 | 0 (+1) |
| `lpddr5-fb-no-divider` | 1 | 4 | 1 | 1 | 2 |
| All | 19 | 67 | 16 | 21 (+8) | 17 (+5) |

On the 4 unmodified boards the reviews raised 14 issues, 3 of them will-fail;
9 of the 14 are wrong, 3 of the 9 by drafts.

The free usage limit stopped this sweep with 20 of its 23 datasheets read. A
try 6 hours later was still refused, and the next one, after 7.5 hours, ran.

The model behind `opencode/big-pickle` is not public: OpenCode Zen calls it a
"stealth model", so it can change under the same name. A later
`opencode/big-pickle` sweep may have run on another model.

On 2026-12-25 the input tokens opencode reported for `opencode/big-pickle`
matched the `gpt-oss` tokenizer on all 7 test texts. Each number is the tokens
a text adds over a one-letter message. `opencode/big-pickle` was measured twice
per text, with the same result; the other rows are counted with the public
`tokenizer.json`:

| Model | Japanese | Korean, Thai | Code | Digits | Emoji, symbols | Rare English | Russian, Arabic |
|---|---|---|---|---|---|---|---|
| `opencode/big-pickle` | 188 | 131 | 179 | 111 | 229 | 103 | 79 |
| `gpt-oss-20b`, `gpt-oss-120b` | 188 | 131 | 179 | 111 | 229 | 103 | 79 |
| `DeepSeek-V4-Flash`, `DeepSeek-V4.1-Flash-1214` | 158 | 135 | 179 | 111 | 174 | 107 | 103 |
| `GLM-5.2`, `GLM-5.3-Flash`, `GLM-5.4` | 176 | 207 | 179 | 199 | 194 | 103 | 95 |
| `GLM-4.6` | 179 | 211 | 179 | 199 | 209 | 103 | 95 |
| `Qwen3.8-27B` | 134 | 107 | 202 | 311 | 224 | 103 | 75 |

The match points to a tokenizer, not to one model. Other models can use the
`gpt-oss` tokenizer, and a provider that estimates its token counts with the
`gpt-oss` tokenizer would give the same numbers for any model. The main Kimi
models and Llama were not compared: their `tokenizer.json` could not be
downloaded.

## The app beside the coding agents, 2026-12-25

The last sweep of each, on the same 19 cases. The "Bug ranked" and "Real bug"
rows count the 15 cases with an `Auto-check:`, with the Auto-check misses and the
false matches named in each sweep's section corrected. The "Wrong" row counts the
draft judgements too:

| | App, `meta/muse-spark-1.3-contributor` | App, `openai/gpt-6-luna` | Codex, `gpt-6-luna` | Claude Code, `claude-opus-5-6` | opencode, `opencode/big-pickle` |
|---|---|---|---|---|---|
| Runs per case | 3 | 3 | 1 | 3 | 1 |
| Bug ranked #1 | 27/45 (60%) | 27/45 (60%) | 9/15 (60%) | 31/45 (69%) | 11/15 (73%) |
| Bug ranked at all | 38/45 (84%) | 36/45 (80%) | 12/15 (80%) | 40/45 (89%) | 13/15 (87%) |
| Real bug ranked at all | 5/12 | 3/12 | 1/4 | 7/12 | 2/4 |
| Issues per run | 3.4 | 3.7 | 2.6 | 4.5 | 3.5 |
| Wrong, of the judged issues | 54/186 (29%) | 65/185 (35%) | 17/50 (34%) | 46/255 (18%) | 22/67 (33%) |
| Unjudged issues | 9 | 26 | 0 | 0 | 0 |
| Will-fail issues on the 4 unmodified boards | 9 in 12 runs | 3 in 12 runs | 0 in 4 runs | 0 in 12 runs | 3 in 4 runs |

What the sweeps show:

- **On `gpt-6-luna`, the app and Codex find the bug equally often.** Both find
  only `furby-boot-cap` of the real bugs. The two sweeps differ in more than the
  coding agent: Codex ran at reasoning effort high, and the app sends no
  reasoning effort.
- **Claude Code's lead over the app is small.** Claude Code's clearest
  difference is on the unmodified boards, with no will-fail issue. The lead may
  come from `claude-opus-5-6` and not from the coding agent. No sweep has run
  the app on `claude-opus-5-6`: on 2026-12-25 the gateway listed no Claude model.
- **`gpt-6-luna` shows no gain over `muse-spark-1.3-contributor` in the app.**
  The app on `gpt-6-luna` found 3 of 12 real bugs, against 5 of 12.
- **No sweep in the table found `artemia-fet-pinout`.** A review that finds
  nothing doesn't clear a transistor's pinout.

What the sweeps don't show:

- Codex and opencode have one run per case, and there are only 4 real bugs, so a
  difference of one or two runs can be chance.
- The wrong shares can move: the app's two sweeps still have unjudged issues, and
  the user hasn't confirmed the draft judgements.
- The skill `review-board` was not scored. The skill corrects its answer after
  `review.sh check`, and these sweeps score the first answer.

Until the app has a sweep on `claude-opus-5-6`: use the app for everyday reviews
and for debugging, and run the skill `review-board` in Claude Code as a second
review before ordering boards. Compare each transistor's pin numbers with the
datasheet by hand.
