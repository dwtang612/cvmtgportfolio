"""Daily Scryfall delta ingestion.

1. Read the bulk-data manifest, find the oracle_cards file.
2. Stream it to a temp dir, parse it incrementally, upsert stripped rows.
3. Embed only cards whose embedding text is new or changed (content_hash).
4. Delete the temp file no matter what.

Run from the repo root:
    uv run --project backend python scripts/ingest_scryfall.py
    uv run --project backend python scripts/ingest_scryfall.py --skip-embed
    uv run --project backend python scripts/ingest_scryfall.py --embed-only --max-embed 500
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import shutil
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import IO, Any

import httpx
import ijson
import psycopg

# Make `app` importable without relying on uv's editable .pth file: on macOS the venv can get
# the "hidden" file flag, and Python 3.13+ silently skips hidden .pth files.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.config import get_settings  # noqa: E402
from app.ingest import repository as repo  # noqa: E402
from app.ingest.scryfall_mapping import CardRow, map_card, printing_price  # noqa: E402
from app.services.embeddings import MAX_BATCH, Embedder, GeminiEmbedder  # noqa: E402

log = logging.getLogger("ingest_scryfall")

BULK_MANIFEST_URL = "https://api.scryfall.com/bulk-data"
BULK_TYPE = "oracle_cards"
PRICES_BULK_TYPE = "default_cards"  # every printing; used only to find the cheapest copy
# Scryfall asks every client to identify itself and to accept JSON.
SCRYFALL_HEADERS = {
    "User-Agent": "mtg_deckbuilder/0.1 (+https://github.com/dwtang612/mtg_deckbuilder)",
    "Accept": "application/json",
}
UPSERT_BATCH = 1000


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument(
        "--force", action="store_true", help="re-ingest even if the bulk file is unchanged"
    )
    p.add_argument("--skip-embed", action="store_true", help="upsert cards only, no Gemini calls")
    p.add_argument("--embed-only", action="store_true", help="skip download, embed the backlog")
    p.add_argument(
        "--skip-prices",
        action="store_true",
        help="skip the default_cards cheapest-printing price pass (~80 MB download)",
    )
    p.add_argument(
        "--max-embed", type=int, default=None, help="cap embeddings this run (cost control)"
    )
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


# ------------------------------------------------------------------ Scryfall


def fetch_bulk_entry(client: httpx.Client, bulk_type: str = BULK_TYPE) -> dict[str, Any]:
    resp = client.get(BULK_MANIFEST_URL)
    resp.raise_for_status()
    for entry in resp.json()["data"]:
        if entry["type"] == bulk_type:
            return entry
    raise RuntimeError(f"No '{bulk_type}' entry in Scryfall bulk-data manifest")


def pick_download_uri(entry: dict[str, Any]) -> str:
    """Scryfall now publishes gzipped JSONL; older manifests had a plain JSON array."""
    for key in ("jsonl_download_uri", "download_uri"):
        if entry.get(key):
            return entry[key]
    raise RuntimeError(f"No download URI in bulk entry: {sorted(entry)}")


def download(client: httpx.Client, url: str, dest: Path) -> int:
    """Stream to disk so memory stays flat regardless of file size."""
    written = 0
    with client.stream("GET", url, timeout=httpx.Timeout(30.0, read=300.0)) as resp:
        resp.raise_for_status()
        with dest.open("wb") as fh:
            for chunk in resp.iter_bytes(chunk_size=1 << 20):
                fh.write(chunk)
                written += len(chunk)
    return written


@contextmanager
def open_bulk(path: Path) -> Iterator[IO[bytes]]:
    """Open plain or gzipped bulk files (sniffs the gzip magic, ignores the extension)."""
    with path.open("rb") as raw:
        is_gzip = raw.read(2) == b"\x1f\x8b"
    fh: IO[bytes] = gzip.open(path, "rb") if is_gzip else path.open("rb")
    try:
        yield fh
    finally:
        fh.close()


def iter_cards(path: Path) -> Iterator[dict[str, Any]]:
    """Yield card objects from a JSON array file or a JSONL file, streaming either way."""
    with open_bulk(path) as fh:
        head = fh.read(4096).lstrip()
    if head.startswith(b"["):
        with open_bulk(path) as fh:
            yield from ijson.items(fh, "item")
        return
    with open_bulk(path) as fh:
        for line in fh:
            if line.strip():
                yield json.loads(line)


def iter_rows(path: Path) -> Iterator[CardRow]:
    seen: set[str] = set()
    for card in iter_cards(path):
        row = map_card(card)
        if row is None or row.oracle_id in seen:
            continue
        seen.add(row.oracle_id)
        yield row


# ------------------------------------------------------------------ pipeline


def ingest_file(conn: psycopg.Connection, path: Path, prune: bool = True) -> repo.UpsertStats:
    existing = repo.load_existing_hashes(conn)
    total = repo.UpsertStats()
    batch: list[CardRow] = []
    seen_ids: set[str] = set()

    def flush() -> None:
        s = repo.upsert_cards(conn, batch, existing)
        total.inserted += s.inserted
        total.text_changed += s.text_changed
        total.other_changed += s.other_changed
        total.unchanged += s.unchanged
        batch.clear()

    for row in iter_rows(path):
        batch.append(row)
        seen_ids.add(row.oracle_id)
        if len(batch) >= UPSERT_BATCH:
            flush()
            log.info("upserted %d cards", len(seen_ids))
    flush()
    if prune:
        total.removed = repo.prune_missing(conn, seen_ids)
    log.info(
        "cards: %d seen, %d new, %d text changed, %d other changed, %d unchanged, %d removed",
        len(seen_ids),
        total.inserted,
        total.text_changed,
        total.other_changed,
        total.unchanged,
        total.removed,
    )
    return total


def cheapest_prices(path: Path) -> dict[str, Decimal]:
    """Fold every printing in a default_cards file into the minimum USD price per oracle_id."""
    best: dict[str, Decimal] = {}
    for card in iter_cards(path):
        hit = printing_price(card)
        if hit is None:
            continue
        oracle_id, price = hit
        if oracle_id not in best or price < best[oracle_id]:
            best[oracle_id] = price
    return best


def ingest_prices(conn: psycopg.Connection, path: Path) -> int:
    prices = cheapest_prices(path)
    changed = repo.apply_cheapest_prices(conn, prices)
    log.info(
        "prices: cheapest printing found for %d cards, %d prices changed", len(prices), changed
    )
    return changed


def embed_backlog(conn: psycopg.Connection, embedder: Embedder, max_embed: int | None) -> int:
    pending_total = repo.count_pending_embeddings(conn)
    target = pending_total if max_embed is None else min(pending_total, max_embed)
    log.info("embedding %d of %d pending cards with %s", target, pending_total, embedder.model)
    done = 0
    while done < target:
        items = repo.fetch_pending_embeddings(conn, min(MAX_BATCH, target - done))
        if not items:
            break
        vectors = embedder.embed([i.text for i in items], "RETRIEVAL_DOCUMENT")
        written = repo.write_embeddings(conn, items, vectors, embedder.model)
        if written == 0:
            log.warning("no embeddings written for a batch (cards changed mid-run?); stopping")
            break
        done += written
        if done % 1000 < MAX_BATCH:
            log.info("embedded %d / %d", done, target)
    return done


def run(args: argparse.Namespace) -> int:
    settings = get_settings()
    if not settings.database_url:
        log.error("DATABASE_URL is not set (see .env.example)")
        return 2
    needs_embed = not args.skip_embed
    if needs_embed and not settings.gemini_api_key:
        log.error("GEMINI_API_KEY is not set; pass --skip-embed to ingest without embeddings")
        return 2

    embedder = (
        GeminiEmbedder(settings.gemini_api_key, settings.gemini_embed_model)
        if needs_embed
        else None
    )

    with psycopg.connect(settings.database_url, autocommit=True) as conn:
        run_id: int | None = None
        stats = repo.UpsertStats()
        embedded = 0
        tmp_dir = Path(tempfile.mkdtemp(prefix="scryfall_"))
        try:
            if not args.embed_only:
                with httpx.Client(headers=SCRYFALL_HEADERS, follow_redirects=True) as client:
                    entry = fetch_bulk_entry(client)
                    bulk_updated_at = datetime.fromisoformat(entry["updated_at"])
                    last = repo.last_successful_bulk_timestamp(conn)
                    if last is not None and bulk_updated_at <= last and not args.force:
                        log.info("bulk file unchanged since %s; skipping download", last)
                    else:
                        run_id = repo.start_run(conn, bulk_updated_at)
                        dest = tmp_dir / "oracle_cards.bulk"
                        t0 = time.monotonic()
                        size = download(client, pick_download_uri(entry), dest)
                        log.info("downloaded %.1f MB in %.1fs", size / 1e6, time.monotonic() - t0)
                        stats = ingest_file(conn, dest)
                        dest.unlink()  # done with it; finally also removes the dir
                        if not args.skip_prices:
                            prices_entry = fetch_bulk_entry(client, PRICES_BULK_TYPE)
                            prices_dest = tmp_dir / "default_cards.bulk"
                            t0 = time.monotonic()
                            size = download(client, pick_download_uri(prices_entry), prices_dest)
                            log.info(
                                "downloaded prices file %.1f MB in %.1fs",
                                size / 1e6,
                                time.monotonic() - t0,
                            )
                            ingest_prices(conn, prices_dest)
                            prices_dest.unlink()

            if embedder is not None:
                if run_id is None:
                    run_id = repo.start_run(conn, None)
                embedded = embed_backlog(conn, embedder, args.max_embed)

            if run_id is not None:
                repo.finish_run(
                    conn,
                    run_id,
                    status="success",
                    cards_seen=stats.inserted
                    + stats.text_changed
                    + stats.other_changed
                    + stats.unchanged,
                    cards_inserted=stats.inserted,
                    cards_updated=stats.text_changed,
                    cards_embedded=embedded,
                    cards_removed=stats.removed,
                )
            log.info(
                "done: %d inserted, %d re-embedded text changes, %d embeddings written",
                stats.inserted,
                stats.text_changed,
                embedded,
            )
            return 0
        except Exception as exc:
            log.exception("ingestion failed")
            if run_id is not None:
                repo.finish_run(
                    conn,
                    run_id,
                    status="failed",
                    cards_embedded=embedded,
                    error=f"{type(exc).__name__}: {exc}"[:2000],
                )
            return 1
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
