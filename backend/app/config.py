"""Environment-driven settings. Reads the repo-root .env locally; CI sets real env vars."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")  # never overrides variables already set (CI secrets win)


@dataclass(frozen=True, slots=True)
class Settings:
    database_url: str | None
    anthropic_api_key: str | None
    claude_model: str


def get_settings() -> Settings:
    return Settings(
        database_url=os.getenv("DATABASE_URL"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY"),
        claude_model=os.getenv("CLAUDE_MODEL", "claude-sonnet-5-5"),
    )
