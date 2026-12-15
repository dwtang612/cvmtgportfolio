"""The upgrade agent (`POST /deck/suggest`): Claude on the deckbuilding tier with one tool.

Claude reads the deck, its audit and the user's goal, searches our card database with
`search_cards` (keyword queries; format, color identity, budget and "not already in the
deck" are enforced by the route, not by Claude), and ends with structured JSON:
`{"add": [...], "cut": [...], "reason": "..."}`. That JSON is untrusted: the route re-checks
every card with the validator (`services/suggestion_check.py`) before the user sees it.

Cost on the user's key is bounded: at most MAX_ROUNDS model calls, MAX_TOKENS each, and the
last round forbids tools so the loop always ends with an answer or a clear failure.

A manual loop rather than the SDK's beta tool runner because the cap, the forced final
round and the per-tool error handling all need control the runner does not give.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, Field, ValidationError

from app.services.llm.client import ClaudeFailure, to_failure

MAX_ROUNDS = 8  # model calls per request, the last one without tools
MAX_TOKENS = 16_000  # per call
EFFORT = "high"  # agentic, rules-heavy work; Opus 5.5 would otherwise default to medium
MAX_ADDS = 10

SYSTEM_PROMPT = """\
You are an expert Magic: The Gathering deckbuilder improving one player's deck toward their
goal. You can only recommend real cards that exist in our database, and you find them with
the search_cards tool.

How to work:
- Read the deck, its audit and the player's goal. Decide which weaknesses matter most for
  that goal.
- Search for candidates. search_cards is keyword search over card names, type lines and
  rules text, not a semantic search: use words that appear on the cards you want ("destroy
  target creature", "draw a card", "add one mana of any color", "\\"each opponent\\""). Try
  several phrasings when a search comes back thin. Every result already obeys the deck's
  format, color identity and budget, and excludes cards already in the deck.
- Recommend only cards that appeared in your search results, spelled exactly as listed.
- Cut cards that are actually in the deck, spelled as listed in the deck.
- Recommend at most 10 additions, each with a cut, in order of impact. In commander
  formats every card is a single copy and the number of cards added must equal the number
  cut. In other formats keep the main deck at its current size.
- Each reason is one or two sentences: what the card does for this deck and this goal.
- If the deck is already well built for the goal, recommend fewer changes, or none.

Finish with your answer in the required JSON format."""

SEARCH_TOOL: dict[str, Any] = {
    "name": "search_cards",
    "description": (
        "Keyword search over every card legal for this deck (format, color identity and "
        "budget already applied; cards already in the deck are excluded). Supports "
        '"exact phrases", OR, and -excluded words. Returns name, mana cost, type line, rules '
        "text, price and popularity rank (lower is more played)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Keywords found on the cards wanted."},
            "type_contains": {
                "type": "string",
                "description": "Only cards whose type line contains this, e.g. Creature.",
            },
            "max_mana_value": {"type": "number", "description": "Highest mana value allowed."},
            "sort": {
                "type": "string",
                "enum": ["relevance", "popularity"],
                "description": "relevance (default) or popularity (most played first).",
            },
            "limit": {"type": "integer", "description": "Results to return, 1 to 20 (default 10)."},
        },
        "required": ["query"],
        "additionalProperties": False,
    },
}

_CHANGE = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "quantity": {"type": "integer"},
        "reason": {"type": "string"},
    },
    "required": ["name", "quantity", "reason"],
    "additionalProperties": False,
}
SUGGEST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "add": {"type": "array", "items": _CHANGE},
        "cut": {"type": "array", "items": _CHANGE},
        "reason": {"type": "string"},
    },
    "required": ["add", "cut", "reason"],
    "additionalProperties": False,
}

FINAL_ROUND_NOTE = (
    "The search budget for this request is used up. Do not call tools again: give your final "
    "answer now, in the required JSON format, using only cards from your earlier results."
)


class SearchInput(BaseModel):
    query: str
    type_contains: str | None = None
    max_mana_value: float | None = None
    sort: Literal["relevance", "popularity"] = "relevance"
    limit: int = Field(10, ge=1, le=20)


class Change(BaseModel):
    name: str
    quantity: int
    reason: str


class SuggestAnswer(BaseModel):
    """Claude's final answer as received: untrusted until checked by the validator."""

    add: list[Change]
    cut: list[Change]
    reason: str


# The route supplies this: runs one search with the deck's hard filters and returns the text
# for the tool result. Raises ValueError with a safe message for a bad search.
SearchFn = Callable[[SearchInput], str]


@dataclass(slots=True)
class AgentResult:
    answer: SuggestAnswer
    rounds: int  # model calls made
    searches: int  # search_cards calls that ran
    names_seen: set[str]  # every card name a search returned


def suggest_prompt(deck_text: str, audit: dict[str, Any], goal: str, budget: float | None) -> str:
    parts = [
        deck_text,
        "",
        "Audit of this deck (from a separate review):",
        json.dumps(audit, indent=1),
        "",
        f"Player's goal: {goal.strip() or 'Make the deck stronger overall.'}",
        f"Budget: {f'at most ${budget:.2f} per added card' if budget is not None else 'none'}",
    ]
    return "\n".join(parts)


def run_agent(
    client: anthropic.Anthropic,
    model: str,
    prompt: str,
    search: SearchFn,
    names_returned: Callable[[], set[str]],
) -> AgentResult:
    messages: list[dict[str, Any]] = [{"role": "user", "content": prompt}]
    searches = 0
    for round_number in range(1, MAX_ROUNDS + 1):
        final_round = round_number == MAX_ROUNDS
        try:
            response = client.messages.create(
                model=model,
                max_tokens=MAX_TOKENS,
                system=SYSTEM_PROMPT,
                tools=[SEARCH_TOOL],
                tool_choice={"type": "none"} if final_round else {"type": "auto"},
                messages=messages,
                output_config={
                    "effort": EFFORT,
                    "format": {"type": "json_schema", "schema": SUGGEST_SCHEMA},
                },
                cache_control={"type": "ephemeral"},  # later rounds reread the deck cheaply
            )
        except anthropic.AnthropicError as exc:
            raise to_failure(exc, model) from None

        if response.stop_reason == "refusal":
            raise ClaudeFailure(422, "Claude declined to suggest changes for this deck.")
        if response.stop_reason == "max_tokens":
            raise ClaudeFailure(502, "Claude's suggestions were cut off. Try again.")

        tool_calls = [b for b in response.content if b.type == "tool_use"]
        if response.stop_reason == "tool_use" and tool_calls and not final_round:
            # Append-only history: the assistant turn exactly as returned (thinking included).
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for call in tool_calls:
                content, is_error = _run_tool(call.name, call.input, search)
                searches += 0 if is_error else 1
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": call.id,
                        "content": content,
                        "is_error": is_error,
                    }
                )
            messages.append({"role": "user", "content": results})
            if round_number == MAX_ROUNDS - 1:
                messages.append({"role": "system", "content": FINAL_ROUND_NOTE})
            continue

        text = next((b.text for b in response.content if b.type == "text"), "")
        try:
            answer = SuggestAnswer.model_validate(json.loads(text))
        except (json.JSONDecodeError, ValidationError):
            raise ClaudeFailure(
                502, "Claude returned suggestions we could not read. Try again."
            ) from None
        return AgentResult(answer, round_number, searches, names_returned())

    raise ClaudeFailure(502, "Claude did not finish its suggestions. Try again.")  # unreachable


def _run_tool(name: str, raw_input: Any, search: SearchFn) -> tuple[str, bool]:
    if name != SEARCH_TOOL["name"]:
        return f"Unknown tool '{name}'. The only tool is search_cards.", True
    try:
        args = SearchInput.model_validate(raw_input)
    except ValidationError:
        return "Invalid search_cards input: query is required; limit is 1 to 20.", True
    try:
        return search(args), False
    except ValueError as exc:  # SearchError and friends carry safe messages
        return f"Search failed: {exc}", True
