from app.analysis.composition import analyze_composition, critical_buckets
from app.db.models import CardIntelligence
from app.domain import Archetype, Card, Deck, DeckEntry, FormatName, ManaCost


def _card(name: str, oid: str, cmc: float, *, creature: bool = True) -> Card:
    return Card(
        oracle_id=oid,
        scryfall_id=oid,
        name=name,
        mana_cost=ManaCost.parse("{R}" * max(1, int(cmc)), cmc),
        type_line="Creature" if creature else "Instant",
        oracle_text="Destroy target creature." if not creature else "",
        colors=["R"],
        color_identity=["R"],
        produced_mana=None,
        legalities={"standard": "legal"},
        layout="normal",
    )


def _intel(oid: str, name: str, **kwargs) -> CardIntelligence:
    row = CardIntelligence(oracle_id=oid, name=name)
    row.roles = kwargs.get("roles", [])
    row.archetypes = kwargs.get("archetypes", [{"tag": "aggro", "w": 1.0}])
    row.provides_tags = kwargs.get("provides_tags", [])
    row.needs_tags = kwargs.get("needs_tags", [])
    row.printed_mv = kwargs.get("printed_mv", 1.0)
    row.effective_mv_typical = kwargs.get("effective_mv_typical", 1.0)
    row.schema_version = 2
    return row


def test_aggro_flags_low_threats_and_high_sweepers():
    threat = _card("Beater", "t1", 1)
    wipe = _card("Wrath", "w1", 4, creature=False)
    deck = Deck(
        mainboard=[
            DeckEntry(threat, 4),
            DeckEntry(wipe, 4),
            DeckEntry(_card("Mountain", "m1", 0, creature=False), 20),
        ],
        format_name=FormatName.STANDARD,
        archetype=Archetype.AGGRO,
    )
    # Fix mountain type
    deck.mainboard[-1].card.type_line = "Basic Land — Mountain"
    intel = {
        "t1": _intel(
            "t1",
            "Beater",
            roles=[{"tag": "threat", "w": 1.0}],
            provides_tags=[{"tag": "cheap_creature", "w": 1.0}],
        ),
        "w1": _intel(
            "w1",
            "Wrath",
            roles=[{"tag": "removal", "w": 0.8}],
            provides_tags=[{"tag": "sweeper", "w": 1.0}],
            archetypes=[{"tag": "control", "w": 0.8}],
        ),
    }
    report = analyze_composition(deck, intel, archetype=Archetype.AGGRO)
    assert any("sweeper" in n.lower() or "Sweeper" in n for n in report.notes) or any(
        g.bucket == "sweepers" for g in report.gaps
    )
    # Only 4 weighted threats — below aggro 14
    assert any(g.bucket == "threats" for g in report.gaps)


def test_control_wants_counters():
    deck = Deck(
        mainboard=[
            DeckEntry(_card("Bolt", "b1", 1, creature=False), 4),
        ],
        format_name=FormatName.STANDARD,
        archetype=Archetype.CONTROL,
    )
    intel = {
        "b1": _intel(
            "b1",
            "Bolt",
            roles=[{"tag": "removal", "w": 0.7}],
            provides_tags=[{"tag": "spot_removal", "w": 1.0}],
            archetypes=[{"tag": "control", "w": 1.0}],
        ),
    }
    report = analyze_composition(deck, intel, archetype=Archetype.CONTROL)
    assert "counters" in critical_buckets(report) or any(
        g.bucket == "counters" for g in report.gaps
    )


def test_meta_staple_note():
    deck = Deck(
        mainboard=[DeckEntry(_card("Beater", "t1", 1), 4)],
        format_name=FormatName.STANDARD,
        archetype=Archetype.MIDRANGE,
    )
    intel = {
        "t1": _intel(
            "t1",
            "Beater",
            roles=[{"tag": "threat", "w": 1.0}],
            archetypes=[{"tag": "midrange", "w": 1.0}],
        ),
    }
    report = analyze_composition(
        deck,
        intel,
        archetype=Archetype.MIDRANGE,
        spell_rates={"Get Lost": 0.55, "Beater": 0.4},
        deck_names={"Beater"},
    )
    assert any("Get Lost" in n for n in report.meta_notes)
