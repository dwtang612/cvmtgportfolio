# MTG AI Deckbuilder: architecture and conventions

The source of truth for architecture, schema, and conventions.
If code and this document disagree, fix one of them in the same change.

## What this is

A Magic: The Gathering deckbuilding assistant grounded in Scryfall bulk data.
The LLMs never invent cards: every card they mention must come back from our
database, and every suggested change passes a deterministic validator.

History: the project began as a Next.js inventory tracker with photo card recognition, then
was rebuilt as this Python AI service in Dec 2026. `docs/legacy_architecture_v1.svg` shows
that retired design; nothing in it reflects the current system.

## Status

- [x] Step 1: repo setup, `.gitignore`, `CLAUDE.md`, `docker-compose.yml`, `db/schema.sql`
- [x] Phase 1: `scripts/ingest_scryfall.py` (delta ingestion + embeddings), 28 tests passing; live run verified 2026-12-14 (35,056 cards, ~6s without embeddings, 71 MB table)
- [ ] Phase 2: `search_cards` service + `core/validator.py`
  - [x] `core/decklist_parser.py` + `core/validator.py` + `services/deck_validation.py`;
    166 tests passing plus 13 live-data tests (`--live`), 98% coverage, 2026-12-15
  - [ ] `search_cards` service
- [ ] Phase 3: `POST /deck/analyze` and `POST /deck/suggest` on the user's own key
  (bring-your-own-key, either provider), with the launch checklist below built in, not bolted on
- [ ] Phase 4: accounts + inventory (hosted auth, `printings` and `inventory_items` tables,
  inventory API, CSV/Excel import); see "Accounts and inventory" below. Needs no LLM key, so it
  is the free tier every user gets
- [ ] Phase 5: `frontend/` web UI (replaces the dev card browser at `backend/app/static/`)
- [ ] Phase 6: `.github/workflows/sync_scryfall.yml` daily sync

### Launch decisions (2026-12-15)

- **Static frontend.** The frontend is a Next.js static export (`output: "export"`) served
  from GitHub Pages; it calls the FastAPI backend on a separate host, with a hosted
  Postgres + pgvector. No server components that fetch at request time, no Next API routes.
- **Bring your own key (BYOK) for all LLM calls.** Users paste their own Anthropic or Gemini API
  key; it is kept in browser `localStorage` and sent with each AI request in an
  `X-Provider-Key` header (plus `X-Provider: anthropic | gemini`). The backend uses it for that
  one request and discards it. Strangers can only spend their own money.
- **Our own keys never reach the frontend.** The only key we pay for is the Gemini key used for
  embeddings (card corpus at ingestion, user queries at search time); it lives in backend env
  only. Backend CORS allows the Pages origin.
- **Saved decks live in browser `localStorage`** as versioned JSON (`{"version": 1, ...}`)
  keyed by Scryfall IDs, never by card name, so the account system can import them.
- **Two tiers (decided 2026-12-15).** Free for everyone: accounts, inventory tracking, the
  collection dashboard, card search, and deck validation; none of these call an LLM. With
  their own key: AI audits and suggestions (BYOK). Gemini users can get a free key from
  Google AI Studio; we never put our own key behind the LLM features.
- **Accounts + inventory are Phase 4**, after the AI endpoints and before the frontend, so v1
  launches with them. Design in "Accounts and inventory" below.

### Launch checklist (blocks going public)

**User key handling.** We hold other people's keys for a few seconds per request; treat them
like passwords.

- [ ] **Never stored**: no DB column, cache, session, analytics, or background job ever receives
  a user key. It lives in a local variable for the duration of one request.
- [ ] **Never logged**: scrub `X-Provider-Key` from access logs, error responses, exception
  traces, and error-reporting payloads. A test sends a request with a sentinel key, forces
  success and failure paths, and asserts the sentinel appears in no captured log output.
- [ ] **No server-side LLM key fallback**: a request without a user key gets `401`, never a
  silent fallback to a key of ours. Phase 3 removes `ANTHROPIC_API_KEY` and `CLAUDE_MODEL` from
  `config.py` and `.env.example`; local development uses BYOK like everyone else.
- [ ] **HTTPS only**: the deployed API rejects plain HTTP; no endpoint accepts a key otherwise.
- [ ] **Clear failures**: a rejected or out-of-credit key returns a plain message naming the
  provider ("your Anthropic key was rejected"), never echoing the key or the provider's raw
  error body.
- [ ] **Stated on the page**: the UI says the key is sent to our server per request, used once,
  and never stored, and that statement is kept true.

**Limits that protect the user's money and our server.**

- [ ] **Request size limits**: reject decklists over 250 lines and goal text over 500 characters
  before any LLM call; cap the agent's `search_cards` tool loop at a fixed number of iterations
  and `max_tokens` per request, so one request has a bounded cost on the user's key.
- [ ] **Cheap paths first**: parse and validate the deck before calling any model, so malformed
  input never costs anything; cache audits by deck hash so repeat requests are free.

**Limits that protect our own key (embeddings).**

- [ ] **Per-client rate limit on search**: every `search_cards` call embeds the query with our
  Gemini key, including the agent's tool calls. Rate limit by client IP, returning `429` with
  `Retry-After`. In-memory counters are fine while the backend is a single instance; use a
  shared store (e.g. Redis) before scaling out. Behind a proxy, read the client IP from the
  host's trusted forwarding header, never a client-supplied one.
- [ ] **Global daily embedding budget** in the backend (calls per day across all clients,
  `503` when hit), plus budget alerts and quotas on the Gemini project as the last line of
  defense.

**Account data (Phase 4).**

- [ ] **User ID from the token only**: every inventory query filters on the user ID read from
  the verified JWT, never on one supplied in the request body, query, or path.
- [ ] **No passwords of ours**: sign-in is the auth provider's; we store no password hashes.
- [ ] **Delete my account**: one endpoint removes the user's inventory rows and the auth user.
- [ ] **Backups** enabled on the hosted DB, and a privacy note on the page saying what we keep
  (email via the auth provider, inventory) and nothing else.

## AI architecture

LLM work goes through a provider interface (`services/llm/`) with an Anthropic and a Gemini
implementation; the user's key decides which one serves the request. Both providers must do
both jobs, so prompts, the `search_cards` tool schema, and the final JSON schema are defined
once and adapted per provider.

| Job | Who pays | Model (default, overridable via env) | Notes |
|---|---|---|---|
| Card + query embeddings | Us (our Gemini key) | `gemini-embedding-001`, `output_dimensionality=768` | Must stay one model: query vectors are only comparable to card vectors from the same model, so users' keys are never used here |
| Whole-deck audit (`/deck/analyze`) | User (BYOK) | `gemini-2.5-flash` or `claude-haiku-5-5` | Fast and cheap; large context for 100 cards of oracle text |
| Upgrade agent with tool calling (`/deck/suggest`) | User (BYOK) | `claude-sonnet-5-5` or `gemini-2.5-pro` | Multi-step `search_cards` tool use, rules reasoning, strict JSON diffs |

Embedding notes:
- `text-embedding-004` was retired by Google in early 2026; `gemini-embedding-001` replaces it.
  It defaults to 3072 dims; we request 768 (Matryoshka truncation). Truncated vectors are
  NOT unit length, so L2-normalize before storing and before querying.
- Use `task_type="RETRIEVAL_DOCUMENT"` for cards and `"RETRIEVAL_QUERY"` for user queries.
- Store the model name in `cards.embedding_model`. Changing models means re-embedding everything
  (null out `embedding`, rerun ingestion); never mix vectors from two models.

Request flow for `/deck/suggest`:
1. Parse decklist -> resolve every line to an `oracle_id` (validator, exact match). No key needed;
   invalid decks are rejected here for free.
2. Audit with the user's provider (or a cached one passed in by the client).
3. The user's model gets: deck (names + oracle text), audit, user goal, and one tool:
   `search_cards`.
4. The model must end with JSON `{"add": [...], "cut": [...], "reason": "..."}` (enforced via a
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
- Meld results (e.g. Brisela) exist as their own rows; they are not deckable on their own and
  the validator rejects them. Empty `mana_cost` does NOT identify them: front-face meld lands
  (Hanweir Battlements, Argoth) have none either. A meld result is `layout = 'meld'` with no
  "meld" in its oracle text (fronts explain the meld; results do not).
- Face names collide with real cards: `prepare`-layout cards (Dec 2026) carry a classic spell
  as their second face ("Emeritus of Conflict // Lightning Bolt", "Harmonized Trio //
  Brainstorm", 20+ staples). Name resolution must prefer a full-name match over a face match,
  or every deck with Lightning Bolt comes back "ambiguous".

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

Pipeline (`services/deck_validation.check_decklist`): `core/decklist_parser` (text -> entries)
-> `lookup_cards` (the one DB query: every card whose `lower(name)` or any lowered face name
matches) -> `resolve_entries` (one card per name) -> `validate_deck` (format rules). No user
key needed, so it runs before any LLM call. Rule details live in the `validator.py` docstring.

- Card existence: exact case-insensitive match on `name` or any `face_names` entry; a full-name
  match always beats a face-name match.
- Several matches: the single format-legal one wins; several legal ones are `ambiguous_name`
  (never guessed); none legal picks the lowest `edhrec_rank`, which then fails legality.
- Format legality: `legalities[format] in {"legal", "restricted"}`; restricted means max 1 copy.
- Commander-style (`commander`, `duel`, `brawl` 100; `standardbrawl` 60): exact size incl.
  commander(s); singleton except basic lands, "any number of cards named", and "up to N cards
  named" (Nazgul, Seven Dwarves); one commander or a valid pair (Partner, Friends forever,
  Background, Doctor's companion); every main and companion card's `color_identity` is a
  subset of the commanders' union. Sideboard entries are a warning, not counted.
- Constructed (60-card formats): min 60 main, max 4 copies across main + sideboard except
  basics, sideboard (companion included) <= 15.
- Issues carry a stable `code` for the frontend; `sideboard_ignored` is a warning, every
  other code makes the deck invalid.
- Known gaps: "Partner with <name>" is treated as plain Partner; Pauper Commander,
  Oathbreaker, Gladiator unsupported; names match exactly (no accent folding: "Nazgul" does
  not find Nazgûl).

### Accounts and inventory (Phase 4)

Auth: a hosted provider (Supabase Auth preferred, since it sits on Postgres; Clerk or Auth0
also fine). The frontend signs in and sends the provider's JWT in `Authorization: Bearer`;
FastAPI verifies the signature on every request and takes `user_id` from the token. No
cross-site cookies (the frontend is on GitHub Pages, the API elsewhere).

Inventory is per printing, so it needs a `printings` table next to `cards` (which stays one
row per Oracle card):

```sql
CREATE TABLE printings (
  scryfall_id      uuid PRIMARY KEY,
  oracle_id        uuid NOT NULL REFERENCES cards(oracle_id),
  set_code         text NOT NULL,
  collector_number text NOT NULL,
  finishes         text[] NOT NULL,   -- nonfoil, foil, etched
  prices           jsonb,             -- usd, usd_foil, usd_etched
  image_uris       jsonb
);

CREATE TABLE inventory_items (
  user_id     uuid NOT NULL,          -- from the verified token
  scryfall_id uuid NOT NULL REFERENCES printings(scryfall_id),
  finish      text NOT NULL,
  condition   text NOT NULL DEFAULT 'NM',
  quantity    int  NOT NULL CHECK (quantity > 0),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (user_id, scryfall_id, finish, condition)
);
```

- Adding copies is an upsert that increments `quantity`; removing the last copy deletes the row.
- Per-card totals ("do I own Sol Ring?") join `inventory_items -> printings -> cards`.
- `printings` is filled by the existing price pass, which already streams `default_cards`
  (every printing); no new download. Same skip rules as the price pass.
- CSV/Excel import reuses the decklist parser's name resolution, plus set code and collector
  number when the file has them; unresolved rows are reported, never guessed.
- Decks saved in `localStorage` are offered for import on first sign-in.

## Repository layout (target)

```
.
├── CLAUDE.md              # instructions for Claude Code sessions
├── docs/architecture.md   # this document
├── docker-compose.yml
├── db/schema.sql
├── backend/                 # Python package (FastAPI), managed with uv
│   ├── pyproject.toml
│   ├── app/
│   │   ├── main.py          # FastAPI app, routers
│   │   ├── config.py        # pydantic-settings, reads .env
│   │   ├── db.py            # psycopg3 pool
│   │   ├── core/validator.py
│   │   ├── services/        # search_cards, embeddings, llm/ (provider interface + anthropic/gemini)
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
#   -> http://localhost:8010 is a throwaway card browser (dev tool, replaced by frontend/ in Phase 5)
#   -> http://localhost:8010/docs is the auto-generated API explorer

cd backend && uv run pytest      # DB tests use <db>_test next to DATABASE_URL; skipped if DB is down
cd backend && uv run pytest --live   # also checks the real ingested DB (read-only); after ingests
cd backend && uv run ruff check . ../scripts && uv run ruff format . ../scripts
```

Test suites (`backend/tests/`):

| File | Covers | Needs |
|---|---|---|
| `test_scryfall_mapping.py` | field mapping, hashing, skip rules | nothing |
| `test_decklist_parser.py` | every decklist format, sections, errors | nothing |
| `test_validator.py` | name resolution and every format rule, hand-built cards | nothing |
| `test_embeddings.py` | Gemini batching, normalization, retry and backoff (fake client) | nothing |
| `test_ingest_db.py` | upsert, pruning, price pass, embedding backlog | test DB |
| `test_ingest_cli.py` | the ingest script end to end with Scryfall faked over HTTP | test DB |
| `test_deck_validation_db.py` | name lookup SQL, parse -> resolve -> validate | test DB |
| `test_api.py` | every `/api/cards` filter, sort, page, 422, injection, `/health`, `/` | test DB |
| `test_live_data.py` | our assumptions hold on real Scryfall data (meld, basics, names) | `--live` |

A `--live` failure after an ingest usually means Scryfall's data changed shape (as the
`prepare` layout did); fix the code, then add a hand-built unit test for the new case.

`scripts/` puts `backend/` on `sys.path` itself: on macOS the `.venv` can get the hidden file
flag and Python 3.13+ silently skips hidden `.pth` files, which breaks uv's editable install.

Test fixtures live in `backend/tests/scryfall_samples.py` as Python dicts (not JSON). Escape
Scryfall's em dashes in type lines are built from `DASH = chr(0x2014)` (ruff format rewrote
`\u2014` escapes into literal em dashes, which breaks the house rule).
