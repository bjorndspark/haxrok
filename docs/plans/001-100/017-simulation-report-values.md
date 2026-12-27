# Plan 017: The simulation reports' values, follow-ups

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-27 | 2026-12-27 | proposed | — | `015-review-from-an-agent.md` (three `Proposed:` items of its step 6 are the steps here), `016-agent-review-follow-ups.md` (the other `Proposed:` items) |

Plan 015 step 6 gave each simulation a report that shows its grounds. The
comparison of two reports with their sources found no wrong value, but three
rows that mislead a person who judges the grounds: a current limit of a mode the
regulator doesn't run in, a window that names one of its two parts, and a header
that is called an IC.

| Step | What | |
|---|---|---|
| 1 | The switch current limit follows the mode the regulator runs in | proposed |
| 2 | The `Start-up window` row names the source's rise too | proposed |
| 3 | An I²C report no longer calls a header an IC | proposed |
| 4 | The datasheet prompt asks for each mode's switch current limit | proposed |

## 1. The switch current limit follows the mode the regulator runs in: proposed

`ratings` (`backend/app/features/debug/datasheets/regulator.py`) takes the first
switch current limit among the datasheet facts. On ORBIT the limit is U15's
boost limit, 5.75 A, though the source (3.6 V) is above the output (3.3 V).
U15's datasheet (TPS63802, p. 6) gives one limit per mode: boost 5.75 A
(maximum), buck-boost 5 A (typical) and buck 3.8 A (typical). The recorded facts
hold the boost limit only.

- `Ratings` keeps each switch current limit with the mode its fact names:
  `buck`, `boost`, `buck-boost` or none.
- The mode comes from the corner's source voltage and the output voltage: `buck`
  when the source is above the output, `boost` when the source is below the
  output, `buck-boost` when the two are equal. A datasheet rarely prints how
  close the two must be for `buck-boost`, so the report names the mode and both
  voltages.
- A limit whose fact names no mode holds in every mode.

Decided (2026-12-27): when the facts hold a limit for another mode only, the
report keeps that limit, marks the row as an assumption and says which mode's
limit is missing. 2 × the rated current would flag every ORBIT run falsely,
because U15's facts give no rated current.

**Check:** a test in `backend/tests/debug/spice/regulators/test_decks.py`: with a
boost limit and a buck limit among the facts, a 3.6 V source gets the buck limit
and a 3.0 V source gets the boost limit.

## 2. The `Start-up window` row names the source's rise too: proposed

The row says 1.1 × the start-up time, which is 600 µs for U15. The window is
650 µs, because the window also holds the source's 50 µs rise (`_RAMP`).

- The row's source says "the source's 50 µs rise + 1.1 × the start-up time".

**Check:** a test in `backend/tests/debug/spice/regulators/test_decks.py` for the
row's text.

## 3. An I²C report no longer calls a header an IC: proposed

U4 on the Rust board is the symbol of the board's own headers (`Rust_Board`).
The I²C calculation takes every part whose reference starts with `U` for an IC,
so the calculation and the report list U4 with a 3.3 V supply. The schematic
excludes U4 from the bill of materials, and KiCad's netlist carries that as
`exclude_from_bom`. U4 is the only `U` part with `exclude_from_bom` on ORBIT,
`rp-micro` and the Rust board.

- `Part` keeps `exclude_from_bom`. The I²C calculation counts a `U` or `IC` part
  with `exclude_from_bom` as a connector.
- A connector on the line still adds 10 pF, as a `J` part does. The report's row
  says "10 pF per IC or connector pin + 10 pF of trace".

Decided (2026-12-27): the rule reads `exclude_from_bom` and holds in the I²C
calculation and its report only. The other checks that ask whether a part is an
IC stay as they are, because the rule there can change reviews of other boards.

**Check:** a test in `backend/tests/debug/circuit/calculations/test_i2c.py`: a
`U` part with `exclude_from_bom` is not among the ICs the calculation names.

## 4. The datasheet prompt asks for each mode's switch current limit: proposed

`DATASHEET_FACTS` (`backend/app/features/debug/datasheets/prompt.py`) asks for
"current limits". The recorded reading of ORBIT's U15 kept the boost limit and
left out the buck limit and the buck-boost limit, so step 1 has no buck limit to
use there.

- `DATASHEET_FACTS` asks for the switch current limit of each mode the datasheet
  gives one for, with the mode's name in `parameter`.

Decided (2026-12-27): the prompt changes, in its own step. The model then reads
every datasheet again on its next use, because the cache key holds the prompt,
and the step runs `make eval-score`.

Decided (2026-12-27): a clear drop in the `make eval-score` sweep stops the step
before its commit. A clear drop is any of these: one planted case misses its bug
in 2 or more of its 3 runs, the real-bug cases miss more than 7 of their 12
runs, or more than 60 issues are judged wrong (the baseline of 2026-11-14 has
60). Otherwise the step records the sweep in `evals/README.md` and commits.

**Check:** a test in `backend/tests/debug/datasheets/test_facts.py` that
`DATASHEET_FACTS` asks for the limit of each mode. `make eval-score` against the
baseline in `evals/README.md`. `Manual:` a coding agent reads U15's datasheet with
the new prompt, and the facts hold the 3.8 A buck limit; the coding agent that
builds the step looks.
