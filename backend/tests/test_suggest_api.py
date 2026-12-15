"""/deck/suggest end to end: audit, agent loop, server-enforced search filters, re-checks.

Anthropic is faked at the HTTP layer (tests/fake_anthropic.py); search runs for real
against the test DB, so the tool results Claude would see are real query results.
"""

from __future__ import annotations

import json
import logging

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import db
from app.ingest.repository import upsert_cards
from app.ingest.scryfall_mapping import map_card
from app.main import app
from app.services.llm import agent as agent_mod
from app.services.llm.client import client_factory
from tests.fake_anthropic import GOOD_AUDIT, FakeAnthropic, message, payload, tool_call
from tests.scryfall_samples import DASH, DELVER, FIRE_ICE, SOL_RING, sample

KEY = "sk-ant-api03-SENTINEL" + "y" * 40
OPUS, SONNET = "claude-opus-5-5", "claude-sonnet-5-5"


def blue(name, oracle_id, text, price="0.50", type_line="Instant", **extra):
    return sample(
        SOL_RING,
        oracle_id=oracle_id,
        name=name,
        mana_cost="{U}",
        cmc=1.0,
        type_line=type_line,
        oracle_text=text,
        colors=["U"],
        color_identity=["U"],
        produced_mana=[],
        legalities={"commander": "legal"},
        game_changer=False,
        edhrec_rank=500,
        prices={"usd": price, "usd_foil": None, "usd_etched": None},
        **extra,
    )


TALRAND = blue(
    "Talrand, Sky Summoner",
    "11111111-1111-4111-8111-111111111111",
    "Whenever you cast an instant or sorcery spell, draw a card.",
    type_line=f"Legendary Creature {DASH} Merfolk Wizard",
)
BRAINSTORM = blue(
    "Brainstorm",
    "22222222-2222-4222-8222-222222222222",
    "Draw three cards, then put two cards from your hand on top of your library.",
)
PRICEY = blue(
    "Pricey Draw Spell", "33333333-3333-4333-8333-333333333333", "Draw two cards.", price="40.00"
)
BOLT = sample(
    BRAINSTORM,
    oracle_id="44444444-4444-4444-8444-444444444444",
    name="Lightning Bolt",
    mana_cost="{R}",
    oracle_text="Lightning Bolt deals 3 damage to any target. Draw nothing.",
    colors=["R"],
    color_identity=["R"],
)
ISLAND = sample(
    SOL_RING,
    oracle_id="b2c6aa39-2d2a-459c-a555-fb48ba993373",
    name="Island",
    mana_cost="",
    cmc=0.0,
    type_line=f"Basic Land {DASH} Island",
    oracle_text="({T}: Add {U}.)",
    color_identity=["U"],
    legalities={"commander": "legal"},
    game_changer=False,
    edhrec_rank=None,
)
DECK = "Commander\n1 Talrand, Sky Summoner\n\nDeck\n1 Sol Ring\n1 Delver of Secrets\n97 Island"
FINAL = {
    "add": [
        {"name": "Brainstorm", "quantity": 1, "reason": "Cheap cantrip that triggers Talrand."},
        {"name": "Lightning Bolt", "quantity": 1, "reason": "Removal."},
        {"name": "Imaginary Card", "quantity": 1, "reason": "Made up."},
    ],
    "cut": [
        {"name": "Island", "quantity": 1, "reason": "Too many lands."},
        {"name": "Delver of Secrets", "quantity": 1, "reason": "Weak here."},
        {"name": "Talrand, Sky Summoner", "quantity": 1, "reason": "No."},
    ],
    "reason": "More spells for Talrand.",
}


class Script:
    """Audit calls get GOOD_AUDIT; agent calls get the next scripted Opus response."""

    def __init__(self, *opus_replies):
        self.opus = list(opus_replies)

    def __call__(self, request):
        if payload(request)["model"] == SONNET:
            return httpx2.Response(200, json=message(json.dumps(GOOD_AUDIT)))
        reply = self.opus.pop(0) if len(self.opus) > 1 else self.opus[0]
        return reply(request) if callable(reply) else httpx2.Response(200, json=reply)


@pytest.fixture
def fake():
    return FakeAnthropic()


@pytest.fixture
def client(conn, db_url, monkeypatch, fake):
    cards = (TALRAND, BRAINSTORM, PRICEY, BOLT, ISLAND, SOL_RING, DELVER, FIRE_ICE)
    upsert_cards(conn, [map_card(c) for c in cards], {})
    monkeypatch.setenv("DATABASE_URL", db_url)
    for var in ("REQUIRE_HTTPS", "TRUSTED_CLIENT_IP_HEADER", "AI_RATE_LIMIT_PER_MINUTE"):
        monkeypatch.delenv(var, raising=False)
    app.dependency_overrides[client_factory] = lambda: fake.factory
    db.close_pool()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    db.close_pool()


def suggest(client, deck=DECK, key=KEY, **extra):
    body = {"decklist": deck, "format": "commander", "goal": "more spells", **extra}
    headers = {"X-Provider-Key": key} if key else {}
    return client.post("/deck/suggest", json=body, headers=headers)


def tool_results(request_payload):
    """The tool_result blocks in the last user turn of an agent request."""
    for m in reversed(request_payload["messages"]):
        if m["role"] == "user" and isinstance(m["content"], list):
            return [b for b in m["content"] if b.get("type") == "tool_result"]
    return []


def test_full_flow_checks_every_suggestion(client, fake):
    fake.respond = Script(tool_call("draw"), message(json.dumps(FINAL)))
    resp = suggest(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert body["model"] == OPUS
    assert [a["name"] for a in body["add"]] == ["Brainstorm"]
    assert body["add"][0]["found_by_search"] is True
    assert body["add"][0]["price_usd"] == 0.5
    # canonical full names, even when Claude used a face name
    assert [c["name"] for c in body["cut"]] == [
        "Island",
        "Delver of Secrets // Insectile Aberration",
    ]
    dropped = {(d["kind"], d["name"]): d["reason"] for d in body["dropped"]}
    assert "color identity" in dropped[("add", "Lightning Bolt")].lower()
    assert "No card named" in dropped[("add", "Imaginary Card")]
    assert dropped[("cut", "Talrand, Sky Summoner")] == "The commander is not cut here."
    # 100 - 2 cuts + 1 add = 99: reported, never patched
    assert body["resulting_deck"]["valid"] is False
    assert {i["code"] for i in body["resulting_deck"]["issues"]} == {"deck_size"}
    assert body["usage"] == {"model_calls": 2, "searches": 1}
    assert body["audit"]["cached"] is False and body["audit"]["model"] == SONNET


def test_search_filters_are_set_by_the_server(client, fake):
    fake.respond = Script(tool_call({"query": "draw", "limit": 20}), message(json.dumps(FINAL)))
    suggest(client, max_price_per_card=5)
    second_agent_call = fake.calls_to(OPUS)[1]
    (result,) = tool_results(second_agent_call)
    names = {h["name"] for h in json.loads(result["content"])}
    assert "Brainstorm" in names
    assert "Lightning Bolt" not in names and "Fire // Ice" not in names  # off-color
    assert "Pricey Draw Spell" not in names  # over budget
    assert "Talrand, Sky Summoner" not in names  # already in the deck


def test_agent_request_shape(client, fake):
    fake.respond = Script(message(json.dumps(FINAL)))
    suggest(client)
    (call,) = fake.calls_to(OPUS)
    assert call["tools"][0]["name"] == "search_cards"
    assert call["tool_choice"] == {"type": "auto"}
    assert call["output_config"]["effort"] == "high"
    assert call["output_config"]["format"]["type"] == "json_schema"
    assert call["cache_control"] == {"type": "ephemeral"}
    prompt = call["messages"][0]["content"]
    assert "Player's goal: more spells" in prompt and "97 Island" in prompt
    assert "No way to win." in prompt  # the audit is in the context


def test_cached_audit_is_reused(client, fake):
    fake.respond = Script(message(json.dumps(FINAL)))
    analyzed = client.post(
        "/deck/analyze",
        json={"decklist": DECK, "format": "commander"},
        headers={"X-Provider-Key": KEY},
    )
    assert analyzed.status_code == 200
    body = suggest(client).json()
    assert body["audit"]["cached"] is True
    assert len(fake.calls_to(SONNET)) == 1


def test_tool_loop_is_capped_and_ends_with_a_forced_answer(client, fake):
    def reply(request):
        if payload(request)["tool_choice"] == {"type": "none"}:
            return httpx2.Response(200, json=message(json.dumps(FINAL)))
        return httpx2.Response(200, json=tool_call("draw"))

    fake.respond = Script(reply)
    body = suggest(client).json()
    calls = fake.calls_to(OPUS)
    assert len(calls) == agent_mod.MAX_ROUNDS
    assert body["usage"] == {"model_calls": agent_mod.MAX_ROUNDS, "searches": 7}
    last = calls[-1]
    assert last["tool_choice"] == {"type": "none"}
    assert last["messages"][-1] == {"role": "system", "content": agent_mod.FINAL_ROUND_NOTE}
    assert all(c["tool_choice"] == {"type": "auto"} for c in calls[:-1])


def test_a_model_that_never_stops_is_a_clean_502(client, fake):
    fake.respond = Script(tool_call("draw"))  # even on the final round
    resp = suggest(client)
    assert resp.status_code == 502 and "could not read" in resp.json()["detail"]
    assert len(fake.calls_to(OPUS)) == agent_mod.MAX_ROUNDS


@pytest.mark.parametrize(
    ("tool_input", "name", "error"),
    [
        ({"query": "draw", "limit": 99}, "search_cards", "Invalid search_cards input"),
        ({"query": "!!!"}, "search_cards", "no searchable words"),
        ({"query": "draw"}, "delete_everything", "Unknown tool"),
    ],
)
def test_bad_tool_calls_return_errors_to_claude(client, fake, tool_input, name, error):
    fake.respond = Script(tool_call(tool_input, name=name), message(json.dumps(FINAL)))
    body = suggest(client).json()
    (result,) = tool_results(fake.calls_to(OPUS)[1])
    assert result["is_error"] is True and error in result["content"]
    assert body["usage"]["searches"] == 0


def test_rejected_before_any_call(client, fake):
    assert suggest(client, key=None).status_code == 401
    assert suggest(client, goal="x" * 501).status_code == 422
    assert suggest(client, max_price_per_card=-1).status_code == 422
    bad = suggest(client, deck="1 Talrand, Sky Summoner\n1 Lightning Bolt")
    assert bad.status_code == 422 and bad.json()["detail"]["valid"] is False
    assert fake.requests == []


def test_agent_failures_are_plain_and_key_stays_out_of_logs(client, fake, caplog):
    caplog.set_level(logging.DEBUG)
    for logger in ("anthropic", "httpx2", "httpcore"):
        logging.getLogger(logger).setLevel(logging.DEBUG)
    error = {"type": "error", "error": {"type": "error", "message": "provider-detail-123"}}
    fake.respond = Script(lambda r: httpx2.Response(401, json=error))
    resp = suggest(client)
    assert resp.status_code == 401 and "Anthropic key was rejected" in resp.json()["detail"]
    assert "provider-detail-123" not in resp.text
    fake.respond = Script(tool_call("draw"), message(json.dumps(FINAL)))
    assert suggest(client).status_code == 200
    logged = "\n".join(f"{r.getMessage()} {r.args!r} {r.exc_text or ''}" for r in caplog.records)
    assert caplog.records and "SENTINEL" not in logged


def test_refusal_and_cutoff(client, fake):
    fake.respond = Script(message(stop_reason="refusal"))
    assert suggest(client).status_code == 422
    fake.respond = Script(message("{", stop_reason="max_tokens"))
    assert suggest(client).status_code == 502
