# Plan 016: The coding agent's review, follow-ups

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-25 | 2026-12-25 | in progress | — | `015-review-from-an-agent.md` (its `Proposed:` items are the steps here), `012-benchmark-scorecard.md` (`judged.md` and the baseline), `011-revision-diffs-and-waivers.md` (the review file `check` compares with) |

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
| 6 | The coding agents' issues have judgements | proposed |
| 7 | `prepare` can write `data/datasheets/` on a Linux host | later |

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

## 6. The coding agents' issues have judgements: proposed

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

**Checks:** `unjudged.md` is empty in the three sweeps after scoring again. No
issue that a narrowed entry still should match is lost: the Log lists each
issue whose judgement changed.

## 7. `prepare` can write `data/datasheets/` on a Linux host: later

On a Linux host the backend server runs as root and `prepare` as the user, so
`prepare` can't write a folder the server created. `prepare` says so and exits
2. Reopen when someone runs the app on Linux.
