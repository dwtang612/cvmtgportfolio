"""Hand-trimmed Scryfall oracle_cards objects covering each layout we care about.

Kept as Python (not JSON) so fixtures live in git without fighting the *.json ignore.
Only fields the mapper reads are included; values mirror real Scryfall shapes.
"""

from copy import deepcopy

# Scryfall type lines use an em dash; built from its code point so source files never
# contain the literal character (house rule) and formatters cannot rewrite it.
DASH = chr(0x2014)

SOL_RING = {
    "object": "card",
    "oracle_id": "6ad8011d-3471-4369-9d68-b264cc027487",
    "name": "Sol Ring",
    "layout": "normal",
    "set_type": "commander",
    "mana_cost": "{1}",
    "cmc": 1.0,
    "type_line": "Artifact",
    "oracle_text": "{T}: Add {C}{C}.",
    "colors": [],
    "color_identity": [],
    "keywords": [],
    "produced_mana": ["C"],
    "legalities": {"commander": "legal", "vintage": "restricted", "modern": "not_legal"},
    "game_changer": True,
    "edhrec_rank": 1,
    "prices": {"usd": "1.49", "usd_foil": "4.00", "usd_etched": None},
    "image_uris": {
        "small": "https://cards.scryfall.io/small/front/sol.jpg",
        "normal": "https://cards.scryfall.io/normal/front/sol.jpg",
        "large": "https://cards.scryfall.io/large/front/sol.jpg",
        "png": "https://cards.scryfall.io/png/front/sol.png",
        "art_crop": "https://cards.scryfall.io/art_crop/front/sol.jpg",
        "border_crop": "https://cards.scryfall.io/border_crop/front/sol.jpg",
    },
    "flavor_text": "Lost to time.",
    "artist": "Mark Tedin",
    "scryfall_uri": "https://scryfall.com/card/c21/263/sol-ring",
}

DELVER = {
    "object": "card",
    "oracle_id": "f8b2a1c4-3e5d-4c1a-9b7e-2d6f8a0c1e3b",
    "name": "Delver of Secrets // Insectile Aberration",
    "layout": "transform",
    "set_type": "expansion",
    "cmc": 1.0,
    "type_line": f"Creature {DASH} Human Wizard // Creature {DASH} Human Insect",
    "color_identity": ["U"],
    "keywords": ["Flying", "Transform"],
    "legalities": {"commander": "legal", "legacy": "legal"},
    "edhrec_rank": 3000,
    "prices": {"usd": None, "usd_foil": "2.10"},
    "card_faces": [
        {
            "name": "Delver of Secrets",
            "mana_cost": "{U}",
            "type_line": f"Creature {DASH} Human Wizard",
            "oracle_text": "At the beginning of your upkeep, look at the top card of your library.",
            "colors": ["U"],
            "power": "1",
            "toughness": "1",
            "artist": "Matt Stewart",
            "image_uris": {"small": "https://x/s1.jpg", "normal": "https://x/n1.jpg"},
        },
        {
            "name": "Insectile Aberration",
            "mana_cost": "",
            "type_line": f"Creature {DASH} Human Insect",
            "oracle_text": "Flying",
            "colors": ["U"],
            "power": "3",
            "toughness": "2",
            "image_uris": {"small": "https://x/s2.jpg", "normal": "https://x/n2.jpg"},
        },
    ],
}

FIRE_ICE = {
    "object": "card",
    "oracle_id": "a1b2c3d4-0000-4000-8000-000000000001",
    "name": "Fire // Ice",
    "layout": "split",
    "set_type": "expansion",
    "mana_cost": "{1}{R} // {1}{U}",
    "cmc": 4.0,
    "type_line": "Instant // Instant",
    "colors": ["R", "U"],
    "color_identity": ["R", "U"],
    "legalities": {"commander": "legal"},
    "prices": {},
    "image_uris": {"normal": "https://x/fire_ice.jpg"},
    "card_faces": [
        {
            "name": "Fire",
            "mana_cost": "{1}{R}",
            "type_line": "Instant",
            "oracle_text": "Fire deals 2 damage divided as you choose.",
        },
        {
            "name": "Ice",
            "mana_cost": "{1}{U}",
            "type_line": "Instant",
            "oracle_text": "Tap target permanent. Draw a card.",
        },
    ],
}

TOKEN = {
    "object": "card",
    "oracle_id": "a1b2c3d4-0000-4000-8000-000000000002",
    "name": "Treasure",
    "layout": "token",
    "set_type": "token",
    "type_line": f"Token Artifact {DASH} Treasure",
}

REVERSIBLE = {
    "object": "card",
    "name": "Sol Ring // Sol Ring",
    "layout": "reversible_card",
    "set_type": "box",
    "card_faces": [
        {"oracle_id": SOL_RING["oracle_id"], "name": "Sol Ring"},
        {"oracle_id": SOL_RING["oracle_id"], "name": "Sol Ring"},
    ],
}


def sample(card: dict, **overrides) -> dict:
    out = deepcopy(card)
    out.update(overrides)
    return out


_printing_ids = iter(range(1, 10_000))


def printing(card: dict, set_code: str, number: str, **overrides) -> dict:
    """A default_cards object: one printing of `card`, with its own Scryfall id."""
    defaults = {
        "id": f"00000000-0000-4000-a000-{next(_printing_ids):012d}",
        "set": set_code,
        "set_name": set_code.upper() + " Set",
        "collector_number": number,
        "lang": "en",
        "released_at": "2021-04-23",
        "rarity": "uncommon",
        "finishes": ["nonfoil", "foil"],
    }
    return sample(card, **{**defaults, **overrides})
