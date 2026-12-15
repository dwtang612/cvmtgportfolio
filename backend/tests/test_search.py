"""search_cards (Postgres full-text search) against the test DB with known card text."""

from __future__ import annotations

import pytest

from app.ingest.repository import upsert_cards
from app.ingest.scryfall_mapping import map_card
from app.services.search import SearchError, SearchFilters, search_cards
from tests.scryfall_samples import DELVER, FIRE_ICE, SOL_RING, sample

SOL, DELVER_NAME, FIRE = "Sol Ring", "Delver of Secrets // Insectile Aberration", "Fire // Ice"


def _card(n: int, name: str, text: str, type_line: str, identity: list[str], **extra) -> dict:
    return sample(
        SOL_RING,
        oracle_id=f"00000000-0000-4000-8000-0000000c{n:04d}",
        name=name,
        oracle_text=text,
        type_line=type_line,
        color_identity=identity,
        legalities={"commander": "legal"},
        **extra,
    )


WRATH = _card(1, "Wrath of God", "Destroy all creatures. They can't be regenerated.", "Sorcery",
              ["W"], edhrec_rank=200, prices={"usd": "3.00"})  # fmt: skip
MURDER = _card(2, "Murder", "Destroy target creature.", "Instant", ["B"], edhrec_rank=300,
               prices={"usd": "0.25"})  # fmt: skip
LESSON = _card(3, "Flying Lesson", "Draw a card.", "Instant", ["U"], edhrec_rank=50,
               prices={"usd": "0.10"})  # fmt: skip
BRISELA = _card(4, "Brisela, Voice of Nightmares", "Flying, first strike, vigilance, lifelink",
                "Legendary Creature", ["W"], layout="meld")  # fmt: skip


@pytest.fixture
def db(conn):
    pool = (SOL_RING, DELVER, FIRE_ICE, WRATH, MURDER, LESSON, BRISELA)
    upsert_cards(conn, [map_card(c) for c in pool], {})
    return conn


def names(hits) -> list[str]:
    return [h.name for h in hits]


# --- query syntax ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("creatures", {"Wrath of God", "Murder", DELVER_NAME}),  # stems; Delver's type line
        ("destroy creature", {"Wrath of God", "Murder"}),  # every word must match
        ('"destroy all creatures"', {"Wrath of God"}),  # phrase, in order
        ('"destroy target creature"', {"Murder"}),
        ('"destroy all"', {"Wrath of God"}),  # "all" is kept: it is the whole difference
        ("upkeep OR damage", {DELVER_NAME, FIRE}),
        ("destroy creature -regenerated", {"Murder"}),  # exclusion
        ("draw", {FIRE, "Flying Lesson"}),  # second face of a split card is searchable
        ("DESTROY", {"Wrath of God", "Murder"}),  # case-insensitive
        ("teleport", set()),
    ],
)
def test_query_syntax(db, query, expected):
    assert set(names(search_cards(db, query))) == expected


def test_name_matches_outrank_rules_text_and_meld_results_are_hidden(db):
    hits = search_cards(db, "flying")
    assert names(hits) == ["Flying Lesson", DELVER_NAME]  # name (A) beats rules text (C)
    assert hits[0].relevance > hits[1].relevance


def test_relevance_is_between_0_and_1_and_descending(db):
    hits = search_cards(db, "destroy OR draw OR flying")
    scores = [h.relevance for h in hits]
    assert all(0 < s < 1 for s in scores)
    assert scores == sorted(scores, reverse=True)


def test_sort_by_popularity(db):
    hits = search_cards(db, "destroy OR draw", sort="popularity")
    assert names(hits) == ["Flying Lesson", "Wrath of God", "Murder", FIRE]  # edhrec 50..none


def test_whitespace_is_collapsed(db):
    assert names(search_cards(db, "   destroy \n  creature  ")) == names(
        search_cards(db, "destroy creature")
    )


def test_sql_injection_in_the_query_is_just_text(db):
    assert search_cards(db, "'; DROP TABLE cards; --") == []
    assert db.execute("SELECT count(*) FROM cards").fetchone()[0] == 7


# --- filters ---------------------------------------------------------------------------

ANY = "add OR card OR destroy OR flying"  # matches every deckable sample card


@pytest.mark.parametrize(
    ("filters", "expected"),
    [
        (SearchFilters(), {SOL, DELVER_NAME, FIRE, "Wrath of God", "Murder", "Flying Lesson"}),
        (SearchFilters(format="Vintage"), {SOL}),  # restricted still counts as playable
        (SearchFilters(format="modern"), set()),
        (SearchFilters(identity=""), {SOL}),  # colorless commander
        (SearchFilters(identity="u"), {SOL, DELVER_NAME, "Flying Lesson"}),
        (SearchFilters(identity="WB"), {SOL, "Wrath of God", "Murder"}),
        (SearchFilters(max_cmc=1), {SOL, DELVER_NAME, "Wrath of God", "Murder", "Flying Lesson"}),
        (SearchFilters(type_contains="instant"), {FIRE, "Murder", "Flying Lesson"}),
        (SearchFilters(type_contains="%"), set()),  # LIKE wildcards in user text are literal
        (SearchFilters(max_price=0.5), {FIRE, "Murder", "Flying Lesson"}),  # unpriced kept
        (
            SearchFilters(exclude_oracle_ids=[SOL_RING["oracle_id"], MURDER["oracle_id"]]),
            {DELVER_NAME, FIRE, "Wrath of God", "Flying Lesson"},
        ),
        (
            SearchFilters(format="commander", identity="UB", max_price=1),
            {"Murder", "Flying Lesson"},
        ),
    ],
)
def test_filters_are_hard_constraints(db, filters, expected):
    assert set(names(search_cards(db, ANY, filters))) == expected


def test_k_limits_results(db):
    assert len(search_cards(db, ANY, k=2)) == 2


def test_hit_fields(db):
    [murder] = search_cards(db, '"destroy target creature"')
    assert (murder.oracle_id, murder.price_usd, murder.edhrec_rank) == (
        MURDER["oracle_id"],
        0.25,
        300,
    )
    assert murder.color_identity == ("B",)
    assert murder.oracle_text == "Destroy target creature."


# --- bad input -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("query", "filters", "k", "sort", "message"),
    [
        ("   ", None, 20, "relevance", "empty"),
        ("x" * 301, None, 20, "relevance", "over 300"),
        ("!!! ???", None, 20, "relevance", "no searchable words"),  # punctuation only
        ("ramp", None, 0, "relevance", "k must be"),
        ("ramp", None, 51, "relevance", "k must be"),
        ("ramp", None, 20, "random", "sort must be"),
        ("ramp", SearchFilters(format="commander'; --"), 20, "relevance", "not a format"),
        ("ramp", SearchFilters(identity="XYZ"), 20, "relevance", "W, U, B, R, G"),
        ("ramp", SearchFilters(max_cmc=-1), 20, "relevance", "negative"),
        ("ramp", SearchFilters(max_price=-0.5), 20, "relevance", "negative"),
        ("ramp", SearchFilters(type_contains="x" * 51), 20, "relevance", "over 50"),
    ],
)
def test_bad_requests_raise_search_error(db, query, filters, k, sort, message):
    with pytest.raises(SearchError, match=message):
        search_cards(db, query, filters, k, sort)
