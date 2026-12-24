# Plan 014: The debug package in layers

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-24 | 2026-12-24 | done | — | `AGENTS.md` ("Structure", "Rules"), `DECISIONS.md` ("Conventions over enforcement"), `013-pcb-checks.md` (the last plan to add modules here) |

`backend/app/features/debug/` holds 38 Python files side by side. Three of
them are over 1,000 lines, and nothing in the folder shows which module may
import which. Its tests have the same shape: 28 files in `backend/tests/`,
one of them 2,663 lines. This plan moves the code into folders along the
layers its imports already have. It changes no behaviour.

The cause is in `AGENTS.md`:

- "One package per feature: `schemas.py` (Pydantic), `service.py` (logic and
  orchestration), `router.py` (thin)." The rule doesn't say what a feature
  does when it outgrows those three files, so each new check became one more
  file beside them.
- "**Features never import other features.**" Debug is the app's only
  feature besides `logs`, so everything the app does lands in it.
- `AGENTS.md` has no line limit and no folder limit.

**Measure.** Tracked `.py`, `.ts`, `.tsx`, `.js`, `.sh` and `.css` files,
tests included, on 2026-12-24. Files over 1,000 lines:

| File | Lines |
|---|---|
| `backend/tests/test_debug_service.py` | 2,663 |
| `backend/app/features/debug/spice_circuits.py` | 1,975 |
| `backend/tests/test_debug_spice_circuits.py` | 1,415 |
| `backend/app/features/debug/calc.py` | 1,347 |
| `backend/app/features/debug/schemas.py` | 1,249 |
| `frontend/src/features/debug/present.test.ts` | 1,179 |

The five largest under 1,000: `messages.ts` (978), `present.ts` (948),
`prompt.py` (760), `types.ts` (736) and `service.py` (689). Folders with more
than 20 source files: `backend/app/features/debug/` (38) and `backend/tests/`
(28). The next largest is `frontend/src/features/debug/components/` (15).

**Imports.** `schemas` is imported by 31 modules, `design` by 26 and `calc`
by 15, so they are the bottom. `service` imports 23 modules and `context` 20,
so they are the top. In between, the checks (`esd`, `mcu`, `ratings`,
`sequencing`, `voltage`, …) never import each other. Most users of `calc`
want only its value parsing and `is_ground`, not its calculations.

**Names.** The folders use words the code has: KiCad, datasheets, SPICE,
checks, and `Analysis` for what the model returns. `calc.py` splits along
`Calculation.kind`; `spice_circuits.py` along its own section comments
(datasheet facts, the circuit, decks, verdicts, running); `schemas.py` along
its section comments (model output, datasheet facts, checked output, …). The
top folder isn't called `review`, because `review` is a mode (`Mode`).

**Cycles found.** None between modules. Three between the folders below, each
broken by moving a function down:

- `spice_circuits` imports `application.parse_henries`, a parser in a check.
  `parse_henries` moves to `circuit/values.py`.
- `budget`, a check, imports `ratings` and `scaled` from `spice_circuits`.
  Both read only datasheet facts, and move to `datasheets/regulator.py` with
  `Ratings`, `ramp` and `supply_range`.
- `facts` imports the datasheet prompt from `prompt`, which imports `power`.
  `DATASHEET_FACTS` and `build_datasheet_message` move to
  `datasheets/prompt.py`.

A script that gave each top-level name its new module, and read today's
imports and calls through that mapping, found no cycle and no import outside
the table below.

The layer order, bottom first. A folder imports only what its row lists; the
modules of one folder may import each other.

| Folder | Holds | Imports |
|---|---|---|
| `schemas/` | The feature's Pydantic models | — |
| `kicad/` | `project`, `cli` (was `kicad`), `design`, `board` | `schemas` |
| `circuit/` | `values` (from `calc`), `roles`, `pins`, `states`, `power`, `reference` | `schemas`, `kicad` |
| `circuit/calculations/` | The rest of `calc`: `nodes`, `regulator`, `led`, `i2c`, `rc`, `overvoltage`, `decoupling`, `usb_cc`, `enable`, `uart`, `lookup` | `schemas`, `kicad`, `circuit` |
| `datasheets/` | `datasheet`, `pdf`, `facts`, `prompt`, `regulator` | `schemas`, `kicad`, `circuit` |
| `checks/` | `application`, `budget`, `esd`, `layout`, `mcu`, `ratings`, `sequencing`, `voltage` | `schemas`, `kicad`, `circuit`, `datasheets` |
| `spice/` | `runner`, `rc` and `ngspice` (from `spice`), `cache`, `models`, `convert` | `schemas`, `kicad`, `circuit`, `circuit/calculations`, `datasheets` |
| `spice/regulators/` | `spice_circuits`: `types`, `cut`, `mux`, `decks`, `verdicts`, `run` | `schemas`, `kicad`, `circuit`, `circuit/calculations`, `datasheets`, `spice` |
| `analysis/` | `context`, `prompt`, `evidence`, `diagram`, `keys`, `record`, `replay`, `review_file` | every folder above |
| the root | `service.py`, `router.py` | every folder above |

Tests move with their modules. The pattern is that
`backend/tests/debug/<path>/test_<module>.py` mirrors
`backend/app/features/debug/<path>/<module>.py`. Outside the pattern:

- `backend/tests/golden/` stays; the tests that read it change their path.
- `test_ai_cache.py`, `test_health.py`, `test_logs.py`, `test_middleware.py`
  and `conftest.py` stay in `backend/tests/`.
- `backend/tests/debug/fakes.py` holds the fakes and boards several test files
  share, and mirrors no module.
- `backend/tests/debug/spice/regulators/fakes.py` holds the fakes and boards
  the regulator tests share, and mirrors no module.
- `backend/tests/debug/test_service_ask.py` is a second test file for
  `service.py`.

**The snapshot.** Every step from 1 to 10 is checked with one script,
`data/plan-014/snapshot.py`. `data/` is ignored by git, mounted in the
backend container, and still there in the next session, which a session's
scratchpad isn't. The script writes JSON with sorted keys:

- the source of every top-level function, class and constant in the debug
  package, and of every test, keyed by its name without the module path. Each
  key holds a sorted list, because several modules have a `check` or a
  `_head`;
- the app's OpenAPI document, and the JSON schemas of `Analysis[Claim]` and
  `DatasheetFacts`, which are sent to the model;
- the collected test names with their parameters.

Step 1 writes `data/plan-014/baseline.json` before it moves anything. A
difference other than a module path is a bug in the step.

**Rules for steps 1 to 10.** The only changed lines are imports, module
docstrings, loggers and, in tests, monkeypatch targets and the path to
`golden/`. A function that would have to import upward moves to the folder
that holds what it reads, and the step records it. No old path keeps a
re-export. `evals/` and `backend/scripts/` import the debug package but
`mypy app` and the tests don't cover them, so each step also runs, in the
backend container, `app_prompts.py`, `scorecard.py`, `replay.py` and
`spice_corpus.py` with `--help`, and imports `layout_text.py`.

The next plans to draft: `frontend/src/features/debug/` (`present.test.ts`
is over 1,000 lines, `present.ts` and `messages.ts` just under).

Decided (2026-12-24): `schemas/__init__.py` re-exports every model. It is the
feature's contract, 31 modules import it, and `from app.features.debug.schemas
import X` stays the one way to import a model. Every other folder has an empty
`__init__.py`. Rejected: no re-exports (step 1 would touch all 31 modules).
Decided (2026-12-24): each test file moves in the step that moves its module.
Rejected: tests stay in place (`backend/tests/` would keep 28 files whose
names no longer match the code).
Decided (2026-12-24): a test enforces the layer order (step 11), and step 11
updates `DECISIONS.md` ("Conventions over enforcement"), which rejected import
contracts because "the flat structure leaves little to enforce"; the structure
is no longer flat. Rejected: the table in `AGENTS.md` only, with drift caught
in review.
Decided (2026-12-24): the line limit is 800 lines for every `.py` file in
`backend/app/` and `backend/tests/`, tests counted, checked by
`backend/tests/test_structure.py` (step 12). The largest file after the split
is `service.py` (689). The frontend joins with its own plan. Rejected: 1,000
(files could grow by almost half first); 600 (`service.py` and `power.py`
would need more splits); no limit.
Decided (2026-12-24): the folder limit is 20 Python files directly in one
folder, in the same test. A line limit alone would have passed 35 of today's
38 files. Rejected: 15 (`circuit/calculations/` starts with 12); no limit.

| Step | What | |
|---|---|---|
| 1 | The snapshot has a baseline, and `schemas/` is a package | done |
| 2 | `kicad/` holds the KiCad import | done |
| 3 | `circuit/` holds what the netlist says | done |
| 4 | `circuit/calculations/` has one module per group of calculation kinds | done |
| 5 | `datasheets/` holds the datasheets and their facts | done |
| 6 | `spice/` holds the RC simulations, the runners and the vendor models | done |
| 7 | `spice/regulators/` replaces `spice_circuits.py` | done |
| 8 | `checks/` holds the checks | done |
| 9 | `analysis/` holds the model's input and its checked answer | done |
| 10 | `test_debug_service.py` is split along the modules it tests | done |
| 11 | A test fails on an import the layer order doesn't allow | done |
| 12 | `AGENTS.md` says how a feature grows, and a check holds the limits | done |

## 1. The snapshot has a baseline, and `schemas/` is a package: done

- The uncommitted change to `mcu.py` and `test_debug_mcu.py` is committed
  first, so that the baseline includes it.
- Write `data/plan-014/snapshot.py` and `data/plan-014/baseline.json`.
- `schemas.py` becomes `schemas/`, split along its section comments:
  `vocabulary` (with `_Strict`), `model_output`, `datasheet_facts`, `checked`,
  `power`, `simulation`, `review_file`, `summary`, `events` and `requests`.

**Check:** `snapshot.py` compared with `baseline.json` shows no difference,
before and after the move; a word changed by hand in one function shows up.
The five scripts load. `make lint` and `make test` pass.

Decided (2026-12-24), default taken in loop: `data/plan-014/check.sh` runs
`snapshot.py compare` and loads the five scripts, so steps 2 to 10 run one
command for both. `snapshot.py write` refuses to replace `baseline.json`.
Decided (2026-12-24), default taken in loop: the snapshot also keeps a name's
decorators, the comment lines right above the name and the docstring string
under a constant, so a comment lost in a move shows up.
Decided (2026-12-24), default taken in loop: the comment on the order of the
SSE events is the docstring of `schemas/events.py`, and the docstring of
`schemas.py` is the docstring of `schemas/__init__.py`. `_Strict` isn't
re-exported, because only `schemas/` uses `_Strict`.
Decided (2026-12-24), default taken in loop: the reviewer ran as
`/code-review medium` started from the session, on Opus 5.6, because the
subagent tool is denied here.
Decided (2026-12-24), default taken in loop: `schemas.py` is still named in
`frontend/src/features/debug/types.ts`, `docs/operations/onboarding.md` and
`AGENTS.md`. Step 12 updates the old file names.

**Checks:** `snapshot.py compare` gave 0 differences before the move and 0
after the move, over 914 names in the debug package, 697 names in the tests
and 566 collected tests. `return` changed by hand to `return not not` in
`calc.is_ground` gave 1 difference and exit 1, and was reverted. The five
scripts loaded. `make lint` and `make test` passed (566 backend, 68 frontend),
each sub-target run on its own. The largest new module is `summary.py` (309
lines). Copies: a search for a name defined twice in `schemas/` found no match.
Names: a search for the new file names found `power.py` and `review_file.py`
beside `schemas/` too, each the module that builds those models; no import of
a `schemas/` submodule from outside `schemas/`.
Bugs found: Docs: the docstrings of `vocabulary.py` and `requests.py` left
out `_Strict` and `AskAnswer`. Round 1 (claude, Opus 5.6): no findings.

## 2. `kicad/` holds the KiCad import: done

- `project.py`, `design.py` and `board.py` move; `kicad.py` becomes `cli.py`.
- `test_debug_board.py` moves, and the parser tests in `test_debug.py` go to
  `test_design.py` and `test_cli.py`.

**Check:** the snapshot shows no difference; the five scripts load; `make
lint` and `make test` pass.

Decided (2026-12-24), default taken in loop: `test_debug.py` keeps its name
until step 9, and its docstring no longer names the KiCad parsers.
Decided (2026-12-24), default taken in loop: the comment on `BOARD_SUFFIX` in
`kicad/project.py` and `DECISIONS.md` ("The PCB is opt-in") still name
`kicad.py`. Step 12 updates the old file names; comments are in the snapshot.

**Checks:** `check.sh` gave 0 differences before the move. After the move
`check.sh` gave 2 differences, both the path to `golden/`
(`.parents[2]` for `.parent`) in `test_board.py` and `test_design.py`, which
the rules for steps 1 to 10 allow; the 2 differences stay in every later
comparison. The five scripts loaded. `make lint` and `make test` passed (566
backend, 68 frontend), each sub-target run on its own.
Copies: a search for a name defined twice in `kicad/` found no match. Names:
a search for imports of the four old module paths in `backend/` and `evals/`
found no match; `kicad.py` is left at `kicad/project.py:17` and
`DECISIONS.md:784` (above).
Bugs found: The rest: the moved imports in `evals/app_prompts.py` were out of
order, which `make lint` doesn't cover; sorted by hand. Round 1 (claude,
Opus 5.6, started from the session): no findings.

## 3. `circuit/` holds what the netlist says: done

- `values.py` takes the value parsing and formatting, `named_voltage` and
  `is_ground` from `calc.py`, and `parse_henries` from `application.py`.
- `roles.py`, `pins.py`, `states.py`, `power.py` and `reference.py` move with
  their tests.

**Check:** as step 2.

Decided (2026-12-24), default taken in loop: `calc.py` imports `_short` from
`circuit/values.py` until step 4 splits `calc.py`, because `is_ground` and
two calculations in `calc.py` use `_short`.
Decided (2026-12-24), default taken in loop: `layout.py` calls
`values.is_ground` where it called `calc.is_ground`, a changed module path.
Decided (2026-12-24), default taken in loop: `test_parse_henries` moves to
`backend/tests/debug/circuit/test_values.py`. The other test of `values.py`,
`test_resistor_values_parse_in_kicad_styles`, stays in
`test_debug_service.py` until step 10.
Proposed: `_short` in `circuit/values.py` does the same as `short_net_name`
in `kicad/design.py`; replace `_short` after step 10, when function bodies may
change.

**Checks:** `check.sh` gave the 2 differences of step 2 before the move. After
the move `check.sh` gave 8 differences: the same 2, `calc.is_ground` turned
into `values.is_ground` in 2 functions of `layout.py`, and the import inside 4
tests of `test_debug_service.py`. All 8 are module paths. The five scripts
loaded. `make lint` and `make test` passed (566 backend, 68 frontend), each
sub-target run on its own.
Copies: a search for a name defined twice in `circuit/` found `_head`, `_norm`,
`_ref_head`, `_ref_key` and `lookup`, all there before the move; the search for
`_short` found `short_net_name` (`kicad/design.py:148`, above). Names: a search
for imports of the five old module paths in `backend/` and `evals/` found no
match.
Bugs found: `application.py` used `parse_henries` without importing it after
the move; `make lint` and `make test` failed, and the import was added.
Round 1 (claude, Opus 5.6, started from the session): no findings.

## 4. `circuit/calculations/` has one module per group of calculation kinds: done

- `nodes.py` holds the helpers and pin-name patterns several kinds share.
- `lookup.py` holds `lookup` and `format_calculations`, and imports the rest.
- The modules between them, by `Calculation.kind`: `regulator`
  (`regulator_output`, `charge_current`, `dropout`), `led` (`led_current`),
  `i2c` (`i2c_pullup`), `rc` (`rc_delay`, `divider`), `overvoltage`
  (`overvoltage_pullup`), `decoupling`, `usb_cc`, `enable` (`enable_pin`) and
  `uart`.

**Check:** as step 2, and `calc.py` is gone.

Decided (2026-12-24), default taken in loop: callers import the function
`lookup` as `calc_lookup`, the name `test_debug_service.py` already used,
because `service.py` has a local variable named `lookup`. The tests that
imported `calc` inside a function use the `calc_lookup` at the top of the file.
Decided (2026-12-24), default taken in loop: `nodes.py` also takes `_supply`
with `_CORE_PIN`, because the I²C and the over-voltage calculations both read
the supply of an IC.
Decided (2026-12-24), default taken in loop: each kind's paragraph in the
docstring of `calc.py` is in the docstring of the module that calculates that
kind, and the introduction is the docstring of `lookup.py`.
Decided (2026-12-24), default taken in loop: the tests of the calculations stay
in `test_debug_service.py` until step 10, which splits that file.
Decided (2026-12-24), default taken in loop: `calc.py` and `calc.lookup` are
still named in `DECISIONS.md`, `evals/README.md` and the docstrings of
`ratings.py`, `budget.py`, `context.py`, `circuit/reference.py`,
`circuit/power.py` and `schemas/summary.py`. Step 12 updates the old file
names.

**Checks:** `check.sh` gave the 8 differences of step 3 before the move. After
the move `check.sh` gave 29 differences, all module paths: 3 functions
(`_by_rail`, `build`, `prepare`) and 20 tests call `calc_lookup`,
`format_calculations`, `RcLine` or `I2cLine` by the new path, and the other 6
are from steps 2 and 3. No name that was in `calc.py` differs. The five scripts
loaded. `make lint` and `make test` passed (566 backend, 68 frontend), each
sub-target run on its own. The largest new module is `regulator.py` (208
lines).
Copies: a search for a name defined twice in `circuit/calculations/` found no
match; the search for the moved helpers found `_head` in `circuit/power.py:617`,
`circuit/states.py:373`, `mcu.py:423` and `spice_circuits.py:480` too, all there
before the move. Names: a search for imports of `debug.calc` in `backend/` and
`evals/` found no match; `lookup` is also the function of `circuit/pins.py:341`
and `circuit/reference.py:152`, the same idea.
Bugs found: none in the own review. Round 1 (claude, Opus 5.6, started from
the session): no findings.

## 5. `datasheets/` holds the datasheets and their facts: done

- `datasheet.py`, `pdf.py` and `facts.py` move with their tests.
- `prompt.py` takes the datasheet prompt from the debug `prompt.py`.
- `regulator.py` takes the datasheet-facts section of `spice_circuits.py`,
  without `regulator_of`, which reads the netlist and stays for `cut.py`.

**Check:** as step 2.

Decided (2026-12-24), default taken in loop: `regulator_of` moves down to the
circuit section of `spice_circuits.py`, because the datasheet-facts section it
was in is gone.
Decided (2026-12-24), default taken in loop: the PDF tests of
`test_debug_facts.py` go to `backend/tests/debug/datasheets/test_pdf.py`, the
mirror of `pdf.py`. The ratings tests stay in `test_debug_spice_circuits.py`
until step 7, as step 7 says, and call `ratings` and `supply_range` by the new
path.
Decided (2026-12-24), default taken in loop: the section comment above
`DATASHEET_FACTS` is the docstring of `datasheets/prompt.py`.

**Checks:** `check.sh` gave the 29 differences of step 4 before the move. After
the move `check.sh` gave 37 differences, all module paths: 1 function
(`_ramped_simulations`), the `FakeExtractor` of the tests and 6 tests are new,
`_ramped` has one more changed line (rewrapped by `ruff format`), and the
others are from steps 2 to 4. The five scripts loaded. `make lint` and `make
test` passed (566 backend, 68 frontend), each sub-target run on its own.
Copies: a search for a name defined twice in `datasheets/` found no match; the
search for `scaled`, `ratings`, `ramp`, `supply_range`, `_SCALE` and
`_DEFAULT_ACCURACY` in `backend/app/` found definitions in
`datasheets/regulator.py` only. Names: a search for imports of the three old
module paths in `backend/` and `evals/` found no match; `regulator.py` is also
`circuit/calculations/regulator.py` and `prompt.py` is also `prompt.py` at the
debug root, both names the plan gives.
Bugs found: The rest: `make lint` failed on import order, long lines and the
docstring of `test_facts.py`; fixed. Round 1
(claude, Opus 5.6, started from the session): no findings.

## 6. `spice/` holds the RC simulations, the runners and the vendor models: done

- `spice.py` splits in three, bottom first: `runner.py` (the `SpiceRunner`,
  `SpiceLoader` and `ModelRunner` protocols, `Log`, `Run`), `rc.py` (the RC
  decks and results) and `ngspice.py` (`Ngspice`, which calls `rc.netlist`).
- `spice_cache.py`, `spice_models.py` and `spice_convert.py` become
  `cache.py`, `models.py` and `convert.py`, with their tests.

**Check:** as step 2.

Decided (2026-12-24), default taken in loop: `ngspice.py` imports only
`runner.py`. `Ngspice` takes a finished deck and never called `netlist`, so
the "calls `rc.netlist`" above doesn't hold.
Decided (2026-12-24), default taken in loop: `one_line`, `time_unit` and
`RESET_RELEASE` stay in `rc.py`, and `spice_circuits.py` imports them from
there. `_write` goes to `ngspice.py`, its only user.
Decided (2026-12-24), default taken in loop: `service.py` imports the modules
`rc` and `convert`, and the protocols by name from `runner.py`.
Decided (2026-12-24), default taken in loop: the tests of `rc.py` and
`ngspice.py` stay in `test_debug_service.py` until step 10, which splits that
file.
Decided (2026-12-24), default taken in loop: `spice.py`, `spice.plan` and
`spice_models` are still named in `backend/Dockerfile`, `kicad/project.py`,
`circuit/calculations/i2c.py`, `circuit/calculations/rc.py`,
`schemas/simulation.py`, `schemas/summary.py` and a docstring in `service.py`.
Step 12 updates the old file names.
Proposed: `model_files` is one function in `spice/convert.py` (a model ready to
run) and another in `spice/models.py` (the model files in a download); rename
one after step 10, when function names may change.
Proposed: security, a fix of its own soon: `unsafe` in `spice/convert.py`
refuses `.control` lines but not lines starting `*#`, which ngspice also runs as
commands, nor a `.control` after a lone carriage return. The reviewer ran a
shell command from a model file with `*#shell` in the backend container. Refuse
both, with a test for each in `test_convert.py`.

**Checks:** `check.sh` gave the 37 differences of step 5 before the move. After
the move `check.sh` gave 50 differences, all module paths: 5 functions of
`service.py` and 7 tests are new, and `logger` is counted once more because
`rc.py` and `ngspice.py` each have one. The others are from steps 2 to 5. The
five scripts loaded. `make lint` and `make test` passed (566 backend, 68
frontend), each sub-target run on its own. The largest new module is
`convert.py` (538 lines).
Copies: a search for a name defined twice in `spice/` found `_PARALLEL`, `_one`,
`logger` and `model_files` (above), all there before the move; the search for
`_seconds` found `format_seconds` (`circuit/values.py:91`), which formats
differently. Names: a search for imports of the four old module paths in
`backend/` and `evals/` found no match; `rc.py` is also
`circuit/calculations/rc.py`, both names the plan gives.
Bugs found: The rest: `test_cache.py` still patched `spice_cache` in one test;
`make lint` and `make test` failed, and the name was changed.
Round 1 (claude, Opus 5.6, started from the session): no findings in the
change. One finding in code the step only moves, skipped as outside the step:
`unsafe` in `spice/convert.py` (the proposal above).

## 7. `spice/regulators/` replaces `spice_circuits.py`: done

- `types.py` holds the dataclasses, and the constants and number formatting
  several modules share, below all the others.
- Above it: `cut.py` (the circuit cut out of the netlist), then `mux.py` (the
  mux probe) and `decks.py` (`plan` and the decks), `verdicts.py`, and
  `run.py` (`simulate`) on top.
- `test_debug_spice_circuits.py` splits the same way; its ratings tests go to
  `backend/tests/debug/datasheets/test_regulator.py`.

**Check:** as step 2, and `spice_circuits.py` is gone.

Decided (2026-12-24), default taken in loop: `_mux_pins` and `_mux_lines` are
in `cut.py`, because `_cut` calls `_mux_lines`, and `mux.py` imports from
`cut.py`. `_runnable` is in `mux.py`, and `run.py` imports `_runnable` from
there.
Decided (2026-12-24), default taken in loop: `service.py` and
`evals/app_prompts.py` import `simulate` from `run.py` as
`simulate_regulators`, because `spice/rc.py` has a `simulate` too and
`evals/app_prompts.py` defines one.
Decided (2026-12-24), default taken in loop: the docstring of
`spice_circuits.py` is split over the docstrings of the modules that do what
each paragraph says.
Decided (2026-12-24), default taken in loop: the helpers that several of the
new test files use are in `backend/tests/debug/spice/regulators/fakes.py`, not
`backend/tests/debug/fakes.py`, because `test_debug_service.py` has its own
`_design` and `_files`, which step 10 moves. `datasheets/test_regulator.py`
imports `_fact` and `_tps_facts` from the regulator tests' `fakes.py`.
Decided (2026-12-24), default taken in loop: a test whose deck shows how the
circuit was cut is in `test_cut.py`, although the test calls `plan`; the tests
that run toy models in ngspice are in `test_run.py`.
Decided (2026-12-24), default taken in loop: `spice_circuits` is still named
in `DECISIONS.md`, `evals/README.md`, `schemas/simulation.py`, a docstring in
`service.py` and a docstring in `test_debug_service.py`. Step 12 updates the
old file names.

**Checks:** `check.sh` gave the 50 differences of step 6 before the move. After
the move `check.sh` gave 98 differences, all module paths: in 48 tests and test
helpers only the `sc.` prefix is gone, and the other 50 are callers, import
lines, `logger` (now one in each of `cut.py`, `mux.py`, `decks.py` and `run.py`)
and the differences of steps 2 to 6. The five scripts loaded. `make lint` and
`make test` passed (566 backend, 68 frontend), each sub-target run on its own.
The largest new module is `cut.py` (577 lines).
Copies: a search for a name defined twice in `spice/regulators/` found `logger`
only; the search for the moved helpers found `_head` in `circuit/power.py`,
`circuit/states.py`, `circuit/calculations/nodes.py` and `mcu.py` too, all there
before the move. Names: a search for imports of `spice_circuits` in `backend/`
and `evals/` found no match; `plan` and `simulate` are also functions of
`spice/rc.py`, the same idea.
Bugs found: The rest: the new test files imported `chain`, `probed` and `pins`,
which are only local names there; `make lint` failed, and the imports were
removed. Docs: the docstring of `mux.py` gave `mux.py` the wrapping that
`cut.py` does; fixed. Round 1 (claude, Opus 5.6, started from the session): no
findings.

## 8. `checks/` holds the checks: done

- `application.py`, `budget.py`, `esd.py`, `layout.py`, `mcu.py`,
  `ratings.py`, `sequencing.py` and `voltage.py` move with their tests.

**Check:** as step 2.

Decided (2026-12-24), default taken in loop: `context.py` and `service.py`
import the check modules from `checks/`, and `evidence.py` imports
`copper_path` from `checks/layout.py`. The three files stay at the root until
step 9.
Decided (2026-12-24), default taken in loop: comments and docstrings that name
a check module (`layout.py`, ``mcu.check``) are unchanged, because the module
names are unchanged.

**Checks:** `check.sh` gave the 98 differences of step 7 before the move and
the same 98 after the move: no function or test of the moved modules changed.
The five scripts loaded. `make lint` and `make test` passed (566 backend, 68
frontend), each sub-target run on its own. The largest moved module is
`layout.py` (530 lines).
Copies: a search for a name defined twice in `checks/` found `check`, `_calc`,
`_one` and `_EPS`, all there before the move. Names: a search for imports of
the eight old module paths in `backend/` and `evals/` found no match;
`checks/` imports only `schemas`, `kicad`, `circuit` and `datasheets`, as the
layer table says.
Bugs found: The rest: the new import in `evidence.py` was out of order;
`ruff check` failed, and the import was moved. Round 1 (claude, Opus 5.6,
started from the session): no findings.

## 9. `analysis/` holds the model's input and its checked answer: done

- `context.py`, `prompt.py`, `evidence.py`, `diagram.py`, `keys.py`,
  `record.py`, `replay.py` and `review_file.py` move with their tests. What is
  left of `test_debug.py` becomes `test_evidence.py`.

**Check:** as step 2, and the debug folder's root holds only `__init__.py`,
`service.py` and `router.py`.

Decided (2026-12-24), default taken in loop: the old paths
`features/debug/record.py` (a comment in `backend/app/core/config.py`, and
`DECISIONS.md`), `features/debug/evidence.py` and
`features/debug/review_file.py` (`DECISIONS.md`) and
`features/debug/prompt.py` (`evals/README.md`) are unchanged. Step 12 updates
them with the old file names.
Decided (2026-12-24), default taken in loop: the docstring of
`backend/scripts/replay.py` gives the new import path of `replay.py`, because
it is a module docstring.

**Checks:** `check.sh` gave the 98 differences of step 8 before the move and 99
after the move. The new difference is an import path inside
`test_a_reference_cite_must_name_a_known_id`. The five scripts loaded.
`make lint` and `make test` passed (566 backend, 68 frontend), each sub-target
run on its own. The debug folder's root holds only `__init__.py`, `service.py`
and `router.py`. The largest moved module is `prompt.py` (674 lines).
Copies: a search for a name defined twice in `analysis/` found `build` only,
there before the move. Names: a search for imports of the eight old module
paths in `backend/` and `evals/` found no match; outside `analysis/`, only
`service.py:37` and `router.py:20` in the app import `analysis/`.
Bugs found: The rest: the new imports were out of order in four places;
`ruff check --fix` sorted them. Round 1 (claude, `/code-review medium` started
from the session, on the session's model, Opus 5.6): no findings.

## 10. `test_debug_service.py` is split along the modules it tests: done

- Its section comments name most targets: upload to `kicad/test_project.py`,
  pin table to `circuit/test_pins.py`, spice to `spice/test_rc.py` and
  `spice/test_ngspice.py`, route to `test_router.py`, reference designs to
  `circuit/test_reference.py` and `circuit/calculations/`.
- The service section keeps `test_service.py`, without the ask and what-if
  tests (`test_service_ask.py`) and the record and replay tests
  (`analysis/test_record.py`, `analysis/test_replay.py`).
- The shared fakes and boards go to `backend/tests/debug/fakes.py`.

**Check:** as step 2, and the snapshot has the same collected test names.

Decided (2026-12-24), default taken in loop: a helper that tests in one file
use stays in that file; a helper that tests in several files use goes to
`backend/tests/debug/fakes.py`, with the helpers it needs.
Decided (2026-12-24), default taken in loop: tests that section comments don't
place go to the test file of the module they call: the numbered symptoms, the
pin warnings and the ask about a ramped RC run to `analysis/test_prompt.py`,
the diagrams to `analysis/test_diagram.py`, the reference cite to
`analysis/test_evidence.py`, the part values to `circuit/test_values.py`, and
`ramp` to `datasheets/test_regulator.py`. The what-if on a ramped RC run goes
to `test_service_ask.py`, and `test_prepare_load_checks_each_found_model` to
`test_service.py`.
Decided (2026-12-24), default taken in loop: three tests stay with their
section although they call a module of another folder. The two parser tests
(`parse_labels`, `parse_netlist`) are in `circuit/test_pins.py`, and
`test_only_a_regulator_output_feeds_a_rail` is in `spice/test_rc.py`.
`kicad/test_design.py` has its own `NETLIST` and
`spice/regulators/test_cut.py` its own `_design`, so moving
`test_parse_netlist_keeps_the_sheet_path` or the regulator test there would
change the test. The `parse_labels` test shares `POWER_SCH` with the pin tests.

**Checks:** `check.sh` gave the 99 differences of step 9 before the move and
101 after the move. The two new differences are the path to `golden/` in the
two tests of a sent board; `GOLDEN` was a difference already and has the new
path too. The collected test names are the same. The five scripts loaded.
`make lint` and `make test` passed (566 backend before and after, 68
frontend), each sub-target run on its own. The largest new file is
`test_service.py` (761 lines), under the limit of 800.
Copies: a search for the helpers of `fakes.py` found another `_design` in six
files, `_files` in `spice/regulators/fakes.py`, `_buck` in
`checks/test_layout.py` and `_analysis` in `analysis/test_evidence.py` and
`analysis/test_keys.py`, all there before the move. Names: a search for
`test_debug_service` outside `docs/plans/` found no match.
Bugs found: none in the step's own review. Round 1 (claude, `/code-review medium`
started from the session, on the session's model, Opus 5.6): no findings.

## 11. A test fails on an import the layer order doesn't allow: done

- `backend/tests/test_structure.py` holds the layer table, reads each debug
  module's imports with `ast`, function-level imports included, and fails with
  `<file>:<line> imports <folder>`. A folder missing from the table fails too.
- `DECISIONS.md` ("Conventions over enforcement") is updated.

**Check:** the test passes; with an import of `analysis.context` added by hand
to `kicad/design.py`, inside a function, the test fails and names the file
and line; the import is removed again.

Decided (2026-12-24), default taken in loop: a second test runs the same check
on a small package in a temporary folder, so `make test` keeps proving that the
check finds an import inside a function, a relative import, an import of the
root and a folder without a row.
Decided (2026-12-24), default taken in loop: `service.py` and `router.py` are
"the root" in the table and in the message, because they sit in no folder of
their own.

**Checks:** `test_structure.py` passed (2 tests). With an import of
`analysis.context` inside a function at the end of `kicad/design.py`, the test
failed with `app/features/debug/kicad/design.py:449 imports analysis`; the
import was removed and the test passed again. `make lint` and `make test`
passed (568 backend, 566 before; 68 frontend), each sub-target run on its own.
`check.sh` gave 101 differences without `test_structure.py`, as in step 10, and
114 with it; the 13 new ones are the names and tests of the new file. The five
scripts loaded.
Copies: a search for `import ast`, `resolve_name` and `rglob(` in `backend/`
found no other import check. Names: a search for `ALLOWED`, `ROOT`,
`_imported_` and `_layer_problems` in `backend/` found no match outside the new
file.
Bugs found: The rest: a line of the new test was over 100 characters, found by
`ruff check` and split. Round 1 (claude, `/code-review medium` started from the
session, on the session's model, Opus 5.6): no findings.

## 12. `AGENTS.md` says how a feature grows, and a check holds the limits: done

- "Structure": the layout tree gets the debug folders, bottom first, and
  `backend/tests/` gets its pattern.
- "Rules": a feature that outgrows `schemas.py`, `service.py` and `router.py`
  splits into folders along its own names. `service.py` and `router.py` stay
  at the root, and a folder imports only the folders below it.
- "Rules": the line limit and the folder limit, held by
  `backend/tests/test_structure.py`, so `make test` runs both.
- Old file names (`calc.py`, `spice_circuits.py`, …) are updated in
  `DECISIONS.md`, `README.md`, `evals/README.md`, comments and docstrings.
  Older plans keep the names they were written with. The docstring of a model
  whose JSON schema goes to the AI model isn't changed, because it is part of
  the prompt.

**Check:** the limit test fails on a file one line over the limit and on a
folder one file over, both made in a temporary folder by the test; `rg` finds
no old file name outside `docs/plans/` and `docs/postmortems/`; the snapshot
differs only in docstrings; `make lint` and `make test` pass.

Decided (2026-12-24), default taken in loop: a file that still has its old
name but moved into a folder is written with its folder (`analysis/record.py`)
in `DECISIONS.md` and `evals/README.md`; in code comments only the names that no
longer exist are changed.
Decided (2026-12-24), default taken in loop: `docs/operations/onboarding.md`
("Adding a feature") points to the new rule in `AGENTS.md`, because the section
repeats the three-file rule.
Decided (2026-12-24), default taken in loop: the comment on the `evals/` mount
in `docker-compose.yml` named `tests/test_debug.py` as a user of the eval cases.
No test reads them, so the comment names `make eval-app` and `make eval-score`.

**Checks:** `test_structure.py` holds the limit test, which fails on a file of
801 lines and on a folder of 21 Python files and passes a file of 800 lines
and a folder of 20. The backend is within both limits: the largest file is
`backend/tests/debug/test_service.py` (761 lines), the fullest folder
`circuit/calculations/` (12 files). `rg` found the old file names before the
step and none after it, outside `docs/plans/` and `docs/postmortems/`.
`make lint` and `make test` passed (570 backend, 568 before; 68 frontend), each
sub-target run on its own. `check.sh` gave 129 differences, 114 before: the new
ones are docstrings, comments, three descriptions in the OpenAPI document that
come from docstrings, and the names and tests added to `test_structure.py`. The
JSON schemas sent to the model didn't change. The five scripts loaded.
Copies: a search for `rglob(`, `splitlines()` and `Counter` in `backend/` found
no other size check. Names: a search for `MAX_LINES`, `MAX_FILES`, `BACKEND` and
`_limit_problems` in `backend/` found only `DEBUG_MAX_FILES` (`config.py:83`) and
`_ZIP_MAX_FILES` (`spice/models.py:57`), limits on an upload and on a ZIP.
Bugs found: Docs: a line of `DECISIONS.md` was left far over the file's width by
a replaced name, and was wrapped again.
Round 1 (claude, `/code-review medium` started from the session, on the
session's model, Opus 5.6): no findings.
