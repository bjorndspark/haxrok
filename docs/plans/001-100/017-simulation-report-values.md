# Plan 017: The simulation reports' values, follow-ups

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-27 | 2026-12-27 | done | — | `015-review-from-an-agent.md` (three `Proposed:` items of its step 6 are the steps here), `016-agent-review-follow-ups.md` (the other `Proposed:` items) |

Plan 015 step 6 gave each simulation a report that shows its grounds. The
comparison of two reports with their sources found no wrong value, but three
rows that mislead a person who judges the grounds: a current limit of a mode the
regulator doesn't run in, a window that names one of its two parts, and a header
that is called an IC.

| Step | What | |
|---|---|---|
| 1 | The switch current limit follows the mode the regulator runs in | done |
| 2 | The `Start-up window` row names the source's rise too | done |
| 3 | An I²C report names a header as maybe a connector | done |
| 4 | The datasheet prompt asks for each mode's switch current limit | dropped |

## 1. The switch current limit follows the mode the regulator runs in: done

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

Decided (2026-12-27), default taken in loop: when the input can fall from above
the output to below it during a run, the regulator goes through every mode, and
the highest limit in the facts counts. The dropout sweep and the bench supply's
start-up are such runs. The buck limit there would flag a boost current that is
within the boost limit.

Decided (2026-12-27), default taken in loop: a valley limit counts only when the
facts give no other switch current limit, and a negative or reverse limit never
counts, because the report compares the limit with the run's peak. When a peak
limit is there too, a report can say that a mode's limit is missing although the
facts hold a valley limit for that mode.

Decided (2026-12-27), default taken in loop: a limit whose fact names both buck
and boost holds in every mode. A limit whose fact names no mode is cited as
before, without a mode or voltages in the row.

Decided (2026-12-27), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** 4 new tests in
`backend/tests/debug/spice/regulators/test_decks.py` failed before the change
and pass after, the buck limit at 3.6 V and the boost limit at 3.0 V among them.
All lint and test targets passed (688 backend, 70 frontend). By hand, with the
real ngspice: ORBIT (`orbit-boot0-high`) with the recorded facts of U15 and U16
gave 4 reports, all passed. The nominal, bench and max reports mark 5.75 A as an
assumption and say that the buck limit is missing. The min report (3.0 V) cites
the boost limit. The ORBIT run came before Round 1's fixes. Copies: `grep` for
`(lim.max, lim.typ, lim.min)` found `regulator.py` twice, for the rated current
and the switch current limit, as before the step. Names: `grep` for `Mode = `
found `schemas/vocabulary.py:18` (debug or review), so the new type is
`RegulatorMode`; `switch_page` has no use left. Bugs found: Names: the new type
was called `Mode` at first. The rest: "buck and boost mode" in a fact's
conditions was read as boost. Round 1 (`claude`, Opus 5.6, `/code-review medium`
on this step's diff) had six findings, all fixed: the dropout sweep and the
bench supply were held to the buck limit while the regulator boosts; a mode in
the conditions was missed beside "buck-boost" in the parameter; "boost
operation", "buck-mode" and "step-down" weren't read as modes; "buck and
buck-boost" lost `buck-boost`; a valley limit could replace the peak limit. No
review saw those fixes.

## 2. The `Start-up window` row names the source's rise too: done

The row says 1.1 × the start-up time, which is 600 µs for U15. The window is
650 µs, because the window also holds the source's 50 µs rise (`_RAMP`).

- The row's source says "the source's 50 µs rise + 1.1 × the start-up time".

**Check:** a test in `backend/tests/debug/spice/regulators/test_decks.py` for the
row's text.

Decided (2026-12-27), default taken in loop: when a mux's model needs its source
stepped on at 0 s, the source has no rise, but the window keeps the 50 µs. The
row then says "a fixed 50 µs + 1.1 × the start-up time".

Decided (2026-12-27), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** a new test for the row's text and a new assertion for a stepped
source, both in `backend/tests/debug/spice/regulators/test_decks.py`, failed
before the change and pass after. All lint and test targets passed (689 backend,
70 frontend). Copies: `grep` for `format_seconds(_RAMP)` found `grounds.py:56`,
the `Source's rise` row, which words the rise differently. Names: `grep` for
`def _row` in `backend/tests` found `test_decks.py:87` only, the new test helper.
Bugs found: none. Round 1 (`claude`, Opus 5.6, `/code-review medium` on this
step's diff) had no findings.

## 3. An I²C report names a header as maybe a connector: done

U4 on the Rust board is the symbol of the board's own headers (`Rust_Board`).
The I²C calculation takes every part whose reference starts with `U` for an IC,
so the calculation and the report list U4 with a 3.3 V supply. The schematic
excludes U4 from the bill of materials, and KiCad's netlist carries that as
`exclude_from_bom`. U4 is the only `U` part with `exclude_from_bom` on ORBIT,
`rp-micro` and the Rust board.

- `Part` keeps `exclude_from_bom`. The I²C calculation checks a `U` or `IC` part
  with `exclude_from_bom` as an IC, and the calculation and the report name the
  part as "U4 (excluded from the BOM, maybe a connector)".
- A connector on the line still adds 10 pF, as a `J` part does. The report's row
  says "10 pF per IC or connector pin + 10 pF of trace".

Decided (2026-12-27): the rule reads `exclude_from_bom` and holds in the I²C
calculation and its report only. The other checks that ask whether a part is an
IC stay as they are, because the rule there can change reviews of other boards.

Decided (2026-12-27): a `U` or `IC` part with `exclude_from_bom` stays in every
I²C check, and only its name changes. The first rule of this step counted the
part as a connector. The first rule hid a missing pull-up, and a pull-up above
the part's supply, when the part is a real IC that the bill of materials leaves
out. Pin names can't tell the two apart: U4 has a `3V3` pin and an `SDA` pin.

Decided (2026-12-27), default taken in loop: the calculation's `ic` is the first
IC on the line without `exclude_from_bom`, when there is one. The report's
supply row says "Lowest supply of a part on the line" and names the parts with
that supply.

Decided (2026-12-27), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Check:** tests in `backend/tests/debug/circuit/calculations/test_i2c.py`: a
`U` part with `exclude_from_bom` is named as maybe a connector, and a missing
pull-up and a pull-up above the part's supply are still flagged.

**Checks:** 3 new tests in `test_i2c.py`, one in
`backend/tests/debug/kicad/test_design.py` and the changed assertions in
`backend/tests/debug/spice/test_report.py` failed against the code before the
step and pass after. All lint and test targets passed (693 backend, 70
frontend). By hand, with the Rust board's netlist, its R18 moved to VBUS and
ngspice faked: the calculation and the report name U4 as maybe a connector, and
the bus capacitance stays at 50 pF. The compact netlists in `evals/cases/` don't
carry `exclude_from_bom`, so the eval cases still show U4 as an IC. Copies:
`grep` for `"J", "P", "CN"` found `i2c.py` twice, `uart.py:150`, `mcu.py:484`
and, with more designators, `lookup.py:54` and `esd.py:35`, all there before the
step. Names: `grep` for `def _is_connector` found `esd.py:121`, which has another
rule, so the new function is `_maybe_connector`. Bugs found: Round 1 (`claude`,
Opus 5.6, `/code-review medium` on this step's diff) had one finding, fixed: the
first rule hid the faults of a real IC with `exclude_from_bom`. The fix follows
the second `Decided` line above. No review saw that fix.

## 4. The datasheet prompt asks for each mode's switch current limit: dropped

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

Decided (2026-12-27): the sweeps run on `meta/muse-ember-1.1`, because the
gateway no longer serves `meta/muse-spark-1.3-contributor`, the model of the
2026-11-14 baseline. `meta/muse-ember-1.1` has no earlier sweep, so one sweep
runs with the old prompt and one with the new prompt. The new prompt's sweep
stops the step when, against the old prompt's sweep, a planted case that the old
prompt finds misses its bug in 2 or more of its 3 runs, the real-bug cases miss
more than 2 more runs, or more issues are judged wrong. These limits replace the
limits above. The app's own `AI_CHAT_MODEL` setting stays as it is.

**Check:** a test in `backend/tests/debug/datasheets/test_facts.py` that
`DATASHEET_FACTS` asks for the limit of each mode. `make eval-score` against the
baseline in `evals/README.md`. `Manual:` a coding agent reads U15's datasheet with
the new prompt, and the facts hold the 3.8 A buck limit; the coding agent that
builds the step looks.

Decided (2026-12-27): dropped (user's answer). The new prompt's sweep had 72
issues judged wrong, drafts included, against 66 with the old prompt, which is
over the limit. Without drafts the counts are 64 and 65. The new prompt showed
no gain either: on `meta/muse-ember-1.1` the old prompt already reads all 3 of
U15's limits, the 3.8 A buck limit among them. `DATASHEET_FACTS` stays as it was.

Decided (2026-12-27), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** the test of the prompt's text failed before the change and passed
after; the test went out with the prompt. The two sweeps ran side by side, 57
runs each, 0 failed. Planted cases missed 0 runs with either prompt. Real-bug
cases missed 4 of 12 runs with the old prompt and 6 with the new prompt; the 2
extra misses are in `lpddr5-fb-no-divider`, whose faulty part (U8) had no
datasheet facts in either sweep. `evals/README.md` has the old prompt's sweep.
By hand: the building session read U15's datasheet with the prompt's first
wording, and `meta/muse-ember-1.1` read the datasheet with the final wording.
Both readings hold the 3.8 A buck limit. Bugs found: Round 1 (`claude`, Opus
5.6, `/code-review medium` on this step's diff, run twice) had findings on the
prompt's first wording, all fixed before the sweep: the wording hid whether a
limit is a peak or a valley limit, named a mode for a limit printed without one,
let a summary table's minimum stand for the limit, and left no place for a
part's channels. No review saw those fixes.
