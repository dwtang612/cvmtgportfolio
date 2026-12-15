"""Collection routes end to end: two signed-in players, every rule, and full isolation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.ingest.repository import sync_printings, upsert_cards
from app.ingest.scryfall_mapping import map_card, map_printing
from app.main import app
from app.services import inventory as inv
from tests.fake_supabase import ISSUER, SUPABASE_URL, FakeSupabase
from tests.scryfall_samples import DELVER, FIRE_ICE, SOL_RING, printing

OTHER_USER = "4b1d2c3e-0000-4000-8000-00000000beef"

C21 = printing(SOL_RING, "c21", "263", prices={"usd": "1.50", "usd_foil": "4.00"})
CMM = printing(SOL_RING, "cmm", "400", finishes=["nonfoil"], prices={"usd": "0.89"})
ISD = printing(DELVER, "isd", "51", finishes=["foil"], prices={"usd_foil": None})


@pytest.fixture
def supa() -> FakeSupabase:
    return FakeSupabase()


@pytest.fixture
def client(conn, db_url, supa, monkeypatch):
    upsert_cards(conn, [map_card(c) for c in (SOL_RING, DELVER, FIRE_ICE)], {})
    sync_printings(conn, [map_printing(p) for p in (C21, CMM, ISD)])
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    auth.reset_signing_keys()
    url = f"{ISSUER}/.well-known/jwks.json"
    auth._keys_by_url[url] = auth.SigningKeys(url, supa.fetch)
    db.close_pool()
    with TestClient(app) as c:
        c.headers["Authorization"] = f"Bearer {supa.token()}"
        yield c
    db.close_pool()
    auth.reset_signing_keys()


@pytest.fixture
def other(client, supa):
    """The same app, signed in as a second player."""
    return {"Authorization": f"Bearer {supa.token(sub=OTHER_USER, email='other@example.com')}"}


def add(client, headers=None, **body):
    return client.post("/api/inventory/add", json=body, headers=headers)


def remove(client, headers=None, **body):
    return client.post("/api/inventory/remove", json=body, headers=headers)


def collection(client, headers=None, **params):
    return client.get("/api/inventory", params=params, headers=headers).json()


# --- sign-in -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "method,path",
    [
        ("GET", "/api/inventory"),
        ("POST", "/api/inventory/add"),
        ("POST", "/api/inventory/remove"),
        ("GET", f"/api/inventory/cards/{SOL_RING['oracle_id']}"),
        ("DELETE", "/api/inventory?confirm=everything"),
    ],
)
def test_every_route_needs_sign_in(client, method, path):
    del client.headers["Authorization"]
    resp = client.request(method, path, json={"set": "c21", "number": "263"})
    assert resp.status_code == 401


def test_a_user_id_in_the_body_is_refused_not_ignored(client):
    resp = add(client, set="c21", number="263", user_id=OTHER_USER)
    assert resp.status_code == 422
    assert OTHER_USER not in resp.text


# --- adding and removing -------------------------------------------------------------------


def test_add_by_code_then_by_id_increments_one_entry(client):
    assert add(client, set="C21", number="263", quantity=2).json() == {
        "scryfall_id": C21["id"],
        "quantity": 2,
    }
    assert add(client, scryfall_id=C21["id"]).json()["quantity"] == 3
    assert collection(client)["totals"]["entries"] == 1


def test_finish_condition_and_language_make_separate_entries(client):
    add(client, set="c21", number="263")
    add(client, set="c21", number="263", finish="foil")
    add(client, set="c21", number="263", condition="LP")
    add(client, set="c21", number="263", language="ja")
    add(client, set="c21", number="263", language="tlh")  # Klingon exists on Scryfall
    totals = collection(client)["totals"]
    assert (totals["entries"], totals["copies"], totals["cards"]) == (5, 5, 1)


def test_a_finish_the_printing_never_had_is_refused(client):
    resp = add(client, set="cmm", number="400", finish="foil")
    assert resp.status_code == 422
    assert "foil" in resp.json()["detail"]


@pytest.mark.parametrize(
    "body",
    [
        {"set": "c21"},  # half a code
        {"scryfall_id": C21["id"], "set": "c21", "number": "263"},  # both ways at once
        {},
        {"set": "c21", "number": "263", "quantity": 0},
        {"set": "c21", "number": "263", "quantity": 1001},
        {"set": "c21", "number": "263", "finish": "gold"},
        {"set": "c21", "number": "263", "condition": "mint"},
        {"set": "c21", "number": "263", "language": "xx"},
        {"scryfall_id": "not-a-uuid"},
    ],
)
def test_bad_bodies_are_422(client, body):
    assert add(client, **body).status_code == 422


def test_unknown_printing_is_404(client):
    assert add(client, set="c21", number="999").status_code == 404


def test_remove_some_then_all(client):
    add(client, set="c21", number="263", quantity=3)
    assert remove(client, set="c21", number="263").json()["quantity"] == 2
    assert remove(client, set="c21", number="263", quantity=2).json()["quantity"] == 0
    assert collection(client)["items"] == []


def test_removing_more_than_you_own_is_refused(client):
    add(client, set="c21", number="263", quantity=2)
    resp = remove(client, set="c21", number="263", quantity=3)
    assert resp.status_code == 409
    assert resp.json()["detail"] == "You own only 2 of that."
    assert collection(client)["totals"]["copies"] == 2  # nothing removed


def test_removing_something_you_do_not_own_is_404(client):
    add(client, set="c21", number="263")
    assert remove(client, set="c21", number="263", finish="foil").status_code == 404


def test_collection_size_limit(client, monkeypatch):
    monkeypatch.setattr(inv, "MAX_ROWS_PER_USER", 2)
    add(client, set="c21", number="263")
    add(client, set="cmm", number="400")
    assert add(client, set="isd", number="51", finish="foil").status_code == 409
    assert add(client, set="c21", number="263").status_code == 200  # existing entry still grows


def test_copies_per_entry_limit(client, monkeypatch):
    monkeypatch.setattr(inv, "MAX_QUANTITY", 5)
    add(client, set="c21", number="263", quantity=5)
    assert add(client, set="c21", number="263").status_code == 422


# --- reading -------------------------------------------------------------------------------


def test_listing_values_each_entry_at_its_finish_price(client):
    add(client, set="c21", number="263", quantity=2)  # 2 x $1.50
    add(client, set="c21", number="263", finish="foil")  # 1 x $4.00
    add(client, set="isd", number="51", finish="foil")  # no foil price
    body = collection(client)
    assert [(i["name"], i["finish"], i["value_usd"]) for i in body["items"]] == [
        ("Delver of Secrets // Insectile Aberration", "foil", None),
        ("Sol Ring", "foil", 4.0),
        ("Sol Ring", "nonfoil", 3.0),
    ]
    assert body["items"][1]["code"] == "C21 263"
    assert body["totals"] == {
        "entries": 3,
        "copies": 4,
        "cards": 2,
        "value_usd": 7.0,
        "unpriced_entries": 1,
    }


def test_search_and_paging(client):
    add(client, set="c21", number="263")
    add(client, set="cmm", number="400")
    add(client, set="isd", number="51", finish="foil")
    assert [i["code"] for i in collection(client, q="sol")["items"]] == ["C21 263", "CMM 400"]
    assert collection(client, q="%")["items"] == []  # LIKE wildcards are literal
    page = collection(client, limit=1, offset=1)
    assert [i["code"] for i in page["items"]] == ["C21 263"]
    assert page["totals"]["entries"] == 3  # totals cover everything, not the page


def test_card_holdings_span_printings(client):
    add(client, set="c21", number="263", quantity=2)
    add(client, set="cmm", number="400")
    add(client, set="isd", number="51", finish="foil")
    body = client.get(f"/api/inventory/cards/{SOL_RING['oracle_id']}").json()
    assert body["copies"] == 3
    assert [i["code"] for i in body["items"]] == ["C21 263", "CMM 400"]
    none = client.get(f"/api/inventory/cards/{FIRE_ICE['oracle_id']}").json()
    assert none == {"copies": 0, "items": []}


# --- isolation between players -------------------------------------------------------------


def test_players_never_see_or_touch_each_others_copies(client, other):
    add(client, set="c21", number="263", quantity=4)
    assert collection(client, headers=other)["items"] == []
    held = client.get(f"/api/inventory/cards/{SOL_RING['oracle_id']}", headers=other).json()
    assert held["copies"] == 0
    assert remove(client, headers=other, set="c21", number="263").status_code == 404
    add(client, headers=other, set="c21", number="263")
    assert collection(client)["totals"]["copies"] == 4  # mine untouched by their add
    assert collection(client, headers=other)["totals"]["copies"] == 1


def test_deleting_everything_needs_confirmation_and_only_deletes_mine(client, other):
    add(client, set="c21", number="263")
    add(client, set="cmm", number="400")
    add(client, headers=other, set="c21", number="263")
    assert client.delete("/api/inventory").status_code == 422  # confirm is required
    assert client.delete("/api/inventory", params={"confirm": "yes"}).status_code == 400
    resp = client.delete("/api/inventory", params={"confirm": "everything"})
    assert resp.json() == {"deleted_entries": 2}
    assert collection(client)["items"] == []
    assert collection(client, headers=other)["totals"]["copies"] == 1


def test_rate_limited(client, monkeypatch):
    monkeypatch.setenv("FREE_RATE_LIMIT_PER_MINUTE", "2")
    codes = [client.get("/api/inventory").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
