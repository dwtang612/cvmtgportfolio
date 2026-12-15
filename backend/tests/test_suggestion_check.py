"""Every rule a suggested change must pass, on hand-built cards. No DB, no Claude."""

from __future__ import annotations

from app.core.validator import CardInfo, ResolvedEntry, card_keys
from app.services.llm.agent import Change, SuggestAnswer
from app.services.suggestion_check import check_suggestions

CMD = {"commander": "legal", "vintage": "legal"}


def card(name, identity="", type_line="Instant", legal=None, price=None, oracle_id=None):
    return CardInfo(
        oracle_id=oracle_id or f"id-{name}",
        name=name,
        face_names=(name,),
        layout="normal",
        type_line=type_line,
        oracle_text="",
        color_identity=frozenset(identity),
        legalities=legal or CMD,
        price_usd=price,
    )


GENERAL = card("The General", "WU", "Legendary Creature - Human")
PLAINS = card("Plains", "W", "Basic Land - Plains")
ISLAND = card("Island", "U", "Basic Land - Island")
COUNTERSPELL = card("Counterspell", "U")
SWORDS = card("Swords to Plowshares", "W")
BRAINSTORM = card("Brainstorm", "U", price=0.5)
BOLT = card("Lightning Bolt", "R")
BANNED = card("Banned Thing", "U", legal={"commander": "banned"})
PRICEY = card("Pricey Thing", "U", price=40.0)
UNPRICED = card("Unpriced Thing", "U")
TWIN_A = card("Twin", "U", oracle_id="twin-a")
TWIN_B = card("Twin", "U", oracle_id="twin-b")
ALL = [BRAINSTORM, BOLT, BANNED, PRICEY, UNPRICED, TWIN_A, TWIN_B, SWORDS]


def e(c, qty=1, section="main"):
    return ResolvedEntry(qty, section, c.name, c)


DECK = [
    e(GENERAL, section="commander"),
    e(PLAINS, 48),
    e(ISLAND, 48),
    e(COUNTERSPELL),
    e(SWORDS),
    e(card("Filler", "U")),
]  # 100 cards, valid commander deck


def candidates():
    out: dict[str, list[CardInfo]] = {}
    for c in ALL:
        for key in card_keys(c):
            out.setdefault(key, []).append(c)
    return out


def answer(add=(), cut=()):
    return SuggestAnswer(
        add=[Change(name=n, quantity=q, reason=" r ") for n, q in add],
        cut=[Change(name=n, quantity=q, reason="r") for n, q in cut],
        reason="why",
    )


def run(add=(), cut=(), deck=DECK, fmt="commander", budget=None):
    return check_suggestions(deck, fmt, answer(add, cut), candidates(), budget)


def dropped(result):
    return {(d.kind, d.name): d.reason for d in result.dropped}


def test_a_balanced_swap_is_accepted():
    r = run(add=[("brainstorm", 1)], cut=[("Counterspell", 1)])
    assert [a.card.name for a in r.adds] == ["Brainstorm"]  # canonical spelling
    assert [c.card.name for c in r.cuts] == ["Counterspell"]
    assert r.adds[0].reason == "r"
    assert r.dropped == [] and r.valid
    names = {x.card.name for x in r.entries}
    assert "Brainstorm" in names and "Counterspell" not in names


def test_unknown_and_ambiguous_adds_are_dropped():
    r = run(add=[("Black Lotus 2", 1), ("Twin", 1)])
    d = dropped(r)
    assert "No card named" in d[("add", "Black Lotus 2")]
    assert "several" in d[("add", "Twin")]
    assert r.adds == []


def test_validator_drops_off_color_and_banned_adds_and_never_patches_size():
    r = run(add=[("Lightning Bolt", 1), ("Banned Thing", 1)], cut=[("Counterspell", 1)])
    d = dropped(r)
    assert "color identity" in d[("add", "Lightning Bolt")].lower()
    assert "banned" in d[("add", "Banned Thing")]
    assert r.adds == []
    # the cut stands, so the deck is now 99 cards: reported, not silently fixed
    assert not r.valid and {i.code for i in r.issues} == {"deck_size"}


def test_add_rules_before_validation():
    r = run(
        add=[
            ("Swords to Plowshares", 1),  # already in this singleton deck
            ("Brainstorm", 0),
            ("Brainstorm", 5),
            ("Brainstorm", 1),
            ("Brainstorm", 1),  # twice
        ]
    )
    d = dropped(r)
    assert d[("add", "Swords to Plowshares")] == "Already in the deck."
    assert d[("add", "Brainstorm")] == "Suggested twice."
    assert sum(1 for x in r.dropped if "Quantity" in x.reason) == 2
    assert [a.card.name for a in r.adds] == ["Brainstorm"]


def test_budget_drops_expensive_adds_and_keeps_unpriced_ones():
    r = run(add=[("Pricey Thing", 1), ("Unpriced Thing", 1)], budget=5)
    assert "over your $5.00 budget" in dropped(r)[("add", "Pricey Thing")]
    assert [a.card.name for a in r.adds] == ["Unpriced Thing"]


def test_cut_rules():
    r = run(
        cut=[
            ("The General", 1),
            ("Not In Deck", 1),
            ("Counterspell", 2),
            ("Island", 0),
            ("Island", 3),
            ("Island", 46),  # 3 + 46 > 48
        ]
    )
    d = dropped(r)
    assert d[("cut", "The General")] == "The commander is not cut here."
    assert d[("cut", "Not In Deck")] == "Not in this deck."
    assert "only 1" in d[("cut", "Counterspell")]
    assert "only 48" in d[("cut", "Island")]
    assert [(c.card.name, c.quantity) for c in r.cuts] == [("Island", 3)]


def test_sideboard_cards_are_not_cut():
    deck = [*DECK, e(BOLT, section="sideboard")]
    r = run(cut=[("Lightning Bolt", 1)], deck=deck)
    assert dropped(r)[("cut", "Lightning Bolt")] == "Only main-deck cards are cut."


def test_constructed_copy_limits_come_from_the_validator():
    sol = card("Sol Ring", type_line="Artifact", legal={"vintage": "restricted"})
    vintage = [e(card("Island", "U", "Basic Land - Island", {"vintage": "legal"}), 59), e(sol)]
    cands = {"sol ring": [sol]}
    r = check_suggestions(vintage, "vintage", answer(add=[("Sol Ring", 1)]), cands)
    assert "restricted" in dropped(r)[("add", "Sol Ring")]
    assert r.valid  # with the bad add gone, the deck is unchanged and legal
