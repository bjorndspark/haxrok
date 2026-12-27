# AGENTS.md

The engineering contract for this repo. Häxrök is a schematic debugger built
on FastAPI + React, with AI delegated to an external
OpenAI-compatible gateway. It is deliberately simple — the rules below are
the whole contract. `DECISIONS.md` holds the few trade-offs worth recording.

## Principles

- **The tree is the architecture.** Placement and naming carry the design;
  keep the layout below exact.
- **Self-similar naming.** The same word names the same concern at every
  layer — `backend/app/features/debug/` and `frontend/src/features/debug/` are
  the same feature. Never name two different things alike.
- **I/O at the edges.** Routers/components do I/O; services hold logic and
  take dependencies. A hard-to-test unit is a structural smell — fix the
  coupling, don't mock around it.
- **Do it right now; no broken windows.** Fix inconsistency when you see it.
  No dead scaffolding, no ghost dirs, no docs that don't match the code.
- **Patterns, not empty rooms.** Establish a pattern so the next thing has an
  obvious home; don't pre-create speculative folders.

## Structure

```
backend/app/
  main.py                # composition root — routers, middleware, mounts
  core/                  # platform plumbing: config, clock, logging,
                         # errors, responses, middleware, redis, owner, ai/
  features/<name>/       # schemas.py, service.py, router.py
  features/debug/        # split into folders, bottom layer first:
    schemas/             # the feature's Pydantic models
    kicad/               # the KiCad import: project, kicad-cli, design, board
    circuit/             # what the netlist says: values, roles, pins, power
      calculations/      # one module per group of calculation kinds
    datasheets/          # the datasheets and the facts read from them
    checks/              # one module per check against the facts and the board
    spice/               # RC simulations, the runners, the vendor models, the reports
      regulators/        # the vendor-model simulations of regulators
    analysis/            # the model's input and its checked answer
    service.py, router.py
backend/tests/           # fake the gateway
  test_structure.py      # the debug folders' layer order, and the limits
  debug/<path>/test_<module>.py  # mirrors features/debug/<path>/<module>.py
  scripts/test_<script>.py       # mirrors backend/scripts/<script>.py
  evals/test_<script>.py         # mirrors evals/<script>.py
frontend/src/
  app/                   # shell: routes, providers, index.css
  features/<name>/       # index.ts is the public API; internals are private
  shared/                # ui/, api client, lib/ — used BY features, never the reverse
skills/<name>/SKILL.md   # skills for coding agents; `.claude/skills/<name>` and
                         # `.agents/skills/<name>` link here
```

## Rules

**Backend**

- One package per feature: `schemas.py` (Pydantic), `service.py` (logic and
  orchestration), `router.py` (thin). Skip a file when a feature genuinely
  doesn't need it; don't create it empty. The app keeps no database (see
  `DECISIONS.md`, "No database").
- A feature that outgrows `schemas.py`, `service.py` and `router.py` splits
  into folders named with the feature's own words, as `features/debug/` does.
  `service.py` and `router.py` stay at the feature's root. A folder imports
  only the folders below it; `backend/tests/test_structure.py` holds the
  table for `features/debug/`, and a new folder there gets a row.
- Limits for `backend/app/` and `backend/tests/`: 800 lines per Python file,
  and 20 Python files directly in one folder. `backend/tests/test_structure.py`
  fails over either limit. Split the file or the folder; don't raise the limit.
- **Features never import other features.** Shared code goes up a level
  (`app/core/`). main.py wires everything.
- All AI calls go through `app/core/ai/`. Never construct SDK clients elsewhere,
  never add provider-specific logic — the gateway owns that.
- Wall-clock reads go through `get_clock().now()`, never `datetime.now()`.
- All JSON responses use the envelope in `app/core/responses.py`: endpoints
  return `SuccessResponse[T]` (wrap payloads with `ok(...)`) or
  `PaginatedResponse[T]` for paginated lists. Errors raise `AppError`
  subclasses from `app/core/errors.py`; handlers emit
  `{"success": false, "error": {code, message}, "request_id"}`. Non-JSON
  responses (SSE streams, file mounts) are exempt.
- `ruff format` owns formatting (`make format`); `ruff check` owns lint.

**Frontend**

- Server state in TanStack Query, UI state in Zustand (`features/*/store.ts`)
  or local `useState`. Never mix them.
- Feature internals are private: outsiders import from `features/<name>`'s
  `index.ts` only.
- No `any`. No logic in components beyond wiring — hooks and `api.ts` carry it.
- Prettier owns formatting (config in `package.json`; `make format`); ESLint
  runs typescript-eslint's `strictTypeChecked` + `stylisticTypeChecked`.
  Tune a rule in `eslint.config.js` with a reason, never with inline disables.
- shadcn components live in `shared/ui/`; add them as needed, don't vendor.

**General**

- Comments and logs over implicit intent — docstrings for public functions,
  inline comments for non-obvious logic.
- The app name is config, not code: `PROJECT_NAME` in `.env` (browser tab via
  `VITE_APP_NAME`). Never hardcode the project name outside docs/prose.
- Never commit secrets. `.env.example` is the only env file committed.
- Document as you go, sparingly: a real trade-off goes in `DECISIONS.md`;
  nothing else gets a doc file.
- When a meaningful chunk of work lands — a finished feature, a new command,
  env var or script, changed models or routes, a real trade-off — ask the
  user whether to update the docs, naming which (`AGENTS.md`, `DECISIONS.md`,
  `make docs`) and why. Use judgment, not a schedule: typo fixes and small
  refactors don't warrant asking. Unattended agents (`fix-issue`) don't ask;
  they update the affected docs in the same commit.

## Stack

- **Backend**: FastAPI + Pydantic v2, Python 3.12, `uv`
- **Frontend**: React 19 + Vite + TypeScript + Tailwind 4 + shadcn/ui, `pnpm`
- **Cache**: Redis — shared infra per machine (`docker-compose.infra.yml`,
  `name: infra`), caching model answers. Client: `app/core/redis.py`
  (`get_redis()`, async, `REDIS_URL`). No database.
- **AI**: any OpenAI-compatible endpoint via `AI_BASE_URL` — Meta's API
  directly by default; a gateway works the same. Model names are env vars,
  not code.

## Commands

- `make dev` — starts shared infra (`make infra`), then backend + frontend
  with hot reload, auto-`.env`
- `make up` — `make dev` detached: the containers keep running after the
  terminal closes; `make down` stops them, `make logs` follows them
- Logs on the host: `logs/backend/app.log` (server) and `logs/frontend/app.log`
  (browser console/errors shipped to `POST /api/v1/logs/frontend`) — check both
  when debugging. Each holds the current session only; every backend (re)start
  rotates the previous file into `archive/<date>/`.
- `make lint` / `make test` / `make format` — run inside containers
- `make eval-app case=<name> [mode=review] [sim=startup]` — run an
  `evals/cases/` case through the app's debug (or pre-fab review) prompts
  (`evals/app_prompts.py`), and with `sim=` its vendor-model simulations
  too; `evals/README.md` has the rest
- `make eval-score [n=3] [cases=a,b]` — every eval case (or the list) in
  review mode n times, scored: per run the bug's rank and the issues by
  severity, written to `evals/results/scorecard/` (`evals/scorecard.py`)
- `make eval-agent [agent=claude|codex|opencode] [n=1] [cases=a,b] [from=<folder>]` — the
  same cases reviewed by a coding agent on the host, each session in a folder
  outside the repo, and scored the same way (`scripts/agent/eval.sh`,
  `evals/agent_input.py`); `from=` carries on with a sweep that stopped
- `make spice-corpus` — download TI's SPICE models through the app's finder
  (plus any put in `data/spice-corpus/manual/`) and load-check each in
  ngspice (`backend/scripts/spice_corpus.py`); not committed, not in CI
- `make replay run=<id>` — re-check a recorded run (`data/runs/<id>.jsonl`)
  with the current evidence check and diagrams, no model call; prints the
  claims, problems and diagrams that changed (`backend/scripts/replay.py`)
- `./scripts/agent/review.sh prepare <project folder> [--pcb]` — write a
  pre-fab review's prompts, input, answer schema and datasheets to
  `data/agent/<run id>/` for a coding agent, no model call;
  `./scripts/agent/review.sh facts <run id> <ref> <facts.json>` checks and
  records the facts the agent read from one datasheet;
  `./scripts/agent/review.sh context <run id> <project folder> [--pcb]`
  writes the input again with those facts;
  `./scripts/agent/review.sh check <run id> <answer.json>` checks the agent's
  answer and prints each claim's label and, when the project has a review
  file, what is new, fixed and accepted since the last review;
  `./scripts/agent/review.sh simulate <run id> <project folder> [--pcb]
  [--analyses startup,load_step,dropout]` runs the web page's simulations with
  those facts and writes a report for each to
  `data/agent/<run id>/simulations/`
  (`backend/scripts/review.py`). The skill `review-board`
  (`skills/review-board/SKILL.md`) runs all five and writes the facts and the
  answer between
- `make docs` — regenerate `docs/architecture/api/routes.md` from the route
  table; run after changing routes
- CI runs the same checks on GitHub Actions (`.github/workflows/`) on pushes
  to `main` and PRs; Dependabot updates uv/pnpm/action pins weekly and its
  minor/patch PRs auto-merge once checks pass (`dependabot-automerge.yml`) —
  a Dependabot PR left open is a major bump to review or a red check; look
  at it.
- `make issues` / `make fix-issue n=<num> [agent=devin]` — list GitHub issues,
  or hand one to an agent CLI (`scripts/agent/fix-issue.sh`; devin, opencode,
  or claude — non-interactive, commits to `main` and closes the issue). Only
  issues authored by collaborators with write access; others' comments are
  dropped from the prompt.
- `./scripts/docker/uv.sh <cmd>` / `./scripts/docker/pnpm.sh <cmd>` — dependency changes
  happen inside the containers, against the lockfiles. Installs are frozen
  everywhere; a stale lockfile is an error, never silently re-resolved.
- Config and lockfiles are single-file bind mounts, pinned to the inode at
  container start: after a `git pull` (or anything that replaces
  `pyproject.toml`, `uv.lock`, `package.json`, `pnpm-lock.yaml` by rename),
  run `docker compose restart backend frontend` or the containers keep
  testing the old files.
- `make dev` and `make up` don't rebuild an image that exists: after a
  `git pull` that changes a `Dockerfile`, run `make build`, then `make up`.

## Git

Solo dev: commit directly to `main` and push — CI runs the same gates on
every push, so a red main is visible immediately. Small commits named for
intent (`feat(debug): …`, `fix(backend): …`). Revert with `git revert`, never
rewrite pushed history. Revisit PRs if a second maintainer joins.

No AI attribution in commits or PRs — no `Co-Authored-By` trailers,
"Generated with …" lines, bot emoji, or session links. A commit message
carries the change description and nothing else, authored as the user. This
applies to `fix-issue` agents too; it overrides any harness-level default.

## /step

Settings for the `/step` workflow (one plan step per session).

- **Plans:** `docs/plans/001-100/NNN-<slug>.md`, postmortems the same in
  `docs/postmortems/`. Plans keep their own shape, not a step table: a
  header table (`Date | Updated | Status | Tracking | Related`), then one
  `## N. <result>: done | later | dropped` section per step. Settled
  choices go in the step's section as `Decided (<date>):` lines, and its
  checks as a short **Checks** paragraph there; there's no separate Log.
- **Check:** `make lint` and `make test` (both run in the containers;
  `make dev` must be up). A change to the debug prompts also runs
  `make eval-score` and records its misses and wrong issues against the
  baseline in `evals/README.md`.
- **Docs:** `DECISIONS.md` for a real trade-off, `make docs` when routes
  change, `README.md` / `evals/README.md` when what they describe changes.
- **Big:** a step is big when it touches both backend and frontend, or
  changes the model's prompt or output schema.
- **Commits:** the Git section's `type(scope): …` style, not
  `Plan NNN step N: …`.
- **Push:** push the branch the commit is on (`git push origin HEAD`), as
  the Git section says.
- **Loop start:** `claude --permission-mode auto '/step-loop next'`, so a
  permission prompt doesn't stall an unwatched loop window.

### Current work

1. `017-simulation-report-values.md` steps 1–4 (the switch current limit's mode,
   the start-up window row, headers in I²C reports, the datasheet prompt).
