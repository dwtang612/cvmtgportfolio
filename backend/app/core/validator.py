"""Deck validator: deterministic deckbuilding rules, no DB, no network, no LLM.

Two pure steps, so every rule is testable with hand-built cards:

1. `resolve_entries` matches parsed decklist names to candidate cards (looked up from the
   DB by `app.services.deck_validation`) and picks one card per name, or reports why not.
2. `validate_deck` checks the resolved deck against the format's rules.

Name resolution. Exact, case-insensitive match on the full name or any face name. A full-name
match always beats a face-name match: some faces reuse a real card's name ("Emeritus of
Conflict // Lightning Bolt"), and "Lightning Bolt" in a decklist means the real card. Full
names are not unique either (Un-card variants, playtest cards), so when several still match:
    - exactly one is legal in the format: use it;
    - several are legal: report `ambiguous_name`, never guess;
    - none is legal: use the most played (lowest edhrec_rank); it fails legality anyway,
      which is the honest error.

Format rules:
    - Legality: legalities[format] must be "legal" or "restricted"; restricted means one copy.
    - Meld results (Brisela, Urza, Planeswalker...) are not deckable on their own.
    - Commander-style formats (`SINGLETON_FORMATS`): exact deck size including the
      commander(s); singleton; the commander is a legendary creature, a legendary Vehicle or
      Spacecraft with a power/toughness box (rule 903.3 since Edge of Eternities), or a card
      that says it can be your commander; one commander, or two that can pair (Partner,
      Friends forever, Choose a Background + a Background, Doctor's companion + a Time Lord
      Doctor); every card's color identity within the commanders' combined identity. The
      companion sits outside the deck but must match the identity. Sideboard entries are
      reported, not counted.
    - Constructed (`CONSTRUCTED_FORMATS`): at least 60 main deck cards, at most 15 sideboard
      cards (a companion counts as one), at most 4 copies of a card across main and sideboard.
    - Copy limits never apply to basic lands or to cards that say "A deck can have any number
      of cards named ..."; "A deck can have up to nine cards named ..." sets its own limit.
    - Maybeboard entries are ignored entirely.

Known gaps: "Partner with <name>" is treated like plain Partner (any partner allowed); Pauper
Commander, Oathbreaker and Gladiator are not supported yet.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from app.core.decklist_parser import DeckEntry, Section

# format -> exact deck size, commander(s) included
SINGLETON_FORMATS: dict[str, int] = {
    "commander": 100,
    "duel": 100,
    "brawl": 100,
    "standardbrawl": 60,
}
CONSTRUCTED_FORMATS = frozenset(
    {"standard", "pioneer", "modern", "legacy", "vintage", "pauper", "premodern", "timeless",
     "historic", "alchemy", "explorer", "penny", "oldschool"}
)  # fmt: skip
SUPPORTED_FORMATS = frozenset(SINGLETON_FORMATS) | CONSTRUCTED_FORMATS
PLANESWALKER_COMMANDER_FORMATS = frozenset({"brawl", "standardbrawl"})

CONSTRUCTED_MIN_MAIN = 60
CONSTRUCTED_MAX_SIDEBOARD = 15
CONSTRUCTED_MAX_COPIES = 4

_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
}  # fmt: skip
_ANY_NUMBER = re.compile(r"a deck can have any number of cards named", re.IGNORECASE)
_UP_TO = re.compile(r"a deck can have up to (\w+) cards named", re.IGNORECASE)
_BASIC_LAND = re.compile(r"^Basic (Snow )?Land\b")
_PARTNER = re.compile(r"\b(partner|friends forever)\b", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CardInfo:
    """The columns of `cards` the validator needs."""

    oracle_id: str
    name: str
    face_names: tuple[str, ...]
    layout: str
    type_line: str
    oracle_text: str
    color_identity: frozenset[str]
    legalities: Mapping[str, str] = field(hash=False)  # a dict cannot be hashed
    edhrec_rank: int | None = None
    mana_cost: str = ""  # for deck stats and AI context; validation ignores both
    cmc: float = 0.0
    price_usd: float | None = None  # cheapest paper printing; for budget checks
    # front face's printed power/toughness (text: "*" and "1+*" exist); None when it has no box
    power: str | None = None
    toughness: str | None = None

    def legality(self, fmt: str) -> str:
        return self.legalities.get(fmt, "not_legal")

    def is_legal_in(self, fmt: str) -> bool:
        return self.legality(fmt) in ("legal", "restricted")

    @property
    def front_type_line(self) -> str:
        return self.type_line.split(" // ")[0]

    @property
    def is_basic_land(self) -> bool:
        return bool(_BASIC_LAND.match(self.type_line))

    @property
    def is_meld_result(self) -> bool:
        # Meld front faces explain the meld ("...melds with..."); the melded back cards
        # (Brisela, Chittering Host) do not. Front-face meld lands have no mana cost either,
        # so the mana cost cannot tell them apart.
        return self.layout == "meld" and "meld" not in self.oracle_text.lower()

    @property
    def copy_limit_override(self) -> int | None:
        """None for normal cards, 0 for "any number", N for "up to N"."""
        if _ANY_NUMBER.search(self.oracle_text):
            return 0
        match = _UP_TO.search(self.oracle_text)
        if match:
            word = match.group(1).lower()
            return int(word) if word.isdigit() else _NUMBER_WORDS.get(word)
        return None


@dataclass(frozen=True, slots=True)
class ResolvedEntry:
    quantity: int
    section: Section
    input_name: str
    card: CardInfo


@dataclass(frozen=True, slots=True)
class Issue:
    code: str
    message: str
    card_name: str | None = None

    @property
    def is_warning(self) -> bool:
        """Warnings are reported but do not make the deck invalid."""
        return self.code in WARNING_CODES


WARNING_CODES = frozenset({"sideboard_ignored"})


@dataclass(slots=True)
class Resolution:
    entries: list[ResolvedEntry] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)


def name_key(name: str) -> str:
    """The lookup key for a card name. Matches Postgres lower() in the DB lookup."""
    return " ".join(name.split()).lower()


def card_keys(card: CardInfo) -> set[str]:
    return {name_key(card.name), *(name_key(face) for face in card.face_names)}


def resolve_entries(
    entries: Iterable[DeckEntry],
    candidates: Mapping[str, Sequence[CardInfo]],
    fmt: str,
) -> Resolution:
    """Pick one card per entry. `candidates` maps name_key(name) to every matching card."""
    result = Resolution()
    for entry in entries:
        if entry.section == "maybeboard":
            continue
        key = name_key(entry.name)
        found = list(candidates.get(key, ()))
        if not found:
            result.issues.append(
                Issue("unknown_card", f"No card named '{entry.name}'.", entry.name)
            )
            continue

        # A full-name match beats a face-name match: "Lightning Bolt" is the card, not the
        # back face of "Emeritus of Conflict // Lightning Bolt" (prepare layout).
        full_name = [card for card in found if name_key(card.name) == key]
        unique = {card.oracle_id: card for card in (full_name or found)}
        if len(unique) == 1:
            card = next(iter(unique.values()))
        else:
            legal = [c for c in unique.values() if c.is_legal_in(fmt)]
            if len(legal) == 1:
                card = legal[0]
            elif legal:
                names = ", ".join(sorted(c.name for c in legal))
                result.issues.append(
                    Issue(
                        "ambiguous_name",
                        f"'{entry.name}' matches several {fmt}-legal cards: {names}.",
                        entry.name,
                    )
                )
                continue
            else:
                card = min(unique.values(), key=_popularity)
        result.entries.append(ResolvedEntry(entry.quantity, entry.section, entry.name, card))
    return result


def validate_deck(entries: Sequence[ResolvedEntry], fmt: str) -> list[Issue]:
    if fmt not in SUPPORTED_FORMATS:
        supported = ", ".join(sorted(SUPPORTED_FORMATS))
        return [Issue("unsupported_format", f"Unknown format '{fmt}'. Supported: {supported}.")]

    issues = _legality_issues(entries, fmt)
    if fmt in SINGLETON_FORMATS:
        issues += _singleton_issues(entries, fmt)
    else:
        issues += _constructed_issues(entries)
    return issues


def _popularity(card: CardInfo) -> tuple[bool, int]:
    return (card.edhrec_rank is None, card.edhrec_rank or 0)


def _legality_issues(entries: Sequence[ResolvedEntry], fmt: str) -> list[Issue]:
    issues: list[Issue] = []
    copies = _copies_by_card(entries, ("commander", "main", "sideboard", "companion"))
    for card, quantity in copies.items():
        if card.is_meld_result:
            issues.append(
                Issue(
                    "meld_result",
                    f"{card.name} is the melded half of two cards and cannot be played on its own.",
                    card.name,
                )
            )
            continue
        status = card.legality(fmt)
        if status == "banned":
            issues.append(Issue("banned", f"{card.name} is banned in {fmt}.", card.name))
        elif status not in ("legal", "restricted"):
            issues.append(Issue("not_legal", f"{card.name} is not legal in {fmt}.", card.name))
        elif status == "restricted" and quantity > 1:
            issues.append(
                Issue(
                    "restricted",
                    f"{card.name} is restricted in {fmt}: 1 copy allowed, deck has {quantity}.",
                    card.name,
                )
            )
    return issues


def _singleton_issues(entries: Sequence[ResolvedEntry], fmt: str) -> list[Issue]:
    issues: list[Issue] = []
    commanders = [e.card for e in entries if e.section == "commander" for _ in range(e.quantity)]
    issues += _commander_issues(commanders, fmt)

    in_deck = [e for e in entries if e.section in ("commander", "main")]
    size = sum(e.quantity for e in in_deck)
    expected = SINGLETON_FORMATS[fmt]
    if size != expected:
        issues.append(
            Issue(
                "deck_size",
                f"A {fmt} deck has exactly {expected} cards including the commander; "
                f"this one has {size}.",
            )
        )

    for card, quantity in _copies_by_card(in_deck, ("commander", "main")).items():
        limit = _copy_limit(card, default=1)
        if limit is not None and quantity > limit:
            issues.append(
                Issue(
                    "too_many_copies",
                    f"{card.name}: {quantity} copies, {fmt} allows {limit}.",
                    card.name,
                )
            )

    if commanders and not any(i.code.startswith("commander") for i in issues):
        identity = frozenset().union(*(c.color_identity for c in commanders))
        checked = [e for e in entries if e.section in ("main", "companion")]
        for card in _copies_by_card(checked, ("main", "companion")):
            outside = card.color_identity - identity
            if outside:
                colors = "".join(c for c in "WUBRG" if c in outside)
                issues.append(
                    Issue(
                        "color_identity",
                        f"{card.name} has {colors} outside the commander's color identity.",
                        card.name,
                    )
                )

    sideboard = sum(e.quantity for e in entries if e.section == "sideboard")
    if sideboard:
        issues.append(
            Issue(
                "sideboard_ignored",
                f"{fmt} decks have no sideboard; {sideboard} sideboard card(s) were not counted.",
            )
        )
    return issues


def _commander_issues(commanders: list[CardInfo], fmt: str) -> list[Issue]:
    if not commanders:
        return [
            Issue(
                "commander_missing",
                "No commander found. Put it under a 'Commander' header in the decklist.",
            )
        ]
    if len(commanders) > 2:
        return [Issue("commander_count", f"{len(commanders)} commanders listed; at most 2.")]

    issues = [
        Issue(
            "commander_not_eligible",
            f"{card.name} cannot be a commander (it must be a legendary creature"
            + (" or planeswalker" if fmt in PLANESWALKER_COMMANDER_FORMATS else "")
            + ", a legendary Vehicle or Spacecraft with power and toughness"
            + ", or say it can be your commander).",
            card.name,
        )
        for card in commanders
        if not _can_be_commander(card, fmt, paired=len(commanders) == 2)
    ]
    if len(commanders) == 2 and not issues and not _can_pair(*commanders):
        a, b = commanders
        issues.append(
            Issue(
                "commander_pairing",
                f"{a.name} and {b.name} cannot be commanders together "
                "(they need Partner, Friends forever, a Background, or a Doctor's companion).",
            )
        )
    return issues


def _can_be_commander(card: CardInfo, fmt: str, paired: bool) -> bool:
    front = card.front_type_line
    if "Legendary" in front and "Creature" in front:
        return True
    # Since Edge of Eternities (rule 903.3): a legendary Vehicle or Spacecraft, but only one
    # with a power/toughness box. Deep Space 9 and The Eternity Elevator have none.
    if (
        "Legendary" in front
        and ("Vehicle" in front or "Spacecraft" in front)
        and card.power is not None
        and card.toughness is not None
    ):
        return True
    if fmt in PLANESWALKER_COMMANDER_FORMATS and "Legendary" in front and "Planeswalker" in front:
        return True
    if paired and "Background" in front:  # never alone; _can_pair checks the partner
        return True
    return "can be your commander" in card.oracle_text.lower()


def _can_pair(a: CardInfo, b: CardInfo) -> bool:
    if _PARTNER.search(a.oracle_text) and _PARTNER.search(b.oracle_text):
        return True
    for x, y in ((a, b), (b, a)):
        text = x.oracle_text.lower()
        if "choose a background" in text and "Background" in y.front_type_line:
            return True
        if "doctor's companion" in text and "Time Lord Doctor" in y.front_type_line:
            return True
    return False


def _constructed_issues(entries: Sequence[ResolvedEntry]) -> list[Issue]:
    issues: list[Issue] = []
    main = sum(e.quantity for e in entries if e.section in ("main", "commander"))
    if main < CONSTRUCTED_MIN_MAIN:
        issues.append(
            Issue(
                "deck_size",
                f"The main deck needs at least {CONSTRUCTED_MIN_MAIN} cards; it has {main}.",
            )
        )
    side = sum(e.quantity for e in entries if e.section in ("sideboard", "companion"))
    if side > CONSTRUCTED_MAX_SIDEBOARD:
        issues.append(
            Issue(
                "sideboard_size",
                f"The sideboard allows {CONSTRUCTED_MAX_SIDEBOARD} cards (companion included); "
                f"it has {side}.",
            )
        )
    sections = ("commander", "main", "sideboard", "companion")
    for card, quantity in _copies_by_card(entries, sections).items():
        limit = _copy_limit(card, default=CONSTRUCTED_MAX_COPIES)
        if limit is not None and quantity > limit:
            issues.append(
                Issue(
                    "too_many_copies",
                    f"{card.name}: {quantity} copies across main deck and sideboard, "
                    f"limit {limit}.",
                    card.name,
                )
            )
    return issues


def _copy_limit(card: CardInfo, default: int) -> int | None:
    """None means unlimited."""
    if card.is_basic_land:
        return None
    override = card.copy_limit_override
    if override == 0:
        return None
    return override if override is not None else default


def _copies_by_card(
    entries: Iterable[ResolvedEntry], sections: Iterable[str]
) -> dict[CardInfo, int]:
    """Total copies per card across the given sections (two spellings, one card)."""
    wanted = set(sections)
    by_id: dict[str, CardInfo] = {}
    counts: Counter[str] = Counter()
    for entry in entries:
        if entry.section in wanted:
            by_id[entry.card.oracle_id] = entry.card
            counts[entry.card.oracle_id] += entry.quantity
    return {by_id[oid]: n for oid, n in counts.items()}


def group_candidates(cards: Iterable[CardInfo], wanted: Iterable[str]) -> dict[str, list[CardInfo]]:
    """Index looked-up cards by every name_key they answer to, limited to `wanted` keys."""
    keys = {name_key(n) for n in wanted}
    out: dict[str, list[CardInfo]] = defaultdict(list)
    for card in cards:
        for key in card_keys(card) & keys:
            out[key].append(card)
    return dict(out)
