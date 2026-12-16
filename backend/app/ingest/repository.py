"""Database side of ingestion: card upserts, pruning, prices, printings, sync_runs."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import psycopg

from app.ingest.scryfall_mapping import CardRow, PrintingRow, row_to_db_params

# prices_usd is only seeded on INSERT (representative printing); after that the cheapest-printing
# pass (apply_cheapest_prices) owns it, so the two writers never fight over the column.
# On conflict: always refresh volatile fields (legality, rank, images).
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
    content_hash = EXCLUDED.content_hash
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
    text_changed: int = 0  # existing card whose rules text changed (errata)
    other_changed: int = 0  # legality / rank / images etc.
    unchanged: int = 0
    removed: int = 0  # no longer in the Scryfall file (or now filtered out)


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


MAX_CARDS_REMOVED_PER_RUN = 100  # a normal day removes none or a handful


def prune_missing(
    conn: psycopg.Connection,
    seen_ids: set[str],
    min_ratio: float = 0.9,
    max_removed: int | None = MAX_CARDS_REMOVED_PER_RUN,
) -> int:
    """Delete cards absent from a complete bulk file, except cards someone owns a copy of.

    Two guards, both raising PruneRefused: the file must hold `min_ratio` of current rows
    (a truncated download), and at most `max_removed` cards may go in one run (a mapping
    bug or an upstream change: on 2026-12-15 a skip rule silently dropped 244 real cards,
    under the ratio guard). `max_removed=None` (--allow-mass-removal) lifts the second.
    """
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM cards")
        existing = cur.fetchone()[0]
    if existing and len(seen_ids) < min_ratio * existing:
        raise PruneRefused(
            f"bulk file has {len(seen_ids)} cards but DB has {existing}; refusing to prune"
        )
    with conn.transaction(), conn.cursor() as cur:
        if max_removed is not None:
            cur.execute(
                "SELECT count(*), array_agg(name ORDER BY name) FILTER (WHERE true)"
                " FROM cards WHERE oracle_id <> ALL(%s::uuid[])",
                (list(seen_ids),),
            )
            count, names = cur.fetchone()
            if count > max_removed:
                raise PruneRefused(
                    f"sync would remove {count} cards (limit {max_removed}), e.g. "
                    f"{', '.join((names or [])[:5])}; check the skip rules, then rerun with "
                    "--allow-mass-removal if it is real"
                )
        cur.execute(
            """
            DELETE FROM cards c WHERE c.oracle_id <> ALL(%s::uuid[])
              AND NOT EXISTS (
                SELECT 1 FROM printings p JOIN inventory_items i USING (scryfall_id)
                WHERE p.oracle_id = c.oracle_id)
            """,
            (list(seen_ids),),
        )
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


# ---------------------------------------------------------------- printings

PRINTING_COLUMNS = (
    "scryfall_id", "oracle_id", "set_code", "set_name", "collector_number", "lang",
    "released_at", "rarity", "finishes", "usd", "usd_foil", "usd_etched", "image_uris",
)  # fmt: skip
_COLS = ", ".join(PRINTING_COLUMNS)
_UPDATABLE = [c for c in PRINTING_COLUMNS if c != "scryfall_id"]


@dataclass
class PrintingStats:
    seen: int = 0  # printings in the file that passed the skip rules
    inserted: int = 0
    changed: int = 0  # prices, images, finishes and the like
    unchanged: int = 0
    removed: int = 0  # no longer in the file
    moved: int = 0  # owned copies moved to a reissued printing (same set and number, new id)
    kept_owned: int = 0  # gone from the file but someone owns a copy, so kept
    unknown_card: int = 0  # printing of a card that is not in `cards` (skipped)


def sync_printings(
    conn: psycopg.Connection, rows: Sequence[PrintingRow], min_ratio: float = 0.9
) -> PrintingStats:
    """Make `printings` match a complete default_cards file, in one transaction.

    Upserts, then moves owned copies off printings Scryfall reissued under a new id (same
    set and number), then deletes printings gone from the file unless someone owns one; the
    deferred (set_code, collector_number) constraint is checked at commit. Guarded like card
    pruning. Rows whose card is not in `cards` are counted and skipped. Unchanged rows are
    never rewritten.
    """
    stats = PrintingStats(seen=len(rows))
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM printings")
        existing = cur.fetchone()[0]
    if existing and len(rows) < min_ratio * existing:
        raise PruneRefused(
            f"printings file has {len(rows)} printings but DB has {existing}; refusing to sync"
        )
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE incoming_printings"
            " (LIKE printings INCLUDING DEFAULTS) ON COMMIT DROP"
        )
        with cur.copy(f"COPY incoming_printings ({_COLS}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row.copy_row())
        cur.execute(
            "DELETE FROM incoming_printings i"
            " WHERE NOT EXISTS (SELECT 1 FROM cards c WHERE c.oracle_id = i.oracle_id)"
        )
        stats.unknown_card = cur.rowcount
        changed = ", ".join(f"{c} = EXCLUDED.{c}" for c in _UPDATABLE)
        old = ", ".join(f"printings.{c}" for c in _UPDATABLE)
        new = ", ".join(f"EXCLUDED.{c}" for c in _UPDATABLE)
        cur.execute(
            f"""
            INSERT INTO printings ({_COLS})
            SELECT {_COLS} FROM incoming_printings
            ON CONFLICT (scryfall_id) DO UPDATE SET {changed}, updated_at = now()
            WHERE ({old}) IS DISTINCT FROM ({new})
            RETURNING (xmax = 0) AS inserted
            """  # only fixed column names are interpolated; values come from COPY
        )
        for (inserted,) in cur.fetchall():
            if inserted:
                stats.inserted += 1
            else:
                stats.changed += 1
        cur.execute(
            """
            UPDATE inventory_items ii SET scryfall_id = new.scryfall_id, updated_at = now()
            FROM printings old
            JOIN incoming_printings new
              ON new.set_code = old.set_code AND new.collector_number = old.collector_number
            WHERE ii.scryfall_id = old.scryfall_id AND old.scryfall_id <> new.scryfall_id
              AND NOT EXISTS (SELECT 1 FROM incoming_printings i
                              WHERE i.scryfall_id = old.scryfall_id)
            """
        )
        stats.moved = cur.rowcount
        cur.execute(
            """
            DELETE FROM printings p
            WHERE NOT EXISTS (SELECT 1 FROM incoming_printings i
                              WHERE i.scryfall_id = p.scryfall_id)
              AND NOT EXISTS (SELECT 1 FROM inventory_items ii
                              WHERE ii.scryfall_id = p.scryfall_id)
            """
        )
        stats.removed = cur.rowcount
        cur.execute(
            "SELECT count(*) FROM printings p WHERE NOT EXISTS"
            " (SELECT 1 FROM incoming_printings i WHERE i.scryfall_id = p.scryfall_id)"
        )
        stats.kept_owned = cur.fetchone()[0]
    stats.unchanged = stats.seen - stats.unknown_card - stats.inserted - stats.changed
    return stats


# ---------------------------------------------------------------- sync_runs


def database_size_bytes(conn: psycopg.Connection) -> int:
    """Disk used by the whole database (tables, indexes, free space Postgres keeps for reuse).

    Supabase's free plan allows 500 MB. The sync logs this every run, so the trend shows in
    the job's log, and a live check fails above DB_SIZE_ALERT_MB (test_live_data.py).
    """
    row = conn.execute("SELECT pg_database_size(current_database())").fetchone()
    return int(row[0])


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
    cards_removed: int = 0,
    printings_seen: int = 0,
    printings_removed: int = 0,
    error: str | None = None,
) -> None:
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(
            """
            UPDATE sync_runs SET finished_at = now(), status = %s, cards_seen = %s,
                cards_inserted = %s, cards_updated = %s,
                cards_removed = %s, printings_seen = %s, printings_removed = %s, error = %s
            WHERE id = %s
            """,
            (
                status,
                cards_seen,
                cards_inserted,
                cards_updated,
                cards_removed,
                printings_seen,
                printings_removed,
                error,
                run_id,
            ),
        )
