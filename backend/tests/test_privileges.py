"""Least privilege: what the backend's database role (mtg_app) can and cannot do.

The test DB gets a stand-in for Supabase's auth schema (users plus sessions that cascade),
so the account-deletion function is exercised the way it runs on Supabase.
"""

from __future__ import annotations

from contextlib import contextmanager

import psycopg
import pytest

from app.ingest.repository import sync_printings, upsert_cards
from app.ingest.scryfall_mapping import map_card, map_printing
from tests.scryfall_samples import SOL_RING, printing

ME = "11111111-1111-4111-8111-111111111111"
YOU = "22222222-2222-4222-8222-222222222222"


@pytest.fixture
def auth_users(conn):
    conn.execute(
        """
        CREATE SCHEMA IF NOT EXISTS auth;
        CREATE TABLE IF NOT EXISTS auth.users (id uuid PRIMARY KEY, email text);
        CREATE TABLE IF NOT EXISTS auth.sessions (
            id serial PRIMARY KEY,
            user_id uuid NOT NULL REFERENCES auth.users (id) ON DELETE CASCADE);
        REVOKE ALL ON SCHEMA auth FROM PUBLIC;
        TRUNCATE auth.users CASCADE;
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'mtg_outsider') THEN
                CREATE ROLE mtg_outsider NOLOGIN;
            END IF;
        END $$;
        """
    )
    for uid, email in ((ME, "me@example.com"), (YOU, "you@example.com")):
        conn.execute("INSERT INTO auth.users VALUES (%s, %s)", (uid, email))
        conn.execute("INSERT INTO auth.sessions (user_id) VALUES (%s)", (uid,))
    upsert_cards(conn, [map_card(SOL_RING)], {})
    p = printing(SOL_RING, "c21", "263")
    sync_printings(conn, [map_printing(p)])
    for uid in (ME, YOU):
        conn.execute(
            "INSERT INTO inventory_items (user_id, scryfall_id, finish, quantity)"
            " VALUES (%s, %s, 'nonfoil', 2)",
            (uid, p["id"]),
        )
    return conn


@contextmanager
def as_role(conn, role: str):
    conn.execute(f"SET ROLE {role}")  # fixed role names from this file only
    try:
        yield conn
    finally:
        conn.execute("RESET ROLE")


def users(conn) -> set[str]:
    return {str(r[0]) for r in conn.execute("SELECT id FROM auth.users").fetchall()}


def test_the_app_role_cannot_read_or_change_supabase_users(auth_users):
    with as_role(auth_users, "mtg_app"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            auth_users.execute("SELECT email FROM auth.users")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            auth_users.execute("DELETE FROM auth.users")


def test_the_app_role_can_do_its_own_work(auth_users):
    with as_role(auth_users, "mtg_app") as conn:
        assert conn.execute("SELECT count(*) FROM inventory_items").fetchone()[0] == 2
        # the ingest sync stages rows in a temporary table: that must work as mtg_app too
        stats = sync_printings(conn, [map_printing(printing(SOL_RING, "cmm", "400"))], 0)
        assert stats.inserted == 1 and stats.kept_owned == 1  # owned C21 kept


def test_delete_account_removes_only_that_user_and_their_sessions(auth_users):
    with as_role(auth_users, "mtg_app") as conn:
        row = conn.execute("SELECT * FROM app_private.delete_account(%s)", (ME,)).fetchone()
    assert row == (1, True)
    assert users(auth_users) == {YOU}
    left = auth_users.execute("SELECT user_id::text FROM inventory_items").fetchall()
    assert left == [(YOU,)]
    sessions = auth_users.execute("SELECT user_id::text FROM auth.sessions").fetchall()
    assert sessions == [(YOU,)]


def test_deleting_an_unknown_or_gone_account_is_harmless(auth_users):
    gone = "33333333-3333-4333-8333-333333333333"
    with as_role(auth_users, "mtg_app") as conn:
        row = conn.execute("SELECT * FROM app_private.delete_account(%s)", (gone,)).fetchone()
    assert row == (0, False)
    assert users(auth_users) == {ME, YOU}


def test_a_null_user_id_deletes_nothing(auth_users):
    with as_role(auth_users, "mtg_app") as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute("SELECT * FROM app_private.delete_account(NULL)")
    assert users(auth_users) == {ME, YOU}


def test_no_other_role_may_call_the_function(auth_users):
    with as_role(auth_users, "mtg_outsider") as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("SELECT * FROM app_private.delete_account(%s)", (ME,))
    assert users(auth_users) == {ME, YOU}


def test_the_function_cannot_be_hijacked_through_search_path(auth_users):
    """A caller's own objects named like ours must not run with the owner's rights."""
    config = auth_users.execute(
        "SELECT proconfig, prosecdef FROM pg_proc WHERE proname = 'delete_account'"
    ).fetchone()
    assert config == (["search_path=pg_catalog, pg_temp"], True)


def test_row_level_security_hides_everything_from_roles_without_a_policy(auth_users):
    """Supabase turns RLS on for new tables; mtg_app must still see rows, others none."""
    auth_users.execute("GRANT SELECT ON cards, inventory_items TO mtg_outsider")
    try:
        with as_role(auth_users, "mtg_outsider") as conn:
            assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 0
            assert conn.execute("SELECT count(*) FROM inventory_items").fetchone()[0] == 0
        with as_role(auth_users, "mtg_app") as conn:
            assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 1
            assert conn.execute("SELECT count(*) FROM inventory_items").fetchone()[0] == 2
    finally:
        auth_users.execute("REVOKE SELECT ON cards, inventory_items FROM mtg_outsider")
