"""GET /api/printings (lookup by set code and collector number) and a card's printings."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import db
from app.ingest.repository import sync_printings, upsert_cards
from app.ingest.scryfall_mapping import map_card, map_printing
from app.main import app
from tests.scryfall_samples import DELVER, FIRE_ICE, REVERSIBLE, SOL_RING, printing

C21 = printing(SOL_RING, "c21", "263", released_at="2021-04-23", prices={"usd": "1.49"})
CMM = printing(SOL_RING, "cmm", "400", released_at="2023-08-04", prices={"usd": "0.89"})
SLD = printing(REVERSIBLE, "sld", "1500", released_at="2024-02-01", finishes=["foil"])
STAR = printing(DELVER, "isd", "51★", lang="ja", prices={"usd_foil": "2.10"})


@pytest.fixture
def client(conn, db_url, monkeypatch):
    upsert_cards(conn, [map_card(c) for c in (SOL_RING, DELVER, FIRE_ICE)], {})
    sync_printings(conn, [map_printing(p) for p in (C21, CMM, SLD, STAR)])
    monkeypatch.setenv("DATABASE_URL", db_url)
    db.close_pool()
    with TestClient(app) as c:
        yield c
    db.close_pool()


def test_lookup_by_code_is_case_insensitive_on_the_set(client):
    body = client.get("/api/printings", params={"set": "C21", "number": "263"}).json()
    assert body["name"] == "Sol Ring"
    assert body["code"] == "C21 263"
    assert body["scryfall_id"] == C21["id"]
    assert body["oracle_id"] == SOL_RING["oracle_id"]
    assert body["prices"] == {"usd": 1.49, "usd_foil": None, "usd_etched": None}
    assert body["images"] == ["https://cards.scryfall.io/normal/front/sol.jpg"]
    assert client.get("/api/printings", params={"set": "c21", "number": "263"}).json() == body


def test_lookup_handles_unusual_collector_numbers(client):
    body = client.get("/api/printings", params={"set": "isd", "number": "51★"}).json()
    assert (body["name"], body["lang"]) == ("Delver of Secrets // Insectile Aberration", "ja")
    assert len(body["images"]) == 2  # one per face


def test_unknown_code_is_404(client):
    resp = client.get("/api/printings", params={"set": "c21", "number": "999"})
    assert resp.status_code == 404


@pytest.mark.parametrize(
    "params",
    [
        {"set": "c21"},  # no number
        {"number": "263"},  # no set
        {"set": "c", "number": "1"},  # too short
        {"set": "c21'; --", "number": "1"},  # not a set code
        {"set": "c21", "number": "x" * 17},
    ],
)
def test_bad_lookup_input_is_422(client, params):
    assert client.get("/api/printings", params=params).status_code == 422


def test_a_cards_printings_newest_first(client):
    body = client.get(f"/api/cards/{SOL_RING['oracle_id']}/printings").json()
    assert [p["code"] for p in body["printings"]] == ["SLD 1500", "CMM 400", "C21 263"]
    assert body["printings"][0]["finishes"] == ["foil"]


def test_a_card_without_printings_is_an_empty_list_and_unknown_is_404(client):
    fire = client.get(f"/api/cards/{FIRE_ICE['oracle_id']}/printings")
    assert fire.status_code == 200 and fire.json() == {"printings": []}
    missing = client.get("/api/cards/00000000-0000-4000-8000-000000000000/printings")
    assert missing.status_code == 404
    assert client.get("/api/cards/not-a-uuid/printings").status_code == 422


def test_printing_routes_share_the_free_rate_limit(client, monkeypatch):
    monkeypatch.setenv("FREE_RATE_LIMIT_PER_MINUTE", "3")
    codes = [
        client.get("/api/printings", params={"set": "c21", "number": "263"}).status_code,
        client.get(f"/api/cards/{SOL_RING['oracle_id']}/printings").status_code,
        client.get("/api/printings", params={"set": "c21", "number": "263"}).status_code,
        client.get(f"/api/cards/{SOL_RING['oracle_id']}/printings").status_code,
    ]
    assert codes == [200, 200, 200, 429]
