"""GET /api/me end to end: the user comes from a verified Supabase token and nowhere else."""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.main import app
from tests.fake_supabase import ISSUER, SUPABASE_URL, USER_ID, FakeSupabase


@pytest.fixture
def supa() -> FakeSupabase:
    return FakeSupabase()


@pytest.fixture
def client(conn, db_url, supa, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL + "/")  # trailing slash is tolerated
    auth.reset_signing_keys()
    auth._keys_by_url[f"{ISSUER}/.well-known/jwks.json"] = auth.SigningKeys(
        f"{ISSUER}/.well-known/jwks.json", supa.fetch
    )
    db.close_pool()
    with TestClient(app) as c:
        yield c
    db.close_pool()
    auth.reset_signing_keys()


def me(client, token: str | None, **kwargs):
    headers = {"Authorization": f"Bearer {token}"} if token is not None else {}
    return client.get("/api/me", headers=headers, **kwargs)


def test_signed_in_user_is_returned(client, supa):
    resp = me(client, supa.token())
    assert resp.status_code == 200
    assert resp.json() == {"user_id": USER_ID, "email": "player@example.com"}


def test_the_user_id_comes_only_from_the_token(client, supa):
    other = "00000000-0000-4000-8000-000000000001"
    client.cookies.set("user_id", other)
    resp = me(client, supa.token(), params={"user_id": other})
    assert resp.json()["user_id"] == USER_ID


def test_no_token_is_401_with_a_bearer_challenge(client):
    resp = me(client, None)
    assert resp.status_code == 401
    assert resp.headers["www-authenticate"] == "Bearer"
    assert resp.json()["detail"] == "Sign in required."


@pytest.mark.parametrize("bad", ["expired", "wrong_project", "garbage"])
def test_bad_tokens_get_one_plain_message(client, supa, bad):
    token = {
        "expired": supa.token(exp=1),
        "wrong_project": supa.token(iss="https://other.supabase.co/auth/v1"),
        "garbage": "not.a.token",
    }[bad]
    resp = me(client, token)
    assert resp.status_code == 401
    assert resp.json()["detail"] == "Your sign-in is invalid or has expired. Sign in again."


def test_not_configured_is_503(client, supa, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL")
    resp = me(client, supa.token())
    assert resp.status_code == 503
    assert supa.fetches == 0


def test_supabase_unreachable_is_503(client, supa):
    supa.down = True
    assert me(client, supa.token()).status_code == 503


def test_https_is_required_when_configured(client, supa, monkeypatch):
    monkeypatch.setenv("REQUIRE_HTTPS", "true")
    resp = me(client, supa.token())
    assert resp.status_code == 400
    assert supa.fetches == 0  # refused before the token was even read


def test_rate_limited_before_the_token_is_checked(client, supa, monkeypatch):
    monkeypatch.setenv("FREE_RATE_LIMIT_PER_MINUTE", "2")
    codes = [me(client, supa.token()).status_code for _ in range(3)]
    assert codes == [200, 200, 429]


def test_tokens_never_reach_logs_or_responses(client, supa, caplog):
    caplog.set_level(logging.DEBUG)
    good = supa.token()
    bad = supa.token(exp=1)
    bodies = [me(client, t).text for t in (good, bad, good + "x", "SENTINELTOKEN")]
    supa.down = True
    auth.reset_signing_keys()
    bodies.append(me(client, good).text)
    logged = "\n".join(f"{r.getMessage()} {r.args!r} {r.exc_text or ''}" for r in caplog.records)
    for token in (good, bad, "SENTINELTOKEN"):
        assert token not in logged
        assert all(token not in b for b in bodies)


def test_docs_offer_a_sign_in_field_on_signed_in_routes_only(client):
    spec = client.get("/openapi.json").json()
    assert "SupabaseSignIn" in spec["components"]["securitySchemes"]
    assert spec["paths"]["/api/me"]["get"]["security"] == [{"SupabaseSignIn": []}]
    assert "security" not in spec["paths"]["/api/cards"]["get"]


# --- deleting the account ------------------------------------------------------------------


@pytest.fixture
def with_account(client, conn, supa):
    """A stand-in Supabase user row for the signed-in user, plus one for someone else."""
    conn.execute(
        "CREATE SCHEMA IF NOT EXISTS auth;"
        " CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text);"
        " TRUNCATE auth.users CASCADE"
    )
    conn.execute("INSERT INTO auth.users VALUES (%s, 'player@example.com')", (USER_ID,))
    conn.execute(
        "INSERT INTO auth.users VALUES ('22222222-2222-4222-8222-222222222222', 'x@example.com')"
    )
    return client


def test_delete_account_needs_the_exact_confirmation(with_account, supa, conn):
    headers = {"Authorization": f"Bearer {supa.token()}"}
    assert with_account.delete("/api/me", headers=headers).status_code == 422
    resp = with_account.delete("/api/me", params={"confirm": "yes"}, headers=headers)
    assert resp.status_code == 400
    assert conn.execute("SELECT count(*) FROM auth.users").fetchone()[0] == 2


def test_delete_account_removes_the_token_users_account_only(with_account, supa, conn):
    resp = with_account.delete(
        "/api/me",
        params={"confirm": "delete-my-account", "user_id": "22222222-2222-4222-8222-222222222222"},
        headers={"Authorization": f"Bearer {supa.token()}"},
    )
    assert resp.json() == {"deleted_entries": 0, "account_deleted": True}
    left = conn.execute("SELECT id::text FROM auth.users").fetchall()
    assert left == [("22222222-2222-4222-8222-222222222222",)]


def test_delete_account_needs_sign_in(with_account):
    resp = with_account.delete("/api/me", params={"confirm": "delete-my-account"})
    assert resp.status_code == 401
