"""Printings (Phase 4): look one up by its set code and collector number, or list a card's.

Free and read-only, like card search. A printing is one physical version of a card ("C21 263"
is the Commander 2021 Sol Ring); decks and search work on cards (oracle_id), inventory on
printings (scryfall_id).
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.limits import free_rate_limit
from app.db import get_pool

router = APIRouter(tags=["printings"], dependencies=[Depends(free_rate_limit)])

_SELECT = """
    SELECT p.scryfall_id::text, p.oracle_id::text, c.name, p.set_code, p.set_name,
           p.collector_number, p.lang, p.released_at, p.rarity, p.finishes,
           p.usd, p.usd_foil, p.usd_etched, p.image_uris
    FROM printings p JOIN cards c USING (oracle_id)
"""


@router.get("/api/printings")
def find_printing(
    set_code: Annotated[str, Query(alias="set", min_length=2, max_length=8, pattern=r"^\w+$")],
    number: Annotated[str, Query(min_length=1, max_length=16)],
) -> dict[str, Any]:
    """The printing with this set code and collector number, e.g. set=C21&number=263."""
    with get_pool().connection() as conn:
        row = conn.execute(
            _SELECT + " WHERE p.set_code = %s AND p.collector_number = %s",
            (set_code.lower(), number.strip()),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "No printing with that set code and collector number.")
    return _shape(row)


@router.get("/api/cards/{oracle_id}/printings")
def card_printings(oracle_id: UUID) -> dict[str, Any]:
    """Every paper printing of one card, newest first."""
    with get_pool().connection() as conn:
        rows = conn.execute(
            _SELECT + " WHERE p.oracle_id = %s"
            " ORDER BY p.released_at DESC NULLS LAST, p.set_code, p.collector_number",
            (oracle_id,),
        ).fetchall()
        if (
            not rows
            and not conn.execute(
                "SELECT 1 FROM cards WHERE oracle_id = %s", (oracle_id,)
            ).fetchone()
        ):
            raise HTTPException(404, "No card with that oracle_id.")
    return {"printings": [_shape(r) for r in rows]}


def _price(value: Any) -> float | None:
    return float(value) if value is not None else None


def _shape(r: dict[str, Any]) -> dict[str, Any]:
    images = r["image_uris"] or {}
    faces = images.get("faces") or [images]
    return {
        "scryfall_id": r["scryfall_id"],
        "oracle_id": r["oracle_id"],
        "name": r["name"],
        "code": f"{r['set_code'].upper()} {r['collector_number']}",
        "set_code": r["set_code"].upper(),
        "set_name": r["set_name"],
        "collector_number": r["collector_number"],
        "lang": r["lang"],
        "released_at": r["released_at"].isoformat() if r["released_at"] else None,
        "rarity": r["rarity"],
        "finishes": r["finishes"],
        "prices": {k: _price(r[k]) for k in ("usd", "usd_foil", "usd_etched")},
        "images": [f.get("normal") or f.get("small") for f in faces if f],
    }
