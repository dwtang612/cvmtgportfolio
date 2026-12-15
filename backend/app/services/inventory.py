"""A player's collection (Phase 4c): copies of printings, per user. Raw SQL, no LLM.

Every function takes `user_id` as its first argument after the connection, and every query
filters on it. Callers get it only from the verified sign-in token (`api/account.py`
`current_user`), never from request input.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import psycopg

from app.services.search import escape_like

Finish = Literal["nonfoil", "foil", "etched"]
Condition = Literal["NM", "LP", "MP", "HP", "DMG"]
# Scryfall's language codes (db/schema.sql checks the same list).
Language = Literal[
    "en", "es", "fr", "de", "it", "pt", "ja", "ko", "ru", "zhs", "zht",
    "he", "la", "grc", "ar", "sa", "ph", "qya", "tlh",
]  # fmt: skip

MAX_ROWS_PER_USER = 20_000  # distinct (printing, finish, condition, language) rows
MAX_QUANTITY = 100_000  # copies in one row; also a CHECK in the schema
PRICE_COLUMN = {"nonfoil": "usd", "foil": "usd_foil", "etched": "usd_etched"}


class InventoryError(Exception):
    """A request we refuse, with a status and a plain message that never echoes input."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True, slots=True)
class CopyKey:
    """One row of a collection: which printing, in which finish, condition and language."""

    scryfall_id: UUID
    finish: Finish
    condition: Condition
    language: Language


def find_printing(
    conn: psycopg.Connection,
    *,
    scryfall_id: UUID | None = None,
    set_code: str | None = None,
    number: str | None = None,
) -> dict[str, Any]:
    """The printing by id, or by set code and collector number; 404 if there is none."""
    if scryfall_id is not None:
        row = conn.execute(
            "SELECT scryfall_id, finishes FROM printings WHERE scryfall_id = %s", (scryfall_id,)
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT scryfall_id, finishes FROM printings"
            " WHERE set_code = %s AND collector_number = %s",
            ((set_code or "").lower(), (number or "").strip()),
        ).fetchone()
    if row is None:
        raise InventoryError(404, "No printing matches that.")
    return row


def add_copies(conn: psycopg.Connection, user_id: UUID, key: CopyKey, quantity: int) -> int:
    """Add copies; returns how many of that row the user now owns."""
    with conn.transaction():
        printing = find_printing(conn, scryfall_id=key.scryfall_id)
        if key.finish not in printing["finishes"]:
            raise InventoryError(422, f"That printing does not come in the {key.finish} finish.")
        owned = conn.execute(
            "SELECT quantity FROM inventory_items WHERE user_id = %s AND scryfall_id = %s"
            " AND finish = %s AND condition = %s AND language = %s FOR UPDATE",
            (user_id, key.scryfall_id, key.finish, key.condition, key.language),
        ).fetchone()
        if owned is None:
            rows = conn.execute(
                "SELECT count(*) AS n FROM inventory_items WHERE user_id = %s", (user_id,)
            ).fetchone()["n"]
            if rows >= MAX_ROWS_PER_USER:
                raise InventoryError(409, "Your collection has reached its size limit.")
        elif owned["quantity"] + quantity > MAX_QUANTITY:
            raise InventoryError(422, f"A single entry can hold at most {MAX_QUANTITY} copies.")
        return conn.execute(
            """
            INSERT INTO inventory_items
              (user_id, scryfall_id, finish, condition, language, quantity)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (user_id, scryfall_id, finish, condition, language) DO UPDATE
              SET quantity = inventory_items.quantity + EXCLUDED.quantity, updated_at = now()
            RETURNING quantity
            """,
            (user_id, key.scryfall_id, key.finish, key.condition, key.language, quantity),
        ).fetchone()["quantity"]


def remove_copies(conn: psycopg.Connection, user_id: UUID, key: CopyKey, quantity: int) -> int:
    """Remove copies; returns how many remain (0: the row is gone). Never removes more than
    the user owns: asking to is refused, not silently clamped."""
    with conn.transaction():
        owned = conn.execute(
            "SELECT quantity FROM inventory_items WHERE user_id = %s AND scryfall_id = %s"
            " AND finish = %s AND condition = %s AND language = %s FOR UPDATE",
            (user_id, key.scryfall_id, key.finish, key.condition, key.language),
        ).fetchone()
        if owned is None:
            raise InventoryError(404, "You do not own a copy like that.")
        have = owned["quantity"]
        if quantity > have:
            raise InventoryError(409, f"You own only {have} of that.")
        where = (user_id, key.scryfall_id, key.finish, key.condition, key.language)
        if quantity == have:
            conn.execute(
                "DELETE FROM inventory_items WHERE user_id = %s AND scryfall_id = %s"
                " AND finish = %s AND condition = %s AND language = %s",
                where,
            )
            return 0
        return conn.execute(
            "UPDATE inventory_items SET quantity = quantity - %s, updated_at = now()"
            " WHERE user_id = %s AND scryfall_id = %s AND finish = %s AND condition = %s"
            " AND language = %s RETURNING quantity",
            (quantity, *where),
        ).fetchone()["quantity"]


_ITEMS = """
    SELECT i.scryfall_id::text, p.oracle_id::text, c.name, p.set_code, p.set_name,
           p.collector_number, p.image_uris, i.finish, i.condition, i.language, i.quantity,
           CASE i.finish WHEN 'foil' THEN p.usd_foil WHEN 'etched' THEN p.usd_etched
                ELSE p.usd END AS price
    FROM inventory_items i
    JOIN printings p USING (scryfall_id)
    JOIN cards c ON c.oracle_id = p.oracle_id
    WHERE i.user_id = %(user_id)s
"""


def list_collection(
    conn: psycopg.Connection, user_id: UUID, *, q: str | None, limit: int, offset: int
) -> dict[str, Any]:
    """One page of the collection, by card name, plus totals over all of it."""
    params: dict[str, Any] = {"user_id": user_id, "limit": limit, "offset": offset}
    name_filter = ""
    if q:
        name_filter = " AND c.name ILIKE %(pattern)s ESCAPE '\\'"
        params["pattern"] = f"%{escape_like(q)}%"
    rows = conn.execute(
        _ITEMS + name_filter + " ORDER BY c.name, p.set_code, p.collector_number, i.finish,"
        " i.condition, i.language LIMIT %(limit)s OFFSET %(offset)s",
        params,
    ).fetchall()
    totals = conn.execute(
        """
        SELECT count(*) AS entries, coalesce(sum(i.quantity), 0) AS copies,
               count(DISTINCT p.oracle_id) AS cards,
               coalesce(sum(i.quantity * CASE i.finish WHEN 'foil' THEN p.usd_foil
                   WHEN 'etched' THEN p.usd_etched ELSE p.usd END), 0) AS value_usd,
               count(*) FILTER (WHERE CASE i.finish WHEN 'foil' THEN p.usd_foil
                   WHEN 'etched' THEN p.usd_etched ELSE p.usd END IS NULL) AS unpriced_entries
        FROM inventory_items i JOIN printings p USING (scryfall_id)
        WHERE i.user_id = %s
        """,
        (user_id,),
    ).fetchone()
    return {
        "items": [_shape(r) for r in rows],
        "totals": {
            "entries": totals["entries"],
            "copies": totals["copies"],
            "cards": totals["cards"],
            "value_usd": float(totals["value_usd"]),
            "unpriced_entries": totals["unpriced_entries"],
        },
    }


def card_holdings(conn: psycopg.Connection, user_id: UUID, oracle_id: UUID) -> dict[str, Any]:
    """Every copy the user owns of one card, across all its printings ("do I own Sol Ring?")."""
    rows = conn.execute(
        _ITEMS + " AND p.oracle_id = %(oracle_id)s"
        " ORDER BY p.set_code, p.collector_number, i.finish, i.condition, i.language",
        {"user_id": user_id, "oracle_id": oracle_id},
    ).fetchall()
    return {"copies": sum(r["quantity"] for r in rows), "items": [_shape(r) for r in rows]}


def delete_collection(conn: psycopg.Connection, user_id: UUID) -> int:
    """Remove every copy the user owns; returns how many entries were deleted."""
    with conn.transaction():
        return conn.execute("DELETE FROM inventory_items WHERE user_id = %s", (user_id,)).rowcount


def _shape(r: dict[str, Any]) -> dict[str, Any]:
    price: Decimal | None = r["price"]
    images = r["image_uris"] or {}
    first = (images.get("faces") or [images])[0] if images else {}
    return {
        "scryfall_id": r["scryfall_id"],
        "oracle_id": r["oracle_id"],
        "name": r["name"],
        "code": f"{r['set_code'].upper()} {r['collector_number']}",
        "set_name": r["set_name"],
        "finish": r["finish"],
        "condition": r["condition"],
        "language": r["language"],
        "quantity": r["quantity"],
        "price_usd": float(price) if price is not None else None,
        "value_usd": float(price * r["quantity"]) if price is not None else None,
        "image": (first or {}).get("small") or (first or {}).get("normal"),
    }
