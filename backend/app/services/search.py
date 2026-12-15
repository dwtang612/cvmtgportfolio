"""search_cards: keyword search over card text, filtered in SQL, ranked by relevance.

Postgres full-text search, no AI and no API key: the query goes through
`websearch_to_tsquery('mtg_english', ...)`, which stems words ("creatures" finds "creature"),
keeps every word ("all" versus "target" matters in Magic; see db/schema.sql), and supports the
syntax people type into search boxes:

    destroy creature            both words, anywhere in the card
    "destroy all creatures"     the exact phrase (does not match "destroy target creature")
    counter OR return           either word
    removal -creature           exclude a word

Matches in the name rank above the type line, above rules text (weights in db/schema.sql).
Hard constraints (format, color identity, mana value, type, price) are SQL filters, so a
result can never break them.

Used by the Phase 3 upgrade agent as its `search_cards` tool: Claude writes the keyword
query, which it is good at, and this function keeps it honest.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

import psycopg
from psycopg.rows import dict_row

MAX_K = 50
MAX_QUERY_CHARS = 300
MAX_TYPE_CHARS = 50

COLORS = frozenset("WUBRG")
_FORMAT = re.compile(r"^[a-z]{2,20}$")

# Fixed ORDER BY fragments; user input never reaches them.
_ORDER = {
    "relevance": "relevance DESC, edhrec_rank ASC NULLS LAST, oracle_id",
    "popularity": "edhrec_rank ASC NULLS LAST, relevance DESC, oracle_id",
}

Sort = Literal["relevance", "popularity"]


class SearchError(ValueError):
    """The request is invalid; the message is safe to show the caller."""


@dataclass(frozen=True, slots=True)
class SearchFilters:
    format: str | None = None  # a legalities key, e.g. "commander"; legal or restricted
    identity: str | None = None  # commander color identity, e.g. "WUBG"; "" = colorless only
    max_cmc: float | None = None
    type_contains: str | None = None  # e.g. "Creature", "Equipment"
    max_price: float | None = None  # USD, cheapest printing; unpriced cards are kept
    exclude_oracle_ids: Sequence[str] = ()  # e.g. cards already in the deck


@dataclass(frozen=True, slots=True)
class SearchHit:
    oracle_id: str
    name: str
    mana_cost: str | None
    cmc: float
    type_line: str
    oracle_text: str
    color_identity: tuple[str, ...]
    price_usd: float | None
    edhrec_rank: int | None
    relevance: float  # 0..1, higher is a better text match; only comparable within one query


def search_cards(
    conn: psycopg.Connection,
    query: str,
    filters: SearchFilters | None = None,
    k: int = 20,
    sort: Sort = "relevance",
) -> list[SearchHit]:
    filters = filters or SearchFilters()
    query = " ".join(query.split())
    if sort not in _ORDER:
        raise SearchError(f"sort must be one of: {', '.join(_ORDER)}.")
    where, params = _validate_and_build(query, filters, k)
    params |= {"query": query, "k": k}

    sql = f"""
        SELECT oracle_id::text, name, mana_cost, cmc, type_line,
               coalesce(oracle_text, '') AS oracle_text, color_identity, prices_usd,
               edhrec_rank, ts_rank_cd(search_tsv, q.tsq, 32) AS relevance
        FROM cards, websearch_to_tsquery('mtg_english', %(query)s) AS q(tsq)
        WHERE search_tsv @@ q.tsq
          AND NOT (layout = 'meld' AND coalesce(oracle_text, '') NOT ILIKE '%%meld%%')
          {"".join(f" AND {clause}" for clause in where)}
        ORDER BY {_ORDER[sort]}
        LIMIT %(k)s
    """  # `where` and ORDER BY are fixed SQL fragments; every value is a bound parameter

    with conn.cursor(row_factory=dict_row) as cur:
        # Punctuation-only input ("!!!") parses to an empty query, which matches nothing.
        terms = cur.execute(
            "SELECT numnode(websearch_to_tsquery('mtg_english', %(query)s)) AS n", params
        ).fetchone()["n"]
        if terms == 0:
            raise SearchError(f"'{query}' has no searchable words.")
        rows = cur.execute(sql, params).fetchall()
    return [_hit(r) for r in rows]


def _validate_and_build(query: str, f: SearchFilters, k: int) -> tuple[list[str], dict]:
    if not query:
        raise SearchError("The search text is empty.")
    if len(query) > MAX_QUERY_CHARS:
        raise SearchError(f"The search text is over {MAX_QUERY_CHARS} characters.")
    if not 1 <= k <= MAX_K:
        raise SearchError(f"k must be between 1 and {MAX_K}.")

    where: list[str] = []
    params: dict = {}
    if f.format is not None:
        fmt = f.format.strip().lower()
        if not _FORMAT.match(fmt):
            raise SearchError(f"'{f.format}' is not a format name.")
        where.append("legalities ->> %(format)s IN ('legal', 'restricted')")
        params["format"] = fmt
    if f.identity is not None:
        colors = set(f.identity.upper()) - {" "}
        if not colors <= COLORS:
            raise SearchError("Color identity uses only W, U, B, R, G.")
        where.append("color_identity <@ %(identity)s::text[]")
        params["identity"] = sorted(colors)
    if f.max_cmc is not None:
        if f.max_cmc < 0:
            raise SearchError("max_cmc cannot be negative.")
        where.append("cmc <= %(max_cmc)s")
        params["max_cmc"] = Decimal(str(f.max_cmc))
    if f.type_contains:
        text = f.type_contains.strip()
        if len(text) > MAX_TYPE_CHARS:
            raise SearchError(f"The type filter is over {MAX_TYPE_CHARS} characters.")
        where.append(r"type_line ILIKE %(type_pattern)s ESCAPE '\'")
        params["type_pattern"] = f"%{_escape_like(text)}%"
    if f.max_price is not None:
        if f.max_price < 0:
            raise SearchError("max_price cannot be negative.")
        where.append("(prices_usd IS NULL OR prices_usd <= %(max_price)s)")
        params["max_price"] = Decimal(str(f.max_price))
    if f.exclude_oracle_ids:
        where.append("oracle_id <> ALL(%(exclude)s::uuid[])")
        params["exclude"] = list(f.exclude_oracle_ids)
    return where, params


def _escape_like(text: str) -> str:
    """Make % and _ in user text literal inside ILIKE."""
    return text.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def _hit(r: dict) -> SearchHit:
    return SearchHit(
        oracle_id=r["oracle_id"],
        name=r["name"],
        mana_cost=r["mana_cost"],
        cmc=float(r["cmc"]),
        type_line=r["type_line"],
        oracle_text=r["oracle_text"],
        color_identity=tuple(r["color_identity"]),
        price_usd=float(r["prices_usd"]) if r["prices_usd"] is not None else None,
        edhrec_rank=r["edhrec_rank"],
        relevance=round(float(r["relevance"]), 6),
    )
