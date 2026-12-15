"""The audit's deterministic parts: stats, hashing, name cleaning, cache. No DB, no Claude."""

from __future__ import annotations

import pytest

from app.core.validator import CardInfo, ResolvedEntry
from app.services.llm import audit as audit_mod
from app.services.llm.audit import (
    ROLES,
    AuditAnswer,
    AuditCache,
    AuditResult,
    _clean,
    deck_hash,
    deck_prompt,
    deck_stats,
)


def card(name, type_line, cmc=0.0, identity="", oracle_id=None, faces=None, cost=""):
    return CardInfo(
        oracle_id=oracle_id or f"id-{name}",
        name=name,
        face_names=tuple(faces or [name]),
        layout="normal",
        type_line=type_line,
        oracle_text=f"{name} text",
        color_identity=frozenset(identity),
        legalities={},
        mana_cost=cost,
        cmc=cmc,
    )


def entry(c, qty=1, section="main"):
    return ResolvedEntry(quantity=qty, section=section, input_name=c.name, card=c)


ISLAND = card("Island", "Basic Land - Island", identity="U")
BOLT = card("Lightning Bolt", "Instant", 1, "R", cost="{R}")
TITAN = card("Big Titan", "Creature - Giant", 9, "G")
MDFC = card(
    "Spell // Land",
    "Instant // Land",
    3,
    "B",
    faces=["Spell", "Land"],
)
COMMANDER = card("The General", "Legendary Creature - Human", 4, "WU")
SIDE = card("Side Card", "Instant", 2, "B")


def test_stats_count_lands_curve_and_identity():
    stats = deck_stats(
        [
            entry(COMMANDER, section="commander"),
            entry(ISLAND, 30),
            entry(BOLT, 4),
            entry(TITAN),
            entry(MDFC),
            entry(SIDE, section="sideboard"),
        ]
    )
    assert stats.cards == 37  # sideboard not counted
    assert stats.lands == 30  # the MDFC's front face is a spell
    assert stats.nonland_cards == 7
    assert stats.curve == {"0": 0, "1": 4, "2": 0, "3": 1, "4": 1, "5": 0, "6": 0, "7+": 1}
    assert stats.average_mana_value == round((4 * 1 + 3 + 4 + 9) / 7, 2)
    assert stats.color_identity == ["W", "U", "B", "R", "G"]  # WUBRG order, sideboard ignored


def test_stats_of_an_empty_deck():
    stats = deck_stats([])
    assert (stats.cards, stats.lands, stats.average_mana_value) == (0, 0, 0.0)
    assert stats.color_identity == []


def test_hash_ignores_order_and_names_but_not_content():
    a = [entry(ISLAND, 59), entry(BOLT)]
    h = deck_hash(a, "vintage", "m")
    assert deck_hash(list(reversed(a)), "vintage", "m") == h
    assert deck_hash([entry(ISLAND, 58), entry(BOLT)], "vintage", "m") != h
    assert deck_hash(a, "legacy", "m") != h
    assert deck_hash(a, "vintage", "other-model") != h
    assert deck_hash([entry(ISLAND, 59), entry(BOLT, section="sideboard")], "vintage", "m") != h


def test_hash_changes_with_prompt_version(monkeypatch):
    a = [entry(ISLAND)]
    before = deck_hash(a, "vintage", "m")
    monkeypatch.setattr(audit_mod, "PROMPT_VERSION", "audit-v999")
    assert deck_hash(a, "vintage", "m") != before


def test_prompt_lists_played_cards_cheapest_first_with_exact_stats():
    entries = [entry(TITAN), entry(BOLT, 4), entry(COMMANDER, section="commander")]
    text = deck_prompt(entries, "commander", deck_stats(entries))
    assert text.index("## Commander") < text.index("## Main")
    assert text.index("4 Lightning Bolt | {R} | Instant") < text.index("1 Big Titan")
    assert "no cost" in text  # cards without a mana cost say so
    assert '"lands": 0' in text


def test_clean_keeps_only_deck_cards_in_canonical_spelling():
    answer = AuditAnswer(
        summary=" s ",
        game_plan="g",
        strengths=["a", " ", "b", "c", "d", "e", "f"],
        weaknesses=[],
        roles=[
            {"role": "targeted_removal", "cards": ["lightning bolt", "Murder"]},
            {"role": "targeted_removal", "cards": ["Lightning Bolt"]},  # duplicate role entry
            {"role": "win_condition", "cards": ["Land"]},  # a face name
        ],
        upgrade_priorities=["x"],
    )
    audit, dropped = _clean(answer, [entry(BOLT, 4), entry(MDFC)])
    roles = {r["role"]: r["cards"] for r in audit["roles"]}
    assert [r["role"] for r in audit["roles"]] == list(ROLES)
    assert roles["targeted_removal"] == ["Lightning Bolt"]
    assert roles["win_condition"] == ["Spell // Land"]
    assert dropped == ["Murder"]
    assert audit["summary"] == "s"
    assert audit["strengths"] == ["a", "b", "c", "d", "e"]  # blanks dropped, capped at 5


def test_unknown_role_is_rejected_by_the_model():
    with pytest.raises(ValueError):
        AuditAnswer(
            summary="s",
            game_plan="g",
            strengths=[],
            weaknesses=[],
            roles=[{"role": "made_up", "cards": []}],
            upgrade_priorities=[],
        )


def _result(tag: str) -> AuditResult:
    return AuditResult(tag, "m", deck_stats([]), {"summary": tag})


def test_cache_is_lru_bounded():
    cache = AuditCache(max_entries=2)
    cache.put("a", _result("a"))
    cache.put("b", _result("b"))
    assert cache.get("a") is not None  # a is now most recent
    cache.put("c", _result("c"))
    assert cache.get("b") is None
    assert cache.get("a") is not None and cache.get("c") is not None


def test_cache_entries_expire(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(audit_mod.time, "monotonic", lambda: now[0])
    cache = AuditCache(ttl_seconds=60)
    cache.put("a", _result("a"))
    now[0] += 59
    assert cache.get("a") is not None
    now[0] += 2
    assert cache.get("a") is None
