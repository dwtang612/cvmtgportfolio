"""Validator rules with hand-built cards: no DB needed."""

import itertools

import pytest

from app.core.decklist_parser import DeckEntry
from app.core.validator import (
    CardInfo,
    ResolvedEntry,
    group_candidates,
    resolve_entries,
    validate_deck,
)
from tests.scryfall_samples import DASH

_ids = itertools.count(1)


def card(
    name: str,
    *,
    type_line: str = "Artifact",
    text: str = "",
    identity: str = "",
    legal: dict[str, str] | None = None,
    layout: str = "normal",
    faces: tuple[str, ...] = (),
    rank: int | None = 100,
    pt: tuple[str, str] | None = None,
) -> CardInfo:
    everywhere = {f: "legal" for f in ("commander", "brawl", "standardbrawl", "modern", "vintage")}
    return CardInfo(
        oracle_id=f"00000000-0000-4000-8000-{next(_ids):012d}",
        name=name,
        face_names=faces or (name,),
        layout=layout,
        type_line=type_line,
        oracle_text=text,
        color_identity=frozenset(identity),
        legalities=legal if legal is not None else everywhere,
        edhrec_rank=rank,
        power=pt[0] if pt else None,
        toughness=pt[1] if pt else None,
    )


def entry(c: CardInfo, quantity: int = 1, section: str = "main") -> ResolvedEntry:
    return ResolvedEntry(quantity, section, c.name, c)


ATRAXA = card("Atraxa", type_line="Legendary Creature", identity="WUBG")
ISLAND = card("Island", type_line=f"Basic Land {DASH} Island", identity="U")


def fillers(n: int, identity: str = "") -> list[ResolvedEntry]:
    return [entry(card(f"Filler {i}", identity=identity)) for i in range(n)]


def commander_deck(*extra: ResolvedEntry, commander: CardInfo = ATRAXA) -> list[ResolvedEntry]:
    """Commander + extra cards + fillers up to exactly 100."""
    size = 1 + sum(e.quantity for e in extra)
    return [entry(commander, section="commander"), *extra, *fillers(100 - size)]


def codes(issues) -> list[str]:
    return [i.code for i in issues]


# --- name resolution -------------------------------------------------------------------


def test_unknown_name_is_reported():
    result = resolve_entries([DeckEntry(1, "Sol Rnig", "main")], {}, "commander")
    assert result.entries == []
    assert codes(result.issues) == ["unknown_card"]


def test_face_name_and_full_name_both_resolve_without_ambiguity():
    fire_ice = card("Fire // Ice", faces=("Fire", "Ice"), type_line="Instant // Instant")
    names = ["Fire", "fire // ice"]
    candidates = group_candidates([fire_ice], names)
    result = resolve_entries([DeckEntry(1, n, "main") for n in names], candidates, "commander")
    assert [e.card for e in result.entries] == [fire_ice, fire_ice]
    assert result.issues == []


def test_full_name_beats_a_face_with_the_same_name():
    bolt = card("Lightning Bolt", rank=5)
    emeritus = card(
        "Emeritus of Conflict // Lightning Bolt", faces=("Emeritus of Conflict", "Lightning Bolt")
    )
    candidates = group_candidates([emeritus, bolt], ["Lightning Bolt", "Emeritus of Conflict"])
    entries = [DeckEntry(1, "Lightning Bolt", "main"), DeckEntry(1, "Emeritus of Conflict", "main")]
    result = resolve_entries(entries, candidates, "commander")
    assert [e.card for e in result.entries] == [bolt, emeritus]
    assert result.issues == []


def test_same_card_matched_twice_is_not_ambiguous():
    sol = card("Sol Ring")
    result = resolve_entries([DeckEntry(1, "Sol Ring", "main")], {"sol ring": [sol, sol]}, "modern")
    assert result.entries[0].card == sol


def test_prefers_the_only_legal_card_among_namesakes():
    real = card("Pick Your Poison", rank=3144)
    playtest = card("Pick Your Poison", legal={}, rank=None)
    candidates = {"pick your poison": [playtest, real]}
    result = resolve_entries([DeckEntry(1, "Pick Your Poison", "main")], candidates, "commander")
    assert result.entries[0].card == real


def test_several_legal_namesakes_are_ambiguous_not_guessed():
    a, b = card("Twin"), card("Twin")
    result = resolve_entries([DeckEntry(1, "Twin", "main")], {"twin": [a, b]}, "commander")
    assert result.entries == []
    assert codes(result.issues) == ["ambiguous_name"]


def test_no_legal_namesake_picks_most_played_and_fails_legality():
    unranked = card("Everythingamajig", legal={}, rank=None)
    ranked = card("Everythingamajig", legal={}, rank=20000)
    candidates = {"everythingamajig": [unranked, ranked]}
    result = resolve_entries([DeckEntry(1, "Everythingamajig", "main")], candidates, "modern")
    assert result.entries[0].card == ranked
    assert "not_legal" in codes(validate_deck(result.entries, "modern"))


def test_maybeboard_is_ignored():
    result = resolve_entries([DeckEntry(1, "Nonsense", "maybeboard")], {}, "commander")
    assert result.entries == [] and result.issues == []


# --- commander -------------------------------------------------------------------------


def test_valid_commander_deck_has_no_issues():
    assert validate_deck(commander_deck(entry(ISLAND, 30)), "commander") == []


@pytest.mark.parametrize(("filler_count", "size"), [(97, 98), (99, 100), (100, 101)])
def test_commander_deck_size_is_exact(filler_count, size):
    deck = [entry(ATRAXA, section="commander"), *fillers(filler_count)]
    assert ("deck_size" in codes(validate_deck(deck, "commander"))) == (size != 100)


def test_singleton_counts_copies_across_lines():
    sol = card("Sol Ring")
    deck = commander_deck(entry(sol), entry(sol))
    assert codes(validate_deck(deck, "commander")) == ["too_many_copies"]


def test_any_number_and_up_to_n_cards():
    rats = card(
        "Relentless Rats", text="A deck can have any number of cards named Relentless Rats."
    )
    nazgul = card("Nazgul", text="A deck can have up to nine cards named Nazgul.")
    assert validate_deck(commander_deck(entry(rats, 40), entry(nazgul, 9)), "commander") == []
    deck = commander_deck(entry(nazgul, 10))
    assert codes(validate_deck(deck, "commander")) == ["too_many_copies"]


def test_color_identity_outside_commander():
    bolt = card("Lightning Bolt", identity="R")
    issues = validate_deck(commander_deck(entry(bolt)), "commander")
    assert codes(issues) == ["color_identity"]
    assert "R outside" in issues[0].message


def test_companion_must_match_identity_but_is_outside_the_hundred():
    lurrus = card("Lurrus", type_line="Legendary Creature", identity="WB")
    jegantha = card("Jegantha", type_line="Legendary Creature", identity="R")
    assert validate_deck(commander_deck() + [entry(lurrus, section="companion")], "commander") == []
    deck = commander_deck() + [entry(jegantha, section="companion")]
    assert codes(validate_deck(deck, "commander")) == ["color_identity"]


@pytest.mark.parametrize(("status", "code"), [("banned", "banned"), ("not_legal", "not_legal")])
def test_banned_and_not_legal(status, code):
    bad = card("Bad Card", legal={"commander": status})
    assert codes(validate_deck(commander_deck(entry(bad)), "commander")) == [code]


def test_meld_result_rejected_but_meld_front_land_allowed():
    brisela = card("Brisela", layout="meld", type_line="Legendary Creature")
    meld_text = "{T}: Add {C}. ... then meld them into Hanweir, the Writhing Township."
    battlements = card("Hanweir Battlements", layout="meld", type_line="Land", text=meld_text)
    assert codes(validate_deck(commander_deck(entry(brisela)), "commander")) == ["meld_result"]
    assert validate_deck(commander_deck(entry(battlements)), "commander") == []


def test_missing_commander():
    issues = validate_deck(fillers(100), "commander")
    assert "commander_missing" in codes(issues)


def test_non_legendary_commander_is_not_eligible():
    bear = card("Grizzly Bears", type_line="Creature")
    assert "commander_not_eligible" in codes(
        validate_deck(commander_deck(commander=bear), "commander")
    )


def test_can_be_your_commander_text_is_eligible():
    teferi = card(
        "Teferi", type_line="Legendary Planeswalker", text="Teferi can be your commander."
    )
    assert validate_deck(commander_deck(commander=teferi), "commander") == []


def test_planeswalker_commander_only_in_brawl():
    jace = card("Jace", type_line="Legendary Planeswalker")
    assert "commander_not_eligible" in codes(
        validate_deck(commander_deck(commander=jace), "commander")
    )
    assert validate_deck(commander_deck(commander=jace), "brawl") == []


@pytest.mark.parametrize("fmt", ["commander", "brawl"])
@pytest.mark.parametrize(
    "type_line",
    [f"Legendary Artifact {DASH} Spacecraft", f"Legendary Artifact {DASH} Vehicle"],
)
def test_legendary_vehicle_or_spacecraft_with_power_toughness_is_eligible(type_line, fmt):
    ship = card("Infinite Guideline Station", type_line=type_line, pt=("7", "15"))
    assert validate_deck(commander_deck(commander=ship), fmt) == []


@pytest.mark.parametrize(
    "ship",
    [
        # no power/toughness box, like The Eternity Elevator and Deep Space 9
        card("Eternity Elevator", type_line=f"Legendary Artifact {DASH} Spacecraft"),
        card("Shuttle", type_line=f"Artifact {DASH} Spacecraft", pt=("3", "3")),  # not legendary
        card("Cart", type_line=f"Artifact {DASH} Vehicle", pt=("3", "2")),
    ],
)
def test_other_vehicles_and_spacecraft_are_not_eligible(ship):
    issues = validate_deck(commander_deck(commander=ship), "commander")
    assert "commander_not_eligible" in codes(issues)
    assert "Vehicle or Spacecraft with power and toughness" in issues[0].message


def _two_commanders(a: CardInfo, b: CardInfo) -> list[ResolvedEntry]:
    return [entry(a, section="commander"), entry(b, section="commander"), *fillers(98)]


def test_partner_pairs():
    thrasios = card("Thrasios", type_line="Legendary Creature", text="Partner", identity="GU")
    tymna = card("Tymna", type_line="Legendary Creature", text="Partner", identity="WB")
    assert validate_deck(_two_commanders(thrasios, tymna), "commander") == []
    assert codes(validate_deck(_two_commanders(thrasios, ATRAXA), "commander")) == [
        "commander_pairing"
    ]


def test_background_pairs_only_with_choose_a_background():
    wilson = card("Wilson", type_line="Legendary Creature", text="Choose a Background")
    background = card("Raised by Giants", type_line=f"Legendary Enchantment {DASH} Background")
    assert validate_deck(_two_commanders(wilson, background), "commander") == []
    alone = commander_deck(commander=background)
    assert "commander_not_eligible" in codes(validate_deck(alone, "commander"))


def test_three_commanders():
    deck = [entry(ATRAXA, section="commander") for _ in range(3)] + fillers(97)
    assert "commander_count" in codes(validate_deck(deck, "commander"))


def test_sideboard_in_commander_is_a_warning():
    deck = commander_deck() + [entry(card("Spare"), section="sideboard")]
    issues = validate_deck(deck, "commander")
    assert codes(issues) == ["sideboard_ignored"]
    assert issues[0].is_warning


def test_standard_brawl_is_sixty():
    deck = [entry(ATRAXA, section="commander"), *fillers(59)]
    assert validate_deck(deck, "standardbrawl") == []


# --- constructed -----------------------------------------------------------------------


def test_valid_sixty_card_deck():
    bolt = card("Lightning Bolt")
    deck = [entry(bolt, 4), entry(ISLAND, 56), entry(card("Pyroblast"), 4, "sideboard")]
    assert validate_deck(deck, "modern") == []


def test_constructed_minimum_size():
    assert codes(validate_deck([entry(ISLAND, 59)], "modern")) == ["deck_size"]


def test_four_copy_limit_counts_sideboard_too():
    bolt = card("Lightning Bolt")
    deck = [entry(bolt, 4), entry(ISLAND, 56), entry(bolt, 1, "sideboard")]
    assert codes(validate_deck(deck, "modern")) == ["too_many_copies"]


def test_sideboard_limit_includes_companion():
    deck = [
        entry(ISLAND, 60),
        *[entry(card(f"Side {i}"), section="sideboard") for i in range(15)],
        entry(card("Lurrus"), section="companion"),
    ]
    assert codes(validate_deck(deck, "modern")) == ["sideboard_size"]


def test_restricted_means_one_copy():
    sol = card("Sol Ring", legal={"vintage": "restricted"})
    assert validate_deck([entry(sol), entry(ISLAND, 59)], "vintage") == []
    assert codes(validate_deck([entry(sol, 2), entry(ISLAND, 58)], "vintage")) == ["restricted"]


def test_unsupported_format():
    assert codes(validate_deck([], "oathbreaker")) == ["unsupported_format"]
