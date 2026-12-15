"""Check Claude's suggested changes against the rules before the user sees them. No LLM.

Request flow step 5: every add is re-resolved against our database and the changed deck is
run through the validator. A suggestion that fails is dropped and reported with the reason,
never silently "fixed" (no quantity clamping, no swapping in a similar card).

Checks, in order:
- cut: must name a card in the main deck, with no more copies than the deck has; the
  commander and companion are never cut.
- add: must resolve to exactly one real card (unknown and ambiguous names are dropped); not
  already in a singleton deck; within the per-card budget; quantity at least 1.
- then the changed deck is validated, and any add the validator objects to (legality, color
  identity, copy limits, meld results) is dropped, repeating until no add is at fault.
Problems no single add caused (e.g. deck size when adds and cuts do not balance) are left in
`issues` for the user to see; the deck is reported as invalid rather than patched.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from app.core.decklist_parser import DeckEntry
from app.core.validator import (
    SINGLETON_FORMATS,
    CardInfo,
    Issue,
    ResolvedEntry,
    name_key,
    resolve_entries,
    validate_deck,
)
from app.services.llm.agent import Change, SuggestAnswer

MAX_QUANTITY = 4


@dataclass(frozen=True, slots=True)
class Accepted:
    card: CardInfo
    quantity: int
    reason: str


@dataclass(frozen=True, slots=True)
class Dropped:
    kind: str  # "add" or "cut"
    name: str
    reason: str


@dataclass(slots=True)
class CheckedSuggestions:
    adds: list[Accepted] = field(default_factory=list)
    cuts: list[Accepted] = field(default_factory=list)
    dropped: list[Dropped] = field(default_factory=list)
    entries: list[ResolvedEntry] = field(default_factory=list)  # the deck after the changes
    issues: list[Issue] = field(default_factory=list)  # validator issues for that deck

    @property
    def valid(self) -> bool:
        return not any(not i.is_warning for i in self.issues)


def check_suggestions(
    deck: Sequence[ResolvedEntry],
    fmt: str,
    answer: SuggestAnswer,
    candidates: Mapping[str, Sequence[CardInfo]],
    max_price: float | None = None,
) -> CheckedSuggestions:
    """`candidates`: name_key -> matching cards for every added name (one DB lookup)."""
    out = CheckedSuggestions()
    _check_cuts(deck, answer.cut, out)
    _check_adds(deck, fmt, answer.add, candidates, max_price, out)

    while True:
        out.entries = _apply(deck, out.cuts, out.adds)
        out.issues = validate_deck(out.entries, fmt)
        added = {a.card.name: a for a in out.adds}
        at_fault = {i.card_name: i for i in out.issues if not i.is_warning and i.card_name in added}
        if not at_fault:
            return out
        for card_name, issue in at_fault.items():
            out.adds.remove(added[card_name])
            out.dropped.append(Dropped("add", card_name, issue.message))


def _check_cuts(deck: Sequence[ResolvedEntry], cuts: Sequence[Change], out: CheckedSuggestions):
    in_deck: dict[str, ResolvedEntry] = {}
    for e in deck:
        for key in {name_key(e.card.name), *(name_key(f) for f in e.card.face_names)}:
            # main beats other sections when a card name appears twice (main + sideboard)
            if key not in in_deck or e.section == "main":
                in_deck[key] = e
    cut_so_far: dict[str, int] = {}
    for change in cuts:
        entry = in_deck.get(name_key(change.name))
        if entry is None:
            out.dropped.append(Dropped("cut", change.name, "Not in this deck."))
        elif entry.section in ("commander", "companion"):
            out.dropped.append(
                Dropped("cut", entry.card.name, f"The {entry.section} is not cut here.")
            )
        elif entry.section != "main":
            out.dropped.append(Dropped("cut", entry.card.name, "Only main-deck cards are cut."))
        elif change.quantity < 1:
            out.dropped.append(Dropped("cut", entry.card.name, "Quantity must be at least 1."))
        elif cut_so_far.get(entry.card.oracle_id, 0) + change.quantity > entry.quantity:
            out.dropped.append(
                Dropped(
                    "cut",
                    entry.card.name,
                    f"The deck has only {entry.quantity} of it.",
                )
            )
        else:
            cut_so_far[entry.card.oracle_id] = (
                cut_so_far.get(entry.card.oracle_id, 0) + change.quantity
            )
            out.cuts.append(Accepted(entry.card, change.quantity, change.reason.strip()))


def _check_adds(
    deck: Sequence[ResolvedEntry],
    fmt: str,
    adds: Sequence[Change],
    candidates: Mapping[str, Sequence[CardInfo]],
    max_price: float | None,
    out: CheckedSuggestions,
) -> None:
    in_deck = {e.card.oracle_id for e in deck if e.section != "sideboard"}
    added: set[str] = set()
    for change in adds:
        if not 1 <= change.quantity <= MAX_QUANTITY:
            out.dropped.append(
                Dropped("add", change.name, f"Quantity must be 1 to {MAX_QUANTITY}.")
            )
            continue
        resolution = resolve_entries(
            [DeckEntry(change.quantity, change.name, "main")], candidates, fmt
        )
        if not resolution.entries:
            reason = resolution.issues[0].message if resolution.issues else "Not a known card."
            out.dropped.append(Dropped("add", change.name, reason))
            continue
        card = resolution.entries[0].card
        if card.oracle_id in added:
            out.dropped.append(Dropped("add", card.name, "Suggested twice."))
        elif fmt in SINGLETON_FORMATS and card.oracle_id in in_deck:
            out.dropped.append(Dropped("add", card.name, "Already in the deck."))
        elif max_price is not None and card.price_usd is not None and card.price_usd > max_price:
            out.dropped.append(
                Dropped(
                    "add", card.name, f"${card.price_usd:.2f} is over your ${max_price:.2f} budget."
                )
            )
        else:
            added.add(card.oracle_id)
            out.adds.append(Accepted(card, change.quantity, change.reason.strip()))


def _apply(
    deck: Sequence[ResolvedEntry], cuts: Sequence[Accepted], adds: Sequence[Accepted]
) -> list[ResolvedEntry]:
    remove: dict[str, int] = {}
    for c in cuts:
        remove[c.card.oracle_id] = remove.get(c.card.oracle_id, 0) + c.quantity
    result: list[ResolvedEntry] = []
    for e in deck:
        quantity = e.quantity
        if e.section == "main" and (n := remove.pop(e.card.oracle_id, 0)):
            quantity -= n
        if quantity > 0:
            result.append(ResolvedEntry(quantity, e.section, e.input_name, e.card))
    result += [ResolvedEntry(a.quantity, "main", a.card.name, a.card) for a in adds]
    return result
