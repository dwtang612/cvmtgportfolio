# MTG AI Deckbuilder: project guide for Claude sessions

Read this first. It is the source of truth for architecture, schema, and conventions.
If code and this file disagree, fix one of them in the same change.

## What this is

A Magic: The Gathering deckbuilding assistant grounded in Scryfall bulk data.
The LLMs never invent cards: every card they mention must come back from our
database, and every suggested change passes a deterministic validator.

## Status

- [x] Step 1: repo setup, `.gitignore`, `CLAUDE.md`, `docker-compose.yml`, `db/schema.sql`
- [x] Phase 1: `scripts/ingest_scryfall.py` (delta ingestion + embeddings), 24 tests passing; live run verified 2026-12-14 (35,056 cards, ~6s without embeddings, 71 MB table)
- [ ] Phase 2: `search_cards` service + `core/validator.py`
- [ ] Phase 3: `POST /deck/analyze` (Gemini), `POST /deck/suggest` (Claude)
- [ ] Phase 4: `frontend/` web UI
  (kickoff: Dennis brings 3 to 5 UI references + a one-line direction; build to that brief, not a
  generic template. Delete the dev card browser at `backend/app/static/` when this lands.)
- [ ] Phase 5: `.github/workflows/sync_scryfall.yml` daily sync

Work one phase at a time and stop for review between phases.

### Launch decisions (2026-12-15)

- **v1 has no accounts.** The frontend is a Next.js static export (`output: "export"`) served
  from GitHub Pages; it calls the FastAPI backend on a separate host, with a hosted
  Postgres + pgvector. No server components that fetch at request time, no Next API routes.
- **API keys never reach the frontend.** Gemini/Claude are called only by the backend; the
  page talks only to our API. Backend CORS allows the Pages origin.
- **Saved decks live in browser `localStorage`** as versioned JSON (`{"version": 1, ...}`)
  keyed by Scryfall IDs, never by card name, so a later account system can import them.
- **Later (unscheduled): accounts + inventory.** Login via a hosted auth service (Supabase
  Auth, Clerk, or Auth0; send tokens in a header, not cross-site cookies), and inventory
  import from Excel/CSV. Inventory is per printing (set, collector number, finish,
  condition), so it needs a `printings` table; `cards` today is one row per Oracle card.
  Import reuses the decklist parser's name resolution.

## Hybrid AI architecture

| Job | Provider | Model (default, overridable via env) | Why |
|---|---|---|---|
| Card + query embeddings | Google Gemini (`google-genai` SDK) | `gemini-embedding-001`, `output_dimensionality=768` | Cheap, batchable; 768 dims fits `vector(768)` |
| Fast whole-deck audit (`/deck/analyze`) | Google Gemini | `gemini-2.5-flash` | Low latency, large context for 100 cards of oracle text |
| Upgrade agent with tool calling (`/deck/suggest`) | Anthropic (`anthropic` SDK) | `claude-sonnet-5-5` | Multi-step `search_cards` tool use, rules reasoning, strict JSON diffs |

Embedding notes:
- `text-embedding-004` was retired by Google in early 2026; `gemini-embedding-001` replaces it.
  It defaults to 3072 dims; we request 768 (Matryoshka truncation). Truncated vectors are
  NOT unit length, so L2-normalize before storing and before querying.
- Use `task_type="RETRIEVAL_DOCUMENT"` for cards and `"RETRIEVAL_QUERY"` for user queries.
- Store the model name in `cards.embedding_model`. Changing models means re-embedding everything
  (null out `embedding`, rerun ingestion); never mix vectors from two models.

Request flow for `/deck/suggest`:
1. Parse decklist -> resolve every line to an `oracle_id` (validator, exact match).
2. Gemini audit (or a cached one passed in by the client).
3. Claude gets: deck (names + oracle text), audit, user goal, and one tool: `search_cards`.
4. Claude must end with JSON `{"add": [...], "cut": [...], "reason": "..."}` (enforced via a
   final forced tool call / schema, not by asking nicely).
5. Every `add` re-resolved against the DB and run through the validator (legality, color identity,
   singleton, budget). Invalid suggestions are dropped and reported, never silently "fixed".

## Database (`db/schema.sql`)

Postgres 17 + pgvector, local via `docker compose up -d` on host port **5433**.
Portable to Supabase/Neon: the schema is idempotent, just run it against their URL.

`cards` (one row per Oracle card, PK `oracle_id`):

| Column | Type | Source / notes |
|---|---|---|
| `oracle_id` | UUID PK | `oracle_id`; for `reversible_card` layout it lives on `card_faces[0].oracle_id` |
| `name` | text | `name` (full, `"A // B"` for multi-face) |
| `face_names` | text[] | `card_faces[].name`, or `[name]` |
| `layout` | text | `layout` |
| `mana_cost` | text | `mana_cost`, else `card_faces[0].mana_cost` |
| `cmc` | numeric(9,1) | `cmc` (numeric: half-CMC Un-cards; Gleemax has cmc 1000000) |
| `type_line` | text | `type_line`, else faces joined with `" // "` |
| `oracle_text` | text | `oracle_text`, else faces joined with `"\n//\n"` |
| `card_faces` | jsonb | per face: `name, mana_cost, type_line, oracle_text, power, toughness, loyalty` only |
| `colors`, `color_identity`, `keywords`, `produced_mana` | text[] | same-named fields, default `[]` |
| `power`, `toughness`, `loyalty` | text | text, since `*` and `1+*` exist |
| `legalities` | jsonb | `legalities` as-is, e.g. `{"commander":"legal"}`; values: legal, not_legal, restricted, banned |
| `game_changer` | bool | `game_changer` (Commander brackets) |
| `edhrec_rank` | int | `edhrec_rank` |
| `prices_usd` | numeric(10,2) | **Cheapest real paper printing**, any finish, from `default_cards` (see price pass). Seeded on insert from the oracle printing (`usd`, then `usd_foil`, then `usd_etched`) |
| `image_uris` | jsonb | URLs only: `small, normal, large, art_crop`. Multi-face: `{"faces": [{...}, {...}]}` from `card_faces[].image_uris` |
| `scryfall_uri` | text | link out |
| `content_hash` | char(64) | sha256 of the embedding text only (see below) |
| `embedding` | vector(768) | null until embedded |
| `embedding_model`, `embedded_at` | text, timestamptz | provenance |

`sync_runs`: one row per ingestion run (counts, status, error).

### Ingestion rules (Phase 1)

- Manifest: `GET https://api.scryfall.com/bulk-data` (the API host, not scryfall.com), pick
  `type == "oracle_cards"`. As of Dec 2026 Scryfall publishes **gzipped JSONL** under
  `jsonl_download_uri` (~26 MB compressed) and no longer sends `download_uri`. The reader sniffs
  gzip by magic bytes and handles both JSONL and the legacy JSON array.
- Scryfall requires a `User-Agent` and `Accept` header on API calls; be polite (< 10 req/s).
- Stream-parse (`ijson`), never `json.load` the whole file. Download to a temp dir, delete in `finally`.
- Skip non-game objects: layouts `token`, `double_faced_token`, `emblem`, `art_series`,
  `vanguard`, `scheme`, `planar`, `reversible_card` (reprints whose faces reuse another card's
  oracle_id); skip set types `memorabilia`, `token`, `minigame`; skip any `type_line` starting with
  `Token` (Roles in normal sets) or equal to `Card` (helper objects like "Red Mana").
  Dedupe by oracle_id within a run.
- Pruning: after a full file is upserted, cards whose oracle_id was not in it are deleted
  (`sync_runs.cards_removed`). Refused (`PruneRefused`) if the file holds < 90% of current rows,
  so a truncated download can never wipe the table.
- Never store: flavor text, artist, illustration ids, prices other than USD, image blobs.
- Embedding text = `name | mana_cost | type_line | oracle_text` (faces joined). `content_hash` is
  sha256 of exactly that string. Prices/legalities/ranks are upserted every run but do NOT change
  the hash, so daily runs only re-embed cards whose rules text actually changed (errata, new cards).
- Upsert with `INSERT ... ON CONFLICT (oracle_id) DO UPDATE`; when the hash differs, set
  `embedding = NULL` so the embed step picks it up. A `WHERE (...) IS DISTINCT FROM (...)` guard
  skips no-op updates so unchanged rows are not rewritten every day.
- Embed step works off the DB backlog (`embedding IS NULL`), most-played first (`edhrec_rank`),
  100 texts per Gemini call, retry with backoff on 408/429/5xx, one commit per batch so a crash
  loses at most one batch. Writes are guarded by `content_hash` so a stale vector is never stored.
- If Scryfall's `updated_at` is not newer than the last successful run, the download is skipped
  (override with `--force`) and only the embedding backlog is processed.

- Price pass: `oracle_cards` prices ONE "most recognizable" printing (Dark Ritual: $11.61 Marvel
  precon vs $0.44 cheapest of 49 printings), useless for budget goals. After the oracle upsert,
  the script streams `default_cards` (~81 MB gz, every printing), keeps min(usd, usd_foil,
  usd_etched) per oracle_id, ignoring digital, oversized, gold-bordered (World Championship) and
  non-game printings, and COPYs the result into `prices_usd`. The oracle upsert never updates
  `prices_usd` on conflict, so the two writers never fight. `--skip-prices` skips the pass.

Code map: `backend/app/ingest/scryfall_mapping.py` (pure mapping + hashing),
`backend/app/ingest/repository.py` (SQL), `backend/app/services/embeddings.py` (Gemini, shared
with search), `scripts/ingest_scryfall.py` (CLI orchestration).

Data quirks seen in the live file (relevant to Phase 2):
- Names are NOT unique: Un-set variants (Everythingamajig x6) and playtest cards share names with
  real cards (Pick Your Poison, Red Herring, Fast // Furious). Name resolution must prefer the row
  legal in the requested format, then lowest `edhrec_rank`; report ambiguity instead of guessing.
- 1,616 cards are legal in no format (Un-cards, old "Summon" promos, Stickers). Format filters
  exclude them; they sort last in the embedding backlog (`edhrec_rank` NULL).
- Meld results (e.g. Brisela) exist as their own rows with empty `mana_cost`; they are not
  deckable on their own and the validator should reject them.

### Search rules (Phase 2)

Filter in SQL first, then rank by cosine distance:
```sql
WHERE color_identity <@ %(identity)s::text[]
  AND legalities @> jsonb_build_object(%(format)s, 'legal')
  AND cmc <= %(max_cmc)s
  AND type_line ILIKE %(type_pattern)s
  AND (prices_usd IS NULL OR prices_usd <= %(max_price)s)
ORDER BY embedding <=> %(query_vec)s
LIMIT %(k)s
```
With selective filters, HNSW can return fewer than `k` rows; set
`SET LOCAL hnsw.iterative_scan = relaxed_order` (pgvector >= 0.8) in the search transaction.

### Validator rules (Phase 2, `core/validator.py`, pure functions, no LLM)

- Card existence: exact case-insensitive match on `name` or any `face_names` entry.
- Format legality: `legalities[format] in {"legal", "restricted"}`; restricted means max 1 copy.
- Commander: exactly 100 cards incl. commander(s); singleton except basic lands and cards whose
  oracle text says "A deck can have any number of cards named"; every card's `color_identity`
  is a subset of the commander's (union for partners).
- Constructed (60-card formats): min 60 main, max 4 copies except basics, sideboard <= 15.

## Repository layout (target)

```
.
├── CLAUDE.md
├── docker-compose.yml
├── db/schema.sql
├── backend/                 # Python package (FastAPI), managed with uv
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py          # FastAPI app, routers
│   │   ├── config.py        # pydantic-settings, reads .env
│   │   ├── db.py            # psycopg3 pool
│   │   ├── core/validator.py
│   │   ├── services/        # search_cards, gemini_client, claude_agent
│   │   └── api/             # deck routes
│   └── tests/               # pytest; fixtures are tiny curated JSON, never bulk dumps
├── scripts/ingest_scryfall.py
├── frontend/                # Next.js (TS + Tailwind)
└── .github/workflows/sync_scryfall.yml
```

## Conventions

- Python 3.13, `uv` for deps, `ruff` for lint/format, type hints everywhere, `pytest`.
- DB access: psycopg3 with raw, parameterized SQL for hot paths (search, upsert);
  SQLAlchemy Core is acceptable elsewhere. Never f-string user input into SQL.
- All config from environment (`.env` locally, GitHub Secrets in CI). Never hardcode keys.
- Filenames use underscores (`ingest_scryfall.py`, `deck_viewer.tsx`), no hyphens or camelCase.
  Exception: files whose names are fixed by a tool (`docker-compose.yml`, `package.json`).
- No em dashes anywhere (code, comments, docs, commit messages).
- LLM outputs are untrusted: parse with Pydantic, validate, and drop what fails.
- Tests for anything deterministic (parser, validator, hashing, field mapping) before wiring LLMs.
- Never commit data: bulk JSON, DB dumps, `.env`. The `.gitignore` blocks `*.json` by default and
  re-includes only named config files; add new exceptions there deliberately.
- Git: Claude does not commit or push; it prints the commands for Dennis to run.

## Local dev

```bash
cp .env.example .env          # fill in keys
docker compose up -d          # Postgres + pgvector on localhost:5433, schema auto-applied
docker compose down -v        # wipe the DB volume (schema reapplies on next up)

uv sync --project backend                                        # install Python deps
uv run --project backend python scripts/ingest_scryfall.py       # full delta sync + embeddings
uv run --project backend python scripts/ingest_scryfall.py --skip-embed        # no Gemini calls
uv run --project backend python scripts/ingest_scryfall.py --embed-only --max-embed 500

uv run --project backend uvicorn app.main:app --app-dir backend --port 8010 --reload
#   -> http://localhost:8010 is a throwaway card browser (dev tool, replaced by frontend/ in Phase 4)
#   -> http://localhost:8010/docs is the auto-generated API explorer

cd backend && uv run pytest      # DB tests use <db>_test next to DATABASE_URL; skipped if DB is down
cd backend && uv run ruff check . ../scripts && uv run ruff format . ../scripts
```

`scripts/` puts `backend/` on `sys.path` itself: on macOS the `.venv` can get the hidden file
flag and Python 3.13+ silently skips hidden `.pth` files, which breaks uv's editable install.

Test fixtures live in `backend/tests/scryfall_samples.py` as Python dicts (not JSON). Escape
Scryfall's em dashes in type lines are built from `DASH = chr(0x2014)` (ruff format rewrote
`\u2014` escapes into literal em dashes, which breaks the house rule).
