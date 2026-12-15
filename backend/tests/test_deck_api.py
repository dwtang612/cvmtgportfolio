"""/deck/validate and /deck/analyze over HTTP, with Anthropic faked at the HTTP layer.

The real SDK runs against `httpx2.MockTransport`, so these tests exercise the real request
building, response parsing and typed errors, without a key or the network.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable

import anthropic
import httpx2
import pytest
from fastapi.testclient import TestClient

from app import db
from app.ingest.repository import upsert_cards
from app.ingest.scryfall_mapping import map_card
from app.main import app
from app.services.llm.client import client_factory, make_client
from tests.scryfall_samples import DASH, SOL_RING, sample

SENTINEL_KEY = "sk-ant-api03-SENTINEL" + "x" * 40  # fake; must never appear in logs or bodies
ISLAND = sample(
    SOL_RING,
    oracle_id="b2c6aa39-2d2a-459c-a555-fb48ba993373",
    name="Island",
    mana_cost="",
    cmc=0.0,
    type_line=f"Basic Land {DASH} Island",
    oracle_text="({T}: Add {U}.)",
    color_identity=["U"],
    produced_mana=["U"],
    legalities={"vintage": "legal", "commander": "legal"},
    game_changer=False,
    edhrec_rank=None,
)
DECK = "1 Sol Ring\n59 Island"
GOOD_AUDIT = {
    "summary": "A mono-blue pile of Islands with one Sol Ring.",
    "game_plan": "Play lands.",
    "strengths": ["Sol Ring is fast mana."],
    "weaknesses": ["No way to win."],
    "roles": [
        {"role": "ramp", "cards": ["sol ring", "Black Lotus"]},  # wrong case; not in deck
        {"role": "win_condition", "cards": []},
    ],
    "upgrade_priorities": ["Add win conditions."],
}


def message(text: str, stop_reason: str = "end_turn") -> dict:
    return {
        "id": "msg_test",
        "type": "message",
        "role": "assistant",
        "model": "claude-sonnet-5-5",
        "content": [{"type": "text", "text": text}],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 50},
    }


class FakeAnthropic:
    """Records outgoing requests; answers with whatever `respond` returns."""

    def __init__(self) -> None:
        self.requests: list[httpx2.Request] = []
        self.respond: Callable[[httpx2.Request], httpx2.Response] = lambda r: httpx2.Response(
            200, json=message(json.dumps(GOOD_AUDIT))
        )

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        return self.respond(request)

    def factory(self, key: str) -> anthropic.Anthropic:
        transport = httpx2.MockTransport(self.handler)
        return make_client(
            key, http_client=anthropic.DefaultHttpxClient(transport=transport), max_retries=0
        )


@pytest.fixture
def fake() -> FakeAnthropic:
    return FakeAnthropic()


@pytest.fixture
def client(conn, db_url, monkeypatch, fake):
    upsert_cards(conn, [map_card(c) for c in (SOL_RING, ISLAND)], {})
    monkeypatch.setenv("DATABASE_URL", db_url)
    for var in ("REQUIRE_HTTPS", "TRUSTED_CLIENT_IP_HEADER", "AI_RATE_LIMIT_PER_MINUTE"):
        monkeypatch.delenv(var, raising=False)
    app.dependency_overrides[client_factory] = lambda: fake.factory
    db.close_pool()
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
    db.close_pool()


def analyze(client, deck: str = DECK, fmt: str = "vintage", key: str | None = SENTINEL_KEY):
    headers = {"X-Provider-Key": key} if key is not None else {}
    return client.post("/deck/analyze", json={"decklist": deck, "format": fmt}, headers=headers)


# --- free validation ---------------------------------------------------------------------


def test_validate_needs_no_key(client, fake):
    resp = client.post("/deck/validate", json={"decklist": DECK, "format": "Vintage"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["valid"] is True
    assert body["stats"]["lands"] == 59
    assert body["stats"]["curve"]["1"] == 1
    assert {c["name"] for c in body["cards"]} == {"Sol Ring", "Island"}
    assert fake.requests == []


def test_validate_reports_problems(client):
    body = client.post(
        "/deck/validate", json={"decklist": "2 Sol Ring\n1 Nope", "format": "vintage"}
    ).json()
    assert body["valid"] is False
    codes = {i["code"] for i in body["issues"]}
    assert {"unknown_card", "deck_size"} <= codes  # Nope, and 3 cards is not 60
    assert codes & {"restricted", "too_many_copies"}  # Sol Ring is restricted in Vintage
    assert all(i["warning"] is False for i in body["issues"])


# --- analyze: happy path, cache, what we send ----------------------------------------------


def test_analyze_returns_a_cleaned_audit(client, fake):
    resp = analyze(client)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["cached"] is False
    assert body["model"] == "claude-sonnet-5-5"  # simple tier
    assert body["stats"]["lands"] == 59
    roles = {r["role"]: r["cards"] for r in body["audit"]["roles"]}
    assert roles["ramp"] == ["Sol Ring"]  # canonical spelling
    assert roles["board_wipe"] == []  # every role present
    assert body["dropped_card_names"] == ["Black Lotus"]  # never shown as if real


def test_request_goes_to_anthropic_with_the_users_key_only(client, fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-server-key-that-must-never-be-used-000")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://evil.example.com")
    assert analyze(client).status_code == 200
    (sent,) = fake.requests
    assert sent.url == "https://api.anthropic.com/v1/messages"  # env cannot redirect the key
    credentials = {k: v for k, v in sent.headers.items() if k in ("authorization", "x-api-key")}
    assert len(credentials) == 1 and SENTINEL_KEY in next(iter(credentials.values()))
    assert "server-key" not in str(sent.headers.raw)  # our environment's key is never sent
    payload = json.loads(sent.content)
    assert payload["model"] == "claude-sonnet-5-5"
    assert payload["output_config"]["effort"] == "medium"
    assert payload["output_config"]["format"]["type"] == "json_schema"
    prompt = payload["messages"][0]["content"]
    assert "59 Island" in prompt and "1 Sol Ring | {1} | Artifact" in prompt


def test_repeat_audit_is_served_from_cache(client, fake):
    first = analyze(client).json()
    second = analyze(client, deck="59 island\n1 SOL RING").json()  # same deck, other order
    assert second["cached"] is True
    assert second["deck_hash"] == first["deck_hash"]
    assert len(fake.requests) == 1


def test_model_tier_is_configurable(client, fake, monkeypatch):
    monkeypatch.setenv("CLAUDE_SIMPLE_MODEL", "claude-haiku-5-5")
    assert analyze(client).json()["model"] == "claude-haiku-5-5"
    assert json.loads(fake.requests[0].content)["model"] == "claude-haiku-5-5"


# --- analyze: rejected before any Claude call ----------------------------------------------


@pytest.mark.parametrize("key", [None, "", "   ", "short", "has spaces in the key 0123456789"])
def test_missing_or_malformed_key_is_401_without_a_call(client, fake, key):
    resp = analyze(client, key=key)
    assert resp.status_code == 401
    assert "Anthropic" in resp.json()["detail"]
    assert fake.requests == []


def test_no_server_key_fallback(client, fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-server-key-that-must-never-be-used-000")
    assert analyze(client, key=None).status_code == 401
    assert fake.requests == []


def test_invalid_deck_is_422_without_a_call(client, fake):
    resp = analyze(client, deck="4 Sol Ring\n1 Black Lotus")
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["valid"] is False and detail["issues"]
    assert fake.requests == []


def test_size_limits_reject_without_echoing_input(client, fake):
    long_deck = "\n".join(["1 Island"] * 251)
    resp = analyze(client, deck=long_deck)
    assert resp.status_code == 422
    assert "over 250 lines" in resp.text
    assert "1 Island\n1 Island" not in resp.text  # the input is not repeated back
    huge = analyze(client, deck="x" * 20_001)
    assert huge.status_code == 422 and "xxxxxxxxxx" not in huge.text
    assert fake.requests == []


# --- analyze: Claude failures become plain messages -----------------------------------------

SECRET_DETAIL = "provider-internal-detail-7731"


def _error(status: int, message: str = SECRET_DETAIL, headers: dict | None = None):
    body = {"type": "error", "error": {"type": "error", "message": message}}
    return lambda r: httpx2.Response(status, json=body, headers=headers or {})


def _refuses(r):
    return httpx2.Response(200, json=message("", stop_reason="refusal"))


def _not_json(r):
    return httpx2.Response(200, json=message("this is not json"))


def _cut_off(r):
    return httpx2.Response(200, json=message('{"summary": "trunc', stop_reason="max_tokens"))


def _unreachable(r):
    raise httpx2.ConnectError("boom", request=r)


@pytest.mark.parametrize(
    ("respond", "status", "phrase"),
    [
        (_error(401), 401, "Anthropic key was rejected"),
        (_error(403), 403, "not allowed to use claude-sonnet-5-5"),
        (_error(400, "Your credit balance is too low"), 402, "out of credit"),
        (_error(429, headers={"retry-after": "17"}), 429, "rate limiting your key"),
        (_error(404), 502, "not available to your Anthropic key"),
        (_error(500), 503, "unavailable right now"),
        (_error(529), 503, "unavailable right now"),
        (_error(400), 502, "could not handle"),
        (_refuses, 422, "declined"),
        (_not_json, 502, "could not read"),
        (_cut_off, 502, "cut off"),
        (_unreachable, 503, "Could not reach Anthropic"),
    ],
)
def test_claude_failures_are_plain_and_safe(client, fake, respond, status, phrase):
    fake.respond = respond
    resp = analyze(client)
    assert resp.status_code == status
    assert phrase in resp.json()["detail"]
    assert SENTINEL_KEY not in resp.text
    assert SECRET_DETAIL not in resp.text  # never the provider's raw error body
    if status == 429:
        assert resp.headers["retry-after"] == "17"


def test_failed_audits_are_not_cached(client, fake):
    fake.respond = _error(500)
    assert analyze(client).status_code == 503
    fake.respond = lambda r: httpx2.Response(200, json=message(json.dumps(GOOD_AUDIT)))
    assert analyze(client).json()["cached"] is False


def test_sentinel_key_never_reaches_logs(client, fake, caplog):
    """Launch checklist: force success and every failure path; the key must appear nowhere."""
    caplog.set_level(logging.DEBUG)  # every logger, including the SDK's and httpx2's
    for logger in ("anthropic", "httpx2", "httpcore"):
        logging.getLogger(logger).setLevel(logging.DEBUG)
    responses = [
        lambda r: httpx2.Response(200, json=message(json.dumps(GOOD_AUDIT))),
        _error(401),
        _error(429),
        _error(500),
        _not_json,
        _unreachable,
    ]
    bodies = []
    for i, respond in enumerate(responses):
        fake.respond = respond
        bodies.append(analyze(client, deck=f"{1} Sol Ring\n{59 - (i % 2)} Island\n").text)
    bodies.append(analyze(client, key=SENTINEL_KEY + " bad").text)  # malformed key path
    logged = "\n".join(f"{r.getMessage()} {r.args!r} {r.exc_text or ''}" for r in caplog.records)
    assert caplog.records  # the test is meaningless if nothing was logged
    assert SENTINEL_KEY not in logged
    assert "SENTINEL" not in logged
    assert all("SENTINEL" not in b for b in bodies)


# --- limits ---------------------------------------------------------------------------------


def test_ai_rate_limit_returns_429_with_retry_after(client, fake, monkeypatch):
    monkeypatch.setenv("AI_RATE_LIMIT_PER_MINUTE", "2")
    assert analyze(client).status_code == 200
    assert analyze(client).status_code == 200  # cached, but still counted
    resp = analyze(client)
    assert resp.status_code == 429
    assert 1 <= int(resp.headers["retry-after"]) <= 60
    # the free tier has its own budget
    assert client.post("/deck/validate", json={"decklist": DECK, "format": "vintage"}).is_success


def test_free_rate_limit_covers_card_browsing(client, monkeypatch):
    monkeypatch.setenv("FREE_RATE_LIMIT_PER_MINUTE", "3")
    codes = [client.get("/api/cards").status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429]


def test_client_ip_comes_only_from_the_trusted_header(client, fake, monkeypatch):
    monkeypatch.setenv("AI_RATE_LIMIT_PER_MINUTE", "1")
    # Not configured: a spoofed X-Forwarded-For does not buy a fresh budget.
    assert analyze(client).status_code == 200
    spoofed = client.post(
        "/deck/analyze",
        json={"decklist": DECK, "format": "vintage"},
        headers={"X-Provider-Key": SENTINEL_KEY, "X-Forwarded-For": "203.0.113.9"},
    )
    assert spoofed.status_code == 429
    # Configured: the proxy's header separates clients.
    monkeypatch.setenv("TRUSTED_CLIENT_IP_HEADER", "Fly-Client-IP")
    for ip, expected in [("198.51.100.1", 200), ("198.51.100.2", 200), ("198.51.100.1", 429)]:
        resp = client.post(
            "/deck/analyze",
            json={"decklist": DECK, "format": "vintage"},
            headers={"X-Provider-Key": SENTINEL_KEY, "Fly-Client-IP": ip},
        )
        assert resp.status_code == expected


def test_https_required_when_configured(client, fake, monkeypatch):
    monkeypatch.setenv("REQUIRE_HTTPS", "true")
    resp = analyze(client)
    assert resp.status_code == 400 and "HTTPS" in resp.json()["detail"]
    assert fake.requests == []
    secure = TestClient(app, base_url="https://testserver")
    assert analyze(secure).status_code == 200
