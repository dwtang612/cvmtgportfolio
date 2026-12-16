-- MTG AI Deckbuilder schema
-- Loaded automatically by docker-compose on first boot (docker-entrypoint-initdb.d).
-- Idempotent: safe to re-run against an existing database (Supabase/Neon).
-- Plain Postgres 17: no extensions needed.

-- ---------------------------------------------------------------
-- cards: one row per Oracle card (Scryfall oracle_cards bulk file).
-- Printings are deliberately out of scope; prices come from the
-- representative printing Scryfall picks for oracle_cards.
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS cards (
    oracle_id        UUID PRIMARY KEY,
    name             TEXT        NOT NULL,          -- full name, "A // B" for multi-face
    face_names       TEXT[]      NOT NULL DEFAULT '{}', -- ["A", "B"]; lets "1 Delver of Secrets" resolve
    layout           TEXT        NOT NULL,          -- normal, transform, modal_dfc, split, adventure, ...
    mana_cost        TEXT,                          -- front face cost for DFCs, joined for split cards
    cmc              NUMERIC(9,1) NOT NULL DEFAULT 0, -- numeric: half CMC Un-cards; Gleemax is 1000000
    type_line        TEXT        NOT NULL,
    oracle_text      TEXT,                          -- faces joined with "\n//\n" when top level is null
    card_faces       JSONB,                         -- [{name, mana_cost, type_line, oracle_text, power, toughness, loyalty}]
    colors           TEXT[]      NOT NULL DEFAULT '{}',
    color_identity   TEXT[]      NOT NULL DEFAULT '{}', -- subset of {W,U,B,R,G}; [] = colorless
    keywords         TEXT[]      NOT NULL DEFAULT '{}',
    produced_mana    TEXT[]      NOT NULL DEFAULT '{}', -- for ramp / mana-base analysis
    power            TEXT,                          -- text: "*", "1+*"
    toughness        TEXT,
    loyalty          TEXT,
    legalities       JSONB       NOT NULL DEFAULT '{}', -- {"commander": "legal", "modern": "not_legal", ...}
    game_changer     BOOLEAN     NOT NULL DEFAULT FALSE, -- Commander bracket "Game Changers" list
    edhrec_rank      INTEGER,
    prices_usd       NUMERIC(10,2),                 -- nonfoil USD; falls back to usd_foil/usd_etched
    image_uris       JSONB,                         -- {"small","normal","large","art_crop"} or {"faces":[{...},{...}]}
    scryfall_uri     TEXT,

    -- Rules-text change detection: sha256 of name | mana_cost | type_line |
    -- oracle_text only. Prices and legalities change daily and are excluded, so
    -- a changed hash means errata or a reprinted text (e.g. to invalidate caches).
    content_hash     CHAR(64)    NOT NULL,

    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Exact-name lookup for the validator and decklist parser (case-insensitive).
CREATE INDEX IF NOT EXISTS cards_name_lower_idx ON cards (lower(name));
CREATE INDEX IF NOT EXISTS cards_face_names_idx ON cards USING GIN (face_names);

-- Filters for card search (format, color identity, mana value, price).
CREATE INDEX IF NOT EXISTS cards_color_identity_idx ON cards USING GIN (color_identity); -- supports <@ (subset)
CREATE INDEX IF NOT EXISTS cards_legalities_idx     ON cards USING GIN (legalities jsonb_path_ops); -- supports @>
CREATE INDEX IF NOT EXISTS cards_cmc_idx            ON cards (cmc);
CREATE INDEX IF NOT EXISTS cards_prices_usd_idx     ON cards (prices_usd);

-- Full-text search (search_cards). Postgres's 'english' setup drops stop words such as
-- all, each, you, not, other, which carry the meaning in Magic ("destroy ALL creatures" vs
-- "destroy TARGET creature", "EACH opponent", "you control", "can't"). mtg_english keeps
-- English stemming (creatures ~ creature) and drops no words.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_ts_dict WHERE dictname = 'english_stem_all_words') THEN
        CREATE TEXT SEARCH DICTIONARY english_stem_all_words (TEMPLATE = snowball, LANGUAGE = english);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_ts_config WHERE cfgname = 'mtg_english') THEN
        CREATE TEXT SEARCH CONFIGURATION mtg_english (COPY = english);
        ALTER TEXT SEARCH CONFIGURATION mtg_english
            ALTER MAPPING FOR asciiword, asciihword, hword_asciipart, word, hword, hword_part
            WITH english_stem_all_words;
    END IF;
END
$$;

-- Generated, so Postgres keeps it in step with the text on every insert/update.
-- Weights rank name hits over type line over rules text.
ALTER TABLE cards ADD COLUMN IF NOT EXISTS search_tsv tsvector GENERATED ALWAYS AS (
    setweight(to_tsvector('mtg_english', name), 'A')
    || setweight(to_tsvector('mtg_english', type_line), 'B')
    || setweight(to_tsvector('mtg_english', coalesce(oracle_text, '')), 'C')
) STORED;
CREATE INDEX IF NOT EXISTS cards_search_tsv_idx ON cards USING GIN (search_tsv);

-- Removed Dec 2026 with Gemini embeddings (Claude BYOK is the only AI; search is
-- full-text). Dropping the columns also drops their indexes.
ALTER TABLE cards DROP COLUMN IF EXISTS embedding;
ALTER TABLE cards DROP COLUMN IF EXISTS embedding_model;
ALTER TABLE cards DROP COLUMN IF EXISTS embedded_at;
DROP EXTENSION IF EXISTS vector;

-- Keep updated_at honest on every upsert.
CREATE OR REPLACE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS cards_set_updated_at ON cards;
CREATE TRIGGER cards_set_updated_at
    BEFORE UPDATE ON cards
    FOR EACH ROW EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------
-- sync_runs: audit trail for each ingestion run (local or GitHub Actions).
-- ---------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sync_runs (
    id               BIGSERIAL PRIMARY KEY,
    started_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at      TIMESTAMPTZ,
    status           TEXT        NOT NULL DEFAULT 'running', -- running | success | failed
    bulk_updated_at  TIMESTAMPTZ,                -- Scryfall's updated_at for the file we pulled
    cards_seen       INTEGER     NOT NULL DEFAULT 0,
    cards_inserted   INTEGER     NOT NULL DEFAULT 0,
    cards_updated    INTEGER     NOT NULL DEFAULT 0,  -- content_hash changed (rules text)
    cards_removed    INTEGER     NOT NULL DEFAULT 0,  -- pruned: gone from the bulk file
    error            TEXT
);

-- Columns added after first release (CREATE TABLE IF NOT EXISTS will not add them).
ALTER TABLE sync_runs ADD COLUMN IF NOT EXISTS cards_removed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sync_runs ADD COLUMN IF NOT EXISTS printings_seen INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sync_runs ADD COLUMN IF NOT EXISTS printings_removed INTEGER NOT NULL DEFAULT 0;

-- One row per real paper printing (Phase 4), from default_cards by the price pass, with the
-- same skip rules (no digital, oversized, gold-bordered or non-game printings). `cards` stays
-- one row per Oracle card; decks and search use oracle_id, inventory uses scryfall_id.
CREATE TABLE IF NOT EXISTS printings (
    scryfall_id      UUID PRIMARY KEY,
    -- CASCADE: a pruned card takes its printings along. inventory_items (Phase 4c) will
    -- reference printings with RESTRICT, so pruning can never silently delete a collection.
    oracle_id        UUID        NOT NULL REFERENCES cards (oracle_id) ON DELETE CASCADE,
    set_code         TEXT        NOT NULL,          -- lowercase as Scryfall ("c21"); shown "C21"
    set_name         TEXT        NOT NULL,
    collector_number TEXT        NOT NULL,          -- text: "263", "12a", "★"
    lang             TEXT        NOT NULL,          -- "en"; a few cards exist only in another language
    released_at      DATE,
    rarity           TEXT,
    finishes         TEXT[]      NOT NULL DEFAULT '{}', -- nonfoil, foil, etched
    usd              NUMERIC(10,2),
    usd_foil         NUMERIC(10,2),
    usd_etched       NUMERIC(10,2),
    image_uris       JSONB,                         -- same shape as cards.image_uris
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- "C21 263" names exactly one printing (unique across all 101,255 on 2026-12-15). A deferred
-- constraint, checked at commit: when Scryfall reissues a printing under a new id, the sync
-- inserts the new row, moves owned copies to it, then deletes the old one, all in one
-- transaction (4c).
DROP INDEX IF EXISTS printings_set_number_idx;
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'printings_set_number_key') THEN
        ALTER TABLE printings ADD CONSTRAINT printings_set_number_key
            UNIQUE (set_code, collector_number) DEFERRABLE INITIALLY DEFERRED;
    END IF;
END
$$;
CREATE INDEX IF NOT EXISTS printings_oracle_id_idx ON printings (oracle_id);
ALTER TABLE sync_runs DROP COLUMN IF EXISTS cards_embedded;

-- A player's collection (Phase 4c): copies of printings. user_id is the Supabase user ID from
-- the verified sign-in token, never from request input. One row per printing, finish,
-- condition and language; adding copies increments quantity, removing the last deletes it.
CREATE TABLE IF NOT EXISTS inventory_items (
    user_id      UUID        NOT NULL,
    -- RESTRICT: nothing may delete a printing someone owns. The sync keeps owned printings
    -- Scryfall dropped, and moves copies when Scryfall reissues one under a new id.
    scryfall_id  UUID        NOT NULL REFERENCES printings (scryfall_id) ON DELETE RESTRICT,
    finish       TEXT        NOT NULL CHECK (finish IN ('nonfoil', 'foil', 'etched')),
    condition    TEXT        NOT NULL DEFAULT 'NM' CHECK (condition IN ('NM', 'LP', 'MP', 'HP', 'DMG')),
    -- Scryfall's language codes, recorded by the player (default_cards is English-only).
    language     TEXT        NOT NULL DEFAULT 'en' CHECK (language IN (
                     'en', 'es', 'fr', 'de', 'it', 'pt', 'ja', 'ko', 'ru', 'zhs', 'zht',
                     'he', 'la', 'grc', 'ar', 'sa', 'ph', 'qya', 'tlh')),
    quantity     INTEGER     NOT NULL CHECK (quantity > 0 AND quantity <= 100000),
    added_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, scryfall_id, finish, condition, language)
);

CREATE INDEX IF NOT EXISTS inventory_items_scryfall_id_idx ON inventory_items (scryfall_id);

-- ---------------------------------------------------------------- least privilege (Phase 4c)
-- The deployed backend logs in as mtg_app, never as the database owner. mtg_app can use our
-- own tables and nothing else: on Supabase it cannot read or change Supabase's auth schema
-- (users, emails, sessions). Created without login here; at deployment (Phase 6) it gets a
-- password once, by hand: ALTER ROLE mtg_app LOGIN PASSWORD '...'. Locally the owner role
-- is used as before.
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mtg_app') THEN
        CREATE ROLE mtg_app NOLOGIN;
    END IF;
END
$$;

GRANT USAGE ON SCHEMA public TO mtg_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON cards, printings, inventory_items, sync_runs TO mtg_app;
GRANT USAGE, SELECT ON SEQUENCE sync_runs_id_seq TO mtg_app;

-- Row-level security on, here and on Supabase alike (where this project also turns it on for
-- every new table): the owner bypasses it, mtg_app gets one allow-all policy (the backend
-- filters by user in SQL), and Supabase's API roles (anon, authenticated) get none, so they
-- see nothing even if the Data API is ever switched back on.
DO $$
DECLARE
    t TEXT;
BEGIN
    FOREACH t IN ARRAY ARRAY['cards', 'printings', 'inventory_items', 'sync_runs'] LOOP
        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS mtg_app_all ON %I', t);
        EXECUTE format(
            'CREATE POLICY mtg_app_all ON %I FOR ALL TO mtg_app USING (true) WITH CHECK (true)', t
        );
    END LOOP;
END
$$;
DO $$
BEGIN
    -- the ingest sync stages rows in temporary tables
    EXECUTE format('GRANT TEMPORARY ON DATABASE %I TO mtg_app', current_database());
END
$$;

-- Deleting an account: the one privileged act the backend needs. A SECURITY DEFINER function
-- runs as its owner (who may delete from auth.users on Supabase), but does exactly one thing
-- for exactly one user ID, which the backend takes from the verified sign-in token. It lives
-- in a schema of its own, never exposed by Supabase's Data API, and only mtg_app (and the
-- owner) may call it. Where there is no auth.users (local Postgres), only our rows go.
CREATE SCHEMA IF NOT EXISTS app_private;
REVOKE ALL ON SCHEMA app_private FROM PUBLIC;
GRANT USAGE ON SCHEMA app_private TO mtg_app;

CREATE OR REPLACE FUNCTION app_private.delete_account(target UUID)
RETURNS TABLE (deleted_entries INTEGER, account_deleted BOOLEAN)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $$
DECLARE
    entries INTEGER;
    accounts INTEGER := 0;
BEGIN
    IF target IS NULL THEN
        RAISE EXCEPTION 'target user id is required';
    END IF;
    DELETE FROM public.inventory_items WHERE user_id = target;
    GET DIAGNOSTICS entries = ROW_COUNT;
    IF to_regclass('auth.users') IS NOT NULL THEN
        -- Supabase removes the user's sessions and identities with it (foreign keys)
        EXECUTE 'DELETE FROM auth.users WHERE id = $1' USING target;
        GET DIAGNOSTICS accounts = ROW_COUNT;
    END IF;
    RETURN QUERY SELECT entries, accounts > 0;
END
$$;

REVOKE ALL ON FUNCTION app_private.delete_account(UUID) FROM PUBLIC;
DO $$
BEGIN
    -- Supabase grants new functions to these API roles by default; take that back.
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
        REVOKE ALL ON FUNCTION app_private.delete_account(UUID) FROM anon;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
        REVOKE ALL ON FUNCTION app_private.delete_account(UUID) FROM authenticated;
    END IF;
END
$$;
GRANT EXECUTE ON FUNCTION app_private.delete_account(UUID) TO mtg_app;
