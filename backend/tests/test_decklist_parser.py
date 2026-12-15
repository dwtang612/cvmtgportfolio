import pytest

from app.core.decklist_parser import DeckEntry, ParseError, parse_decklist


def test_plain_line():
    deck = parse_decklist("1 Sol Ring")
    assert deck.entries == [DeckEntry(1, "Sol Ring", "main")]
    assert deck.errors == []


@pytest.mark.parametrize(
    ("line", "quantity", "name"),
    [
        ("Sol Ring", 1, "Sol Ring"),
        ("1x Sol Ring", 1, "Sol Ring"),
        ("1 x Sol Ring", 1, "Sol Ring"),
        ("1X Sol Ring", 1, "Sol Ring"),
        ("4 Lightning Bolt", 4, "Lightning Bolt"),
        ("1 Sol Ring (C21) 263", 1, "Sol Ring"),
        ("1 Sol Ring (C21)", 1, "Sol Ring"),
        ("1 Sol Ring (C21) 263 *F*", 1, "Sol Ring"),
        ("1 Sol Ring (PLST) C21-263 *E*", 1, "Sol Ring"),
        ("1x Sol Ring (c21) 263 [Ramp]", 1, "Sol Ring"),
        ("1 Fire // Ice", 1, "Fire // Ice"),
        ("1 Fire // Ice (MH2) 290", 1, "Fire // Ice"),
        ("1 Xenagos, God of Revels", 1, "Xenagos, God of Revels"),
        ("1 Borrowing 100,000 Arrows", 1, "Borrowing 100,000 Arrows"),
        ("+2 Mace", 1, "+2 Mace"),
        ("1 1996 World Champion", 1, "1996 World Champion"),
        ("  1   Sol    Ring  ", 1, "Sol Ring"),
        ("1\tSol Ring", 1, "Sol Ring"),
    ],
)
def test_line_formats(line, quantity, name):
    deck = parse_decklist(line)
    assert deck.entries == [DeckEntry(quantity, name, "main")]
    assert deck.errors == []


def test_crlf_and_byte_order_mark():
    deck = parse_decklist("﻿1 Sol Ring\r\n1 Arcane Signet\r\n")
    assert [e.name for e in deck.entries] == ["Sol Ring", "Arcane Signet"]
    assert deck.errors == []


def test_comments_are_skipped_but_split_names_survive():
    deck = parse_decklist("# ramp\n// more ramp\n1 Fire // Ice\n1 Sol Ring")
    assert deck.entries == [
        DeckEntry(1, "Fire // Ice", "main"),
        DeckEntry(1, "Sol Ring", "main"),
    ]


@pytest.mark.parametrize(
    "header",
    ["Sideboard", "sideboard", "SIDEBOARD:", "Sideboard (2)", "// Sideboard", "# Sideboard"],
)
def test_header_variants(header):
    deck = parse_decklist(f"4 Lightning Bolt\n{header}\n2 Pyroblast")
    assert deck.entries == [
        DeckEntry(4, "Lightning Bolt", "main"),
        DeckEntry(2, "Pyroblast", "sideboard"),
    ]


def test_every_section_header():
    text = """Commanders
1 Atraxa, Praetors' Voice
Companion:
1 Lurrus of the Dream-Den
Deck
1 Sol Ring
Mainboard
1 Arcane Signet
Sideboard
1 Pyroblast
Maybeboard
1 Mana Crypt
"""
    deck = parse_decklist(text)
    assert [(e.name, e.section) for e in deck.entries] == [
        ("Atraxa, Praetors' Voice", "commander"),
        ("Lurrus of the Dream-Den", "companion"),
        ("Sol Ring", "main"),
        ("Arcane Signet", "main"),
        ("Pyroblast", "sideboard"),
        ("Mana Crypt", "maybeboard"),
    ]


def test_headers_make_blank_lines_meaningless():
    deck = parse_decklist("Commander\n1 Atraxa, Praetors' Voice\n\nDeck\n1 Sol Ring\n\n1 Island")
    assert [e.section for e in deck.entries] == ["commander", "main", "main"]


def test_merges_duplicates_within_a_section():
    deck = parse_decklist("2 Lightning Bolt\n1 lightning  bolt\nSideboard\n1 Lightning Bolt")
    assert deck.entries == [
        DeckEntry(3, "Lightning Bolt", "main"),
        DeckEntry(1, "Lightning Bolt", "sideboard"),
    ]


@pytest.mark.parametrize(
    ("line", "reason_start"),
    [
        ("0 Sol Ring", "quantity must be at least 1"),
        ("-1 Sol Ring", "quantity must be at least 1"),
        ("251 Relentless Rats", "quantity 251 is over the limit"),
        ("1996 World Champion", "quantity 1996 is over the limit"),
        ("4", "quantity with no card name"),
        ("4x", "quantity with no card name"),
        ("1 [Ramp]", "no card name"),
    ],
)
def test_bad_lines_are_errors(line, reason_start):
    deck = parse_decklist(line)
    assert deck.entries == []
    assert len(deck.errors) == 1
    assert deck.errors[0].reason.startswith(reason_start)


def test_errors_keep_original_line_and_count_every_line():
    text = "# comment\n\n1 Sol Ring\n0  Bad\tLine\n1 Arcane Signet"
    deck = parse_decklist(text)
    assert deck.errors == [
        ParseError(4, "0  Bad\tLine", "quantity must be at least 1, got 0"),
    ]
    assert [e.name for e in deck.entries] == ["Sol Ring", "Arcane Signet"]


def test_empty_input():
    assert parse_decklist("") == parse_decklist("\n\n  \n# just a comment")
    assert parse_decklist("").entries == []


def test_mtga_blank_line_means_sideboard():
    deck = parse_decklist("4 Lightning Bolt\n56 Mountain\n\n2 Pyroblast\n\n1 Smash to Smithereens")
    assert [(e.name, e.section) for e in deck.entries] == [
        ("Lightning Bolt", "main"),
        ("Mountain", "main"),
        ("Pyroblast", "sideboard"),
        ("Smash to Smithereens", "sideboard"),
    ]


def test_moxfield_commander_last_after_blank_line():
    deck = parse_decklist("1 Sol Ring\n98 Island\n\n1 Talrand, Sky Summoner")
    assert deck.entries[-1] == DeckEntry(1, "Talrand, Sky Summoner", "commander")
    assert {e.section for e in deck.entries[:-1]} == {"main"}


def test_moxfield_partner_commanders_last():
    deck = parse_decklist("98 Island\n\n1 Thrasios, Triton Hero\n1 Tymna the Weaver")
    assert [e.section for e in deck.entries] == ["main", "commander", "commander"]


def test_single_sideboard_card_is_not_mistaken_for_a_commander():
    deck = parse_decklist("60 Island\n\n1 Pyroblast")
    assert deck.entries[-1].section == "sideboard"
