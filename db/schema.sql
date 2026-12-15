-- MTG AI Deckbuilder schema
-- Loaded automatically by docker-compose on first boot (docker-entrypoint-initdb.d).
-- Idempotent: safe to re-run against an existing database (Supabase/Neon).

CREATE EXTENSION IF NOT EXISTS vector;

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

    -- Delta detection. content_hash covers ONLY the text that feeds the
    -- embedding (name, mana_cost, type_line, oracle_text, faces). Prices and
    -- legalities change daily; hashing them would re-embed the whole DB.
    content_hash     CHAR(64)    NOT NULL,
    embedding        vector(768),
    embedding_model  TEXT,                          -- which model produced the vector
    embedded_at      TIMESTAMPTZ,

    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Exact-name lookup for the validator and decklist parser (case-insensitive).
CREATE INDEX IF NOT EXISTS cards_name_lower_idx ON cards (lower(name));
CREATE INDEX IF NOT EXISTS cards_face_names_idx ON cards USING GIN (face_names);

-- Pre-filters applied BEFORE vector similarity.
CREATE INDEX IF NOT EXISTS cards_color_identity_idx ON cards USING GIN (color_identity); -- supports <@ (subset)
CREATE INDEX IF NOT EXISTS cards_legalities_idx     ON cards USING GIN (legalities jsonb_path_ops); -- supports @>
CREATE INDEX IF NOT EXISTS cards_cmc_idx            ON cards (cmc);
CREATE INDEX IF NOT EXISTS cards_prices_usd_idx     ON cards (prices_usd);

-- Rows still waiting for an embedding (cheap scan for the ingestion job).
CREATE INDEX IF NOT EXISTS cards_needs_embedding_idx ON cards (oracle_id) WHERE embedding IS NULL;

-- ANN index, cosine distance (<=>). With ~30k rows an exact scan after
-- filtering is also fast; HNSW matters once filters are loose.
CREATE INDEX IF NOT EXISTS cards_embedding_hnsw_idx
    ON cards USING hnsw (embedding vector_cosine_ops);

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
    cards_updated    INTEGER     NOT NULL DEFAULT 0,  -- content_hash changed (re-embedded)
    cards_embedded   INTEGER     NOT NULL DEFAULT 0,
    cards_removed    INTEGER     NOT NULL DEFAULT 0,  -- pruned: gone from the bulk file
    error            TEXT
);

-- Columns added after first release (CREATE TABLE IF NOT EXISTS will not add them).
ALTER TABLE sync_runs ADD COLUMN IF NOT EXISTS cards_removed INTEGER NOT NULL DEFAULT 0;
