# Plan 016: The coding agent's review, follow-ups

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-25 | 2026-12-26 | done | — | `015-review-from-an-agent.md` (its `Proposed:` items are the steps here), `012-benchmark-scorecard.md` (`judged.md` and the baseline), `011-revision-diffs-and-waivers.md` (the review file `check` compares with) |

Plan 015 lets a coding agent write a pre-fab review, and left seven proposals
undone. The reviews that ran show why they matter. `check` downgraded true
claims because it misread their text, and two coding agents then changed the
claims to please `check`. Codex's log shows no read of about 45 pages of a
datasheet, and `facts` still said that every datasheet was read. The scores
rest on one run per case, and 42 of the 204 issues have no judgement.

| Step | What | |
|---|---|---|
| 1 | `check` no longer takes a voltage or a part's value for a net or a pin | done |
| 2 | `facts` names the pages no fact cites | done |
| 3 | `check` prints what is new, unchanged and accepted since the last review | done |
| 4 | A test holds `review.sh` and `files.ts` to the same files | done |
| 5 | Claude Code reviews each case three times | done |
| 6 | The coding agents' issues have judgements | done |
| 7 | `review.sh` can write `data/datasheets/` and `data/models/` on a Linux host | done |

## 1. `check` no longer takes a voltage or a part's value for a net or a pin: done

Run `20261225-074336-3eba7a` (Claude Code on `rp-micro-ldo-en`) had 3 of 13
claims downgraded, all three true and cited:

- "at least 1.6 V" was read as net `6` ("It mentions net 6 but doesn't cite
  it");
- "the RP2040 pin U1.47" and "the RP2040 pin U1.46" were read as a pin named
  `RP2040.U1`.

Both come from `mentioned_nets` and `PIN_MENTION` in
`backend/app/features/debug/analysis/evidence.py`. The web page's reviews go
through the same functions.

- A net whose name is only digits counts as mentioned only when the text calls
  it a net ("net 6"). Any other net is matched as before.
- "<value> pin <REF.PIN>" names the pin `<REF.PIN>` only. "U2 pin 9" still
  names `U2.9`.

Decided (2026-12-25), default taken in loop: a text calls a number a net in
these forms: "net 6", "net named 6", "the 6 net", "nets 5 and 6", "ネット6" and
"6番ネット", with or without quotes or Markdown marks around the number.

Decided (2026-12-25), default taken in loop: `/code-review medium` ran as a skill
of the building session, on Opus 5.6, because the settings deny the `Agent` tool.

**Checks:** the tests in `backend/tests/debug/analysis/test_evidence.py` for the
three claims failed on the old code, tried on a copy of the backend, and pass
after. The tests that "net 6" and "U2 pin 8" with no citation are downgraded
passed before and after. `make replay run=20261225-074336-3eba7a` reports the
three claims as changed: h1 claim 4 is `datasheet` again, and h2 claims 2 and 4
are `schematic` again. `make replay` changed no label on the 19 other runs it
can read. It can't read 6 runs, before or after: `20261112-021544-b5be8a` and
`20261112-023001-f5874a` have answers with a missing field, and
`20261115-040821-fd2989`, `20261117-101801-0cbf2a`, `20261117-101814-257537` and
`20261224-164412-8a1963` have no model line. All lint and test targets passed (637
backend, 68 frontend). Copies: `grep` for the pin pattern, `_names(` and
`short_net_names` found no copy; `PIN_MENTION` (`design.py:59`) is the only pin
pattern. Names: `grep` for the new names found no other use. Bugs found: The
rest: a quoted number ("net `6`") no longer counted as a net, fixed. Round 1
(`claude`, Opus, `/code-review medium` on this step's diff) had three findings,
all fixed: only the first number in "nets 5 and 6" counted; "the 6 net" and
"net named 6" didn't count; the net name `NET6` counted as net `6`. No review
saw those fixes.

## 2. `facts` names the pages no fact cites: done

`facts` prints "every datasheet is read; run context" once each datasheet has
facts. `review.sh` can't see what the coding agent read, so the line claims more
than `review.sh` knows.

- The line becomes "every datasheet has facts; run context".
- `facts` prints the pages it sent that no kept fact cites, as ranges. Many
  pages hold no fact, so the list is not an error.
- The skill `review-board` says: read each listed page you haven't read yet, and
  run `facts` again if one holds a fact. The report names the pages that stayed
  unread.

Decided (2026-12-25), default taken in loop: `facts` prints the line `pages no
kept fact cites: 2-3, 5, 8` on every run, with `none` when each page sent is
cited. The page a part's range is printed on (`range_page`) counts as cited.

Decided (2026-12-25), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** two tests in `backend/tests/scripts/test_review.py`, one for the page
ranges and one for the new line, failed before the change and pass after. On
three recorded runs, read without changing them, the list for the 64-page
datasheet of U2 is nearly the whole datasheet (`1-5, 7-59, 63` in run
`20261224-172041-b34cc6`), so the list is long when few pages hold a fact. No
coding agent has run the changed skill. All lint and test targets passed (638
backend, 68 frontend). Copies: `grep` for `groupby` and for functions named
after ranges, runs or cited pages found no copy. Names: `grep` for `uncited`,
`cited_pages` and `_page_ranges` found no other use as a function. Bugs found:
The rest: `mypy` refused the untyped tuple of facts in `cited_pages`, fixed with
a type. Round 1 (`claude`, Opus 5.6, `/code-review medium` on this step's diff)
had no findings. The round started before the `mypy` fix.

## 3. `check` prints what is new, unchanged and accepted since the last review: done

The `review_diff` event already records how each issue compares with the
project's review file, and `check` doesn't print it.

- With a review file, `check` prints each issue's mark, the fixed issues and
  the accepted ones, in the words the web page uses. Without one, the output
  stays as it is.
- The skill's report says which issues are new, unchanged, fixed or accepted.

Decided (2026-12-25), default taken in loop: a review file that can't be used
gets the web page's sentence for it, since `check` would otherwise look as if the
project had no review file. As on the web page, an accepted issue is out of the
other counts, and is back when its circuit changed.

Decided (2026-12-25), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

Proposed: `check` writes the next review file. Only the web page can save one
today, so a coding agent's review can't become the baseline of the next review.

Proposed: the web page shows no mark or acceptance for issues that share an id.
It looks both up by id, as `check` did before round 1's fix.

**Checks:** three tests in `backend/tests/scripts/test_review.py`: one with a
new, an unchanged, a fixed and an accepted issue, one with a review file that
can't be used, and one for round 1's fixes. All three failed on the old code,
tried on a copy of the backend, and pass after. No recorded run has a review
file, and no coding agent has run the changed skill. All lint and test targets
passed (641 backend, 68 frontend). Copies: `grep` for `likely the same`,
`circuit changed` and `isprintable` found the web page's words in
`frontend/src/features/debug/messages.ts:185-211`, which a comment at `NOTES`
names, and `one_line` (`spice/rc.py:74`), which `check` now uses in place of a
second copy. Names: `grep` for `_mark`, `_accepted`, `_compared` and `NOTES`
found no other use in the backend. Bugs found: Round 1 (`claude`, Opus 5.6,
`/code-review medium` on this step's diff) had three findings, all fixed: a line
break in the review file's text could forge a line of `check`'s output; the
acceptance date named no time zone; and an issue that shared its id with an
accepted one was printed as accepted. No review saw those fixes.

## 4. A test holds `review.sh` and `files.ts` to the same files: done

The rule for which files leave the project folder is written twice, in
`pick_files` (`scripts/agent/review.sh`) and in `sentFiles` and `runFiles`
(`frontend/src/features/debug/files.ts`). Only a comment in each holds them
together. The rule decides what leaves the user's machine, so the two must not
drift apart.

- One frontend test lays out a folder with backups, another project's board, a
  review file and a `.kicad_pcb`, and compares the files each side picks, with
  and without the board.
- The frontend container doesn't have `review.sh` today. The step mounts
  `scripts/agent/` read-only in `docker-compose.yml`, which recreates the
  running frontend container, and CI gets the same mount.

Decided (2026-12-25), default taken in loop: the frontend's dev image installs
`bash`, because `review.sh` needs it and the Alpine image has none. CI needs no
mount, since its checkout holds `scripts/agent/`. The frontend workflow also
runs when `review.sh` changes.

Decided (2026-12-25), default taken in loop: the test runs the real
`review.sh prepare` with a stand-in for `docker` that lists the files in the tar,
and compares both sides with a written list. It has two folders, one with a
`.kicad_pro` and one without.

Decided (2026-12-25), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** `frontend/src/features/debug/files.test.ts` passes on the code as it
is (2 tests), so the two rules agree today. On a copy in the container, each of
11 changes to one side's rule failed it: 6 in `review.sh` (such as keeping
`.history`, or always sending the board) and 5 in `files.ts` (such as sending any
board). All lint and test targets passed (641 backend, 70 frontend). The changed
workflow has not run. Copies: `grep` for `mkdtempSync`, `execFileSync` and
`child_process` found no match; `present.test.ts:109` and `:140` test the web
page's side alone. Names: `grep` for `sentFiles`, `runFiles` and `pick_files`
found the uses in `useDebug.ts:107` and `InputView.tsx:156`, unchanged. Bugs
found: Round 1 (`claude`, Opus 5.6, `/code-review medium` on this step's diff)
had one finding, fixed: with a frontend image built before this step, `make up`
keeps the image without `bash` and the test fails, so `AGENTS.md` now says to run
`make build` after a pull that changes a `Dockerfile`. No review saw that fix.

## 5. Claude Code reviews each case three times: done

One run per case can't show how much the answers vary. The baseline has three.

- `make eval-agent n=3 from=evals/results/scorecard/claude-code_claude-opus-5-6/20261224T165705Z`
  adds two runs of each of the 19 cases.
- `eval.sh` refuses to add to a sweep of another Claude Code version. If Claude
  Code has been updated since 2.1.358, the step starts a new sweep with `n=3`.
- `evals/README.md` gets the numbers beside the baseline's.

Decided (2026-12-25): the loop runs both extra runs of each case. The runs use
the user's Claude plan. The first sweep, which also read the datasheets, was $30
at API prices, so two more runs are at most about $60.

Decided (2026-12-25), default taken in loop: a run the usage limit stopped is
run again with `from=`, since the coding agent never got to answer. The numbers
stand beside the sweep of 2026-11-18, the gateway model's last one of the same 19
cases. The baseline of 2026-11-14 has 18.

Decided (2026-12-25), default taken in loop: no review round ran, since the
step changes only docs.

**Checks:** the scorecard held 19 runs before the step and holds 57 now, 0
failed. Claude Code was still 2.1.358, so the runs went into the same sweep. Run
1 of each case kept its scores. The usage limit stopped 3 runs on the first try
(`usbc-buck-cin-far` run 3, `usbc-buck-no-fault` runs 2 and 3), and all 3
answered on the second. The bug ranked #1 in 31 of 45 runs and was missed in 6;
its rank changed between runs in 4 of 15 cases. The two added runs of each case
cost about $35 at API prices. All lint and test targets passed (641 backend, 70
frontend). Bugs found: none.

## 6. The coding agents' issues have judgements: done

The three sweeps have 87 unjudged issues (62 Claude Code, 17 Codex, 8
opencode). In run 1 of the Claude Code sweep, 6 issues also match a `judged.md`
entry about something else (`evals/README.md` names them); runs 2 and 3 haven't
been read for such matches.

- Each unjudged issue gets an entry in its case's `judged.md`, checked against
  the netlist and the datasheet, and marked `(draft)`. The scorecard counts
  drafts apart, so no confirmed number rests on them until the user confirms
  them.
- The `Match:` of the entries that caught the wrong issue is narrowed.
- `orbit-uart-swapped`'s `Auto-check:` takes "straight through", the words
  Codex ranked the bug first in.
- Every saved sweep whose cases changed is scored again (`make eval-score
  from=`), the baseline too, and `evals/README.md` says which numbers moved.

`Manual:` the user reads the draft entries and confirms or corrects them.

Decided (2026-12-26), default taken in loop: an issue that says the same as a
confirmed entry widens that entry's `Match:`, and the entry stays confirmed. Only
a new judgement is a `(draft)` entry. An entry that caught an issue about
something else is narrowed, or the new entry stands before it, since the first
match wins.

Decided (2026-12-26), default taken in loop: `rust-board-usb-no-esd`'s
`Auto-check:` takes "static discharge", the words Claude Code ranked the bug #5
in, and "static protection", its words on other boards. The reason is the same as
for "straight through".

Decided (2026-12-26), default taken in loop: entries are written for the three
sweeps only. The unjudged issues of the `meta/muse-spark-1.3-contributor` and
`openai/gpt-6-luna` sweeps stay, unless a new entry matches them.

Decided (2026-12-26), default taken in loop: a verdict that rests on a number
nobody could check says so in its `Why:`. The numbers are the FT230X's 3V3OUT
rule, the MIC2288's feedback voltage and the USB PD and Type-C levels.

Decided (2026-12-26), default taken in loop: `/code-review medium` ran as a
forked skill of the building session, on Opus 5.6, because the settings deny
the `Agent` tool.

**Checks:** `make eval-score from=` ran on all 15 saved sweeps with no failure.
`unjudged.md` is empty in the three sweeps, where it held 62, 17 and 8 issues.
The 19 cases have 36 different new `(draft)` entries, and a board's cases share
theirs. The two about Q1's gate have other verdicts in `rust-board-part-ratings`,
where R15 is planted at 100R. No number of the baseline moved. Two bugs that counted as missed are
found: Codex's `orbit-uart-swapped` #1 and Claude Code's `rust-board-usb-no-esd`
run 3 #5. All lint and test targets passed (641 backend, 70 frontend).

An issue that had a judgement has another one now in 40 cases. "2026-11-17" and
"2026-11-18" are the `meta/muse-spark-1.3-contributor` sweeps in
`evals/README.md`:

| Entry before | Entry now | Issues |
|---|---|---|
| TPS3839 holds EN low for minutes (wrong) | Motor current on +3V3 can reset the ESP32 (real) | `furby-boot-cap`: Claude Code run 1 #2 |
| Shared I2C has no pull-ups (wrong) | Translator OE and DIR lines float until the host drives them (real) | `lpddr5-fb-no-divider`: Claude Code run 3 #4 |
| VCC input range never defined (wrong) | D4 conducts on the supply or the RS-485 bus (wrong) | `moist-sensor-no-fault`: Claude Code run 1 #2 |
| VCC input range never defined (wrong) | Q1 has no part number, and its gate sees the full supply (wrong) | `moist-sensor-no-fault`: Claude Code run 2 #3, opencode #3 |
| VCC input range never defined (wrong) | D4 shorts a reversed supply ahead of Q1 (wrong) | `moist-sensor-no-fault`: opencode #2 |
| VCC input range never defined (wrong) | none (unjudged) | `moist-sensor-no-fault`: `openai/gpt-6-luna` run 2 #1 |
| RS485 DE shares ISP SCK (wrong) | I2C lines have no pull-ups (wrong) | `moist-sensor-no-fault`: `openai/gpt-6-luna` run 1 #2, run 2 #2 |
| RESET has no pull-up (wrong) | SWCLK has no pull-up (real) | `samd21-breakout-no-fault`: Claude Code run 1 #3, run 2 #3 |
| Two Schottkys in series from VBUS (real) | Charger supplied one diode drop below USB (real) | Claude Code: `rust-board-fb-swapped` run 1 #4, run 2 #4, run 3 #4; `rust-board-i2c-vbus` run 1 #5, run 3 #5; `rust-board-part-ratings` run 1 #5, run 3 #5; `rust-board-usb-no-esd` run 1 #3, run 3 #2 |
| Two Schottkys in series from VBUS (real) | Q1 turns on slowly when USB is unplugged (real) | `rust-board-usb-no-esd`: Claude Code run 2 #2 |
| Two Schottkys in series from VBUS (real) | D4's leakage lifts Q1's gate on battery (real) | `rust-board-usb-no-esd`: Claude Code run 3 #4 |
| 32k crystal fitted with load caps and R12 DNP (real) | R12 shorts the 32k crystal (wrong) | `rust-board-usb-no-esd`: opencode #1 |
| USB D+/D- with no ESD array (real) | USB connector shield left floating (real) | `orbit-boot0-high`: opencode #4 |
| USB-C shield left floating (real) | Copper around J1 closer than the board's rules (real) | `usbc-buck-cin-far`: Claude Code run 1 #2, run 3 #3, 2026-11-18 run 1 #4, run 2 #4; `usbc-buck-no-fault`: Claude Code run 1 #2, run 2 #2, run 3 #1, 2026-11-17 run 1 #2, run 2 #2, 2026-11-18 run 2 #4 |
| CC1/CC2 into the LM358 with no ESD protection (real) | Copper around J1 closer than the board's rules (real) | `usbc-buck-cin-far`: Claude Code run 2 #3, 2026-11-17 run 1 #5 |
| CC REF stuck at 5 V, buck never enables (wrong) | CC thresholds move with the USB voltage (real) | `usbc-buck-cin-far`: Claude Code run 1 #5 |
| CC REF stuck at 5 V, buck never enables (wrong) | USB PD messages on CC switch the output off (real) | `usbc-buck-cin-far`: Claude Code run 3 #1 |
| J5 "5V conn." carries BUCK-EN, not +5V (wrong) | USB PD messages on CC switch the output off (real) | `usbc-buck-no-fault`: Claude Code run 1 #1, run 2 #1 |

The `Manual:` read of the draft entries was not done. Bugs found: The rest: two
new entries caught another issue in the `meta/muse-spark-1.3-contributor`
sweeps, fixed by narrowing them. Round 1 (`claude`, Opus 5.6, `/code-review
medium` on this step's diff) had four findings, all fixed: issues about SWCLK and
RESET together were counted wrong; two entries about Q1's gate were real in
`rust-board-part-ratings`, where they are false; the `Auto-check:` of
`rust-board-usb-no-esd` didn't take "static protection"; and the entry about the
copper around J1 missed two issues of the 2026-11-18 sweep. No review saw those
fixes.

## 7. `review.sh` can write `data/datasheets/` and `data/models/` on a Linux host: done

On a Linux host the backend server runs as root and `prepare` as the user, so
`prepare` can't write a folder the server created. `prepare` says so and exits
2. `review.sh simulate` (plan 015 step 6) will save SPICE models in
`data/models/`, which the server creates the same way.

- Reproduce the failure first, in a throwaway `ubuntu:24.04` container. Docker
  runs inside the container, and the repo is copied in, not mounted from macOS,
  because a folder shared from macOS hides the owner of a file.
- In the container a user who isn't root starts the app, the server creates both
  folders, and the user runs `review.sh prepare`.
- Then fix the ownership for both folders, and for folders an earlier version of
  the app already created as root.
- The build picks the fix and writes the reason here. The fix must keep the app
  working on macOS, and must not make the folders writable by every user.

Decided (2026-12-26):

- The step no longer waits for someone who runs the app on Linux. An
  `ubuntu:24.04` container stands in for the Linux host.
- The container runs with `--privileged`, which Docker inside a container needs.
  It is a throwaway: the step removes only the container and the volumes it
  created itself.
- This step comes before plan 015 step 6, which writes to `data/models/`.

Decided (2026-12-26), picked in the build:

- The server gives each folder and file it saves in `data/` the owner of the
  folder above it (`make_folder` and `match_parent_owner` in `backend/app/core/owner.py`). Handing
  over the folders alone isn't enough: the server saves a datasheet with mode
  0600 and a model's folder with mode 0700, so the user could neither read a
  model nor replace it.
- `backend/docker-entrypoint.sh` hands over the folders that an earlier version
  of the app left to root, each time the backend container starts. The script
  follows `DATASHEET_DIR`, `SPICE_MODEL_DIR` and `DEBUG_RUN_DIR`, and leaves a
  folder outside `data/` alone.
- `data/runs/` gets the same fix. The server creates `data/runs/` the same way,
  and `prepare` exits 2 when it can't write the run's record.
- The server still runs as root. Running the server as the user would also need
  a new owner for `.venv`, the `uv` cache and `logs/`, which is a larger change.
- No folder's mode changes, so no other user gets write access.

**Checks:** `backend/tests/test_owner.py` (5 tests): 2 tests of the owner
failed before the fix, 2 more came with Round 1's fix, and all 5 pass. CI
doesn't run as root, so it skips those 4 tests; `make test` runs them. In an `ubuntu:24.04` container with
Docker inside, on `rp-micro-ldo-en`, a web review made the server create the
folders, owned by root. Before the fix `prepare` exited 2 (`Permission denied`
in `data/datasheets/`), and the user couldn't save a model. After the fix and a
restart, the old folders belonged to the user, `prepare` exited 0, and the user
read, added and replaced models in `data/models/`. The same held with the three
folders deleted and created again by the fixed server. `SpiceModelStore.put` was
called by a script for these checks, because no model was found for the board. On
macOS, the entrypoint ran on a scratch folder and changed no owner. All lint and
test targets passed (646 backend, 70 frontend). Not covered: Redis didn't start
in the nested Docker (its memory limit failed), and the app ran without Redis;
the frontend wasn't started there; the Docker on this machine is arm64, so an
x86-64 Linux host stays untried. Copies: `grep` for `chown`, `geteuid` and
`--reference` found only `owner.py` and `docker-entrypoint.sh`, which name
each other. Names: `grep` for `owner` and `owned` found no other name for the
idea in `backend/app`. Bugs found: Round 1 (`claude`, `/code-review medium` on
this step's diff, as a forked skill on Opus 5.6) had one finding, fixed: a folder
moved by a setting stayed root's, and so did a folder created on the way to it.
No review saw that fix; the checks in the `ubuntu:24.04` container ran again
after it.
