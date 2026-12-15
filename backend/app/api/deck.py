"""Deck routes. `/deck/validate` is free (no key); `/deck/analyze` and `/deck/suggest` run
Claude on the user's key.

Order inside an AI route, cheapest first, so a bad request never costs the user anything:
HTTPS check -> rate limit -> size limits (request model) -> key present -> parse and
validate the deck (DB only) -> audit cache -> Claude.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from pydantic import BaseModel, Field, field_validator

from app.api.limits import ai_rate_limit, free_rate_limit, require_https
from app.config import get_settings
from app.core.validator import SINGLETON_FORMATS, group_candidates
from app.db import get_pool
from app.services.deck_validation import DeckReport, check_decklist, lookup_cards
from app.services.llm.agent import SearchInput, run_agent, suggest_prompt
from app.services.llm.audit import (
    AuditResult,
    audit_cache,
    deck_hash,
    deck_prompt,
    deck_stats,
    run_audit,
)
from app.services.llm.client import ClientFactory, client_factory, read_provider_key
from app.services.search import SearchFilters, search_cards
from app.services.suggestion_check import CheckedSuggestions, check_suggestions

# Only so /docs shows an "Authorize" box for the key and the OpenAPI spec names the header.
# auto_error=False: it never rejects anything; `read_provider_key` does the real check, with
# our own messages, and its return value is discarded here.
provider_key_docs = APIKeyHeader(
    name="X-Provider-Key",
    scheme_name="AnthropicKey",
    description=(
        "Your own Anthropic API key. Sent with each AI request, used for that request only, "
        "and never stored or logged."
    ),
    auto_error=False,
)
AI_ROUTE = [Depends(require_https), Depends(ai_rate_limit), Security(provider_key_docs)]

router = APIRouter(prefix="/deck", tags=["deck"])

MAX_DECKLIST_LINES = 250
MAX_DECKLIST_CHARS = 20_000
MAX_GOAL_CHARS = 500
MAX_TOOL_TEXT_CHARS = 600  # rules text per search hit sent back to Claude


class DeckRequest(BaseModel):
    decklist: str = Field(max_length=MAX_DECKLIST_CHARS, description="pasted decklist text")
    format: str = Field(max_length=30, description="e.g. commander, modern")

    @field_validator("decklist")
    @classmethod
    def _line_limit(cls, text: str) -> str:
        if len(text.splitlines()) > MAX_DECKLIST_LINES:
            raise ValueError(f"decklist is over {MAX_DECKLIST_LINES} lines")
        return text


class SuggestRequest(DeckRequest):
    goal: str = Field("", max_length=MAX_GOAL_CHARS, description="what the player wants")
    max_price_per_card: float | None = Field(
        None, ge=0, le=100_000, description="USD, cheapest printing; applies to added cards"
    )


def _check(body: DeckRequest) -> DeckReport:
    with get_pool().connection() as conn:  # released before any Claude call
        return check_decklist(conn, body.decklist, body.format)


def _report_json(report: DeckReport) -> dict[str, Any]:
    return {
        "format": report.format,
        "valid": report.valid,
        "cards": [
            {
                "quantity": e.quantity,
                "section": e.section,
                "name": e.card.name,
                "oracle_id": e.card.oracle_id,
            }
            for e in report.entries
        ],
        "issues": [
            {
                "code": i.code,
                "message": i.message,
                "card_name": i.card_name,
                "warning": i.is_warning,
            }
            for i in report.issues
        ],
        "parse_errors": [
            {"line_number": p.line_number, "line": p.line, "reason": p.reason}
            for p in report.parse_errors
        ],
        "stats": deck_stats(report.entries).as_dict(),
    }


@router.post("/validate", dependencies=[Depends(free_rate_limit)])
def validate(body: DeckRequest) -> dict[str, Any]:
    """Parse, resolve and check a decklist. Free: needs no key and calls no model."""
    return _report_json(_check(body))


@router.post("/analyze", dependencies=AI_ROUTE)
def analyze(
    body: DeckRequest,
    request: Request,
    make_client: Annotated[ClientFactory, Depends(client_factory)],
) -> dict[str, Any]:
    """Whole-deck audit by Claude (simple tier) on the caller's X-Provider-Key."""
    key = read_provider_key(request.headers)
    report = _check(body)
    if not report.valid:
        raise HTTPException(
            422, {"message": "Fix the deck before it can be reviewed.", **_report_json(report)}
        )

    model = get_settings().claude_simple_model
    cache_key = deck_hash(report.entries, report.format, model)
    if (cached := audit_cache.get(cache_key)) is not None:
        return _audit_json(cached, report, cached=True)

    client = make_client(key)
    try:
        result = run_audit(client, model, report.entries, report.format)
    finally:
        client.close()
    audit_cache.put(cache_key, result)
    return _audit_json(result, report, cached=False)


def _audit_json(result: AuditResult, report: DeckReport, *, cached: bool) -> dict[str, Any]:
    return {
        "deck_hash": result.deck_hash,
        "cached": cached,
        "model": result.model,
        "format": report.format,
        "stats": result.stats.as_dict(),
        "audit": result.audit,
        "dropped_card_names": result.dropped_card_names,
        "warnings": [i.message for i in report.issues if i.is_warning],
    }


@router.post("/suggest", dependencies=AI_ROUTE)
def suggest(
    body: SuggestRequest,
    request: Request,
    make_client: Annotated[ClientFactory, Depends(client_factory)],
) -> dict[str, Any]:
    """Upgrade suggestions by the deckbuilding agent (deckbuilding tier) on X-Provider-Key.

    Reuses a cached audit of the same deck if there is one, else runs the audit first
    (simple tier). Every suggested card is then re-checked by the validator.
    """
    key = read_provider_key(request.headers)
    report = _check(body)
    if not report.valid:
        raise HTTPException(
            422, {"message": "Fix the deck before asking for suggestions.", **_report_json(report)}
        )

    settings = get_settings()
    fmt, entries = report.format, report.entries
    filters = SearchFilters(
        format=fmt,
        identity=_commander_identity(report) if fmt in SINGLETON_FORMATS else None,
        max_price=body.max_price_per_card,
        exclude_oracle_ids=sorted({e.card.oracle_id for e in entries}),
    )
    seen: set[str] = set()

    def search(args: SearchInput) -> str:
        narrowed = dataclasses.replace(
            filters, max_cmc=args.max_mana_value, type_contains=args.type_contains
        )
        with get_pool().connection() as conn:  # one short checkout per search
            hits = search_cards(conn, args.query, narrowed, k=args.limit, sort=args.sort)
        seen.update(h.name for h in hits)
        if not hits:
            return "No cards matched. Try other keywords or a looser phrase."
        return json.dumps(
            [
                {
                    "name": h.name,
                    "mana_cost": h.mana_cost,
                    "type_line": h.type_line,
                    "text": h.oracle_text[:MAX_TOOL_TEXT_CHARS],
                    "price_usd": h.price_usd,
                    "popularity_rank": h.edhrec_rank,
                }
                for h in hits
            ],
            separators=(",", ":"),
        )

    client = make_client(key)
    try:
        audit_model = settings.claude_simple_model
        audit_key = deck_hash(entries, fmt, audit_model)
        audit = audit_cache.get(audit_key)
        audit_was_cached = audit is not None
        if audit is None:
            audit = run_audit(client, audit_model, entries, fmt)
            audit_cache.put(audit_key, audit)
        prompt = suggest_prompt(
            deck_prompt(entries, fmt, audit.stats), audit.audit, body.goal, body.max_price_per_card
        )
        agent = run_agent(
            client, settings.claude_deckbuilding_model, prompt, search, lambda: set(seen)
        )
    finally:
        client.close()

    names = [c.name for c in agent.answer.add]
    with get_pool().connection() as conn:
        candidates = group_candidates(lookup_cards(conn, names), names) if names else {}
    checked = check_suggestions(entries, fmt, agent.answer, candidates, body.max_price_per_card)
    return _suggest_json(checked, agent.answer.reason, audit, audit_was_cached, agent, settings)


def _commander_identity(report: DeckReport) -> str:
    commanders = [e.card for e in report.entries if e.section == "commander"]
    return "".join(sorted(set().union(*(c.color_identity for c in commanders))))


def _suggest_json(
    checked: CheckedSuggestions,
    reason: str,
    audit: AuditResult,
    audit_was_cached: bool,
    agent: Any,
    settings: Any,
) -> dict[str, Any]:
    return {
        "model": settings.claude_deckbuilding_model,
        "reason": reason.strip(),
        "add": [
            {
                "name": a.card.name,
                "oracle_id": a.card.oracle_id,
                "quantity": a.quantity,
                "reason": a.reason,
                "price_usd": a.card.price_usd,
                "found_by_search": a.card.name in agent.names_seen,
            }
            for a in checked.adds
        ],
        "cut": [
            {
                "name": c.card.name,
                "oracle_id": c.card.oracle_id,
                "quantity": c.quantity,
                "reason": c.reason,
            }
            for c in checked.cuts
        ],
        "dropped": [{"kind": d.kind, "name": d.name, "reason": d.reason} for d in checked.dropped],
        "resulting_deck": {
            "valid": checked.valid,
            "issues": [
                {
                    "code": i.code,
                    "message": i.message,
                    "card_name": i.card_name,
                    "warning": i.is_warning,
                }
                for i in checked.issues
            ],
            "stats": deck_stats(checked.entries).as_dict(),
        },
        "audit": {
            "deck_hash": audit.deck_hash,
            "cached": audit_was_cached,
            "model": audit.model,
            **audit.audit,
        },
        "usage": {"model_calls": agent.rounds, "searches": agent.searches},
    }
