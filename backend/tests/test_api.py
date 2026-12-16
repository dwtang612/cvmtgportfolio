"""HTTP tests for the FastAPI app (health, dev page, card browsing) against the test DB."""

from __future__ import annotations

import psycopg
import pytest
from fastapi.testclient import TestClient

from app import db, main
from app.ingest.repository import upsert_cards
from app.ingest.scryfall_mapping import map_card
from app.main import app
from tests.scryfall_samples import DELVER, FIRE_ICE, SOL_RING

SOL = "Sol Ring"
DELVER_NAME = "Delver of Secrets // Insectile Aberration"
FIRE = "Fire // Ice"


@pytest.fixture
def client(conn, db_url, monkeypatch):
    """The real app, its pool pointed at the test DB, loaded with three sample cards.

    Sol Ring: colorless, cmc 1, $1.49, rank 1, commander + vintage (restricted).
    Delver: U, cmc 1, $2.10, rank 3000, commander + legacy, a creature.
    Fire // Ice: RU, cmc 4, no price, no rank, commander.
    """
    upsert_cards(conn, [map_card(c) for c in (SOL_RING, DELVER, FIRE_ICE)], {})
    monkeypatch.setenv("DATABASE_URL", db_url)
    db.close_pool()  # never reuse a pool opened against another database
    with TestClient(app) as c:  # runs the lifespan: opens and closes the pool
        yield c
    db.close_pool()


def names(resp) -> list[str]:
    assert resp.status_code == 200, resp.text
    return [c["name"] for c in resp.json()["cards"]]


def test_health_checks_the_database(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "database": "up"}


def test_health_is_503_when_the_database_is_down(client, monkeypatch):
    class DownPool:
        def connection(self, timeout=None):
            raise psycopg.OperationalError("connection refused to secret-host:5432")

    monkeypatch.setattr(main, "get_pool", lambda: DownPool())
    resp = client.get("/health")
    assert resp.status_code == 503
    assert resp.json() == {"status": "unavailable", "database": "down"}
    assert "secret-host" not in resp.text  # never the connection details


def test_dev_card_browser_page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert "Card Browser" in resp.text
    assert resp.headers["cache-control"] == "no-cache"  # edits show up without a hard reload


def test_list_defaults_to_popularity_with_unranked_last(client):
    resp = client.get("/api/cards")
    assert names(resp) == [SOL, DELVER_NAME, FIRE]
    assert resp.json()["total"] == 3


@pytest.mark.parametrize(
    ("params", "expected"),
    [
        ({"q": "sol"}, [SOL]),
        ({"q": "INSECTILE"}, [DELVER_NAME]),  # case-insensitive, matches the back face
        ({"text": "damage divided"}, [FIRE]),  # oracle text of a split card's face
        ({"format": "legacy"}, [DELVER_NAME]),
        ({"identity": "U"}, [SOL, DELVER_NAME]),  # colorless fits any identity
        ({"identity": "ur"}, [SOL, DELVER_NAME, FIRE]),
        ({"identity": ""}, [SOL]),  # colorless-only commander
        ({"type": "creature"}, [DELVER_NAME]),
        ({"max_cmc": 1}, [SOL, DELVER_NAME]),
        ({"max_price": 2}, [SOL]),  # unpriced cards are excluded by a price cap
        ({"q": "o", "max_cmc": 1, "identity": "U"}, [SOL, DELVER_NAME]),  # filters combine
        ({"q": "no such card"}, []),
        ({"format": "vintage"}, [SOL]),  # restricted counts as playable
        # LIKE wildcards are literal characters, not "match anything"
        ({"q": "%"}, []),
        ({"q": "_"}, []),
        ({"text": "%"}, []),
        ({"type": "_"}, []),
        ({"q": "//"}, [DELVER_NAME, FIRE]),  # ordinary punctuation still matches
    ],
)
def test_filters(client, params, expected):
    assert names(client.get("/api/cards", params=params)) == expected


@pytest.mark.parametrize(
    ("sort", "expected"),
    [
        ("name", [DELVER_NAME, FIRE, SOL]),
        ("price_asc", [SOL, DELVER_NAME, FIRE]),  # unpriced last
        ("price_desc", [DELVER_NAME, SOL, FIRE]),  # unpriced still last
        ("cmc_desc", [FIRE, SOL, DELVER_NAME]),
    ],
)
def test_sorts(client, sort, expected):
    assert names(client.get("/api/cards", params={"sort": sort})) == expected


def test_pages_never_repeat_or_skip(client):
    seen = []
    for offset in range(3):
        resp = client.get("/api/cards", params={"limit": 1, "offset": offset})
        assert resp.json()["total"] == 3
        seen += names(resp)
    assert sorted(seen) == sorted([SOL, DELVER_NAME, FIRE])
    assert names(client.get("/api/cards", params={"offset": 3})) == []


@pytest.mark.parametrize(
    "params",
    [
        {"sort": "random"},
        {"format": "not_a_format"},
        {"identity": "XYZ"},
        {"limit": 0},
        {"limit": 121},
        {"max_cmc": -1},
        {"q": "x" * 101},
    ],
)
def test_bad_parameters_are_422(client, params):
    assert client.get("/api/cards", params=params).status_code == 422


def test_card_shape(client):
    cards = {c["name"]: c for c in client.get("/api/cards").json()["cards"]}
    sol, delver = cards[SOL], cards[DELVER_NAME]
    assert sol["legal_in"] == ["commander", "vintage"]  # restricted still counts as playable
    assert sol["price_usd"] == 1.49
    assert sol["cmc"] == 1.0
    assert len(delver["images"]) == 2 and len(delver["thumbs"]) == 2  # one per face
    assert cards[FIRE]["price_usd"] is None


def test_sql_injection_in_filters_is_inert(client):
    attack = "'; DROP TABLE cards; --"
    for key in ("q", "text", "type"):
        assert names(client.get("/api/cards", params={key: attack})) == []
    assert client.get("/api/cards").json()["total"] == 3


def test_stats(client):
    stats = client.get("/api/cards/stats").json()
    assert stats["cards"] == 3
    assert stats["last_sync"] is None
