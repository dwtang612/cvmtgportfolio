"""Shared fixtures. DB tests use a throwaway `<db>_test` database next to DATABASE_URL."""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import psycopg
import pytest

from app.config import REPO_ROOT, get_settings

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))  # so `from tests.x import y` works

SCHEMA_SQL = (REPO_ROOT / "db" / "schema.sql").read_text()


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--live",
        action="store_true",
        help="also run tests marked `live` against the real DATABASE_URL (read-only)",
    )


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if config.getoption("--live"):
        return
    skip = pytest.mark.skip(reason="live data test; run with --live")
    for item in items:
        if "live" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def live_conn():
    """Read-only connection to the real, ingested database (not the _test copy)."""
    # LIVE_DB_REQUIRED=1 (the daily sync job): an unreachable database fails the run instead
    # of skipping, so an outage can never pass as "0 failed".
    unavailable = pytest.fail if os.getenv("LIVE_DB_REQUIRED") == "1" else pytest.skip
    url = get_settings().database_url
    if not url:
        unavailable("DATABASE_URL not set")
    try:
        conn = psycopg.connect(url, autocommit=True, connect_timeout=10)
    except psycopg.OperationalError as exc:
        unavailable(f"Postgres not reachable ({exc.__class__.__name__}); run docker compose up -d")
    with conn:
        conn.execute("SET default_transaction_read_only = on")  # a test can never write here
        if conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 0:
            pytest.skip("cards table is empty; run scripts/ingest_scryfall.py first")
        yield conn


def _test_db_url() -> str | None:
    if url := os.getenv("TEST_DATABASE_URL"):
        return url
    base = get_settings().database_url
    if not base:
        return None
    head, _, dbname = base.rpartition("/")
    dbname, sep, query = dbname.partition("?")
    return f"{head}/{dbname}_test{sep}{query}"


@pytest.fixture(scope="session")
def db_url() -> str:
    url = _test_db_url()
    if url is None:
        pytest.skip("DATABASE_URL / TEST_DATABASE_URL not set")
    head, _, rest = url.rpartition("/")
    dbname = rest.partition("?")[0]
    admin_url = f"{head}/postgres"
    try:
        with psycopg.connect(admin_url, autocommit=True, connect_timeout=3) as admin:
            exists = admin.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", (dbname,)
            ).fetchone()
            if not exists:
                admin.execute(f'CREATE DATABASE "{dbname}"')
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres not reachable ({exc.__class__.__name__}); run docker compose up -d")
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(SCHEMA_SQL)
    return url


@pytest.fixture
def conn(db_url: str):
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("TRUNCATE cards, printings, inventory_items, sync_runs RESTART IDENTITY")
        yield c


@pytest.fixture(scope="session")
def ingest_script():
    path = REPO_ROOT / "scripts" / "ingest_scryfall.py"
    spec = importlib.util.spec_from_file_location("ingest_scryfall", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _fresh_limits_and_caches():
    """Rate-limit windows and cached audits are process-wide; no test may see another's."""
    from app.api.limits import limiter
    from app.services.llm.audit import audit_cache

    limiter.reset()
    audit_cache.clear()
    yield
    limiter.reset()
    audit_cache.clear()
