"""Checks against the real ingested Scryfall data (read-only). Opt in: `pytest --live`.

The unit tests prove the logic on hand-built cards; these prove the logic's assumptions hold
on Scryfall's actual data (names, meld cards, basics, deck-limit wording, prices). Rerun them
after every big ingest: a failure here means Scryfall's data changed shape, not our code.
"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from app import db
from app.core.validator import name_key
from app.ingest.repository import database_size_bytes
from app.ingest.scryfall_mapping import SKIPPED_LAYOUTS
from app.main import app
from app.services.deck_validation import check_decklist, lookup_cards
from app.services.search import SearchFilters, search_cards

pytestmark = pytest.mark.live

# Supabase's free plan allows 500 MB. Failing at 400 MB (an email from the daily job) leaves
# months to clean up or upgrade. Override with DB_SIZE_ALERT_MB.
DEFAULT_DB_SIZE_ALERT_MB = 400

LEGAL_BASICS = {
    "Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes",
    "Snow-Covered Plains", "Snow-Covered Island", "Snow-Covered Swamp",
    "Snow-Covered Mountain", "Snow-Covered Forest", "Snow-Covered Wastes",
}  # fmt: skip


def cards_where(conn, where: str, params=()) -> list:
    names = [r[0] for r in conn.execute(f"SELECT name FROM cards WHERE {where}", params)]
    return lookup_cards(conn, names)


# --- ingestion -------------------------------------------------------------------------


def test_table_is_fully_loaded(live_conn):
    count, priced = live_conn.execute("SELECT count(*), count(prices_usd) FROM cards").fetchone()
    assert count > 30_000
    assert priced > 0.8 * count


def test_no_non_game_objects_were_ingested(live_conn):
    bad = live_conn.execute(
        "SELECT name FROM cards WHERE layout = ANY(%s) OR type_line LIKE 'Token%%' "
        "OR type_line = 'Card' LIMIT 5",
        (list(SKIPPED_LAYOUTS),),
    ).fetchall()
    assert bad == []


def test_legality_values_are_the_known_four(live_conn):
    values = {
        r[0]
        for r in live_conn.execute("SELECT DISTINCT value FROM cards, jsonb_each_text(legalities)")
    }
    assert values <= {"legal", "not_legal", "restricted", "banned"}


def test_cheapest_printing_prices(live_conn):
    price = live_conn.execute("SELECT prices_usd FROM cards WHERE name = 'Sol Ring'").fetchone()[0]
    assert 0 < price < 5


def test_cards_scryfall_shows_by_a_memorabilia_printing_are_present(live_conn):
    """2026-12-15: these went missing when the skip rule read the wrong printing."""
    names = ["Tundra", "Choke", "Diabolic Edict", "Squirrel Farm", "Infernal Spawn of Evil"]
    found = {
        r[0]
        for r in live_conn.execute(
            "SELECT name FROM cards WHERE name = ANY(%s)", (names,)
        ).fetchall()
    }
    assert found == set(names)
    assert live_conn.execute("SELECT count(*) FROM cards").fetchone()[0] > 34_900


def test_memorabilia_only_objects_stay_out(live_conn):
    names = ["The Harvester", "Distract the Hydra", "1996 World Champion"]
    hits = live_conn.execute("SELECT name FROM cards WHERE name = ANY(%s)", (names,)).fetchall()
    assert hits == []


def test_database_has_room_to_grow(live_conn):
    alert_mb = int(os.getenv("DB_SIZE_ALERT_MB", DEFAULT_DB_SIZE_ALERT_MB))
    size_mb = database_size_bytes(live_conn) / 1e6
    assert size_mb < alert_mb, (
        f"database is {size_mb:.0f} MB, past the {alert_mb} MB alert (Supabase free plan: "
        "500 MB). Check what grew (cards, printings, collections), then clean up or upgrade."
    )


# --- printings (Phase 4) -----------------------------------------------------------------


def test_printings_cover_the_real_paper_cards(live_conn):
    total, cards, langs = live_conn.execute(
        "SELECT count(*), count(DISTINCT oracle_id), array_agg(DISTINCT lang) FROM printings"
    ).fetchone()
    assert total > 90_000  # 101,251 on 2026-12-15
    assert cards > 30_000
    assert "en" in langs


def test_sol_ring_has_many_printings_and_the_card_price_is_the_cheapest(live_conn):
    count, cheapest = live_conn.execute(
        """
        SELECT count(*), min(least(usd, usd_foil, usd_etched))
        FROM printings p JOIN cards c USING (oracle_id) WHERE c.name = 'Sol Ring'
        """
    ).fetchone()
    assert count > 50
    card_price = live_conn.execute(
        "SELECT prices_usd FROM cards WHERE name = 'Sol Ring'"
    ).fetchone()[0]
    assert card_price == cheapest


def test_set_code_and_collector_number_name_one_printing(live_conn):
    dupes = live_conn.execute(
        "SELECT count(*) FROM (SELECT 1 FROM printings"
        " GROUP BY set_code, collector_number HAVING count(*) > 1) d"
    ).fetchone()[0]
    assert dupes == 0  # also enforced by a unique index; this states the data assumption
    codes = live_conn.execute(
        "SELECT count(*) FROM printings WHERE set_code <> lower(set_code)"
    ).fetchone()[0]
    assert codes == 0


# --- validator assumptions -------------------------------------------------------------


def test_names_resolve_by_full_and_face_name(live_conn):
    found = {c.name for c in lookup_cards(live_conn, ["sol ring", "Delver of Secrets", "Ice"])}
    assert {"Sol Ring", "Delver of Secrets // Insectile Aberration", "Fire // Ice"} <= found


def test_duplicate_names_resolve_to_the_legal_card(live_conn):
    report = check_decklist(live_conn, "1 Pick Your Poison\n1 Fast // Furious", "commander")
    chosen = {e.card.name: e.card.legality("commander") for e in report.entries}
    assert chosen == {"Pick Your Poison": "legal", "Fast // Furious": "legal"}
    assert not any(i.code == "ambiguous_name" for i in report.issues)


def test_meld_results_and_fronts_are_told_apart(live_conn):
    meld = cards_where(live_conn, "layout = 'meld'")
    results = {c.name for c in meld if c.is_meld_result}
    fronts = {c.name for c in meld if not c.is_meld_result}
    assert {"Brisela, Voice of Nightmares", "Urza, Planeswalker"} <= results
    assert {"Hanweir Battlements", "Bruna, the Fading Light"} <= fronts
    assert len(fronts) == 2 * len(results)  # every meld result comes from exactly two fronts


def test_basic_land_detection(live_conn):
    basics = cards_where(live_conn, "type_line LIKE 'Basic%%'")
    legal_basics = {c.name for c in basics if c.is_basic_land and c.is_legal_in("commander")}
    assert legal_basics == LEGAL_BASICS


def test_every_deck_limit_sentence_is_understood(live_conn):
    cards = cards_where(live_conn, "oracle_text ILIKE '%%a deck can have%%cards named%%'")
    assert len(cards) >= 10
    for card in cards:
        assert card.copy_limit_override is not None, card.name
    limits = {c.name: c.copy_limit_override for c in cards}
    assert limits["Relentless Rats"] == 0  # 0 means any number
    assert limits["Seven Dwarves"] == 7


def test_lookup_keys_match_postgres_lower(live_conn):
    """name_key() in Python must agree with lower() in SQL for every name, accents included."""
    mismatched = [
        name
        for name, lowered in live_conn.execute("SELECT name, lower(name) FROM cards")
        if name_key(name) != lowered
    ]
    assert mismatched == []


# --- end to end ------------------------------------------------------------------------


def test_a_real_commander_deck_validates(live_conn):
    """Atraxa + the 60 most played cards in her colors + basics = a legal deck."""
    rows = live_conn.execute(
        """
        SELECT name FROM cards
        WHERE color_identity <@ ARRAY['W','U','B','G']
          AND legalities->>'commander' = 'legal'
          AND type_line NOT LIKE 'Basic%%'
          AND name <> 'Atraxa, Praetors'' Voice'
          AND NOT (layout = 'meld' AND oracle_text NOT ILIKE '%%meld%%')
          AND edhrec_rank IS NOT NULL
        ORDER BY edhrec_rank LIMIT 60
        """
    ).fetchall()
    main = "\n".join(f"1 {r[0]}" for r in rows)
    basics = "10 Plains\n10 Island\n10 Swamp\n9 Forest"
    text = f"Commander\n1 Atraxa, Praetors' Voice\nDeck\n{main}\n{basics}"
    report = check_decklist(live_conn, text, "commander")
    assert report.issues == [] and report.parse_errors == []
    assert report.valid


def test_legendary_vehicles_and_spacecraft_as_commanders(live_conn):
    """Rule 903.3 since Edge of Eternities: eligible only with a power/toughness box."""
    ships = cards_where(
        live_conn,
        "split_part(type_line, ' // ', 1) ILIKE 'Legendary%%' "
        "AND split_part(type_line, ' // ', 1) NOT ILIKE '%%Creature%%' "
        "AND (split_part(type_line, ' // ', 1) ILIKE '%%Vehicle%%' "
        "OR split_part(type_line, ' // ', 1) ILIKE '%%Spacecraft%%')",
    )
    assert len(ships) > 50  # 61 on 2026-12-15
    for ship in ships:
        text = f"Commander\n1 {ship.name}\nDeck\n99 Wastes"
        codes = {i.code for i in check_decklist(live_conn, text, "commander").issues}
        has_box = ship.power is not None and ship.toughness is not None
        assert ("commander_not_eligible" in codes) is not has_box, ship.name
    no_box = {s.name for s in ships if s.power is None}
    assert {"The Eternity Elevator", "Deep Space 9"} <= no_box


def test_a_broken_deck_reports_each_problem(live_conn):
    text = "Commander\n1 Atraxa, Praetors' Voice\nDeck\n1 Lightning Bolt\n2 Sol Ring\n1 Sol Rnig"
    codes = {i.code for i in check_decklist(live_conn, text, "commander").issues}
    assert codes == {"color_identity", "too_many_copies", "unknown_card", "deck_size"}


def test_api_reports_the_live_card_count(live_conn, monkeypatch):
    db.close_pool()
    with TestClient(app) as client:
        stats = client.get("/api/cards/stats").json()
        sol = client.get("/api/cards", params={"q": "Sol Ring", "format": "commander"}).json()
    db.close_pool()
    assert stats["cards"] == live_conn.execute("SELECT count(*) FROM cards").fetchone()[0]
    assert sol["cards"][0]["name"] == "Sol Ring"


# --- card search (full-text, no key needed) -------------------------------------------


@pytest.mark.parametrize(
    ("query", "identity", "any_of"),
    [
        (
            '"destroy all creatures"',
            "W",
            {"Wrath of God", "Day of Judgment", "Austere Command", "Hallowed Burial"},
        ),
        ('"counter target spell"', "U", {"Counterspell", "Cancel", "Dissolve", "Negate"}),
        (
            '"search your library for a basic land"',
            "G",
            {"Rampant Growth", "Cultivate", "Kodama's Reach", "Farseek", "Nature's Lore"},
        ),
        ("draw cards", "U", {"Brainstorm", "Divination", "Rhystic Study", "Preordain"}),
    ],
)
def test_search_finds_the_obvious_cards(live_conn, query, identity, any_of):
    filters = SearchFilters(format="commander", identity=identity)
    found = {h.name for h in search_cards(live_conn, query, filters, k=15, sort="popularity")}
    assert found & any_of, f"{query!r} returned {sorted(found)}"


def test_all_and_target_are_different_searches(live_conn):
    """The reason for the mtg_english config: stop-word removal would merge these."""
    wipes = {h.name for h in search_cards(live_conn, '"destroy all creatures"', k=50)}
    spot = {h.name for h in search_cards(live_conn, '"destroy target creature"', k=50)}
    assert "Wrath of God" in wipes and "Wrath of God" not in spot
    assert "Murder" in spot and "Murder" not in wipes


def test_search_results_obey_every_filter(live_conn):
    filters = SearchFilters(format="commander", identity="BG", max_cmc=3, max_price=1)
    hits = search_cards(live_conn, "graveyard creature", filters, k=30)
    assert len(hits) == 30
    cards = {c.name: c for c in lookup_cards(live_conn, [h.name for h in hits])}
    for hit in hits:
        assert set(hit.color_identity) <= {"B", "G"}, hit.name
        assert hit.cmc <= 3, hit.name
        assert hit.price_usd is None or hit.price_usd <= 1, hit.name
        assert cards[hit.name].is_legal_in("commander"), hit.name


def test_search_is_fast_on_the_full_table(live_conn):
    import time

    start = time.perf_counter()
    search_cards(live_conn, "draw OR destroy OR counter", SearchFilters(format="commander"), k=50)
    assert time.perf_counter() - start < 0.5
