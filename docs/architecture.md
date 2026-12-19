# MTG AI Deckbuilder: architecture and conventions

The source of truth for architecture, schema, and conventions.
If code and this document disagree, fix one of them in the same change.

## What this is

A Magic: The Gathering deckbuilding assistant grounded in Scryfall bulk data.
Claude, on the user's own API key, is the only AI. It never invents cards: every card they mention must come back from our
database, and every suggested change passes a deterministic validator.

History: the project began as a Next.js inventory tracker with photo card recognition, then
was rebuilt as this Python AI service in Dec 2026. `docs/legacy_architecture_v1.svg` shows
that retired design; nothing in it reflects the current system.

## Status

- [x] Step 1: repo setup, `.gitignore`, `docker-compose.yml`, `db/schema.sql`
- [x] Phase 1: `scripts/ingest_scryfall.py` (delta ingestion, prices, pruning); live run verified
  2026-12-14 (35,056 cards, ~6s, 71 MB table). Embedding step removed 2026-12-15 (see below)
- [x] Phase 2: `search_cards` service + `core/validator.py`; reviewed 2026-12-15: 186 tests
  passing plus 20 live-data tests (`--live`) on all 35,056 cards, ruff clean
  - [x] `core/decklist_parser.py` + `core/validator.py` + `services/deck_validation.py`;
    166 tests plus 13 live-data tests, 98% coverage at the time, 2026-12-15
  - [x] `services/search.py` `search_cards` (Postgres full-text search, no key); 40 tests
    plus live search checks, under 0.5 s on the full table, 2026-12-15
- [x] Phase 3: `POST /deck/analyze` and `POST /deck/suggest` on the user's own Anthropic key
  (bring-your-own-key), with the launch checklist below built in, not bolted on; closed
  2026-12-15: 267 tests passing plus 21 live-data tests, ruff clean, both routes verified
  against the real Anthropic API
  - [x] 3a: key handling (`services/llm/client.py`), rate limits and HTTPS rule
    (`api/limits.py`), free `POST /deck/validate`, `POST /deck/analyze` audit with cache;
    `ANTHROPIC_API_KEY` removed from config. 232 tests + 20 live, 2026-12-15
  - [x] 3b: `POST /deck/suggest` agent (`services/llm/agent.py`, deckbuilding tier) with
    server-enforced search filters and validator re-checks (`services/suggestion_check.py`).
    252 tests + 20 live, 2026-12-15
  - [x] Live run with a real Anthropic key, 2026-12-15, on a 100-card five-color Infinite Guideline
    Station deck: `/deck/analyze` on Sonnet 5.5 returned a full audit with no dropped card
    names; `/deck/suggest` on Opus 5.5 reused the cached audit, made 4 model calls and 7
    searches, and proposed 10 adds (all found by search, all under the $10 budget) and 10
    cuts; nothing dropped, resulting deck valid at 100 cards. The live run also surfaced two
    validator gaps, both fixed first: legendary Spacecraft as commanders, and Secret Lair
    alternate names (e.g. "Man-Thing, Marsh Protector") not resolving (see Known gaps)
- [ ] Phase 4: accounts + inventory (hosted auth, `printings` and `inventory_items` tables,
  inventory API, CSV/Excel import); see "Accounts and inventory" below. Needs no AI key, so it
  is part of the free tier every user gets
  - [x] 4a: `printings` table, filled by the default_cards pass (same skip rules, pruned with
    the 90% guard, unchanged rows never rewritten), plus `GET /api/printings?set=&number=` and
    `GET /api/cards/{oracle_id}/printings`. Live run 2026-12-15: 101,251 printings of 33,787
    cards, (set, number) unique across all of them, whole sync 16 s, a second run wrote
    nothing; 312 tests with `--live`. Awaiting review
  - [x] 4b: Supabase Auth sign-in check (`app/auth.py`, `GET /api/me`): tokens verified
    locally against the project's public keys, user ID from the token only. 45 new tests,
    357 with `--live`; the real project's ES256 key parses and a forged token under its key
    ID is rejected, 2026-12-15. Not yet seen: a genuine token from a real sign-in (comes
    with the Phase 5 frontend, or by hand; see "Sign-in" below). Awaiting review
  - [x] 4c-1: `inventory_items` and the collection API (`services/inventory.py`,
    `api/inventory.py`); the sync keeps owned printings and moves copies to reissued ones.
    34 new tests, 367 passing plus 24 live, 2026-12-15; live sync with the deferred
    set-and-number constraint clean over 101,255 printings; real cards added and listed for
    a test user. Awaiting review
  - [x] 4c-2: delete-my-account through one narrow database function, with the backend
    on a restricted role (decided 2026-12-15, over holding Supabase's secret key: no new
    secret, and the backend's login cannot read or change Supabase's users). 10 new tests,
    377 passing plus 24 live, 2026-12-15, against a stand-in for Supabase's auth tables;
    the real `auth.users` delete is checked at deployment. Awaiting review
  - [ ] 4c-3: CSV/Excel import
- [ ] Phase 5: `frontend/` web UI (replaces the dev card browser at `backend/app/static/`)
- [x] Phase 6: `.github/workflows/sync_scryfall.yml` daily sync; see "Daily sync" below
  - [x] Workflow, strict live checks after each sync, `/health` checks the database. Its
    steps ran locally as the restricted `mtg_app` role, 2026-12-15: sync, 26 live checks,
    and a second run that correctly did nothing. 383 tests plus 26 live
  - [x] Found while testing, fixed: the skip rule read Scryfall's *representative* printing,
    which Scryfall had just moved to memorabilia reprints for 243 real cards (Tundra, Choke,
    Squirrel Farm...); a sync deleted them locally. Now decided by whether any printing is a
    game printing, plus a 100-card removal limit per run. Restored exactly: 35,057 cards,
    101,251 printings. Awaiting review
  - [x] One-time setup done 2026-12-16: schema applied to Supabase, `mtg_app` logs in through
    the Session pooler as `mtg_app.<ref>` (TLS 1.3) and sees rows under RLS; first workflow
    run (forced) loaded 35,057 cards and 101,251 printings in about a minute, 26 live checks
    passed against Supabase. Actions are pinned to commit SHAs (`setup-uv` publishes no
    major-version tag)
  - [ ] Watch for a week: the scheduled runs stay green, and the daily writes keep the free
    Supabase project from pausing
- [ ] Deployment: the API on Google Cloud Run (decided 2026-12-18); see "Deployment" below
  - [x] `Dockerfile`, Terraform in `infra/`, and `.github/workflows/deploy_api.yml` (test,
    build, push, roll out, health check). The image ran locally against the local database
    (health, search, HTTPS rule, non-root); `terraform validate` clean; the workflow's test
    job passed on a fresh Postgres 17 (386 tests). Client IP now read from the right of
    X-Forwarded-For. 2026-12-18. Awaiting review
  - [x] One-time Google Cloud setup and the first deploy, 2026-12-19: project
    `mtg-deckbuilder-2612` (free trial billing), 22 resources from Terraform, the deploy
    workflow passed tests, built, pushed, rolled out and saw `/health` answer 200 on its
    first run, so the deployer's narrow permissions are enough
  - [x] Checked on the live service, 2026-12-19: `/health` reports the database up (Supabase
    through the `mtg_app` login), card search answers, plain HTTP is redirected (302), AI
    routes without a key get the plain 401, and eleven AI requests each sent with a
    different fake X-Forwarded-For prefix were limited at the tenth like one client: Google
    does append the real address last
  - [ ] Before the free trial ends (about 2027-03-19): move to a paid account, and add the
    automatic billing kill switch first
- [ ] Phase 7: hosted MCP server at `/mcp`, so players connect our card data and validator to
  their own Claude app with one URL; see "Hosted MCP server" below. Public tools need only a
  deployed backend; the collection tools need Phase 4

### Launch decisions (2026-12-15)

- **Static frontend.** The frontend is a Next.js static export (`output: "export"`) served
  from GitHub Pages; it calls the FastAPI backend on a separate host, with a hosted
  plain Postgres 17. No server components that fetch at request time, no Next API routes.
- **Claude only, bring your own key (BYOK) (decided 2026-12-15).** Users paste their own
  Anthropic API key; it is kept in browser `localStorage` and sent with each AI request in an
  `X-Provider-Key` header. The backend uses it for that one request and discards it.
  Strangers can only spend their own money. Everything that is not AI (search, validation,
  browsing) needs no key at all.
- **We pay for no AI.** There is no key of ours anywhere: Gemini embeddings were removed and
  card search is Postgres full-text search. Our only running costs are hosting and the DB.
  Backend CORS allows the Pages origin.
- **Backend on Google Cloud Run (decided 2026-12-18).** Over Fly.io (about $3 a month,
  always on) and AWS Lambda (needs an adapter and a shared store for the in-memory limits):
  Cloud Run runs the same container unchanged, allows requests up to 60 minutes, and bills
  only while requests run, so a hobby load fits the free allowance. Cost: a few seconds'
  wake-up after idle. Defined in Terraform, deployed by GitHub Actions without stored keys.
- **Saved decks live in browser `localStorage`** as versioned JSON (`{"version": 1, ...}`)
  keyed by `oracle_id`, never by card name, so the account system can import them. (Decks
  name cards, not copies: `oracle_id`. Inventory counts copies: `scryfall_id`, Phase 4.)
- **Two tiers (decided 2026-12-15).** Free for everyone: accounts, inventory tracking, the
  collection dashboard, card search, and deck validation; none of these call an LLM. With
  their own Anthropic key: AI audits and suggestions (BYOK). There is no free AI tier: we
  never put a key of ours behind the AI features, so users without a key get everything else.
- **Accounts + inventory are Phase 4**, after the AI endpoints and before the frontend, so v1
  launches with them. Design in "Accounts and inventory" below.
- **Bring your own Claude app (decided 2026-12-15).** Besides BYOK in our site, players can
  connect a hosted MCP server to the Claude they already use (claude.ai, the desktop app,
  Claude Code). Their Claude does the thinking on their own plan; our server only answers
  database and validator queries, so it costs us no AI and the player no API key. Nobody
  downloads or runs our code. Phase 7.

### Launch checklist (blocks going public)

**User key handling.** We hold other people's keys for a few seconds per request; treat them
like passwords.

- [x] **Never stored**: no DB column, cache, session, analytics, or background job ever receives
  a user key. It lives in a local variable for the duration of one request. *Both AI routes:
  the key goes header -> `read_provider_key` -> `make_client` and nowhere else; the client
  is closed in `finally`; the audit cache holds results only; the agent's search closure
  never sees the key. Any new AI route must keep this shape.*
- [x] **Never logged**: scrub `X-Provider-Key` from access logs, error responses, exception
  traces, and error-reporting payloads. A test sends a request with a sentinel key, forces
  success and failure paths, and asserts the sentinel appears in no captured log output.
  *Proof: `test_sentinel_key_never_reaches_logs` (every logger at DEBUG, SDK included); 422s
  never echo request input (`invalid_request` handler); SDK errors are re-raised `from None`.*
- [x] **No server-side LLM key fallback**: a request without a user key gets `401`, never a
  silent fallback to a key of ours. `ANTHROPIC_API_KEY` is gone from `config.py` and
  `.env.example`; local development uses BYOK like everyone else. The model settings stay
  (they choose a model, not whose key pays). *Proof: `test_no_server_key_fallback`, and
  `test_request_goes_to_anthropic_with_the_users_key_only` (an `ANTHROPIC_API_KEY` or
  `ANTHROPIC_BASE_URL` in our environment is never used; the API host is pinned).*
- [x] **HTTPS only**: the deployed API rejects plain HTTP; no endpoint accepts a key otherwise.
  *Code done: `REQUIRE_HTTPS=true` makes AI routes refuse plain HTTP before reading the key
  (`test_https_required_when_configured`). Config done: Terraform sets `REQUIRE_HTTPS=true`,
  the image runs uvicorn with `--proxy-headers`, and Cloud Run redirects plain HTTP to HTTPS
  before it reaches us. Confirmed on the live service 2026-12-19 (HTTP gets a 302 to HTTPS).*
- [x] **Clear failures**: a rejected or out-of-credit key returns a plain message naming the
  provider ("your Anthropic key was rejected"), never echoing the key or the provider's raw
  error body. *Proof: `test_claude_failures_are_plain_and_safe` (401, 403, credit, 429 with
  Retry-After, 404, 5xx, 529, refusal, unreadable or cut-off answer, network failure).*
- [ ] **Stated on the page**: the UI says the key is sent to our server per request, used once,
  and never stored, and that statement is kept true.

**Limits that protect the user's money and our server.**

- [x] **Request size limits**: reject decklists over 250 lines and goal text over 500 characters
  before any LLM call; cap the agent's `search_cards` tool loop at a fixed number of iterations
  and `max_tokens` per request, so one request has a bounded cost on the user's key.
  *Proof: decklists 250 lines / 20,000 characters, goal 500 characters, budget >= 0, all
  422 before any call (`test_rejected_before_any_call`, `test_size_limits_reject_without_echoing_input`);
  `max_tokens` 16,000 per call; the agent makes at most 8 calls, the last with tools
  forbidden (`test_tool_loop_is_capped_and_ends_with_a_forced_answer`). Worst case per
  `/deck/suggest`: one Sonnet audit (skipped when cached) plus 8 Opus calls.*
- [x] **Cheap paths first**: parse and validate the deck before calling any model, so malformed
  input never costs anything; cache audits by deck hash so repeat requests are free.
  *Proof: both AI routes validate first (`test_invalid_deck_is_422_without_a_call`,
  `test_rejected_before_any_call`); audits are cached and `/deck/suggest` reuses a cached
  audit (`test_repeat_audit_is_served_from_cache`, `test_cached_audit_is_reused`).*

**Limits that protect our server.**

- [x] **Per-client rate limit** on public endpoints (search, validation, AI routes), by client
  IP, returning `429` with `Retry-After`. Search costs only DB time now, so the limit guards
  the server, not a bill. In-memory counters are fine while the backend is a single instance;
  use a shared store (e.g. Redis) before scaling out. Behind a proxy, read the client IP from
  the host's trusted forwarding header, never a client-supplied one. *Proof: `api/limits.py`
  (AI 10/min, free 120/min per IP, env-configurable; `TRUSTED_CLIENT_IP_HEADER` names the
  proxy's header, X-Forwarded-For is never trusted by default, and a list header is read
  from the right, the entry our proxy appended); `test_limits.py` and the
  rate-limit tests in `test_deck_api.py`. Any new public route must add a limit dependency.*

**Account data (Phase 4).**

- [x] **User ID from the token only**: every inventory query filters on the user ID read from
  the verified JWT, never on one supplied in the request body, query, or path. *4b: signed-in
  routes get the user only through the `current_user` dependency, which reads the verified
  `sub` claim (`test_the_user_id_comes_only_from_the_token` sends a different ID in the
  query and a cookie). 4c: every collection query in `services/inventory.py` filters on the
  `user_id` argument, which the routes take from `CurrentUser` only; request bodies forbid
  extra fields, so a `user_id` in a body is a 422, not ignored. Proof:
  `test_players_never_see_or_touch_each_others_copies` and
  `test_deleting_everything_needs_confirmation_and_only_deletes_mine` (both fail when the
  filter is removed, checked 2026-12-15).*
- [x] **No passwords of ours**: sign-in is the auth provider's; we store no password hashes.
  *Supabase Auth holds them; our schema has no credential column and the backend needs no
  Supabase secret at all (public keys only).*
- [ ] **Delete my account**: one endpoint removes the user's inventory rows and the auth user.
  *Code done (4c-2): `DELETE /api/me?confirm=delete-my-account` calls
  `app_private.delete_account`, which removes the collection and the Supabase user (its
  sessions cascade); proof in `test_privileges.py` and `test_account_api.py` against a
  stand-in auth schema. Left: run it once against the real Supabase project at deployment.*
- [ ] **Backups** enabled on the hosted DB, and a privacy note on the page saying what we keep
  (email via the auth provider, inventory) and nothing else.

## AI architecture

Claude is the only model, always on the user's key (`services/llm/`, Phase 3). Prompts, the
`search_cards` tool schema, and the final JSON schema are defined once.

Two model tiers (decided 2026-12-15), set in `backend/app/config.py`:
- **Deckbuilding** (`claude_deckbuilding_model`, env `CLAUDE_DECKBUILDING_MODEL`, default
  `claude-opus-5-5`): the complex job. `/deck/suggest` is a multi-step agent that searches,
  weighs rules and synergy, and must return a valid diff, so it gets the strongest model.
- **Simple** (`claude_simple_model`, env `CLAUDE_SIMPLE_MODEL`, default `claude-sonnet-5-5`):
  every single-call job, starting with the `/deck/analyze` audit. A new AI job defaults to
  this tier unless it is agentic deckbuilding work.
- Both run on the user's key, so the tier sets the user's cost per request. Opus 5.5 is
  about 2x Sonnet 5.5 per token. Opus 5.5 defaults to `medium` effort, so set `effort`
  explicitly per call in Phase 3.

| Job | Who pays | Model (default, overridable via env) | Notes |
|---|---|---|---|
| Whole-deck audit (`/deck/analyze`) | User (BYOK) | Simple tier: `claude-sonnet-5-5` | One call; 100 cards of oracle text fit easily |
| Upgrade agent with tool calling (`/deck/suggest`) | User (BYOK) | Deckbuilding tier: `claude-opus-5-5` | Multi-step `search_cards` tool use, rules reasoning, strict JSON diffs |
| Card search (`search_cards`) | Nobody | none: Postgres full-text search | Claude writes keyword queries ("destroy all creatures"); SQL does the matching |

Why no embeddings (2026-12-15): semantic search needed a Gemini key of ours (a bill, rate
limits, a budget to guard) or a self-hosted embedding model. Full-text search with
Magic-aware settings finds the obvious cards on the live data (tested), and the agent
compensates for vague goals by trying several keyword queries. Revisit only if live testing
of `/deck/suggest` shows search, not reasoning, is the bottleneck.

Request flow for `/deck/suggest`:
1. Parse decklist -> resolve every line to an `oracle_id` (validator, exact match). No key needed;
   invalid decks are rejected here for free.
2. Audit with Claude on the user's key (or a cached audit passed in by the client).
3. Claude gets: deck (names + oracle text), audit, user goal, and one tool: `search_cards`.
4. Claude must end with JSON `{"add": [...], "cut": [...], "reason": "..."}` (enforced via a
   final forced tool call / schema, not by asking nicely).
5. Every `add` re-resolved against the DB and run through the validator (legality, color identity,
   singleton, budget). Invalid suggestions are dropped and reported, never silently "fixed".

## Deck API (Phase 3, `api/deck.py`)

| Route | Key | Rate bucket | Does |
|---|---|---|---|
| `POST /deck/validate` | none | free | parse, resolve, validate; returns cards, issues, parse errors, stats |
| `POST /deck/analyze` | `X-Provider-Key` | ai | the above, then a Claude audit (simple tier), cached |
| `POST /deck/suggest` | `X-Provider-Key` | ai | audit (cached or fresh), then the upgrade agent (deckbuilding tier), then validator re-checks |
| `GET /api/cards` | none | free | dev card browser listing (replaced in Phase 5) |
| `GET /api/printings?set=C21&number=263` | none | free | one printing by its code (set case-insensitive); 404 if none |
| `GET /api/cards/{oracle_id}/printings` | none | free | every paper printing of a card, newest first; 404 for an unknown card |
| `GET /api/me` | Supabase sign-in (`Authorization: Bearer`) | free | the signed-in user's ID and email; 401 without a valid token, 503 if sign-in is not configured |
| `GET /api/inventory?q=&limit=&offset=` | sign-in | free | your collection by card name, a page at a time (max 500), with totals over all of it: entries, copies, distinct cards, value, unpriced entries |
| `POST /api/inventory/add` | sign-in | free | add copies: `{scryfall_id}` or `{set, number}`, plus `finish`, `condition`, `language`, `quantity` (1 to 1,000); returns the entry's new count |
| `POST /api/inventory/remove` | sign-in | free | same body; removing more than you own is 409, reaching 0 deletes the entry |
| `GET /api/inventory/cards/{oracle_id}` | sign-in | free | every copy you own of one card, across printings |
| `DELETE /api/inventory?confirm=everything` | sign-in | free | delete your whole collection |
| `DELETE /api/me?confirm=delete-my-account` | sign-in | free | delete your account: collection and Supabase user; `account_deleted` is false locally, where there is no Supabase user table |

Body for both deck routes: `{"decklist": "...", "format": "commander"}` (max 250 lines,
20,000 characters). An AI route runs cheapest first: HTTPS check, rate limit, size limits,
key present and well-formed, deck valid (DB only), audit cache, then Claude. Anything that
fails before Claude costs the user nothing.

The audit (`services/llm/audit.py`): counted stats (lands, curve, average mana value,
identity) come from our data; Claude gives judgment only (summary, game plan, strengths,
weaknesses, cards per role, upgrade priorities) as structured JSON (`output_config.format`),
validated with Pydantic. Card names in its answer that are not in the deck are dropped and
returned in `dropped_card_names`. The cache key is a hash of the deck's
(section, oracle_id, quantity) rows plus format, model and `PROMPT_VERSION` (bump it when
the prompt or schema changes); in memory, LRU 512, 24 hours.

The upgrade agent (`services/llm/agent.py`, `POST /deck/suggest`): body adds `goal` (max 500
characters) and `max_price_per_card` (USD). Claude (deckbuilding tier, effort `high`) gets
the deck, the audit and the goal, plus one tool, `search_cards`. Claude chooses only the
keywords, a type, a mana value cap, the sort and up to 20 results; the route fixes the
format, the commander's color identity, the budget, and "not already in the deck", so no
result can break them. A manual loop, at most 8 calls: the 7th call's tool results are
followed by a mid-conversation system message, and the 8th call sets `tool_choice: none`,
so the loop always ends. History is append-only (assistant turns are passed back exactly as
returned, thinking blocks included) and top-level `cache_control` caches the growing
prefix, so later rounds reread the deck at cache prices. The final answer is structured
JSON (`{"add", "cut", "reason"}`) parsed with Pydantic.

Then `services/suggestion_check.py` re-checks it (no LLM): cuts must be main-deck cards with
enough copies (never the commander or companion); adds must resolve to exactly one real
card, not already in a singleton deck, within budget; then the changed deck is validated
and any add the validator objects to (legality, color identity, copy limits, meld) is
dropped, repeating until none is at fault. Every drop is returned in `dropped` with its
reason. Problems no single add caused (deck size when adds and cuts do not balance) stay in
`resulting_deck.issues`; the deck is reported invalid, never patched. Each add also says
`found_by_search` (whether a search actually returned it).

Errors: Claude failures become `ClaudeFailure` with a fixed message (401 key rejected, 402
out of credit, 403 model not allowed, 429 Anthropic rate limit with `Retry-After`, 422
refusal, 502 unusable answer, 503/504 Anthropic unreachable or down). Request validation
422s list the field and reason but never repeat the input.

Note: Anthropic SDK 2.x sends the key as `Authorization`, not `x-api-key`; the tests check
for exactly one credential header, holding the user's key.

## Database (`db/schema.sql`)

Postgres 17 (no extensions), local via `docker compose up -d` on host port **5433**, using the
official `postgres:17` image. (Until 2026-12-15 it was `pgvector/pgvector:pg17`, the same
Postgres 17; an existing volume works with either, since no database ever had the extension.)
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
| `content_hash` | char(64) | sha256 of the rules text only (see below) |
| `search_tsv` | tsvector | generated by Postgres from name (weight A), type line (B), rules text (C) with the `mtg_english` config; GIN-indexed |

`sync_runs`: one row per ingestion run (card and printing counts, status, error). `printings`: one row per paper printing (Phase 4, below).

### Ingestion rules (Phase 1)

- Manifest: `GET https://api.scryfall.com/bulk-data` (the API host, not scryfall.com), pick
  `type == "oracle_cards"`. As of Dec 2026 Scryfall publishes **gzipped JSONL** under
  `jsonl_download_uri` (~26 MB compressed) and no longer sends `download_uri`. The reader sniffs
  gzip by magic bytes and handles both JSONL and the legacy JSON array.
- Scryfall requires a `User-Agent` and `Accept` header on API calls; be polite (< 10 req/s).
- Stream-parse (`ijson`), never `json.load` the whole file. Download to a temp dir, delete in `finally`.
- Skip non-game objects: layouts `token`, `double_faced_token`, `emblem`, `art_series`,
  `vanguard`, `scheme`, `planar`, `reversible_card` (reprints whose faces reuse another card's
  oracle_id); skip any `type_line` starting with `Token` (Roles in normal sets) or equal to
  `Card` (helper objects like "Red Mana"). Dedupe by oracle_id within a run.
- Set types `memorabilia`, `token`, `minigame`: an oracle object's `set_type` is that of the
  ONE printing Scryfall picked to represent the card, and Scryfall changes the pick. So such a
  card is skipped only if none of its printings in `default_cards` is a game printing
  (`game_printing_oracle_id`: paper, not oversized or gold-bordered, not one of these set
  types). That keeps Tundra when its representative is a Collector's Edition-style reprint,
  and still drops the 63 objects with no game printing (Theros Hero cards, Dungeons,
  challenge-deck cards, "1996 World Champion"). Hence `default_cards` is downloaded and
  scanned before the cards are upserted, on every run.
- Pruning: after a full file is upserted, cards whose oracle_id was not in it are deleted
  (`sync_runs.cards_removed`), except cards someone owns. Refused (`PruneRefused`, run marked
  failed, nothing deleted) if the file holds < 90% of current rows (a truncated download), or
  if more than 100 cards would go in one run (a mapping bug; the 243-card loss above slipped
  under the ratio guard). `--allow-mass-removal` lifts the second guard after a human check.
- Never store: flavor text, artist, illustration ids, prices other than USD, image blobs.
- Rules text = `name | mana_cost | type_line | oracle_text` (faces joined). `content_hash` is
  sha256 of exactly that string. Prices/legalities/ranks are upserted every run but do NOT change
  the hash, so a changed hash means errata (`sync_runs.cards_updated`), e.g. to invalidate
  cached audits later.
- Upsert with `INSERT ... ON CONFLICT (oracle_id) DO UPDATE`. A `WHERE (...) IS DISTINCT FROM
  (...)` guard skips no-op updates so unchanged rows are not rewritten every day.
  `search_tsv` is a generated column, so search text follows errata with no extra step.
- No API keys: ingestion talks only to Scryfall.
- If Scryfall's `updated_at` is not newer than the last successful run, nothing is downloaded
  and no run is recorded (override with `--force`).

- Price pass: `oracle_cards` prices ONE "most recognizable" printing (Dark Ritual: $11.61 Marvel
  precon vs $0.44 cheapest of 49 printings), useless for budget goals. After the oracle upsert,
  the script streams `default_cards` (~81 MB gz, every printing), keeps min(usd, usd_foil,
  usd_etched) per oracle_id, ignoring digital, oversized, gold-bordered (World Championship) and
  non-game printings, and COPYs the result into `prices_usd`. The oracle upsert never updates
  `prices_usd` on conflict, so the two writers never fight. `--skip-prices` writes no prices
  or printings (the file is still read, to decide which cards are real).
- Printings (Phase 4): the same pass maps each printing (`map_printing`, same skip rules) and
  `sync_printings` makes the `printings` table match the file in one transaction: rows of
  cards not in `cards` are counted and skipped (helper objects like Storm Counter), rows gone
  from the file are deleted first (so a renumbered printing never collides with the unique
  set-and-number index), then an upsert with an `IS DISTINCT FROM` guard. Refused
  (`PruneRefused`) if the file holds < 90% of current rows. `sync_runs.printings_seen` and
  `printings_removed` record it. A repeated id or code in the file is logged and dropped.
- Size, measured 2026-12-15 after `VACUUM FULL`: `cards` 82 MB, `printings` 69 MB, database
  159 MB. Daily syncs update most `cards` rows (EDHREC ranks move), and Postgres reuses that
  space rather than shrinking, so expect about 250 MB in steady state before inventories.

Code map: `backend/app/ingest/scryfall_mapping.py` (pure mapping + hashing),
`backend/app/ingest/repository.py` (SQL), `scripts/ingest_scryfall.py` (CLI orchestration),
`backend/app/api/printings.py` (printing lookups), `backend/app/auth.py` (sign-in check),
`backend/app/api/account.py` (signed-in routes), `backend/app/services/inventory.py` and
`backend/app/api/inventory.py` (the collection). `scripts/dev_server.sh` starts the local API
(database first). `scripts/supabase_psql.sh` opens `psql` on the hosted database through the
local container (host from `.env`, password asked each run, never stored or put on a command
line).

Data quirks seen in the live file (relevant to Phase 2):
- An oracle object's set, set type, prices and images come from one representative printing
  that Scryfall re-picks without notice (2026-12-15: 243 real cards moved to memorabilia
  reprints overnight). Never decide anything about the card from those fields alone.
- Names are NOT unique: Un-set variants (Everythingamajig x6) and playtest cards share names with
  real cards (Pick Your Poison, Red Herring, Fast // Furious). Name resolution must prefer the row
  legal in the requested format, then lowest `edhrec_rank`; report ambiguity instead of guessing.
- 1,616 cards are legal in no format (Un-cards, old "Summon" promos, Stickers). Format filters
  exclude them; they have no `edhrec_rank`, so popularity sorts put them last.
- Meld results (e.g. Brisela) exist as their own rows; they are not deckable on their own and
  the validator rejects them. Empty `mana_cost` does NOT identify them: front-face meld lands
  (Hanweir Battlements, Argoth) have none either. A meld result is `layout = 'meld'` with no
  "meld" in its oracle text (fronts explain the meld; results do not).
- Face names collide with real cards: `prepare`-layout cards (Dec 2026) carry a classic spell
  as their second face ("Emeritus of Conflict // Lightning Bolt", "Harmonized Trio //
  Brainstorm", 20+ staples). Name resolution must prefer a full-name match over a face match,
  or every deck with Lightning Bolt comes back "ambiguous".

### Search rules (Phase 2, `services/search.py`)

`search_cards(conn, query, SearchFilters(...), k, sort)`: Postgres full-text search, no AI, no
key. The query goes through `websearch_to_tsquery('mtg_english', ...)`, so it accepts
search-box syntax: `destroy creature` (all words), `"destroy all creatures"` (phrase),
`counter OR return`, `removal -creature`.
```sql
FROM cards, websearch_to_tsquery('mtg_english', %(query)s) AS q(tsq)
WHERE search_tsv @@ q.tsq
  AND NOT (layout = 'meld' AND oracle_text NOT ILIKE '%meld%')   -- no meld results
  AND legalities ->> %(format)s IN ('legal', 'restricted')
  AND color_identity <@ %(identity)s::text[]
  AND cmc <= %(max_cmc)s
  AND type_line ILIKE %(type_pattern)s             -- user % and _ escaped
  AND (prices_usd IS NULL OR prices_usd <= %(max_price)s)
  AND oracle_id <> ALL(%(exclude)s::uuid[])        -- e.g. cards already in the deck
ORDER BY ts_rank_cd(search_tsv, q.tsq, 32) DESC, edhrec_rank   -- or popularity first
LIMIT %(k)s                                        -- 1..50
```
- **`mtg_english`, not `english`**: Postgres's English config drops stop words (all, each, you,
  not, other), which carry the meaning in Magic. With it, `"destroy all creatures"` also
  matched Murder ("destroy target creature"). `mtg_english` keeps English stemming
  (creatures ~ creature) and drops no words; defined in `db/schema.sql`.
- Name matches outrank type-line matches outrank rules-text matches (tsvector weights A/B/C).
- Every filter is optional; filters are hard constraints. `restricted` counts as playable.
- Invalid input (empty, too long, bad format/identity, negative limits, punctuation-only)
  raises `SearchError` with a safe message.
- Under 0.5 s on the full table (live test); the GIN index does the matching.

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
  named" (Nazgul, Seven Dwarves); the commander is a legendary creature, a legendary Vehicle
  or Spacecraft with a power/toughness box (rule 903.3 since Edge of Eternities; Deep Space 9
  and The Eternity Elevator have none, so they cannot lead), or says it can be your commander;
  one commander or a valid pair (Partner, Friends forever,
  Background, Doctor's companion); every main and companion card's `color_identity` is a
  subset of the commanders' union. Sideboard entries are a warning, not counted.
- Constructed (60-card formats): min 60 main, max 4 copies across main + sideboard except
  basics, sideboard (companion included) <= 15.
- Issues carry a stable `code` for the frontend; `sideboard_ignored` is a warning, every
  other code makes the deck invalid.
- Known gaps: "Partner with <name>" is treated as plain Partner; Pauper Commander,
  Oathbreaker, Gladiator unsupported; names match exactly (no accent folding: "Nazgul" does
  not find Nazgûl); Universes Beyond alternate names printed on some Secret Lair cards
  ("Man-Thing, Marsh Protector" for Bristly Bill, Spine Sower) are not stored, so they do not
  resolve (Scryfall's `flavor_name` would fix it); Markdown decklists (`**Heading**` lines,
  code fences) are not understood, and a blank line starts the sideboard, as in MTGA exports.

### Accounts and inventory (Phase 4)

Auth: a hosted provider (Supabase Auth preferred, since it sits on Postgres; Clerk or Auth0
also fine). The frontend signs in and sends the provider's JWT in `Authorization: Bearer`;
FastAPI verifies the signature on every request and takes `user_id` from the token. No
cross-site cookies (the frontend is on GitHub Pages, the API elsewhere).

**Sign-in (4b, `app/auth.py`).** Project: `https://sinirxuinwhxuceqvpbr.supabase.co`
(organization notDennis, free plan, created 2026-12-15), set as `SUPABASE_URL`. Not a secret,
and nothing else from Supabase is needed: the backend holds no Supabase key or password.

- Tokens are checked locally with PyJWT against `<SUPABASE_URL>/auth/v1/.well-known/jwks.json`
  (the project signs with ES256). Rules: signature by a published key whose algorithm matches
  the token's (ES256 or RS256 only; `none`, HS256 and legacy shared-secret keys refused, so
  the public key cannot be abused as an HMAC secret); `exp` (30 s leeway) and `iat` present;
  `iss` = `<SUPABASE_URL>/auth/v1`; `aud` and `role` = `authenticated`; `sub` a UUID; not
  `is_anonymous`. Tokens over 8,000 characters are refused unread.
- Keys are cached 10 minutes (Supabase's guidance). An unknown key ID refetches at most
  every 30 s, so a rotated key works on first use and random key IDs cannot make us flood
  Supabase. If Supabase is unreachable we keep the last keys; with none, 503.
- Signed-in routes run: HTTPS rule, per-IP rate limit, then the token check, and take the
  user only from the `current_user` dependency (`CurrentUser`). Failures are 401 with
  `WWW-Authenticate: Bearer` and one fixed message, or 503; the token is never logged,
  stored, or echoed.
- Supabase's Data API (its auto-generated REST access to tables) is **off** for this project,
  and RLS is on for new tables: FastAPI is the only way to the data, and the publishable
  key the frontend will carry opens nothing.

Inventory is per printing, so it needs a `printings` table next to `cards` (which stays one
row per Oracle card). Built in 4a; `db/schema.sql` has the full definition: `scryfall_id` PK,
`oracle_id` (FK to `cards`, `ON DELETE CASCADE`), `set_code` (lowercase, shown uppercase),
`set_name`, `collector_number` (text: "51a", "263★"), `lang`, `released_at`, `rarity`,
`finishes`, `usd`, `usd_foil`, `usd_etched`, `image_uris`; unique on
`(set_code, collector_number)`.

`inventory_items` (built in 4c-1; `db/schema.sql` has the definition): one row per user,
printing, finish, condition and language, with `quantity`, `added_at`, `updated_at`. The
database itself checks every value: finish `nonfoil | foil | etched`, condition
`NM | LP | MP | HP | DMG`, the language list below, quantity 1 to 100,000. `scryfall_id`
references `printings` with `ON DELETE RESTRICT`.

- Adding copies is an upsert that increments `quantity`; removing the last copy deletes the row.
  Removing more than you own is refused (409), never clamped. Adding a finish the printing
  was never made in (a foil of a nonfoil-only printing) is 422.
- Limits per player: 20,000 entries and 100,000 copies per entry (`MAX_ROWS_PER_USER`,
  `MAX_QUANTITY`), so one account cannot fill the free database.
- Value uses the price for the entry's finish (`usd`, `usd_foil` or `usd_etched`); entries
  with no price (Alpha Black Lotus has none on Scryfall) count in `unpriced_entries`, never
  as $0.
- **Language is recorded by the player, not looked up (decided 2026-12-15).** `default_cards`
  holds English printings only (plus cards printed in just one other language), so
  `printings` has one row per set code and collector number, and a French copy points at
  that same row with `language = 'fr'`. Codes are Scryfall's (`en, es, fr, de, it, pt, ja,
  ko, ru, zhs, zht, he, la, grc, ar, sa, ph, qya, tlh`; Quenya and Klingon exist in the
  data), checked by the API and by the database, not trusted from input.
  Known limit: prices and images shown are the English printing's; a foreign copy can be
  worth more or less. Reading Scryfall's all-languages file instead (several times larger)
  is the upgrade path if per-language prices or art ever matter.
- Per-card totals ("do I own Sol Ring?") join `inventory_items -> printings -> cards`.
- `printings` is filled by the existing price pass, which already streams `default_cards`
  (every printing); no new download. Same skip rules as the price pass.
- **Owned printings survive Scryfall removals (decided 2026-12-15).** The sync never deletes
  something a player owns: a printing gone from Scryfall's file is kept while anyone owns a
  copy (`sync_runs` logs `kept_owned`), and so is its card (`prune_missing` skips it). When
  Scryfall reissues a printing under a new id with the same set and number, owned copies
  move to the new id and the old row is deleted (`moved`). This works because the
  set-and-number uniqueness is a `DEFERRABLE INITIALLY DEFERRED` constraint, checked at
  commit, so the sync can insert the new row before deleting the old. `RESTRICT` stays as
  the last line of defense: any other delete of an owned printing fails.
- CSV/Excel import reuses the decklist parser's name resolution, plus set code and collector
  number when the file has them; unresolved rows are reported, never guessed.
- Decks saved in `localStorage` are offered for import on first sign-in.

**Least privilege and account deletion (4c-2, `db/schema.sql`).**

- The deployed backend logs in as `mtg_app`, never as the database owner. `mtg_app` may
  read and write our four tables (and make the temporary tables the sync uses) and nothing
  else, so on Supabase it cannot read emails or touch accounts in the `auth` schema.
- Row-level security is on for our four tables, locally and on Supabase (which this project
  set to enable it on every new table; without a policy `mtg_app` would see empty tables).
  `mtg_app` has one allow-all policy, since the backend filters by user in SQL; the owner
  bypasses RLS; Supabase's `anon` and `authenticated` roles have no policy and see nothing.
- Deleting an account is the one privileged act: `app_private.delete_account(user_id)`, a
  `SECURITY DEFINER` function owned by the schema owner, with a fixed `search_path` (so a
  caller's look-alike objects cannot run with its rights). It deletes that user's collection
  and, where `auth.users` exists, the user row (Supabase cascades sessions and identities).
  Only `mtg_app` may call it: `PUBLIC`, and Supabase's `anon` and `authenticated` roles, are
  revoked, and `app_private` is not a schema Supabase's Data API exposes.
- Why not Supabase's secret key: it would be a second master key on the server, able to
  create users and mint sign-in links for any of them (account takeover). The database
  route adds no secret beyond the database login the server needs anyway.
- Cost: it relies on Supabase's internal `auth.users` table. One function, and a `--live`
  check at deployment, keep that contained.
- Known limit: Supabase tokens are checked locally, so a deleted user's token stays valid
  until it expires (an hour at most). The frontend signs out at once; a hostile client
  could still add collection rows for the deleted ID in that hour (orphans no one can see).
  If that ever matters: shorten the token lifetime, or check `auth.users` on writes.
- **Phase 6 steps:** run `db/schema.sql` as the owner, then `ALTER ROLE mtg_app LOGIN
  PASSWORD '<new secret>'` once, by hand; the backend's `DATABASE_URL` uses `mtg_app`
  (through the Session pooler). Locally everything still runs as the owner `mtg`.

### Daily sync (Phase 6, `.github/workflows/sync_scryfall.yml`)

- Runs daily at 10:17 UTC, and on demand (Actions tab, "Run workflow", optional force).
  Steps: install with `uv sync --frozen`, run `scripts/ingest_scryfall.py`, then the real-data
  checks (`pytest --live tests/test_live_data.py`) with `LIVE_DB_REQUIRED=1`, so an
  unreachable database fails the job instead of skipping. A failed scheduled run emails the
  repo owner (GitHub's default).
- One secret: `SYNC_DATABASE_URL`, the restricted `mtg_app` login through Supabase's Session
  pooler (GitHub's runners need IPv4). Never the owner login. `permissions: contents: read`;
  checkout keeps no token; one run at a time, never cancelled mid-transaction. Third-party
  actions are pinned to full commit SHAs with the version in a comment, so a moved tag
  cannot run new code in a job that holds the secret; upgrade by looking up the new SHA.
- Unchanged Scryfall files mean a ~5 second run that does nothing. A full sync is about a
  minute. Scryfall is free; GitHub Actions is free on public repos and well inside the free
  minutes on private ones.
- GitHub disables scheduled workflows in a repo with no activity for 60 days; re-enable on
  the Actions tab. The daily writes should also keep the free Supabase project from pausing
  for inactivity; confirm once it has run a week.
- **Space alarm.** Supabase's free plan allows 500 MB. Every sync logs `database size: N MB`
  (the trend is in the job's log), and the live check `test_database_has_room_to_grow` fails
  the job, so GitHub emails, once the database passes 400 MB (`DB_SIZE_ALERT_MB`). Estimate,
  2026-12-16: cards and printings level off around 250 MB and then grow about 15 MB a year;
  collections take roughly 250 bytes per entry, so the rest fits several hundred keen
  collectors or a few thousand casual ones. Local size that day: 212 MB.
- `GET /health` returns 200 `{"status": "ok", "database": "up"}` only if the database answers
  within 2 s, else 503 with no detail; for the host's uptime checks (Phase 6 deployment).

**One-time setup (by hand; needs passwords, so not automated):**

1. Add `SUPABASE_POOLER_HOST` to `.env` (see `.env.example`). Then apply the schema as the
   owner, from the repo root; `scripts/supabase_psql.sh` asks for the owner password:
   ```bash
   scripts/supabase_psql.sh < db/schema.sql
   ```
   Re-running it is safe (the schema is idempotent).
2. Give `mtg_app` its login: run `scripts/supabase_psql.sh` with no input, then at the prompt
   `\password mtg_app` (asks twice; use letters and digits only, so the URL needs no
   encoding; save it in the password manager first), `ALTER ROLE mtg_app LOGIN;`, `\q`.
   Not in the SQL Editor: it keeps query history. To check the new login:
   `SUPABASE_DB_ROLE=mtg_app scripts/supabase_psql.sh`.
3. Add the repository secret `SYNC_DATABASE_URL` (GitHub: Settings, Secrets and variables,
   Actions) = `postgresql://mtg_app.<ref>:<password>@<pooler-host>:5432/postgres?sslmode=require`.
4. Actions tab, `sync_scryfall`, "Run workflow" with force on. The first run loads all 35,000
   cards and 101,000 printings; the live checks then confirm the hosted copy.

### Deployment (Google Cloud Run)

The API runs as one container on Cloud Run in `us-east4` (Virginia, next to Supabase's
`us-east-1`), at https://mtg-api-pqmvny52hq-uk.a.run.app until a custom domain is added.

- **Container** (`Dockerfile`, `.dockerignore`): Python 3.13 slim, dependencies from
  `uv.lock` only, no uv or build tools in the final image, runs as a non-root user. Base
  images are pinned by digest. uvicorn runs with `--proxy-headers`, so the HTTPS rule sees
  the original scheme; Cloud Run takes traffic only from Google's front end, which ends TLS.
- **Settings**: `REQUIRE_HTTPS=true`; `TRUSTED_CLIENT_IP_HEADER=x-forwarded-for` (Google
  appends the client's address last; `limits.client_ip` reads the last entry, so whatever a
  client puts earlier in the header is ignored); `SUPABASE_URL`; `DATABASE_URL` from Secret
  Manager (the restricted `mtg_app` login through the Session pooler).
- **Scaling**: 0 to 1 instances. Zero when idle (free; the first request after a quiet
  spell waits a few seconds). At most one, because the rate limiter and audit cache live in
  memory; raise it only after moving them to a shared store. 1 CPU, 512 MiB, billed only
  while handling requests, 40 concurrent requests, 20-minute request timeout (the upgrade
  agent's worst case is 8 Claude calls of up to 2 minutes, plus an audit).
- **Infrastructure as code** (`infra/`, Terraform, Google provider 7.x, state in a Cloud
  Storage bucket): the service, the image registry (keeps the 5 newest images, inside the
  0.5 GB free storage), the secret (empty; its value is added by hand, so it is never in
  Terraform state), two service accounts, keyless deploy access, and a $5 budget alert
  (alerts at 50%, 90%, 100% and forecast 100%; Google has no hard cap). The deploy workflow
  owns the running image; Terraform ignores it, so an apply never rolls the service back.
- **Least privilege.** The runtime account can read its one secret, nothing else. The
  deployer can push to the one registry, update the one service, and run it as the runtime
  account; it cannot read the secret or change permissions.
- **Keyless deploys** (`.github/workflows/deploy_api.yml`): on a push to `main` that
  touches the API (or by hand), a test job (ruff, then pytest against a throwaway Postgres
  17) gates a deploy job that logs in to Google with GitHub's short-lived OIDC token
  (Workload Identity Federation), builds, pushes, deploys by image digest, and fails unless
  `/health` answers 200. Google accepts the token only from this repository, matched by its
  numeric ID, and only from `refs/heads/main`. No Google key exists anywhere. Actions are
  pinned to commit SHAs, as in the sync job. Its four settings are repository *variables*,
  not secrets: none grants anything by itself.
- **Free allowance** (checked 2026-12-18 on Google's pricing pages; per billing account,
  monthly): Cloud Run 180,000 vCPU-seconds, 360,000 GiB-seconds and 2 million requests;
  Artifact Registry 0.5 GB; Secret Manager 6 secret versions and 10,000 reads.
- Google requires hyphens, not underscores, in service, account, registry and pool names
  (`mtg-api`, `mtg-deployer`); the secret is `mtg_database_url`.

**One-time setup (by hand; needs sign-in and billing, so not automated):**

1. Install the tools: `brew install --cask gcloud-cli`, then
   `brew tap hashicorp/tap && brew install hashicorp/tap/terraform`.
2. In the Google Cloud console, create a project and link a billing account (the free
   allowance still needs one). Then sign in on this machine:
   `gcloud auth login`, `gcloud auth application-default login`, and
   `gcloud config set project <project-id>`, and
   `gcloud auth application-default set-quota-project <project-id>`.
3. Turn on the two APIs Terraform needs before it can read the project, then make the
   state bucket once, private and versioned:
   ```bash
   gcloud services enable cloudresourcemanager.googleapis.com serviceusage.googleapis.com
   gcloud storage buckets create gs://<project-id>-tfstate --location=us-east4 --uniform-bucket-level-access --public-access-prevention
   gcloud storage buckets update gs://<project-id>-tfstate --versioning
   ```
4. In `infra/`: copy `terraform.tfvars.example` to `terraform.tfvars` (git-ignored) and
   fill it in, then create the secret first, because the service will not start without a
   value in it:
   ```bash
   terraform init -backend-config="bucket=<project-id>-tfstate"
   terraform apply -target=google_secret_manager_secret.database_url
   ```
5. Add the database URL (same form as the sync job's `SYNC_DATABASE_URL`). Typed at a
   hidden prompt, so it lands in no file and no shell history:
   ```bash
   read -rs "url?Database URL: " && printf %s "$url" | gcloud secrets versions add mtg_database_url --data-file=- && unset url
   ```
6. `terraform apply` for the rest; it starts Google's placeholder image, so the service
   exists before the first real deploy.
7. Copy `terraform output github_variables` into the repository's Actions variables
   (Settings, Secrets and variables, Actions, Variables; or `gh variable set`).
8. Actions tab, `deploy_api`, "Run workflow" on `main`. It prints the URL when healthy.

A remote MCP server (Streamable HTTP transport) mounted at `/mcp` on the same FastAPI app,
built with the official `mcp` Python SDK in stateless mode. A player adds the URL as a custom
connector in their Claude app; nothing is installed on their machine. A local (stdio) server
is out of scope: it would make every player clone the repo and run Python.

**It never calls Claude and never sees a key.** No `X-Provider-Key`, no `services/llm/` import;
the player's Claude app is the model. The tools are thin wrappers over services that already
exist, so the web API and MCP share one implementation and one test suite of rules.

Tools (read-only; JSON results; same input limits as the deck routes):

| Tool | Wraps | Auth |
|---|---|---|
| `search_cards` | `services/search.py`; format, identity, budget and exclusions are arguments here, since there is no server-side deck | none |
| `get_cards` | `lookup_cards` + `resolve_entries`: exact names to oracle text, legality, price | none |
| `check_deck` | `check_decklist`: parse, resolve, validate, stats | none |
| `check_changes` | `check_suggestions` (no LLM): a deck plus proposed adds and cuts; returns what passes, what is dropped and why, and the resulting deck's issues | none |
| `get_my_decks`, `get_my_collection` | Phase 4 tables, filtered by the user ID from the verified token | OAuth |

**The guarantee changes.** In our own app the server checks every suggestion before the player
sees it. Here the player's Claude writes the final answer and we cannot force a check on it, so
"never invents cards" becomes a strong habit, not a guarantee. Mitigations: the server's
instructions and every tool description say to propose changes only through `check_changes`
and to name only cards our tools returned; `check_changes` results are written to be quoted
as-is. The site keeps the hard guarantee; the docs for the connector say so plainly.

**Rate limits are not per IP here.** Custom connector traffic from claude.ai arrives from
Anthropic's servers, not the player's machine, so a per-IP limit would throttle every player
together. Public tools get a generous global ceiling plus a per-MCP-session limit; the
personal tools limit per authenticated user. Revisit once real traffic shapes are known.

**Auth for personal tools** follows the MCP authorization spec (OAuth 2.1): the server
publishes protected-resource metadata pointing at our auth provider (Phase 4), and the
player's Claude app runs the sign-in. The user-ID-from-token-only rule applies unchanged.
Until Phase 4 ships, only the public tools exist.

Open questions for build time:
- Which Claude plans allow custom connectors, and any review step for listing in a
  connector directory; check Anthropic's current docs, not memory.
- Whether the auth provider chosen in Phase 4 can act as the OAuth authorization server
  for MCP directly, or needs a thin adapter.

Launch checklist additions: the endpoint is HTTPS only (same rule as the AI routes); tool
errors never echo input; a test drives every tool through an in-process MCP client; a
`--live` test runs `search_cards` and `check_changes` against the real data.

## Repository layout (target)

```
.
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
│   │   ├── services/        # search_cards, deck_validation, llm/ (Claude on the user's key)
│   │   ├── api/             # deck routes
│   │   └── mcp/             # Phase 7: hosted MCP server, mounted at /mcp
│   └── tests/               # pytest; fixtures are tiny curated JSON, never bulk dumps
├── scripts/ingest_scryfall.py
├── frontend/                # Next.js (TS + Tailwind)
├── Dockerfile               # the API image for Cloud Run
├── infra/                   # Terraform: Cloud Run, registry, secret, keyless deploys, budget
└── .github/workflows/       # sync_scryfall.yml (daily data), deploy_api.yml (test + deploy)
```

## Conventions

- Python 3.13, `uv` for deps, `ruff` for lint/format, type hints everywhere, `pytest`.
- DB access: psycopg3 with raw, parameterized SQL for hot paths (search, upsert);
  SQLAlchemy Core is acceptable elsewhere. Never f-string user input into SQL.
- All config from environment (`.env` locally, GitHub Secrets in CI). Never hardcode keys.
- Filenames use underscores (`ingest_scryfall.py`, `deck_viewer.tsx`), no hyphens or camelCase.
  Exception: files whose names are fixed by a tool (`docker-compose.yml`, `package.json`,
  `Dockerfile`, Terraform's `main.tf`), and cloud resource names where Google allows only
  hyphens (`mtg-api`).
- No em dashes anywhere (code, comments, docs, commit messages).
- LLM outputs are untrusted: parse with Pydantic, validate, and drop what fails.
- Tests for anything deterministic (parser, validator, hashing, field mapping) before wiring LLMs.
- Never commit data: bulk JSON, DB dumps, `.env`. The `.gitignore` blocks `*.json` by default and
  re-includes only named config files; add new exceptions there deliberately.

## Local dev

```bash
cp .env.example .env          # DATABASE_URL, plus SUPABASE_URL for sign-in; no API keys
docker compose up -d          # Postgres 17 on localhost:5433, schema auto-applied
docker compose down -v        # wipe the DB volume (schema reapplies on next up)

uv sync --project backend                                        # install Python deps
uv run --project backend python scripts/ingest_scryfall.py       # delta sync + price pass
uv run --project backend python scripts/ingest_scryfall.py --force --skip-prices  # no prices/printings
uv run --project backend python scripts/ingest_scryfall.py --allow-mass-removal  # after checking a refused run

scripts/dev_server.sh          # database up if needed, then the API on :8010 with --reload
                               # (MTG_API_PORT=8020 for another port; Ctrl+C stops the API)
uv run --project backend uvicorn app.main:app --app-dir backend --port 8010 --reload  # same, by hand
#   -> http://localhost:8010 is a throwaway card browser (dev tool, replaced by frontend/ in Phase 5)
#   -> http://localhost:8010/docs is the auto-generated API explorer; to try the AI routes,
#      put your own Anthropic key in the X-Provider-Key header (it is never stored)

cd backend && uv run pytest      # DB tests use <db>_test next to DATABASE_URL; skipped if DB is down
cd backend && uv run pytest --live   # also checks the real ingested DB (read-only); after ingests
cd backend && uv run pytest --live --cov=app --cov-report=term-missing   # 99% on 2026-12-15
cd backend && uv run ruff check . ../scripts && uv run ruff format . ../scripts
```

Test suites (`backend/tests/`):

| File | Covers | Needs |
|---|---|---|
| `test_scryfall_mapping.py` | field mapping, hashing, skip rules | nothing |
| `test_config.py` | Claude model tiers: defaults and per-tier env overrides | nothing |
| `test_audit.py` | audit stats, deck hash, card-name cleaning, cache LRU and expiry | nothing |
| `test_limits.py` | rate-limit windows, buckets, memory sweep | nothing |
| `test_suggestion_check.py` | every rule for suggested adds and cuts, budget, validator re-check loop | nothing |
| `test_suggest_api.py` | `/deck/suggest` end to end: real searches with server filters, loop cap and forced final round, bad tool calls, audit reuse, failures, sentinel key | test DB |
| `test_deck_api.py` | `/deck/validate`, `/deck/analyze` with Anthropic faked at HTTP: key rules, no fallback, sentinel never logged, every failure mapping, limits (X-Forwarded-For read from the right), HTTPS | test DB |
| `test_decklist_parser.py` | every decklist format, sections, errors | nothing |
| `test_validator.py` | name resolution and every format rule, hand-built cards | nothing |
| `test_ingest_db.py` | upsert, errata detection, pruning, price pass, printings sync (resync, prune guard, renumbering, cascade), owned printings kept, copies moved to reissued printings | test DB |
| `test_printings_api.py` | `/api/printings` lookup, a card's printings, 404s, 422s, rate limit | test DB |
| `test_auth.py` | every token rule, forged and tampered tokens, `alg: none`, HS256 key confusion, key caching, rotation, refetch cap, Supabase down (keys made in the test, `fake_supabase.py`) | nothing |
| `test_account_api.py` | `/api/me`: user from the token only, 401/503, HTTPS, rate limit, tokens never logged, docs Authorize box | test DB |
| `test_privileges.py` | as `mtg_app`: cannot read or delete Supabase users, can do its own work (sync included), can call `delete_account`; other roles cannot; the function's `search_path` is pinned; deleting removes only that user and their sessions | test DB |
| `test_inventory_api.py` | collection routes with two signed-in players: add, remove, limits, values, search, paging, per-card holdings, delete-all, isolation between players | test DB |
| `test_ingest_cli.py` | the ingest script end to end with Scryfall faked over HTTP; real cards shown by a memorabilia printing kept; mass-removal refusal and override, database size logged every run | test DB |
| `test_deck_validation_db.py` | name lookup SQL, parse -> resolve -> validate | test DB |
| `test_search.py` | query syntax, all vs target, name weighting, every filter, bad input | test DB |
| `test_api.py` | every `/api/cards` filter, sort, page, 422, injection, `/health` (database up and down), `/` | test DB |
| `test_live_data.py` | real Scryfall data: meld, basics, names, search finds the staples, printings (count, unique codes, cheapest price), cards shown by memorabilia printings present, memorabilia-only objects absent, database under the size alarm; `LIVE_DB_REQUIRED=1` turns an unreachable DB into a failure | `--live` |
| `test_repo_hygiene.py` | no `"name 2.py"` duplicates (sync-service leftovers) in `app/`, `tests/` or `scripts/` | nothing |

A `--live` failure after an ingest usually means Scryfall's data changed shape (as the
`prepare` layout did); fix the code, then add a hand-built unit test for the new case.

**Keep the repo out of iCloud.** Since 2026-12-16 it lives at
`~/Developer/projects/mtg_deckbuilder`, which iCloud does not sync. Until then it sat in
`~/Documents` under iCloud's "Desktop & Documents" sync, which cost two days of oddities:
iCloud marked files in `.venv` hidden and "dataless" (Python 3.13+ skips hidden `.pth`
files, breaking uv's editable install), and left `"name 2.py"` copies whenever git rewrote a
file (14 on 2026-12-15, which pytest silently ran as 73 extra tests; one duplicate folder
imported as an empty package and broke Starlette's test client). The `.venv.nosync` symlink
workaround is gone; `backend/.venv` is a normal uv environment again (`uv sync --project
backend`). `test_repo_hygiene.py` stays as a guard: it fails, listing any `"name 2.py"` copy
in `app/`, `tests/` or `scripts/`; check each against its original (`git hash-object`)
before deleting. `scripts/` still puts `backend/` on `sys.path` itself.

Test fixtures live in `backend/tests/scryfall_samples.py` as Python dicts (not JSON). Escape
Scryfall's em dashes in type lines are built from `DASH = chr(0x2014)` (ruff format rewrote
`\u2014` escapes into literal em dashes, which breaks the house rule).
