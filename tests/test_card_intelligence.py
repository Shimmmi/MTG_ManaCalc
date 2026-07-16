"""Tests for card intelligence validation, BYD legality, advice post-upload removal."""

from app.ai.routerai import validate_swaps
from app.intelligence import validate_intelligence
from app.intelligence.ontology import flatten_tags, tag_weights


def test_validate_intelligence_crab_effective_mv():
    raw = {
        "name": "Eddymurk Crab",
        "roles": ["threat", "finisher"],
        "archetypes": ["tempo", "control"],
        "printed_mv": 7,
        "effective_mv_typical": 2.5,
        "cost_modifiers": ["reduce_per_instant_sorcery_in_gy"],
        "needs_tags": ["instant", "sorcery", "self_mill"],
        "provides_tags": ["creature", "flash"],
        "synergy_keywords": ["graveyard", "spells"],
        "anti_synergy": ["few_instants_sorceries"],
        "mana_colors": ["U"],
        "curve_impact": "counts_as_cheap_if_gy_setup",
        "notes_ru": "Дешевеет за каждое instant/sorcery в GY",
    }
    v = validate_intelligence(
        raw,
        expected_name="Eddymurk Crab",
        expected_oracle_id="oracle-crab",
        printed_mv=7.0,
    )
    assert v["effective_mv_typical"] == 2.5
    assert v["printed_mv"] == 7.0
    assert "reduce_per_instant_sorcery_in_gy" in v["cost_modifiers"]
    needs = flatten_tags(v["needs_tags"])
    assert "instant" in needs
    assert "self_mill" in needs
    roles = tag_weights(v["roles"])
    assert roles["threat"] == 1.0
    assert "anti_few_instants_sorceries" in flatten_tags(v["anti_synergy"])


def test_validate_intelligence_weighted_v2():
    raw = {
        "roles": [{"tag": "threat", "w": 0.95}, {"tag": "pump", "w": 0.5}],
        "archetypes": [{"tag": "aggro", "w": 0.5}, {"tag": "midrange", "w": 0.4}],
        "provides": [{"tag": "combat_tricks", "w": 0.8}],
        "needs": [{"tag": "need_combat", "w": 0.3}],
        "printed_mv": 1,
        "effective_mv_typical": 1,
    }
    v = validate_intelligence(
        raw, expected_name="Pump", expected_oracle_id="p", printed_mv=1
    )
    assert tag_weights(v["roles"])["threat"] == 0.95
    assert tag_weights(v["archetypes"])["aggro"] == 0.5
    assert flatten_tags(v["provides_tags"]) == ["combat_tricks"]


def test_validate_drops_unknown_tags():
    raw = {
        "roles": ["threat", "made_up_role"],
        "provides_tags": ["spot_removal", "totally_fake_tag"],
        "printed_mv": 2,
        "effective_mv_typical": 2,
    }
    v = validate_intelligence(
        raw, expected_name="X", expected_oracle_id="x", printed_mv=2
    )
    assert flatten_tags(v["roles"]) == ["threat"]
    assert flatten_tags(v["provides_tags"]) == ["spot_removal"]


def test_validate_intelligence_name_mismatch_forced():
    raw = {"name": "Wrong Name", "roles": ["threat"], "printed_mv": 3, "effective_mv_typical": 3}
    v = validate_intelligence(
        raw,
        expected_name="Correct Card",
        expected_oracle_id="oid",
        printed_mv=3,
    )
    assert v["name"] == "Correct Card"


def test_validate_swaps_rejects_rotated():
    ok, rejected = validate_swaps(
        [{"cut": "Island", "add": "Shivan Reef", "qty": 1}],
        {"Island", "Mountain", "Starting Town"},
    )
    assert "Shivan Reef" in rejected
    assert not any(s.get("add") == "Shivan Reef" for s in ok)


def test_build_advice_local_only_default():
    import asyncio

    from app.advice import build_advice, build_local_advice
    from app.analysis import analyze_deck
    from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost

    deck = Deck(
        mainboard=[
            DeckEntry(
                Card(
                    oracle_id="1",
                    scryfall_id="1",
                    name="Shock",
                    mana_cost=ManaCost.parse("{R}", 1),
                    type_line="Instant",
                    oracle_text="",
                    colors=["R"],
                    color_identity=["R"],
                    produced_mana=None,
                    legalities={"standard": "legal"},
                    layout="normal",
                ),
                4,
            ),
            DeckEntry(
                Card(
                    oracle_id="2",
                    scryfall_id="2",
                    name="Mountain",
                    mana_cost=ManaCost.parse("", 0),
                    type_line="Basic Land — Mountain",
                    oracle_text="",
                    colors=[],
                    color_identity=["R"],
                    produced_mana=["R"],
                    legalities={"standard": "legal"},
                    layout="normal",
                ),
                20,
            ),
        ],
        format_name=FormatName.STANDARD,
    )
    report = analyze_deck(deck)
    local = build_local_advice(deck, report)
    assert "Practical tips" in local

    class S:
        enable_ai_advice = True
        effective_ai_api_key = "x"
        routerai_base_url = "http://localhost"
        effective_ai_model = "x"
        ai_max_tokens = 100

    text = asyncio.run(build_advice(S(), deck, report, allow_ai=False))  # type: ignore[arg-type]
    assert "AI tips" not in text
