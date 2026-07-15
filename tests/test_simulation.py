from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost
from app.simulation import SimConfig, run_simulation


def _card(name: str, mana: str, cmc: float, type_line: str, produced=None) -> Card:
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse(mana, cmc),
        type_line=type_line,
        oracle_text="Add {R}." if "Land" in type_line else "Deal 3 damage.",
        colors=["R"] if "Land" not in type_line else [],
        color_identity=["R"],
        produced_mana=produced,
        legalities={"standard": "legal"},
        layout="normal",
    )


def _aggro_deck() -> Deck:
    bolt = _card("Shock", "{R}", 1, "Instant")
    mountain = _card("Mountain", "", 0, "Basic Land — Mountain", ["R"])
    creature = _card("Swiftspear", "{R}", 1, "Creature — Human Monk")
    main = [
        DeckEntry(bolt, 4),
        DeckEntry(creature, 4),
        DeckEntry(mountain, 20),
        DeckEntry(_card("Strike", "{1}{R}", 2, "Instant"), 12),
        DeckEntry(_card("Burn", "{2}{R}", 3, "Sorcery"), 20),
    ]
    # 60 cards
    return Deck(mainboard=main, format_name=FormatName.STANDARD)


def test_simulation_deterministic():
    deck = _aggro_deck()
    cfg = SimConfig(runs=200, on_the_play=True, seed=42)
    a = run_simulation(deck, cfg, karsten_lands=22.0)
    b = run_simulation(deck, cfg, karsten_lands=22.0)
    assert a.land_drop_rate == b.land_drop_rate
    assert a.avg_lands_in_hand_opener == b.avg_lands_in_hand_opener
    assert a.runs == 200
    # With 20 mountains in 60, T1 land drop should be reasonably high
    assert a.land_drop_rate[1] > 0.5


def test_simulation_too_small():
    deck = Deck(
        mainboard=[DeckEntry(_card("Mountain", "", 0, "Basic Land — Mountain", ["R"]), 3)]
    )
    result = run_simulation(deck, SimConfig(runs=10, seed=1))
    assert result.runs == 0
