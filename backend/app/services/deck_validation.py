"""Decklist text -> validated deck: parse, look names up in the DB, resolve, validate.

The only part that touches the DB is `lookup_cards`; everything else lives in pure modules
(`app.core.decklist_parser`, `app.core.validator`). Needs no LLM and no user key, so it
runs before any model call (launch checklist: "cheap paths first").
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from app.core.decklist_parser import ParseError, parse_decklist
from app.core.validator import (
    SUPPORTED_FORMATS,
    CardInfo,
    Issue,
    ResolvedEntry,
    group_candidates,
    name_key,
    resolve_entries,
    validate_deck,
)

# Every card whose full name or any face name matches, case-insensitively. Full names use
# the lower(name) index; face names are a scan of ~35k short arrays, a few milliseconds.
LOOKUP_SQL = """
    SELECT oracle_id::text, name, face_names, layout, type_line,
           coalesce(oracle_text, '') AS oracle_text, color_identity, legalities, edhrec_rank,
           coalesce(mana_cost, '') AS mana_cost, cmc, prices_usd,
           coalesce(power, card_faces -> 0 ->> 'power') AS power,
           coalesce(toughness, card_faces -> 0 ->> 'toughness') AS toughness
    FROM cards
    WHERE lower(name) = ANY(%(keys)s)
       OR EXISTS (SELECT 1 FROM unnest(face_names) AS f WHERE lower(f) = ANY(%(keys)s))
"""


@dataclass(slots=True)
class DeckReport:
    format: str
    entries: list[ResolvedEntry]
    issues: list[Issue]
    parse_errors: list[ParseError]

    @property
    def valid(self) -> bool:
        return not self.parse_errors and not any(not i.is_warning for i in self.issues)


def lookup_cards(conn: psycopg.Connection, names: Iterable[str]) -> list[CardInfo]:
    keys = sorted({name_key(n) for n in names})
    if not keys:
        return []
    with conn.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(LOOKUP_SQL, {"keys": keys}).fetchall()
    return [
        CardInfo(
            oracle_id=r["oracle_id"],
            name=r["name"],
            face_names=tuple(r["face_names"]),
            layout=r["layout"],
            type_line=r["type_line"],
            oracle_text=r["oracle_text"],
            color_identity=frozenset(r["color_identity"]),
            legalities=r["legalities"] or {},
            edhrec_rank=r["edhrec_rank"],
            mana_cost=r["mana_cost"],
            cmc=float(r["cmc"] or 0),
            price_usd=float(r["prices_usd"]) if r["prices_usd"] is not None else None,
            power=r["power"],
            toughness=r["toughness"],
        )
        for r in rows
    ]


def check_decklist(conn: psycopg.Connection, text: str, fmt: str) -> DeckReport:
    """Parse, resolve and validate a pasted decklist for one format."""
    fmt = fmt.strip().lower()
    parsed = parse_decklist(text)
    if fmt not in SUPPORTED_FORMATS:
        return DeckReport(fmt, [], validate_deck([], fmt), parsed.errors)

    names = [e.name for e in parsed.entries if e.section != "maybeboard"]
    candidates = group_candidates(lookup_cards(conn, names), names)
    resolution = resolve_entries(parsed.entries, candidates, fmt)
    issues = resolution.issues + validate_deck(resolution.entries, fmt)
    return DeckReport(fmt, resolution.entries, issues, parsed.errors)
