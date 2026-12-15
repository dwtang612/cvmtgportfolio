"""Decklist text parser.

Pure function, no DB, no network. It turns pasted text into (quantity, name, section)
entries. Resolving names to oracle_ids is the validator's job (Phase 2), not this module's.

Accepted line formats (seen in real Moxfield / Archidekt / MTGA exports):

    1 Sol Ring
    1x Sol Ring  /  1 x Sol Ring
    Sol Ring                          -> quantity 1
    1 Sol Ring (C21) 263              -> set code + collector number are ignored
    1 Sol Ring (C21) 263 *F*          -> foil / etched marker ignored
    1x Sol Ring (c21) 263 [Ramp]      -> Archidekt category ignored
    1 Fire // Ice                     -> split names keep " // "
    4 Lightning Bolt                  -> constructed quantities

Cleanup: a leading byte-order mark is dropped, every run of whitespace (tabs, non-breaking
spaces) becomes one space, and `\\r\\n` line endings are handled by `str.splitlines`.

Sections. A header line switches the section for the lines after it:
    "Commander", "Commanders", "Deck", "Mainboard", "Main", "Sideboard", "Companion",
    "Maybeboard": case-insensitive, with or without a trailing ":" and an optional card
    count such as "Sideboard (15)".
    Lines starting with "//" or "#" are comments. Exception: if the comment's text is
    itself a header ("// Commander", "# Sideboard"), it acts as that header.

Blank lines. If the text has any header at all, blank lines are ignored and headers decide
everything. With no headers, blank lines split the text into blocks:
    - The first block is the main deck (MTGA: everything after it is the sideboard).
    - Moxfield exception: if there are exactly two blocks, the second has one or two lines
      of quantity 1, and the two blocks together make exactly 100 or 60 cards, the second
      block is the commander(s) (one commander or a partner pair, Commander or Brawl).

Rules:
    - Same name twice in one section: quantities merge (name compared case-insensitively;
      the first spelling seen is kept). Entries keep first-seen order.
    - Never raises on bad input. Unparseable lines go into `errors` with their 1-based line
      number in the original text and the original line, and parsing continues.
    - Quantity 0, negative, or over 250: error. Note a bare "1996 World Champion" (the
      Un-card, no quantity) reads as 1996 copies and is reported as an error; write
      "1 1996 World Champion" instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

Section = Literal["commander", "main", "sideboard", "companion", "maybeboard"]

MAX_QUANTITY = 250

_HEADERS: dict[str, Section] = {
    "commander": "commander",
    "commanders": "commander",
    "deck": "main",
    "mainboard": "main",
    "main": "main",
    "sideboard": "sideboard",
    "companion": "companion",
    "maybeboard": "maybeboard",
}

# "1 Sol Ring", "1x Sol Ring", "1 x Sol Ring". The -? lets negatives reach the range check
# instead of becoming part of the name. "1 Xenagos" still works: "x" must be followed by
# whitespace to count as the multiplier.
_QUANTITY = re.compile(r"^(-?\d+)(?:\s*x\s+|\s+)(.+)$", re.IGNORECASE)
# A quantity with nothing after it: "4", "4x".
_BARE_QUANTITY = re.compile(r"^-?\d+\s*x?$", re.IGNORECASE)

# Trailing export noise, stripped from the end of the name until none matches.
_SUFFIXES = (
    re.compile(r"\s*\[[^\]]*\]$"),  # Archidekt category: [Ramp]
    re.compile(r"\s*\*[a-z]+\*$", re.IGNORECASE),  # foil / etched: *F*, *E*
    re.compile(r"\s+\([a-z0-9]{2,8}\)(?:\s+\S+)?$", re.IGNORECASE),  # (C21) 263
)
_HEADER_COUNT = re.compile(r"\s*\(\d+\)$")


@dataclass(frozen=True, slots=True)
class DeckEntry:
    quantity: int
    name: str
    section: Section


@dataclass(frozen=True, slots=True)
class ParseError:
    line_number: int
    line: str
    reason: str


@dataclass(slots=True)
class ParsedDeck:
    entries: list[DeckEntry] = field(default_factory=list)
    errors: list[ParseError] = field(default_factory=list)


@dataclass(frozen=True, slots=True)
class _Card:
    quantity: int
    name: str


def parse_decklist(text: str) -> ParsedDeck:
    errors: list[ParseError] = []
    # Pass 1: classify every line. Each item is None (blank), a Section (header), or a _Card.
    items: list[Section | _Card | None] = []

    for line_number, raw in enumerate(text.removeprefix("﻿").splitlines(), start=1):
        line = " ".join(raw.split())
        if not line:
            items.append(None)
            continue

        if line.startswith(("#", "//")):
            section = _header(line.lstrip("#/").strip())
            if section is not None:
                items.append(section)
            continue  # a plain comment produces nothing, not even a blank

        section = _header(line)
        if section is not None:
            items.append(section)
            continue

        card = _parse_card(line)
        if isinstance(card, str):
            errors.append(ParseError(line_number, raw, card))
        else:
            items.append(card)

    # Pass 2: assign sections, then merge duplicates.
    if any(isinstance(item, str) for item in items):
        placed = _sections_from_headers(items)
    else:
        placed = _sections_from_blank_lines(items)
    return ParsedDeck(entries=_merge(placed), errors=errors)


def _header(line: str) -> Section | None:
    key = line.casefold().rstrip(":").strip()
    key = _HEADER_COUNT.sub("", key).rstrip(":").strip()
    return _HEADERS.get(key)


def _parse_card(line: str) -> _Card | str:
    """A _Card, or the reason the line is unusable."""
    if _BARE_QUANTITY.match(line):
        return "quantity with no card name"

    match = _QUANTITY.match(line)
    if match:
        quantity, name = int(match.group(1)), match.group(2)
    else:
        quantity, name = 1, line

    if quantity < 1:
        return f"quantity must be at least 1, got {quantity}"
    if quantity > MAX_QUANTITY:
        return f"quantity {quantity} is over the limit of {MAX_QUANTITY}"

    name = _strip_suffixes(name)
    if not name:
        return "no card name"
    return _Card(quantity, name)


def _strip_suffixes(name: str) -> str:
    changed = True
    while changed:
        changed = False
        for pattern in _SUFFIXES:
            stripped = pattern.sub("", name)
            if stripped != name:
                name, changed = stripped, True
    return name.strip()


def _sections_from_headers(items: list[Section | _Card | None]) -> list[tuple[Section, _Card]]:
    section: Section = "main"
    placed: list[tuple[Section, _Card]] = []
    for item in items:
        if isinstance(item, _Card):
            placed.append((section, item))
        elif item is not None:
            section = item
    return placed


def _sections_from_blank_lines(
    items: list[Section | _Card | None],
) -> list[tuple[Section, _Card]]:
    blocks: list[list[_Card]] = [[]]
    for item in items:
        if isinstance(item, _Card):
            blocks[-1].append(item)
        elif blocks[-1]:  # a blank line closes a non-empty block
            blocks.append([])
    blocks = [block for block in blocks if block]
    if not blocks:
        return []

    main, rest = blocks[0], [card for block in blocks[1:] for card in block]
    if len(blocks) == 2 and _looks_like_commanders(main, blocks[1]):
        rest_section: Section = "commander"
    else:
        rest_section = "sideboard"
    return [("main", card) for card in main] + [(rest_section, card) for card in rest]


def _looks_like_commanders(main: list[_Card], last: list[_Card]) -> bool:
    if not 1 <= len(last) <= 2 or any(card.quantity != 1 for card in last):
        return False
    total = sum(card.quantity for card in main) + len(last)
    return total in (100, 60)


def _merge(placed: list[tuple[Section, _Card]]) -> list[DeckEntry]:
    merged: dict[tuple[Section, str], DeckEntry] = {}
    for section, card in placed:
        key = (section, card.name.casefold())
        if key in merged:
            existing = merged[key]
            merged[key] = DeckEntry(existing.quantity + card.quantity, existing.name, section)
        else:
            merged[key] = DeckEntry(card.quantity, card.name, section)
    return list(merged.values())
