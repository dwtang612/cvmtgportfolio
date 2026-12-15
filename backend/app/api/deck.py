"""Deck routes. `/deck/validate` is free (no key); `/deck/analyze` runs Claude on the user's key.

Order inside an AI route, cheapest first, so a bad request never costs the user anything:
HTTPS check -> rate limit -> size limits (request model) -> key present -> parse and
validate the deck (DB only) -> audit cache -> Claude.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.api.limits import ai_rate_limit, free_rate_limit, require_https
from app.config import get_settings
from app.db import get_pool
from app.services.deck_validation import DeckReport, check_decklist
from app.services.llm.audit import AuditResult, audit_cache, deck_hash, deck_stats, run_audit
from app.services.llm.client import ClientFactory, client_factory, read_provider_key

router = APIRouter(prefix="/deck", tags=["deck"])

MAX_DECKLIST_LINES = 250
MAX_DECKLIST_CHARS = 20_000


class DeckRequest(BaseModel):
    decklist: str = Field(max_length=MAX_DECKLIST_CHARS, description="pasted decklist text")
    format: str = Field(max_length=30, description="e.g. commander, modern")

    @field_validator("decklist")
    @classmethod
    def _line_limit(cls, text: str) -> str:
        if len(text.splitlines()) > MAX_DECKLIST_LINES:
            raise ValueError(f"decklist is over {MAX_DECKLIST_LINES} lines")
        return text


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


@router.post("/analyze", dependencies=[Depends(require_https), Depends(ai_rate_limit)])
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
