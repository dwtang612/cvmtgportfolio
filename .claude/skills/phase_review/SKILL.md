---
name: phase_review
description: End-of-phase review for the MTG deckbuilder. Use when Dennis says a phase (or a piece of one) is done, asks to wrap up, review, or close out a phase, or before printing commit commands for phase work. Runs tests and lint, checks house rules, updates docs/architecture.md status, checks launch checklist items, and prints git commands.
---

# Phase review

Run these in order. Report each step's result; do not skip a step silently. If a step fails,
stop at the end of the checklist, report every failure, and fix nothing that is Dennis's to
build (see CLAUDE.md) unless he asks.

## 1. Scope

- `git status --short` and `git diff main...HEAD --stat` plus the working tree diff: list what
  this phase changed.
- Name the phase from the Status list in `docs/architecture.md` and restate its goal in one line.
- Flag any changed file that belongs to a different phase.

## 2. Tests and lint

```bash
cd backend && uv run pytest
cd backend && uv run ruff check . ../scripts
cd backend && uv run ruff format --check . ../scripts
```

- DB tests skip when Postgres is down; if any were skipped, say so and run
  `docker compose up -d` before calling the phase done.
- Report counts (passed, skipped, failed). Never report "passing" from a run with skips
  without saying what was skipped.
- New deterministic code (parser, validator, mapping, hashing) must have tests. List any new
  module without a matching `backend/tests/test_*.py`.

## 3. House rules

- No em dashes in any changed file:
  `git diff main --name-only | xargs grep -n $'—'` (plus untracked files). Test fixtures
  build Scryfall's dash from `DASH = chr(0x2014)`, never a literal.
- New files and directories use underscores, no hyphens or camelCase (tool-fixed names such as
  `docker-compose.yml`, `package.json` excepted).
- No data committed: no bulk JSON, DB dumps, or `.env`. Check `git status` for new `*.json`
  and confirm any is a deliberate `.gitignore` exception.
- No secrets or keys in code, tests, or docs. User provider keys never appear in logs, DB
  columns, or fixtures.
- SQL takes user input only as parameters, never f-strings.
- LLM output (Phase 3+) is parsed with Pydantic and validated; failures are dropped and reported.

## 4. Docs

- Tick the phase's box in the Status list of `docs/architecture.md` only if steps 2 and 3
  pass; add the verification note in the same style as Phase 1 (test count, date, live result).
- If the phase changed schema, conventions, endpoints, or the code map, the doc must already
  say so; list any gap and fix it.
- If phase numbers moved, grep for `Phase [0-9]` across docs, CLAUDE.md, README.md, and
  backend so every reference agrees.

## 5. Launch checklist

- For each item in "Launch checklist" that this phase touches, say whether it is now done
  (with the test or code that proves it), partly done, or untouched. Tick only items with
  proof. Phase 3 touches user key handling and request limits; Phase 4 touches account data;
  search work touches the embedding limits.

## 6. Git commands

Claude never commits or pushes. Print commands for Dennis, one per fenced `bash` block:

- If on `main`, a `git switch -c <phase_branch_name>` first (underscores in the name).
- `git add` naming the exact files (never `git add -A` or `.`).
- `git commit -m "<one-line summary of the phase work>"` with no em dashes.
- `git push -u origin <branch>`.

Then stop for Dennis's review, per the one-phase-at-a-time rule.
