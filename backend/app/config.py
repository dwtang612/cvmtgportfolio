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


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str | None
    anthropic_api_key: str | None
    claude_deckbuilding_model: str
    claude_simple_model: str


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        claude_deckbuilding_model=os.getenv("CLAUDE_DECKBUILDING_MODEL")
        or DEFAULT_DECKBUILDING_MODEL,
        claude_simple_model=os.getenv("CLAUDE_SIMPLE_MODEL") or DEFAULT_SIMPLE_MODEL,
    )
