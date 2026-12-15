"""Database side of ingestion: card upserts, embedding backlog, sync_runs bookkeeping."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg

from app.ingest.scryfall_mapping import CardRow, embedding_text, row_to_db_params

# prices_usd is only seeded on INSERT (representative printing); after that the cheapest-printing
# pass (apply_cheapest_prices) owns it, so the two writers never fight over the column.
# On conflict: always refresh volatile fields (legality, rank, images).
# Only when the embedding text changed do we null the vector so it gets re-embedded.
# The WHERE clause skips no-op updates so unchanged rows are not rewritten daily.
UPSERT_SQL = """
INSERT INTO cards (
    oracle_id, name, face_names, layout, mana_cost, cmc, type_line, oracle_text,
    card_faces, colors, color_identity, keywords, produced_mana, power, toughness,
    loyalty, legalities, game_changer, edhrec_rank, prices_usd, image_uris,
    scryfall_uri, content_hash
) VALUES (
    %(oracle_id)s, %(name)s, %(face_names)s, %(layout)s, %(mana_cost)s, %(cmc)s,
    %(type_line)s, %(oracle_text)s, %(card_faces)s::jsonb, %(colors)s,
    %(color_identity)s, %(keywords)s, %(produced_mana)s, %(power)s, %(toughness)s,
    %(loyalty)s, %(legalities)s::jsonb, %(game_changer)s, %(edhrec_rank)s,
    %(prices_usd)s, %(image_uris)s::jsonb, %(scryfall_uri)s, %(content_hash)s
)
ON CONFLICT (oracle_id) DO UPDATE SET
    name = EXCLUDED.name,
    face_names = EXCLUDED.face_names,
    layout = EXCLUDED.layout,
    mana_cost = EXCLUDED.mana_cost,
    cmc = EXCLUDED.cmc,
    type_line = EXCLUDED.type_line,
    oracle_text = EXCLUDED.oracle_text,
    card_faces = EXCLUDED.card_faces,
    colors = EXCLUDED.colors,
    color_identity = EXCLUDED.color_identity,
    keywords = EXCLUDED.keywords,
    produced_mana = EXCLUDED.produced_mana,
    power = EXCLUDED.power,
    toughness = EXCLUDED.toughness,
    loyalty = EXCLUDED.loyalty,
    legalities = EXCLUDED.legalities,
    game_changer = EXCLUDED.game_changer,
    edhrec_rank = EXCLUDED.edhrec_rank,
    image_uris = EXCLUDED.image_uris,
    scryfall_uri = EXCLUDED.scryfall_uri,
    content_hash = EXCLUDED.content_hash,
    embedding = CASE WHEN cards.content_hash = EXCLUDED.content_hash
                     THEN cards.embedding END,
    embedding_model = CASE WHEN cards.content_hash = EXCLUDED.content_hash
                           THEN cards.embedding_model END,
    embedded_at = CASE WHEN cards.content_hash = EXCLUDED.content_hash
                       THEN cards.embedded_at END
WHERE (
    cards.name, cards.face_names, cards.layout, cards.mana_cost, cards.cmc,
    cards.type_line, cards.oracle_text, cards.card_faces, cards.colors,
    cards.color_identity, cards.keywords, cards.produced_mana, cards.power,
    cards.toughness, cards.loyalty, cards.legalities, cards.game_changer,
    cards.edhrec_rank, cards.image_uris, cards.scryfall_uri,
    cards.content_hash
) IS DISTINCT FROM (
    EXCLUDED.name, EXCLUDED.face_names, EXCLUDED.layout, EXCLUDED.mana_cost, EXCLUDED.cmc,
    EXCLUDED.type_line, EXCLUDED.oracle_text, EXCLUDED.card_faces, EXCLUDED.colors,
    EXCLUDED.color_identity, EXCLUDED.keywords, EXCLUDED.produced_mana, EXCLUDED.power,
    EXCLUDED.toughness, EXCLUDED.loyalty, EXCLUDED.legalities, EXCLUDED.game_changer,
    EXCLUDED.edhrec_rank, EXCLUDED.image_uris, EXCLUDED.scryfall_uri,
    EXCLUDED.content_hash
)
"""


@dataclass(slots=True)
class UpsertStats:
    inserted: int = 0
    text_changed: int = 0  # existing card whose embedding text changed
    other_changed: int = 0  # prices / legality / images etc. (no re-embed)
    unchanged: int = 0
    removed: int = 0  # no longer in the Scryfall file (or now filtered out)


@dataclass(frozen=True, slots=True)
class PendingEmbedding:
    oracle_id: str
    content_hash: str
    text: str


def load_existing_hashes(conn: psycopg.Connection) -> dict[str, str]:
    with conn.cursor() as cur:
        cur.execute("SELECT oracle_id::text, content_hash FROM cards")
        return dict(cur.fetchall())


def upsert_cards(
    conn: psycopg.Connection, rows: Sequence[CardRow], existing: dict[str, str]
) -> UpsertStats:
    """Upsert a batch in one transaction. `existing` is updated in place."""
    stats = UpsertStats()
    if not rows:
        return stats
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(UPSERT_SQL, [row_to_db_params(r) for r in rows])
        # executemany does not give a per-row rowcount; classify from the hash map instead
        # and use the total rowcount to split "changed" from "unchanged".
        written = cur.rowcount
    new_rows = [r for r in rows if r.oracle_id not in existing]
    text_changed = [
        r for r in rows if r.oracle_id in existing and existing[r.oracle_id] != r.content_hash
    ]
    stats.inserted = len(new_rows)
    stats.text_changed = len(text_changed)
    if written >= 0:
        stats.other_changed = max(0, written - stats.inserted - stats.text_changed)
        stats.unchanged = len(rows) - stats.inserted - stats.text_changed - stats.other_changed
    for r in rows:
        existing[r.oracle_id] = r.content_hash
    return stats


class PruneRefused(RuntimeError):
    """The new file looks truncated; refusing to mass-delete cards."""


def prune_missing(conn: psycopg.Connection, seen_ids: set[str], min_ratio: float = 0.9) -> int:
    """Delete cards absent from a complete bulk file.

    Guarded: if the file holds fewer than `min_ratio` of the cards we already have, something is
    wrong upstream (partial download, format change) and we refuse rather than wipe the table.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cards")
        existing = cur.fetchone()[0]
    if existing and len(seen_ids) < min_ratio * existing:
        raise PruneRefused(
            f"bulk file has {len(seen_ids)} cards but DB has {existing}; refusing to prune"
        )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DELETE FROM cards WHERE oracle_id <> ALL(%s::uuid[])", (list(seen_ids),))
        return cur.rowcount


def apply_cheapest_prices(conn: psycopg.Connection, prices: dict[str, Decimal]) -> int:
    """Set prices_usd to the cheapest printing per card; only rows whose price changed."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE cheapest (oracle_id uuid PRIMARY KEY, price numeric(10,2))"
            " ON COMMIT DROP"
        )
        with cur.copy("COPY cheapest (oracle_id, price) FROM STDIN") as copy:
            for oracle_id, price in prices.items():
                copy.write_row((oracle_id, price))
        cur.execute(
            """
            UPDATE cards c SET prices_usd = t.price
            FROM cheapest t
            WHERE c.oracle_id = t.oracle_id AND c.prices_usd IS DISTINCT FROM t.price
            """
        )
        return cur.rowcount


def fetch_pending_embeddings(conn: psycopg.Connection, limit: int) -> list[PendingEmbedding]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT oracle_id::text, content_hash, name, mana_cost, type_line, oracle_text
            FROM cards
            WHERE embedding IS NULL
            ORDER BY edhrec_rank NULLS LAST, oracle_id
            LIMIT %s
            """,
            (limit,),
        )
        return [
            PendingEmbedding(oid, h, embedding_text(name, mana, type_line, text))
            for oid, h, name, mana, type_line, text in cur.fetchall()
        ]


def count_pending_embeddings(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cards WHERE embedding IS NULL")
        return cur.fetchone()[0]


def write_embeddings(
    conn: psycopg.Connection,
    items: Sequence[PendingEmbedding],
    vectors: Sequence[Sequence[float]],
    model: str,
) -> int:
    """Store vectors. The content_hash guard drops a vector if the card changed meanwhile."""
    params = [
        (_vector_literal(vec), model, item.oracle_id, item.content_hash)
        for item, vec in zip(items, vectors, strict=True)
    ]
    with conn.transaction(), conn.cursor() as cur:
        cur.executemany(
            """
            UPDATE cards
            SET embedding = %s::vector, embedding_model = %s, embedded_at = now()
            WHERE oracle_id = %s AND content_hash = %s
            """,
            params,
        )
        return cur.rowcount


def _vector_literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{x:.8g}" for x in vec) + "]"


# ---------------------------------------------------------------- sync_runs


def last_successful_bulk_timestamp(conn: psycopg.Connection) -> datetime | None:
    with conn.cursor() as cur:
        cur.execute("SELECT max(bulk_updated_at) FROM sync_runs WHERE status = 'success'")
        return cur.fetchone()[0]


def start_run(conn: psycopg.Connection, bulk_updated_at: datetime | None) -> int:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "INSERT INTO sync_runs (bulk_updated_at) VALUES (%s) RETURNING id",
            (bulk_updated_at,),
        )
        return cur.fetchone()[0]


def finish_run(
    conn: psycopg.Connection,
    run_id: int,
    *,
    status: str,
    cards_seen: int = 0,
    cards_inserted: int = 0,
    cards_updated: int = 0,
    cards_embedded: int = 0,
    cards_removed: int = 0,
    error: str | None = None,
) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_runs SET finished_at = now(), status = %s, cards_seen = %s,
                cards_inserted = %s, cards_updated = %s, cards_embedded = %s,
                cards_removed = %s, error = %s
            WHERE id = %s
            """,
            (
                status,
                cards_seen,
                cards_inserted,
                cards_updated,
                cards_embedded,
                cards_removed,
                error,
                run_id,
            ),
        )
