"""Integration tests against Postgres + pgvector (skipped if the DB is not running)."""

from __future__ import annotations

import json
import math
from decimal import Decimal

from app.ingest import repository as repo
from app.ingest.scryfall_mapping import map_card
from tests.scryfall_samples import DELVER, FIRE_ICE, REVERSIBLE, SOL_RING, TOKEN, sample


class FakeEmbedder:
    model = "fake-embedder"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts, task_type):
        assert task_type == "RETRIEVAL_DOCUMENT"
        self.calls.append(list(texts))
        # Deterministic unit vector per text.
        out = []
        for t in texts:
            v = [0.0] * 768
            v[hash(t) % 768] = 1.0
            out.append(v)
        return out


def _write_bulk(tmp_path, cards):
    path = tmp_path / "oracle_cards.json"
    path.write_text(json.dumps(cards))
    return path


def _embedded_texts(embedder: FakeEmbedder) -> list[str]:
    return [t for call in embedder.calls for t in call]


def test_first_ingest_inserts_and_skips_non_game_objects(conn, tmp_path, ingest_script):
    path = _write_bulk(tmp_path, [SOL_RING, DELVER, FIRE_ICE, TOKEN, REVERSIBLE])
    stats = ingest_script.ingest_file(conn, path)
    assert stats.inserted == 3
    names = {r[0] for r in conn.execute("SELECT name FROM cards").fetchall()}
    assert names == {"Sol Ring", "Delver of Secrets // Insectile Aberration", "Fire // Ice"}
    assert repo.count_pending_embeddings(conn) == 3


def test_jsonb_and_array_columns_round_trip(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [DELVER]))
    faces, images, legal, price = conn.execute(
        "SELECT face_names, image_uris, legalities, prices_usd FROM cards"
    ).fetchone()
    assert faces == ["Delver of Secrets", "Insectile Aberration"]
    assert len(images["faces"]) == 2
    assert legal["legacy"] == "legal"
    assert price == Decimal("2.10")


def test_price_change_keeps_embedding_but_errata_clears_it(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING, DELVER]))
    emb = FakeEmbedder()
    assert ingest_script.embed_backlog(conn, emb, None) == 2

    # Day 2: Sol Ring changes popularity rank (volatile field), Delver gets errata.
    errata = sample(DELVER, oracle_text="Changed rules text.")
    day2 = [sample(SOL_RING, edhrec_rank=2), errata]
    stats = ingest_script.ingest_file(conn, _write_bulk(tmp_path, day2))
    assert stats.inserted == 0
    assert stats.text_changed == 1
    assert stats.other_changed == 1

    sol = conn.execute(
        "SELECT edhrec_rank, embedding IS NOT NULL FROM cards WHERE name = 'Sol Ring'"
    ).fetchone()
    assert sol == (2, True)
    assert repo.count_pending_embeddings(conn) == 1

    emb2 = FakeEmbedder()
    assert ingest_script.embed_backlog(conn, emb2, None) == 1
    assert _embedded_texts(emb2) == [map_card(errata).embedding_text()]


def test_identical_rerun_writes_nothing(conn, tmp_path, ingest_script):
    path = _write_bulk(tmp_path, [SOL_RING, DELVER, FIRE_ICE])
    ingest_script.ingest_file(conn, path)
    before = conn.execute("SELECT max(updated_at) FROM cards").fetchone()[0]
    stats = ingest_script.ingest_file(conn, path)
    after = conn.execute("SELECT max(updated_at) FROM cards").fetchone()[0]
    assert (stats.inserted, stats.text_changed, stats.other_changed, stats.unchanged) == (
        0,
        0,
        0,
        3,
    )
    assert before == after


def test_max_embed_caps_gemini_calls(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING, DELVER, FIRE_ICE]))
    emb = FakeEmbedder()
    assert ingest_script.embed_backlog(conn, emb, 2) == 2
    assert repo.count_pending_embeddings(conn) == 1
    # Most-played cards (lowest edhrec_rank) are embedded first.
    assert _embedded_texts(emb)[0].startswith("Sol Ring")


def test_stale_vector_is_not_written_after_concurrent_change(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING]))
    pending = repo.fetch_pending_embeddings(conn, 10)
    conn.execute("UPDATE cards SET content_hash = repeat('f', 64)")
    written = repo.write_embeddings(conn, pending, [[1.0] + [0.0] * 767], "fake")
    assert written == 0


def test_stored_vectors_support_cosine_search(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING, DELVER, FIRE_ICE]))
    ingest_script.embed_backlog(conn, FakeEmbedder(), None)
    norm = conn.execute("SELECT embedding::text FROM cards WHERE name = 'Sol Ring'").fetchone()[0]
    values = [float(x) for x in norm.strip("[]").split(",")]
    assert math.isclose(sum(x * x for x in values), 1.0, rel_tol=1e-6)
    hits = conn.execute(
        """
        SELECT name FROM cards
        WHERE color_identity <@ ARRAY['U']::text[]
          AND legalities @> '{"commander": "legal"}'
        ORDER BY embedding <=> (SELECT embedding FROM cards WHERE name = 'Sol Ring')
        """
    ).fetchall()
    assert [h[0] for h in hits] == ["Sol Ring", "Delver of Secrets // Insectile Aberration"]


def test_sync_run_bookkeeping(conn):
    run_id = repo.start_run(conn, None)
    repo.finish_run(conn, run_id, status="success", cards_seen=5, cards_embedded=2)
    status, seen, embedded = conn.execute(
        "SELECT status, cards_seen, cards_embedded FROM sync_runs WHERE id = %s", (run_id,)
    ).fetchone()
    assert (status, seen, embedded) == ("success", 5, 2)


def test_reads_gzipped_jsonl_and_plain_array(tmp_path, ingest_script):
    import gzip

    cards = [SOL_RING, DELVER, TOKEN]
    array_path = tmp_path / "array.json"
    array_path.write_text(json.dumps(cards))
    jsonl_gz = tmp_path / "cards.bulk"
    with gzip.open(jsonl_gz, "wt") as fh:
        fh.write("\n".join(json.dumps(c) for c in cards) + "\n")
    pick = ingest_script.pick_download_uri
    assert pick({"jsonl_download_uri": "a", "download_uri": "b"}) == "a"
    assert pick({"download_uri": "b"}) == "b"
    for path in (array_path, jsonl_gz):
        names = [r.name for r in ingest_script.iter_rows(path)]
        assert names == ["Sol Ring", "Delver of Secrets // Insectile Aberration"]


def test_cards_missing_from_new_file_are_pruned(conn, tmp_path, ingest_script):
    cards = [SOL_RING, DELVER, FIRE_ICE] + [
        sample(SOL_RING, oracle_id=f"00000000-0000-4000-8000-{i:012d}", name=f"Filler {i}")
        for i in range(20)
    ]
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, cards))
    stats = ingest_script.ingest_file(
        conn, _write_bulk(tmp_path, [c for c in cards if c is not FIRE_ICE])
    )
    assert stats.removed == 1
    assert conn.execute("SELECT count(*) FROM cards WHERE name = 'Fire // Ice'").fetchone()[0] == 0


def test_prune_refuses_when_file_looks_truncated(conn, tmp_path, ingest_script):
    import pytest

    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING, DELVER, FIRE_ICE]))
    with pytest.raises(repo.PruneRefused):
        ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING]))
    assert conn.execute("SELECT count(*) FROM cards").fetchone()[0] == 3


def _printing(base, set_code, usd=None, usd_foil=None, **extra):
    return sample(base, set=set_code, prices={"usd": usd, "usd_foil": usd_foil}, **extra)


def test_price_pass_uses_cheapest_real_printing(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING, DELVER]))
    printings = [
        _printing(SOL_RING, "c21", usd="1.49"),
        _printing(SOL_RING, "cmm", usd="0.89", usd_foil="3.00"),
        _printing(SOL_RING, "sld", usd="0.10", digital=True),  # Arena-style digital: ignored
        _printing(SOL_RING, "wc97", usd="0.05", border_color="gold"),  # not tournament legal
        _printing(SOL_RING, "ovs", usd="0.01", oversized=True),
        _printing(DELVER, "isd", usd=None, usd_foil="2.10"),  # foil-only still counts
    ]
    path = tmp_path / "default_cards.json"
    path.write_text(json.dumps(printings))
    # Only Sol Ring changes: Delver was already seeded at its $2.10 foil price.
    assert ingest_script.ingest_prices(conn, path) == 1
    prices = dict(conn.execute("SELECT name, prices_usd FROM cards").fetchall())
    assert prices["Sol Ring"] == Decimal("0.89")
    assert prices["Delver of Secrets // Insectile Aberration"] == Decimal("2.10")
    # Re-running with the same prices writes nothing.
    assert ingest_script.ingest_prices(conn, path) == 0


def test_oracle_upsert_does_not_overwrite_cheapest_price(conn, tmp_path, ingest_script):
    ingest_script.ingest_file(conn, _write_bulk(tmp_path, [SOL_RING]))
    path = tmp_path / "default_cards.json"
    path.write_text(json.dumps([_printing(SOL_RING, "cmm", usd="0.89")]))
    ingest_script.ingest_prices(conn, path)
    # Next day's oracle file still carries the pricier representative printing.
    stats = ingest_script.ingest_file(
        conn, _write_bulk(tmp_path, [sample(SOL_RING, prices={"usd": "9.99"})])
    )
    assert stats.unchanged == 1
    price = conn.execute("SELECT prices_usd FROM cards").fetchone()[0]
    assert price == Decimal("0.89")
