# Plan 016: The coding agent's review, follow-ups

| Date | Updated | Status | Tracking | Related |
|---|---|---|---|---|
| 2026-12-25 | 2026-12-25 | proposed | — | `015-review-from-an-agent.md` (its `Proposed:` items are the steps here), `012-benchmark-scorecard.md` (`judged.md` and the baseline), `011-revision-diffs-and-waivers.md` (the review file `check` compares with) |

Plan 015 lets a coding agent write a pre-fab review, and left seven proposals
undone. The reviews that ran show why they matter. `check` downgraded true
claims because it misread their text, and two coding agents then changed the
claims to please `check`. Codex's log shows no read of about 45 pages of a
datasheet, and `facts` still said that every datasheet was read. The scores
rest on one run per case, and 42 of the 204 issues have no judgement.

| Step | What | |
|---|---|---|
| 1 | `check` no longer takes a voltage or a part's value for a net or a pin | proposed |
| 2 | `facts` names the pages no fact cites | proposed |
| 3 | `check` prints what is new, unchanged and accepted since the last review | proposed |
| 4 | A test holds `review.sh` and `files.ts` to the same files | proposed |
| 5 | Claude Code reviews each case three times | proposed |
| 6 | The coding agents' issues have judgements | proposed |
| 7 | `prepare` can write `data/datasheets/` on a Linux host | later |

## 1. `check` no longer takes a voltage or a part's value for a net or a pin: proposed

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

**Checks:** tests in `backend/tests/debug/analysis/` for the three claims above
fail before the change and pass after; tests that a claim about "net 6" or
"U2 pin 9" with no citation is still downgraded pass before and after. `make
replay run=20261225-074336-3eba7a` reports the three claims as changed. `make
replay` on the other runs in `data/runs/` changes no label for another reason;
the Log names each label that changed.

## 2. `facts` names the pages no fact cites: proposed

`facts` prints "every datasheet is read; run context" once each datasheet has
facts. `review.sh` can't see what the coding agent read, so the line claims more
than `review.sh` knows.

- The line becomes "every datasheet has facts; run context".
- `facts` prints the pages it sent that no kept fact cites, as ranges. Many
  pages hold no fact, so the list is not an error.
- The skill `review-board` says: read each listed page you haven't read yet, and
  run `facts` again if one holds a fact. The report names the pages that stayed
  unread.

**Checks:** a test in `backend/tests/scripts/test_review.py` for the page
ranges and the new line fails before the change and passes after.

## 3. `check` prints what is new, unchanged and accepted since the last review: proposed

The `review_diff` event already records how each issue compares with the
project's review file, and `check` doesn't print it.

- With a review file, `check` prints each issue's mark, the fixed issues and
  the accepted ones, in the words the web page uses. Without one, the output
  stays as it is.
- The skill's report says which issues are new, unchanged, fixed or accepted.

**Checks:** a test in `backend/tests/scripts/test_review.py`, with a review file
that has an unchanged, a fixed and an accepted issue, fails before the change
and passes after.

## 4. A test holds `review.sh` and `files.ts` to the same files: proposed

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

**Checks:** the test passes on the code as it is, and fails when either side's
rule is changed, tried on a copy.

## 5. Claude Code reviews each case three times: proposed

One run per case can't show how much the answers vary. The baseline has three.

- `make eval-agent n=3 from=evals/results/scorecard/claude-code_claude-opus-5-6/20261224T165705Z`
  adds two runs of each of the 19 cases.
- `eval.sh` refuses to add to a sweep of another Claude Code version. If Claude
  Code has been updated since 2.1.358, the step starts a new sweep with `n=3`.
- `evals/README.md` gets the numbers beside the baseline's.

Decided (2026-12-25): the loop runs both extra runs of each case. The runs use
the user's Claude plan. The first sweep, which also read the datasheets, was $30
at API prices, so two more runs are at most about $60.

**Checks:** 57 runs in the scorecard, each failed run named.

## 6. The coding agents' issues have judgements: proposed

The three sweeps have 42 unjudged issues (17 Claude Code, 17 Codex, 8
opencode), and step 5 adds more. In the Claude Code sweep, 6 issues also match a
`judged.md` entry about something else (`evals/README.md` names them).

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
