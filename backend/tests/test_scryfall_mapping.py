from decimal import Decimal

from app.ingest.scryfall_mapping import (
    content_hash,
    map_card,
    printing_price,
    row_to_db_params,
)
from app.services.embeddings import l2_normalize
from tests.scryfall_samples import DASH, DELVER, FIRE_ICE, REVERSIBLE, SOL_RING, TOKEN, sample


def test_normal_card_maps_core_fields():
    row = map_card(SOL_RING)
    assert row is not None
    assert row.oracle_id == SOL_RING["oracle_id"]
    assert row.face_names == ["Sol Ring"]
    assert row.mana_cost == "{1}"
    assert row.cmc == Decimal("1.0")
    assert row.color_identity == []
    assert row.legalities["vintage"] == "restricted"
    assert row.game_changer is True
    assert row.prices_usd == Decimal("1.49")
    assert row.card_faces is None


def test_unused_fields_are_dropped():
    params = row_to_db_params(map_card(SOL_RING))
    blob = repr(params)
    assert "Lost to time" not in blob
    assert "Mark Tedin" not in blob
    assert "png" not in params["image_uris"]
    assert "border_crop" not in params["image_uris"]


def test_image_uris_keep_only_url_subset():
    row = map_card(SOL_RING)
    assert set(row.image_uris) == {"small", "normal", "large", "art_crop"}


def test_transform_dfc_uses_faces():
    row = map_card(DELVER)
    assert row.face_names == ["Delver of Secrets", "Insectile Aberration"]
    assert row.mana_cost == "{U}"  # front face cost
    assert row.colors == ["U"]  # top-level colors absent on DFCs
    assert row.power == "1" and row.toughness == "1"
    assert "\n//\n" in row.oracle_text
    assert row.image_uris == {
        "faces": [
            {"small": "https://x/s1.jpg", "normal": "https://x/n1.jpg"},
            {"small": "https://x/s2.jpg", "normal": "https://x/n2.jpg"},
        ]
    }
    assert all("artist" not in f and "image_uris" not in f for f in row.card_faces)


def test_split_card_keeps_top_level_cost_and_single_image():
    row = map_card(FIRE_ICE)
    assert row.mana_cost == "{1}{R} // {1}{U}"
    assert row.image_uris == {"normal": "https://x/fire_ice.jpg"}
    assert row.oracle_text.startswith("Fire deals 2 damage")
    assert row.prices_usd is None


def test_price_falls_back_to_foil():
    assert map_card(DELVER).prices_usd == Decimal("2.10")


def test_tokens_and_reversible_cards_are_skipped():
    assert map_card(TOKEN) is None
    assert map_card(REVERSIBLE) is None


def test_missing_oracle_id_is_skipped():
    card = sample(SOL_RING)
    del card["oracle_id"]
    assert map_card(card) is None


def test_hash_ignores_prices_and_legalities():
    base = map_card(SOL_RING)
    repriced = map_card(
        sample(SOL_RING, prices={"usd": "99.99"}, legalities={"commander": "banned"}, edhrec_rank=7)
    )
    assert base.content_hash == repriced.content_hash


def test_hash_changes_on_errata():
    errata = map_card(sample(SOL_RING, oracle_text="{T}: Add {C}{C}{C}."))
    assert errata.content_hash != map_card(SOL_RING).content_hash


def test_hash_is_sha256_of_embedding_text():
    row = map_card(SOL_RING)
    assert row.embedding_text() == "Sol Ring | {1} | Artifact | {T}: Add {C}{C}."
    assert row.content_hash == content_hash(row.embedding_text())
    assert len(row.content_hash) == 64


def test_l2_normalize():
    v = l2_normalize([3.0, 4.0])
    assert v == [0.6, 0.8]
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]


def test_token_roles_and_helper_objects_are_skipped():
    role = sample(SOL_RING, type_line=f"Token Enchantment {DASH} Aura Role", layout="normal")
    helper = sample(SOL_RING, type_line="Card", name="Red Mana")
    assert map_card(role) is None
    assert map_card(helper) is None


def test_printing_price_takes_cheapest_finish_and_skips_fakes():
    assert printing_price(sample(SOL_RING, prices={"usd": "2.00", "usd_foil": "1.50"})) == (
        SOL_RING["oracle_id"],
        Decimal("1.50"),
    )
    assert printing_price(sample(SOL_RING, digital=True)) is None
    assert printing_price(sample(SOL_RING, border_color="gold")) is None
    assert printing_price(sample(SOL_RING, prices={})) is None
    assert printing_price(TOKEN) is None


def test_reversible_printing_counts_for_price():
    rev = sample(REVERSIBLE, prices={"usd": "0.50"})
    assert printing_price(rev) == (SOL_RING["oracle_id"], Decimal("0.50"))
