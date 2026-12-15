"""Model tiers: deckbuilding gets the strongest model, simple jobs get Sonnet."""

from __future__ import annotations

import pytest

from app.config import DEFAULT_DECKBUILDING_MODEL, DEFAULT_SIMPLE_MODEL, get_settings


@pytest.fixture
def no_model_env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    monkeypatch.delenv("CLAUDE_DECKBUILDING_MODEL", raising=False)
    monkeypatch.delenv("CLAUDE_SIMPLE_MODEL", raising=False)
    return monkeypatch


def test_default_tiers(no_model_env: pytest.MonkeyPatch) -> None:
    settings = get_settings()
    assert settings.claude_deckbuilding_model == "claude-opus-5-5"
    assert settings.claude_simple_model == "claude-sonnet-5-5"
    assert DEFAULT_DECKBUILDING_MODEL != DEFAULT_SIMPLE_MODEL


def test_each_tier_overrides_independently(no_model_env: pytest.MonkeyPatch) -> None:
    no_model_env.setenv("CLAUDE_DECKBUILDING_MODEL", "claude-fable-5-2")
    settings = get_settings()
    assert settings.claude_deckbuilding_model == "claude-fable-5-2"
    assert settings.claude_simple_model == DEFAULT_SIMPLE_MODEL


def test_blank_override_falls_back_to_default(no_model_env: pytest.MonkeyPatch) -> None:
    no_model_env.setenv("CLAUDE_SIMPLE_MODEL", "")
    assert get_settings().claude_simple_model == DEFAULT_SIMPLE_MODEL
