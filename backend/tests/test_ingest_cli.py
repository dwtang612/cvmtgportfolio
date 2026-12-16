"""The ingest script end to end: `run()` with Scryfall faked over HTTP and the test DB.

Covers what test_ingest_db.py does not: the manifest, downloads, the skip-if-unchanged check,
sync_runs bookkeeping on success and failure, and temp file cleanup.
"""

from __future__ import annotations

import gzip
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from tests.scryfall_samples import DELVER, FIRE_ICE, SOL_RING, TOKEN, printing, sample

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
            printing(SOL_RING, "c21", "263", prices={"usd": "1.49"}),
            printing(SOL_RING, "cmm", "400", prices={"usd": "0.89"}),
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


@pytest.fixture
def cli(conn, db_url, monkeypatch, tmp_path, ingest_script):
    """Run the script's `main(argv)` against the test DB and a FakeScryfall."""
    monkeypatch.setenv("DATABASE_URL", db_url)

    temp_dirs: list[Path] = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked_mkdtemp(**kwargs):
        path = real_mkdtemp(dir=tmp_path, **kwargs)
        temp_dirs.append(Path(path))
        return path

    monkeypatch.setattr(ingest_script.tempfile, "mkdtemp", tracked_mkdtemp)

    state = SimpleNamespace(scryfall=FakeScryfall(), temp_dirs=temp_dirs)

    def fake_client(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(state.scryfall.handler), **kwargs)

    monkeypatch.setattr(
        ingest_script, "httpx", SimpleNamespace(Client=fake_client, Timeout=httpx.Timeout)
    )

    def run(*argv: str) -> int:
        return ingest_script.main(list(argv))

    state.run = run
    return state


def _runs(conn) -> list[tuple]:
    return conn.execute(
        "SELECT status, cards_seen, cards_inserted, cards_removed, error FROM sync_runs ORDER BY id"
    ).fetchall()


def test_full_run(cli, conn):
    assert cli.run() == 0
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 3  # token skipped
    assert _runs(conn) == [("success", 3, 3, 0, None)]
    price = conn.execute("SELECT prices_usd FROM cards WHERE name = 'Sol Ring'").fetchone()[0]
    assert str(price) == "0.89"  # the price pass ran and kept the cheapest printing
    assert cli.scryfall.requested == [MANIFEST_URL, ORACLE_URL, MANIFEST_URL, DEFAULT_URL]
    codes = conn.execute("SELECT set_code, collector_number FROM printings ORDER BY 1").fetchall()
    assert codes == [("c21", "263"), ("cmm", "400")]
    assert conn.execute("SELECT printings_seen FROM sync_runs").fetchone()[0] == 2


def test_sends_scryfall_identification_headers(cli):
    cli.run("--skip-prices")
    for headers in cli.scryfall.headers:
        assert headers["user-agent"].startswith("mtg_deckbuilder/")
        assert headers["accept"] == "application/json"


def test_skip_prices_writes_no_prices_or_printings(cli, conn):
    assert cli.run("--skip-prices") == 0
    assert DEFAULT_URL in cli.scryfall.requested  # still read: it decides which cards are real
    assert conn.execute("SELECT count(*) FROM printings").fetchone()[0] == 0
    price = conn.execute("SELECT prices_usd FROM cards WHERE name = 'Sol Ring'").fetchone()[0]
    assert str(price) == "1.49"  # the oracle file's own price, not the cheapest printing


def _serve(cli, oracle: list[dict], printings: list[dict]) -> None:
    cli.scryfall.oracle_body = gzip.compress("\n".join(json.dumps(c) for c in oracle).encode())
    cli.scryfall.default_body = json.dumps(printings).encode()


def test_a_real_card_shown_by_a_memorabilia_printing_is_kept(cli, conn):
    """2026-12-15: Scryfall made a Collector's Edition-style reprint Tundra's representative;
    skipping on that printing's set type deleted 244 real cards."""
    tundra = sample(SOL_RING, name="Tundra", set_type="memorabilia")
    hero = sample(
        DELVER, name="The Harvester", set_type="memorabilia", type_line="Hero", card_faces=None
    )
    _serve(
        cli,
        [tundra, hero],
        [
            printing(tundra, "ced", "1", set_type="memorabilia"),
            printing(tundra, "lea", "283", set_type="core"),  # a real game printing
            printing(hero, "thp1", "1", set_type="memorabilia"),  # its only printing
        ],
    )
    assert cli.run() == 0
    names = {r[0] for r in conn.execute("SELECT name FROM cards").fetchall()}
    assert names == {"Tundra"}
    codes = conn.execute("SELECT set_code FROM printings").fetchall()
    assert codes == [("lea",)]  # the memorabilia printing is not a printing we store


def test_a_run_that_would_remove_many_cards_is_refused(cli, conn, monkeypatch, ingest_script):
    cards = [
        sample(SOL_RING, name=f"Card {n}", oracle_id=f"00000000-0000-4000-8000-{n:012d}")
        for n in range(20)
    ]
    _serve(cli, cards, [printing(c, "set", str(n)) for n, c in enumerate(cards)])
    assert cli.run() == 0
    monkeypatch.setattr(ingest_script.repo, "MAX_CARDS_REMOVED_PER_RUN", 1)
    _serve(cli, cards[:18], [printing(c, "set", str(n)) for n, c in enumerate(cards[:18])])
    assert cli.run("--force") == 1  # 2 to remove > limit 1 (18 of 20 passes the 90% guard)
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 20
    error = conn.execute("SELECT error FROM sync_runs ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert "would remove 2 cards" in error and "--allow-mass-removal" in error
    assert cli.run("--force", "--allow-mass-removal") == 0
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 18


def test_unchanged_bulk_file_is_not_downloaded_again(cli, conn):
    cli.run("--skip-prices")
    cli.scryfall.requested.clear()
    assert cli.run("--skip-prices") == 0
    assert cli.scryfall.requested == [MANIFEST_URL]  # checked the date, downloaded nothing
    assert len(_runs(conn)) == 1  # and recorded no new run


def test_force_downloads_an_unchanged_file(cli):
    cli.run("--skip-prices")
    cli.scryfall.requested.clear()
    assert cli.run("--skip-prices", "--force") == 0
    assert ORACLE_URL in cli.scryfall.requested


def test_failed_download_records_a_failed_run(cli, conn):
    cli.scryfall.fail_oracle = True
    assert cli.run() == 1
    [(status, *_rest, error)] = _runs(conn)
    assert status == "failed"
    assert "HTTPStatusError" in error
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 0


@pytest.mark.parametrize("fail", [False, True])
def test_temp_files_are_always_removed(cli, fail):
    cli.scryfall.fail_oracle = fail
    cli.run()
    assert cli.temp_dirs and not any(d.exists() for d in cli.temp_dirs)


def test_missing_database_url_exits_2(cli, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "")
    assert cli.run() == 2
    assert cli.scryfall.requested == []


def test_needs_no_api_keys(cli, monkeypatch):
    for key in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    assert cli.run("--skip-prices") == 0


def test_every_run_logs_the_database_size(cli, caplog):
    """The daily job's log is where the trend toward Supabase's 500 MB shows."""
    caplog.set_level("INFO", logger="ingest_scryfall")
    assert cli.run() == 0  # a full sync
    assert cli.run() == 0  # nothing new: returns early
    sizes = [r.getMessage() for r in caplog.records if r.getMessage().startswith("database size:")]
    assert len(sizes) == 2
    assert all(m.endswith(" MB") and int(m.split()[2]) > 0 for m in sizes)
