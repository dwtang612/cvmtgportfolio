# MTG AI Deckbuilder

An AI deckbuilding assistant for Magic: The Gathering that **never invents cards**. Every card
Claude suggests comes from a database built from Scryfall's bulk data, and every suggested change
passes a deterministic rules validator before you see it.

> Status: **Phases 1 to 3 complete**: data pipeline, search, decklist parsing, validation,
> and the AI audit and upgrade agent on your own Anthropic key (verified against the live
> API). Accounts with inventory and the web UI are next. See [Roadmap](#roadmap).

## Why

General-purpose chatbots are bad deckbuilders: they hallucinate cards, ignore format legality,
break Commander color identity, and have no idea what a card costs today. This project grounds the
models in real data and puts hard rules between the model and the user:

- **Retrieval, not recall.** The model finds cards through a `search_cards` tool: Postgres
  full-text search tuned for Magic wording, with format, color identity, mana value, and budget
  as hard filters.
- **Deterministic validation.** Legality, singleton rules, color identity, and card existence are
  checked in plain Python, not by asking the model to be careful.
- **Bring your own key.** Audits and suggestions run on Claude with the user's own Anthropic API
  key, used once per request and never stored. Everything else (search, validation, browsing)
  needs no key, and the project pays for no AI at all.

## Architecture

```mermaid
flowchart LR
    SF[(Scryfall bulk data)] -->|daily delta sync| ING[ingest_scryfall.py]
    ING --> DB[(Postgres 17, full-text search)]
    UI[Web UI] --> API[FastAPI]
    API -->|/deck/analyze| AUD[Deck audit: Claude, user's key]
    API -->|/deck/suggest| AG[Upgrade agent: Claude, user's key]
    AG -->|search_cards tool| DB
    AG --> VAL[Deterministic validator]
    VAL --> API
```

## What works today

- **Delta ingestion** of ~35,000 Oracle cards in about 12 seconds, with no API keys. A content
  hash over the rules text flags errata, and unchanged rows are never rewritten.
- **Real budget prices.** Scryfall's per-card price comes from one "most recognizable" printing
  (Dark Ritual: $11.47). The pipeline scans every printing and stores the cheapest real paper copy
  ($0.44), so "under $5 per card" means what it says.
- **Safe syncing.** Streaming parse of gzipped JSONL, per-batch commits, a run log, and pruning of
  removed cards that refuses to run if a download looks truncated.
- **Dev card browser** at `localhost:8010` with filters for format, color identity, type, mana
  value, and price, plus sorting.
- **Card search** (`search_cards`): search-box syntax (`"destroy all creatures"`, `OR`, `-word`),
  a custom text config that keeps words like *all*, *target*, *each* and *you* (Postgres's
  default drops them, which turns "destroy all creatures" into "destroy target creature"),
  and hard filters.
- **Decklist parser and validator**: Moxfield, Archidekt and MTGA exports; legality, singleton,
  color identity, commander pairing, meld results, and name collisions in Scryfall's real data.
- **AI on your own key** (`POST /deck/analyze`, `POST /deck/suggest`): a Sonnet deck audit and an
  Opus upgrade agent that searches the card database. Format, color identity, budget and
  "not already in the deck" are enforced by the server, and every suggested card is
  re-checked by the validator; bad suggestions are dropped and reported, never shown as
  valid. Keys are sent per request, used once, and never stored or logged (tested).
- **Free deck checking** (`POST /deck/validate`) and per-IP rate limits on every public route.
- **267 tests** (pytest, 99% coverage), plus 21 opt-in checks against the real card database (`--live`).
  Claude is faked at the HTTP layer in tests, so the suite needs no key and costs nothing.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Schema, Scryfall delta ingestion, cheapest-printing prices | Done |
| 2 | `search_cards` (full-text search + SQL filters), decklist parser, deck validator | Done |
| 3 | `POST /deck/analyze` and `POST /deck/suggest` (tool calling) on the user's own Anthropic key | Done |
| 4 | Accounts and inventory tracking (free, no AI key): hosted sign-in, per-printing counts, CSV/Excel import | Planned |
| 5 | Web UI: decklist import, deck view, mana curve, accept/reject diff panel, collection dashboard | Planned |
| 6 | GitHub Actions daily sync | Planned |
| 7 | Hosted MCP server: connect our card search and validator to your own Claude app with one URL (no download, no API key) | Planned |

## Tech stack

| Layer | Choice |
|---|---|
| API | Python 3.13, FastAPI, psycopg 3 |
| Database | PostgreSQL 17 (full-text search with a Magic-aware text config) |
| Audits, deckbuilding agent | Anthropic Claude on the user's own key (tool calling, structured JSON output) |
| Frontend | Next.js + TypeScript + Tailwind (Phase 5) |
| Tooling | uv, ruff, pytest, Docker Compose, GitHub Actions |

## Run it locally

Requires Docker and [uv](https://docs.astral.sh/uv/).

```bash
cp .env.example .env                 # no API keys needed
docker compose up -d                 # Postgres 17 on localhost:5433
uv sync --project backend

# Load cards: about a minute the first time (cards, cheapest prices, every printing)
uv run --project backend python scripts/ingest_scryfall.py

# Start the API (starts the database too if it is down), then browse http://localhost:8010
scripts/dev_server.sh

# Tests
cd backend && uv run pytest
```

**Keeping local cards current.** The hosted database is refreshed by a daily GitHub Actions
job, but your local copy is not: it stays as of your last sync. To update it (after a new set
releases, say), run the same command again:

```bash
uv run --project backend python scripts/ingest_scryfall.py
```

If Scryfall has published nothing new it notices in seconds and changes nothing. The daily job
only writes card data to the hosted database; it never changes the code, so there is nothing to
`git pull` because of it.

## Project layout

```
db/schema.sql                  Postgres schema (cards, sync_runs, full-text search config)
scripts/ingest_scryfall.py     Daily sync: download, upsert, price pass, prune
backend/app/ingest/            Scryfall field mapping (pure) and SQL
backend/app/core/              Decklist parser and deck validator (pure, no DB)
backend/app/services/          search_cards and deck validation (DB-backed)
backend/app/api/               FastAPI routes
backend/tests/                 pytest suite
docs/architecture.md           Architecture, schema, and conventions
CLAUDE.md                      Instructions for Claude Code sessions
```

## License and data

Code is MIT licensed; see [LICENSE](LICENSE).

Card data and images are provided by [Scryfall](https://scryfall.com/) under their
[API guidelines](https://scryfall.com/docs/api). This project is unofficial Fan Content permitted
under the [Wizards of the Coast Fan Content Policy](https://company.wizards.com/en/legal/fancontentpolicy).
Not approved or endorsed by Wizards. Portions of the materials used are property of Wizards of the
Coast. ©Wizards of the Coast LLC.
