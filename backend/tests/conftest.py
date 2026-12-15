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
        c.execute("TRUNCATE cards, sync_runs RESTART IDENTITY")
        yield c


@pytest.fixture(scope="session")
def ingest_script():
    path = REPO_ROOT / "scripts" / "ingest_scryfall.py"
    spec = importlib.util.spec_from_file_location("ingest_scryfall", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
