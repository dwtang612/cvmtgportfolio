"""Pure mapping from a Scryfall oracle_cards object to a `cards` row.

No I/O here: everything is deterministic and unit tested. See
docs/architecture.md ("Database" and "Ingestion rules") for the field-by-field contract.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

# Non-game objects that should never be deckbuilding candidates.
SKIPPED_LAYOUTS = frozenset(
    {
        "token",
        "double_faced_token",
        "emblem",
        "art_series",
        "vanguard",
        "scheme",
        "planar",
        # Reversible cards are reprints whose faces share an oracle_id with a
        # normal card that is already in the file; keeping them would collide.
        "reversible_card",
    }
)
SKIPPED_SET_TYPES = frozenset({"memorabilia", "token", "minigame"})

IMAGE_KEYS = ("small", "normal", "large", "art_crop")
FACE_KEYS = ("name", "mana_cost", "type_line", "oracle_text", "power", "toughness", "loyalty")

FACE_TEXT_SEPARATOR = "\n//\n"


@dataclass(frozen=True, slots=True)
class CardRow:
    oracle_id: str
    name: str
    face_names: list[str]
    layout: str
    mana_cost: str | None
    cmc: Decimal
    type_line: str
    oracle_text: str | None
    card_faces: list[dict[str, Any]] | None
    colors: list[str]
    color_identity: list[str]
    keywords: list[str]
    produced_mana: list[str]
    power: str | None
    toughness: str | None
    loyalty: str | None
    legalities: dict[str, str]
    game_changer: bool
    edhrec_rank: int | None
    prices_usd: Decimal | None
    image_uris: dict[str, Any] | None
    scryfall_uri: str | None
    content_hash: str

    def rules_text(self) -> str:
        return rules_text(self.name, self.mana_cost, self.type_line, self.oracle_text)


def should_skip(card: dict[str, Any], game_card_ids: AbstractSet[str] = frozenset()) -> bool:
    """True for objects that are not deck cards.

    `game_card_ids`: oracle_ids with at least one real game printing, from default_cards.
    An oracle_cards object's `set_type` describes only the one printing Scryfall picked to
    represent the card, and Scryfall changes that pick: on 2026-12-15 it moved Tundra, Choke,
    Squirrel Farm and 241 other real cards to memorabilia reprints, and skipping on set_type
    alone deleted them. So a memorabilia/token/minigame representative is skipped only when
    the card has no game printing anywhere (Theros Hero cards, Dungeons, challenge decks).
    """
    if card.get("layout") in SKIPPED_LAYOUTS:
        return True
    if card.get("set_type") in SKIPPED_SET_TYPES and _oracle_id(card) not in game_card_ids:
        return True
    # Stragglers that are not deck cards: token Roles printed in normal sets ("Token
    # Enchantment ..."), and helper objects typed just "Card" (e.g. "Red Mana").
    type_line = card.get("type_line") or ""
    return type_line.startswith("Token") or type_line == "Card"


def _oracle_id(card: dict[str, Any]) -> str | None:
    faces = card.get("card_faces") or [{}]
    return card.get("oracle_id") or faces[0].get("oracle_id")


def rules_text(name: str, mana_cost: str | None, type_line: str, oracle_text: str | None) -> str:
    """A card's rules identity. content_hash is sha256 of this and nothing else, so prices,
    legality and rank changes never count as a text change."""
    return " | ".join([name, mana_cost or "", type_line, oracle_text or ""])


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def map_card(card: dict[str, Any], game_card_ids: AbstractSet[str] = frozenset()) -> CardRow | None:
    """Map one Scryfall card object; returns None for skipped or unusable objects."""
    if should_skip(card, game_card_ids):
        return None

    faces: list[dict[str, Any]] = card.get("card_faces") or []
    front = faces[0] if faces else {}

    oracle_id = card.get("oracle_id") or front.get("oracle_id")
    if not oracle_id:
        return None

    name = card["name"]
    mana_cost = card["mana_cost"] if "mana_cost" in card else front.get("mana_cost")
    type_line = card.get("type_line") or " // ".join(f.get("type_line", "") for f in faces)
    oracle_text = card.get("oracle_text")
    if oracle_text is None and faces:
        oracle_text = FACE_TEXT_SEPARATOR.join(f.get("oracle_text", "") for f in faces)

    colors = card.get("colors")
    if colors is None:
        colors = sorted({c for f in faces for c in f.get("colors", [])})

    row_text = rules_text(name, mana_cost, type_line, oracle_text)

    return CardRow(
        oracle_id=oracle_id,
        name=name,
        face_names=[f["name"] for f in faces if f.get("name")] or [name],
        layout=card.get("layout", "normal"),
        mana_cost=mana_cost,
        cmc=_to_decimal(card.get("cmc")) or Decimal(0),
        type_line=type_line,
        oracle_text=oracle_text,
        card_faces=[_strip_face(f) for f in faces] or None,
        colors=list(colors),
        color_identity=list(card.get("color_identity", [])),
        keywords=list(card.get("keywords", [])),
        produced_mana=list(card.get("produced_mana", [])),
        power=card.get("power", front.get("power")),
        toughness=card.get("toughness", front.get("toughness")),
        loyalty=card.get("loyalty", front.get("loyalty")),
        legalities=dict(card.get("legalities", {})),
        game_changer=bool(card.get("game_changer", False)),
        edhrec_rank=card.get("edhrec_rank"),
        prices_usd=_pick_price(card.get("prices") or {}),
        image_uris=_pick_images(card, faces),
        scryfall_uri=card.get("scryfall_uri"),
        content_hash=content_hash(row_text),
    )


# Printings that exist but are not real, playable paper copies you could buy for a deck.
_PRICE_SKIPPED_LAYOUTS = SKIPPED_LAYOUTS - {"reversible_card"}  # reversible Sol Ring is real
PRICE_KEYS = ("usd", "usd_foil", "usd_etched")


@dataclass(frozen=True, slots=True)
class PrintingRow:
    """One paper printing from default_cards, as stored in `printings`."""

    scryfall_id: str
    oracle_id: str
    set_code: str
    set_name: str
    collector_number: str
    lang: str
    released_at: str | None  # ISO date
    rarity: str | None
    finishes: tuple[str, ...]
    usd: Decimal | None
    usd_foil: Decimal | None
    usd_etched: Decimal | None
    image_uris: dict[str, Any] | None

    def copy_row(self) -> tuple[Any, ...]:
        return (
            self.scryfall_id,
            self.oracle_id,
            self.set_code,
            self.set_name,
            self.collector_number,
            self.lang,
            self.released_at,
            self.rarity,
            list(self.finishes),
            self.usd,
            self.usd_foil,
            self.usd_etched,
            json.dumps(self.image_uris) if self.image_uris is not None else None,
        )


def is_paper_game_printing(card: dict[str, Any]) -> bool:
    """A real paper copy of a game card: not digital, oversized, gold-bordered or a token."""
    return not (
        card.get("digital")
        or card.get("oversized")
        or card.get("border_color") == "gold"  # World Championship decks: not tournament legal
        or card.get("layout") in _PRICE_SKIPPED_LAYOUTS
        or card.get("set_type") in SKIPPED_SET_TYPES
    )


def game_printing_oracle_id(card: dict[str, Any]) -> str | None:
    """The oracle_id of a default_cards printing that is a real paper game printing, else None."""
    return _oracle_id(card) if is_paper_game_printing(card) else None


def printing_price(card: dict[str, Any]) -> tuple[str, Decimal] | None:
    """(oracle_id, cheapest USD across finishes) for one printing from default_cards.

    oracle_cards prices a single "most recognizable" printing (e.g. Dark Ritual from a $11
    Commander precon instead of its $0.44 reprint). Budget filters need the cheapest copy,
    so the ingester folds every printing through this and keeps the minimum per oracle_id.
    """
    if not is_paper_game_printing(card):
        return None
    oracle_id = _oracle_id(card)
    prices = card.get("prices") or {}
    values = [v for v in (_to_decimal(prices.get(k)) for k in PRICE_KEYS) if v is not None]
    if not oracle_id or not values:
        return None
    return oracle_id, min(values)


def map_printing(card: dict[str, Any]) -> PrintingRow | None:
    """The `printings` row for a paper printing, or None (skipped, or missing an identifier)."""
    oracle_id = _oracle_id(card)
    required = (card.get("id"), oracle_id, card.get("set"), card.get("collector_number"))
    if not is_paper_game_printing(card) or not all(required):
        return None
    prices = card.get("prices") or {}
    faces = card.get("card_faces") or []
    return PrintingRow(
        scryfall_id=card["id"],
        oracle_id=oracle_id,
        set_code=card["set"].lower(),
        set_name=card.get("set_name") or card["set"].upper(),
        collector_number=card["collector_number"],
        lang=card.get("lang") or "en",
        released_at=card.get("released_at"),
        rarity=card.get("rarity"),
        finishes=tuple(card.get("finishes") or ()),
        usd=_to_decimal(prices.get("usd")),
        usd_foil=_to_decimal(prices.get("usd_foil")),
        usd_etched=_to_decimal(prices.get("usd_etched")),
        image_uris=_pick_images(card, faces),
    )


def _strip_face(face: dict[str, Any]) -> dict[str, Any]:
    return {k: face[k] for k in FACE_KEYS if face.get(k) is not None}


def _pick_price(prices: dict[str, Any]) -> Decimal | None:
    for key in ("usd", "usd_foil", "usd_etched"):
        value = _to_decimal(prices.get(key))
        if value is not None:
            return value
    return None


def _pick_images(card: dict[str, Any], faces: list[dict[str, Any]]) -> dict[str, Any] | None:
    # Split, flip and adventure cards keep one top-level image; true DFCs put one on each face.
    if card.get("image_uris"):
        return _image_subset(card["image_uris"])
    face_images = [_image_subset(f["image_uris"]) for f in faces if f.get("image_uris")]
    return {"faces": face_images} if face_images else None


def _image_subset(uris: dict[str, Any]) -> dict[str, str]:
    return {k: uris[k] for k in IMAGE_KEYS if uris.get(k)}


def _to_decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def row_to_db_params(row: CardRow) -> dict[str, Any]:
    """Parameters for the upsert statement; JSON columns are pre-serialized."""
    return {
        "oracle_id": row.oracle_id,
        "name": row.name,
        "face_names": row.face_names,
        "layout": row.layout,
        "mana_cost": row.mana_cost,
        "cmc": row.cmc,
        "type_line": row.type_line,
        "oracle_text": row.oracle_text,
        "card_faces": json.dumps(row.card_faces) if row.card_faces is not None else None,
        "colors": row.colors,
        "color_identity": row.color_identity,
        "keywords": row.keywords,
        "produced_mana": row.produced_mana,
        "power": row.power,
        "toughness": row.toughness,
        "loyalty": row.loyalty,
        "legalities": json.dumps(row.legalities),
        "game_changer": row.game_changer,
        "edhrec_rank": row.edhrec_rank,
        "prices_usd": row.prices_usd,
        "image_uris": json.dumps(row.image_uris) if row.image_uris is not None else None,
        "scryfall_uri": row.scryfall_uri,
        "content_hash": row.content_hash,
    }
