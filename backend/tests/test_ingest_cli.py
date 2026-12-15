"""The ingest script end to end: `run()` with Scryfall faked over HTTP and the test DB.

Covers what test_ingest_db.py does not: the manifest, downloads, the skip-if-unchanged check,
sync_runs bookkeeping on success and failure, the embed-only path, and temp file cleanup.
"""

from __future__ import annotations

import gzip
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from app.ingest import repository as repo
from tests.scryfall_samples import DELVER, FIRE_ICE, SOL_RING, TOKEN, sample

MANIFEST_URL = "https://api.scryfall.com/bulk-data"
ORACLE_URL = "https://data.scryfall.io/oracle-cards/oracle.jsonl.gz"
DEFAULT_URL = "https://data.scryfall.io/default-cards/default.json"
UPDATED_AT = "2026-12-15T09:00:00+00:00"


class FakeScryfall:
    """Serves the manifest and both bulk files; records every URL requested."""

    def __init__(self, updated_at: str = UPDATED_AT, fail_oracle: bool = False) -> None:
        self.updated_at = updated_at
        self.fail_oracle = fail_oracle
        self.requested: list[str] = []
        self.headers: list[httpx.Headers] = []
        oracle_lines = "\n".join(json.dumps(c) for c in (SOL_RING, DELVER, FIRE_ICE, TOKEN))
        self.oracle_body = gzip.compress(oracle_lines.encode())
        printings = [
            sample(SOL_RING, set="c21", prices={"usd": "1.49"}),
            sample(SOL_RING, set="cmm", prices={"usd": "0.89"}),
        ]
        self.default_body = json.dumps(printings).encode()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        self.requested.append(url)
        self.headers.append(request.headers)
        if url == MANIFEST_URL:
            return httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "type": "oracle_cards",
                            "updated_at": self.updated_at,
                            "jsonl_download_uri": ORACLE_URL,
                        },
                        {
                            "type": "default_cards",
                            "updated_at": self.updated_at,
                            "download_uri": DEFAULT_URL,
                        },
                    ]
                },
            )
        if url == ORACLE_URL:
            if self.fail_oracle:
                return httpx.Response(500)
            return httpx.Response(200, content=self.oracle_body)
        if url == DEFAULT_URL:
            return httpx.Response(200, content=self.default_body)
        return httpx.Response(404)


class FakeEmbedder:
    model = "fake-embedder"

    def __init__(self, *_args) -> None:
        self.texts: list[str] = []

    def embed(self, texts, task_type):
        self.texts += texts
        return [[1.0] + [0.0] * 767 for _ in texts]


@pytest.fixture
def cli(conn, db_url, monkeypatch, tmp_path, ingest_script):
    """Run the script's `main(argv)` against the test DB and a FakeScryfall."""
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    temp_dirs: list[Path] = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked_mkdtemp(**kwargs):
        path = real_mkdtemp(dir=tmp_path, **kwargs)
        temp_dirs.append(Path(path))
        return path

    monkeypatch.setattr(ingest_script.tempfile, "mkdtemp", tracked_mkdtemp)

    state = SimpleNamespace(scryfall=FakeScryfall(), temp_dirs=temp_dirs, embedder=None)

    def fake_client(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(state.scryfall.handler), **kwargs)

    monkeypatch.setattr(
        ingest_script, "httpx", SimpleNamespace(Client=fake_client, Timeout=httpx.Timeout)
    )

    def fake_gemini(*args):
        state.embedder = FakeEmbedder(*args)
        return state.embedder

    monkeypatch.setattr(ingest_script, "GeminiEmbedder", fake_gemini)

    def run(*argv: str) -> int:
        return ingest_script.main(list(argv))

    state.run = run
    return state


def _runs(conn) -> list[tuple]:
    return conn.execute(
        "SELECT status, cards_seen, cards_inserted, cards_embedded, error "
        "FROM sync_runs ORDER BY id"
    ).fetchall()


def test_full_run_without_embeddings(cli, conn):
    assert cli.run("--skip-embed") == 0
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 3  # token skipped
    assert _runs(conn) == [("success", 3, 3, 0, None)]
    price = conn.execute("SELECT prices_usd FROM cards WHERE name = 'Sol Ring'").fetchone()[0]
    assert str(price) == "0.89"  # the price pass ran and kept the cheapest printing
    assert cli.scryfall.requested == [MANIFEST_URL, ORACLE_URL, MANIFEST_URL, DEFAULT_URL]


def test_sends_scryfall_identification_headers(cli):
    cli.run("--skip-embed", "--skip-prices")
    for headers in cli.scryfall.headers:
        assert headers["user-agent"].startswith("mtg_deckbuilder/")
        assert headers["accept"] == "application/json"


def test_skip_prices_downloads_only_the_oracle_file(cli):
    assert cli.run("--skip-embed", "--skip-prices") == 0
    assert DEFAULT_URL not in cli.scryfall.requested


def test_unchanged_bulk_file_is_not_downloaded_again(cli, conn):
    cli.run("--skip-embed", "--skip-prices")
    cli.scryfall.requested.clear()
    assert cli.run("--skip-embed", "--skip-prices") == 0
    assert cli.scryfall.requested == [MANIFEST_URL]  # checked the date, downloaded nothing
    assert len(_runs(conn)) == 1  # and recorded no new run


def test_force_downloads_an_unchanged_file(cli):
    cli.run("--skip-embed", "--skip-prices")
    cli.scryfall.requested.clear()
    assert cli.run("--skip-embed", "--skip-prices", "--force") == 0
    assert ORACLE_URL in cli.scryfall.requested


def test_failed_download_records_a_failed_run(cli, conn):
    cli.scryfall.fail_oracle = True
    assert cli.run("--skip-embed") == 1
    [(status, *_rest, error)] = _runs(conn)
    assert status == "failed"
    assert "HTTPStatusError" in error
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 0


@pytest.mark.parametrize("fail", [False, True])
def test_temp_files_are_always_removed(cli, fail):
    cli.scryfall.fail_oracle = fail
    cli.run("--skip-embed")
    assert cli.temp_dirs and not any(d.exists() for d in cli.temp_dirs)


def test_embed_only_processes_the_backlog(cli, conn, monkeypatch):
    cli.run("--skip-embed", "--skip-prices")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    cli.scryfall.requested.clear()
    assert cli.run("--embed-only") == 0
    assert cli.scryfall.requested == []  # no Scryfall traffic at all
    assert repo.count_pending_embeddings(conn) == 0
    assert len(cli.embedder.texts) == 3
    assert _runs(conn)[-1][:4] == ("success", 0, 0, 3)


def test_max_embed_caps_the_run(cli, conn, monkeypatch):
    cli.run("--skip-embed", "--skip-prices")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert cli.run("--embed-only", "--max-embed", "2") == 0
    assert repo.count_pending_embeddings(conn) == 1


def test_missing_database_url_exits_2(cli, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    assert cli.run("--skip-embed") == 2
    assert cli.scryfall.requested == []


def test_missing_gemini_key_exits_2_unless_skipping_embeddings(cli):
    assert cli.run() == 2
    assert cli.scryfall.requested == []
    assert cli.run("--skip-embed", "--skip-prices") == 0
