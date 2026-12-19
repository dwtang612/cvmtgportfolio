"""Environment-driven settings. Reads the repo-root .env locally; CI sets real env vars."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")  # never overrides variables already set (CI secrets win)

# Two Claude tiers, both run on the user's own key (BYOK). Deckbuilding (`/deck/suggest`: a
# multi-step tool-using agent that must reason about rules and synergy) gets the strongest
# model; every simpler single-call job (the `/deck/analyze` audit and anything like it) gets
# Sonnet. Override per tier with CLAUDE_DECKBUILDING_MODEL / CLAUDE_SIMPLE_MODEL.
DEFAULT_DECKBUILDING_MODEL = "claude-opus-5-5"
DEFAULT_SIMPLE_MODEL = "claude-sonnet-5-5"


# There is deliberately no Anthropic key setting: every AI request uses the caller's own key
# (X-Provider-Key header), and a request without one gets 401, never a key of ours.


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str | None
    claude_deckbuilding_model: str
    claude_simple_model: str
    # Requests per client IP per minute. AI routes spend the user's money and our CPU; the
    # free routes (search, validation, browsing) cost only DB time.
    ai_rate_limit_per_minute: int
    free_rate_limit_per_minute: int
    # Header the hosting proxy sets to the real client IP ("x-forwarded-for" on Cloud Run,
    # whose last entry is the one Google added). Unset means use the TCP peer address.
    trusted_client_ip_header: str | None
    # Reject AI requests that did not arrive over HTTPS (on in production; off for localhost).
    require_https: bool
    # Supabase project URL (https://<ref>.supabase.co), for checking sign-in tokens (Phase 4).
    # Not a secret: tokens are checked against the project's public keys. Unset means
    # signed-in routes answer 503, so nothing else breaks without it.
    supabase_url: str | None


def _int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value else default


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL"),
        claude_deckbuilding_model=os.getenv("CLAUDE_DECKBUILDING_MODEL")
        or DEFAULT_DECKBUILDING_MODEL,
        claude_simple_model=os.getenv("CLAUDE_SIMPLE_MODEL") or DEFAULT_SIMPLE_MODEL,
        ai_rate_limit_per_minute=_int("AI_RATE_LIMIT_PER_MINUTE", 10),
        free_rate_limit_per_minute=_int("FREE_RATE_LIMIT_PER_MINUTE", 120),
        trusted_client_ip_header=(os.getenv("TRUSTED_CLIENT_IP_HEADER") or "").lower() or None,
        require_https=os.getenv("REQUIRE_HTTPS", "").lower() in {"1", "true", "yes"},
        supabase_url=(os.getenv("SUPABASE_URL") or "").strip().rstrip("/") or None,
    )
