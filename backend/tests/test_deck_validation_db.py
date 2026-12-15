"""Name lookup and the full parse -> resolve -> validate path against a real (test) DB."""

from app.ingest.repository import upsert_cards
from app.ingest.scryfall_mapping import map_card
from app.services.deck_validation import check_decklist, lookup_cards
from tests.scryfall_samples import FIRE_ICE, SOL_RING, sample

PLAYTEST_SOL_RING = sample(
    SOL_RING,
    oracle_id="00000000-0000-4000-8000-00000000abcd",
    legalities={"commander": "not_legal", "vintage": "not_legal"},
    edhrec_rank=None,
)


def _load(conn, *cards):
    upsert_cards(conn, [map_card(c) for c in cards], {})


def test_lookup_matches_full_and_face_names_case_insensitively(conn):
    _load(conn, SOL_RING, FIRE_ICE)
    found = lookup_cards(conn, ["SOL RING", "ice", "Nope"])
    assert sorted(c.name for c in found) == ["Fire // Ice", "Sol Ring"]
    fire_ice = next(c for c in found if c.name == "Fire // Ice")
    assert fire_ice.face_names == ("Fire", "Ice")
    assert fire_ice.color_identity == frozenset("RU")


def test_lookup_with_no_names_skips_the_query(conn):
    assert lookup_cards(conn, []) == []


def test_check_decklist_end_to_end(conn):
    _load(conn, SOL_RING, PLAYTEST_SOL_RING, FIRE_ICE)
    report = check_decklist(
        conn, "1 Sol Ring\n2 Fire // Ice\n1 Black Lotus\nbad 0 line\n0 x", "Vintage"
    )
    assert report.format == "vintage"
    by_name = {e.card.name: e for e in report.entries}
    # the legal Sol Ring wins over its playtest namesake
    assert by_name["Sol Ring"].card.oracle_id == SOL_RING["oracle_id"]
    codes = {i.code for i in report.issues}
    assert {"unknown_card", "not_legal", "deck_size"} <= codes  # Fire // Ice: no vintage key
    assert [e.line_number for e in report.parse_errors] == [5]
    assert not report.valid


def test_unsupported_format_skips_lookup(conn):
    report = check_decklist(conn, "1 Sol Ring", "oathbreaker")
    assert [i.code for i in report.issues] == ["unsupported_format"]
    assert report.entries == []
