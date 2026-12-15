"""Read-only card browsing for the dev page: plain SQL filters (no ranking by text)."""

from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query

from app.api.limits import free_rate_limit
from app.db import get_pool
from app.services.search import escape_like

router = APIRouter(prefix="/api/cards", tags=["cards"], dependencies=[Depends(free_rate_limit)])

COLORS = set("WUBRG")
# Whitelisted sort keys -> ORDER BY fragments. User input never reaches SQL directly.
# Every option ends in a unique tiebreaker so OFFSET pages never repeat or skip cards.
SORTS = {
    "popular": "edhrec_rank ASC NULLS LAST, name, oracle_id",
    "name": "name ASC, oracle_id",
    "price_asc": "prices_usd ASC NULLS LAST, edhrec_rank ASC NULLS LAST, oracle_id",
    "price_desc": "prices_usd DESC NULLS LAST, edhrec_rank ASC NULLS LAST, oracle_id",
    "cmc_asc": "cmc ASC, edhrec_rank ASC NULLS LAST, oracle_id",
    "cmc_desc": "cmc DESC, edhrec_rank ASC NULLS LAST, oracle_id",
}

FORMATS = {
    "standard", "pioneer", "modern", "legacy", "vintage", "commander",
    "pauper", "historic", "brawl", "oathbreaker", "timeless", "premodern",
}  # fmt: skip


@router.get("")
def list_cards(
    q: Annotated[str | None, Query(max_length=100, description="name contains")] = None,
    text: Annotated[str | None, Query(max_length=100, description="oracle text contains")] = None,
    fmt: Annotated[str | None, Query(alias="format")] = None,
    identity: Annotated[
        str | None, Query(max_length=5, description="commander color identity, e.g. UB")
    ] = None,
    type_line: Annotated[str | None, Query(alias="type", max_length=50)] = None,
    max_cmc: Annotated[float | None, Query(ge=0, le=20)] = None,
    max_price: Annotated[float | None, Query(ge=0)] = None,
    limit: Annotated[int, Query(ge=1, le=120)] = 60,
    offset: Annotated[int, Query(ge=0)] = 0,
    sort: Annotated[str, Query(description=", ".join(SORTS))] = "popular",
) -> dict[str, Any]:
    if sort not in SORTS:
        raise HTTPException(422, f"unknown sort '{sort}'; use one of: {', '.join(SORTS)}")
    where: list[str] = []
    params: dict[str, Any] = {"limit": limit, "offset": offset}

    if q:
        where.append(
            r"(name ILIKE %(q)s ESCAPE '\' OR EXISTS "
            r"(SELECT 1 FROM unnest(face_names) f WHERE f ILIKE %(q)s ESCAPE '\'))"
        )
        params["q"] = f"%{escape_like(q)}%"
    if text:
        where.append(r"oracle_text ILIKE %(text)s ESCAPE '\'")
        params["text"] = f"%{escape_like(text)}%"
    if fmt:
        if fmt not in FORMATS:
            raise HTTPException(422, f"unknown format '{fmt}'")
        # restricted cards are playable (one copy), as everywhere else in the app
        where.append("legalities ->> %(fmt)s IN ('legal', 'restricted')")
        params["fmt"] = fmt
    if identity is not None:
        colors = sorted(set(identity.upper()))
        if not set(colors) <= COLORS:
            raise HTTPException(422, "identity must use only W, U, B, R, G")
        where.append("color_identity <@ %(identity)s::text[]")
        params["identity"] = colors
    if type_line:
        where.append(r"type_line ILIKE %(type_line)s ESCAPE '\'")
        params["type_line"] = f"%{escape_like(type_line)}%"
    if max_cmc is not None:
        where.append("cmc <= %(max_cmc)s")
        params["max_cmc"] = Decimal(str(max_cmc))
    if max_price is not None:
        where.append("prices_usd <= %(max_price)s")
        params["max_price"] = Decimal(str(max_price))

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT oracle_id::text, name, layout, mana_cost, cmc, type_line, oracle_text,
               color_identity, legalities, game_changer, edhrec_rank, prices_usd,
               image_uris, scryfall_uri,
               count(*) OVER () AS total
        FROM cards {where_sql}
        ORDER BY {SORTS[sort]}
        LIMIT %(limit)s OFFSET %(offset)s
    """  # where_sql is built only from fixed fragments; values are bound parameters

    with get_pool().connection() as conn:
        rows = conn.execute(sql, params).fetchall()

    total = rows[0]["total"] if rows else 0
    return {"total": total, "cards": [_shape(r) for r in rows]}


@router.get("/stats")
def stats() -> dict[str, Any]:
    with get_pool().connection() as conn:
        row = conn.execute(
            """
            SELECT count(*) AS cards,
                   (SELECT max(finished_at) FROM sync_runs WHERE status = 'success') AS last_sync
            FROM cards
            """
        ).fetchone()
    return row


def _shape(r: dict[str, Any]) -> dict[str, Any]:
    images = r["image_uris"] or {}
    faces = images.get("faces") or [images]
    return {
        "oracle_id": r["oracle_id"],
        "name": r["name"],
        "layout": r["layout"],
        "mana_cost": r["mana_cost"],
        "cmc": float(r["cmc"]),
        "type_line": r["type_line"],
        "oracle_text": r["oracle_text"],
        "color_identity": r["color_identity"],
        "legal_in": sorted(k for k, v in r["legalities"].items() if v in ("legal", "restricted")),
        "game_changer": r["game_changer"],
        "edhrec_rank": r["edhrec_rank"],
        "price_usd": float(r["prices_usd"]) if r["prices_usd"] is not None else None,
        # small (146x204) for grid thumbnails, normal (488x680) for the detail view
        "thumbs": [f.get("small") or f.get("normal") for f in faces if f],
        "images": [f.get("normal") or f.get("small") for f in faces if f],
        "scryfall_uri": r["scryfall_uri"],
    }
