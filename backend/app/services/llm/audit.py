"""Whole-deck audit (`POST /deck/analyze`): one Claude call on the simple tier.

The deck is already parsed and validated (no key needed, no cost) before anything here
runs. Numbers we can count ourselves (lands, curve) are computed here, deterministically;
Claude is asked only for judgment. Its answer is structured JSON, validated with Pydantic,
and every card name it mentions must be a card in the deck: anything else is dropped and
reported, never shown as if it were real.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, ValidationError

from app.core.validator import ResolvedEntry, name_key
from app.services.llm.client import ClaudeFailure, to_failure

# Bump when the prompt or schema changes, so cached audits from the old prompt are not reused.
PROMPT_VERSION = "audit-v1"
MAX_TOKENS = 16_000
EFFORT = "medium"  # one structured analysis; high effort buys little here (measure before raising)
MAX_LIST_ITEMS = 5

Role = Literal[
    "ramp",
    "card_draw",
    "targeted_removal",
    "board_wipe",
    "counterspell",
    "protection",
    "tutor",
    "win_condition",
]
ROLES: tuple[str, ...] = Role.__args__  # type: ignore[attr-defined]

SYSTEM_PROMPT = """\
You are an expert Magic: The Gathering deckbuilder reviewing one player's deck.

The deck below is complete and already checked for legality. Each card is listed as
quantity, name, mana cost, type line and rules text. Judge only these cards, as written;
do not assume cards that are not listed, and do not recommend specific new cards (a
separate step does that).

Return:
- summary: two to four sentences on what the deck is and how well it is built.
- game_plan: how the deck wins and what it does in the early, middle and late game.
- strengths and weaknesses: up to five each, specific to this list (name the cards involved).
- roles: for each role, the cards in this deck that fill it, using their exact names as
  listed. Leave a role's list empty if no card fills it; do not stretch.
- upgrade_priorities: up to five areas to improve, most important first, each one sentence.

Use the counted stats you are given for land count and mana curve rather than recounting.
Be direct and concrete; skip generic advice that would apply to any deck."""

AUDIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "game_plan": {"type": "string"},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "weaknesses": {"type": "array", "items": {"type": "string"}},
        "roles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "role": {"type": "string", "enum": list(ROLES)},
                    "cards": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["role", "cards"],
                "additionalProperties": False,
            },
        },
        "upgrade_priorities": {"type": "array", "items": {"type": "string"}},
    },
    "required": [
        "summary",
        "game_plan",
        "strengths",
        "weaknesses",
        "roles",
        "upgrade_priorities",
    ],
    "additionalProperties": False,
}


class RoleCards(BaseModel):
    role: Role
    cards: list[str]


class AuditAnswer(BaseModel):
    """Claude's answer as received; untrusted until `_clean` has checked every card name."""

    summary: str
    game_plan: str
    strengths: list[str]
    weaknesses: list[str]
    roles: list[RoleCards]
    upgrade_priorities: list[str]


@dataclass(frozen=True, slots=True)
class DeckStats:
    cards: int
    lands: int
    nonland_cards: int
    average_mana_value: float  # nonland cards only
    curve: dict[str, int]  # nonland mana value -> count: "0" .. "6", "7+"
    color_identity: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "cards": self.cards,
            "lands": self.lands,
            "nonland_cards": self.nonland_cards,
            "average_mana_value": self.average_mana_value,
            "curve": self.curve,
            "color_identity": self.color_identity,
        }


@dataclass(slots=True)
class AuditResult:
    deck_hash: str
    model: str
    stats: DeckStats
    audit: dict[str, Any]
    dropped_card_names: list[str] = field(default_factory=list)


PLAYED_SECTIONS = ("commander", "companion", "main")
_WUBRG = "WUBRG"


def is_land(entry: ResolvedEntry) -> bool:
    return "Land" in entry.card.type_line.split(" // ")[0]  # front face decides (MDFC spells)


def deck_stats(entries: Sequence[ResolvedEntry]) -> DeckStats:
    played = [e for e in entries if e.section in ("commander", "main")]
    lands = sum(e.quantity for e in played if is_land(e))
    spells = [e for e in played if not is_land(e)]
    curve = {str(n): 0 for n in range(7)} | {"7+": 0}
    for e in spells:
        bucket = "7+" if e.card.cmc >= 7 else str(int(e.card.cmc))
        curve[bucket] += e.quantity
    nonland = sum(e.quantity for e in spells)
    total_mv = sum(e.card.cmc * e.quantity for e in spells)
    identity = set().union(*(e.card.color_identity for e in played)) if played else set()
    return DeckStats(
        cards=sum(e.quantity for e in played),
        lands=lands,
        nonland_cards=nonland,
        average_mana_value=round(total_mv / nonland, 2) if nonland else 0.0,
        curve=curve,
        color_identity=[c for c in _WUBRG if c in identity],
    )


def deck_hash(entries: Sequence[ResolvedEntry], fmt: str, model: str) -> str:
    """Same cards, sections, format, model and prompt version -> same hash, in any order."""
    rows = sorted((e.section, e.card.oracle_id, e.quantity) for e in entries)
    payload = json.dumps([PROMPT_VERSION, model, fmt, rows], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def deck_prompt(entries: Sequence[ResolvedEntry], fmt: str, stats: DeckStats) -> str:
    lines = [f"Format: {fmt}", "", "Counted stats (exact):", json.dumps(stats.as_dict()), ""]
    for section in PLAYED_SECTIONS:
        cards = [e for e in entries if e.section == section]
        if not cards:
            continue
        lines.append(f"## {section.title()} ({sum(e.quantity for e in cards)})")
        for e in sorted(cards, key=lambda e: (e.card.cmc, e.card.name)):
            text = " ".join(e.card.oracle_text.split())
            cost = e.card.mana_cost or "no cost"
            lines.append(f"{e.quantity} {e.card.name} | {cost} | {e.card.type_line} | {text}")
        lines.append("")
    return "\n".join(lines).rstrip()


def run_audit(
    client: anthropic.Anthropic,
    model: str,
    entries: Sequence[ResolvedEntry],
    fmt: str,
) -> AuditResult:
    stats = deck_stats(entries)
    try:
        response = client.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": deck_prompt(entries, fmt, stats)}],
            output_config={
                "effort": EFFORT,
                "format": {"type": "json_schema", "schema": AUDIT_SCHEMA},
            },
        )
    except anthropic.AnthropicError as exc:
        raise to_failure(exc, model) from None  # `from None`: no SDK detail in the chain

    if response.stop_reason == "refusal":
        raise ClaudeFailure(422, "Claude declined to review this deck.")
    if response.stop_reason == "max_tokens":
        raise ClaudeFailure(502, "Claude's review was cut off before it finished. Try again.")
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        answer = AuditAnswer.model_validate(json.loads(text))
    except (json.JSONDecodeError, ValidationError):
        raise ClaudeFailure(502, "Claude returned a review we could not read. Try again.") from None

    audit, dropped = _clean(answer, entries)
    return AuditResult(deck_hash(entries, fmt, model), model, stats, audit, dropped)


def _clean(
    answer: AuditAnswer, entries: Sequence[ResolvedEntry]
) -> tuple[dict[str, Any], list[str]]:
    """Keep only card names that are in this deck (canonical spelling); report the rest."""
    in_deck: dict[str, str] = {}
    for e in entries:
        for name in (e.card.name, *e.card.face_names):
            in_deck.setdefault(name_key(name), e.card.name)

    dropped: list[str] = []
    roles: list[dict[str, Any]] = []
    for role in ROLES:  # fixed order, every role present, duplicates merged
        cards: list[str] = []
        for item in (r for r in answer.roles if r.role == role):
            for name in item.cards:
                canonical = in_deck.get(name_key(name))
                if canonical is None:
                    dropped.append(name)
                elif canonical not in cards:
                    cards.append(canonical)
        roles.append({"role": role, "cards": cards})

    audit = {
        "summary": answer.summary.strip(),
        "game_plan": answer.game_plan.strip(),
        "strengths": [s.strip() for s in answer.strengths if s.strip()][:MAX_LIST_ITEMS],
        "weaknesses": [s.strip() for s in answer.weaknesses if s.strip()][:MAX_LIST_ITEMS],
        "roles": roles,
        "upgrade_priorities": [s.strip() for s in answer.upgrade_priorities if s.strip()][
            :MAX_LIST_ITEMS
        ],
    }
    return audit, sorted(set(dropped))


class AuditCache:
    """In-memory LRU of finished audits, keyed by deck hash. Holds no keys or user text.

    Fine while the backend is one instance; a second instance would just miss and pay again.
    """

    def __init__(self, max_entries: int = 512, ttl_seconds: float = 24 * 3600) -> None:
        self._items: OrderedDict[str, tuple[float, AuditResult]] = OrderedDict()
        self._max = max_entries
        self._ttl = ttl_seconds
        self._lock = threading.Lock()

    def get(self, key: str) -> AuditResult | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            stored_at, result = item
            if time.monotonic() - stored_at > self._ttl:
                del self._items[key]
                return None
            self._items.move_to_end(key)
            return result

    def put(self, key: str, result: AuditResult) -> None:
        with self._lock:
            self._items[key] = (time.monotonic(), result)
            self._items.move_to_end(key)
            while len(self._items) > self._max:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


audit_cache = AuditCache()
