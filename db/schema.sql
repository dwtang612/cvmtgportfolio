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

-- "C21 263" names exactly one printing (unique across all 101,255 on 2026-12-15).
CREATE UNIQUE INDEX IF NOT EXISTS printings_set_number_idx ON printings (set_code, collector_number);
CREATE INDEX IF NOT EXISTS printings_oracle_id_idx ON printings (oracle_id);
ALTER TABLE sync_runs DROP COLUMN IF EXISTS cards_embedded;
