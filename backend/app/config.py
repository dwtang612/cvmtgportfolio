"""Environment-driven settings. Reads the repo-root .env locally; CI sets real env vars."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")  # never overrides variables already set (CI secrets win)

EMBEDDING_DIMENSIONS = 768  # must match vector(768) in db/schema.sql


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str | None
    gemini_api_key: str | None
    anthropic_api_key: str | None
    gemini_embed_model: str
    gemini_chat_model: str
    claude_model: str


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL"),
        gemini_api_key=os.getenv("GEMINI_API_KEY"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        gemini_embed_model=os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-001"),
        gemini_chat_model=os.getenv("GEMINI_CHAT_MODEL", "gemini-2.5-flash"),
        claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
    )
