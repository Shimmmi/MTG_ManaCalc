from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost
from app.simulation.lands import (
    BoardState,
    BattlefieldLand,
    build_deck_context,
    play_land,
    plugin_for,
    sources_from_board,
)
from app.simulation.payment import can_pay, parse_payment


def _land(
    name: str,
    produces: list[str],
    oracle: str,
    type_line: str = "Land",
) -> Card:
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse("", 0),
        type_line=type_line,
        oracle_text=oracle,
        colors=[],
        color_identity=[c for c in produces if c in "WUBRG"],
        produced_mana=produces,
        legalities={"standard": "legal"},
        layout="normal",
    )


def test_starting_town_tapped_as_fourth_land():
    town = _land(
        "Starting Town",
        ["W", "U", "B", "R", "G", "C"],
        "This land enters tapped if you have 3 or more other lands.\n"
        "{T}: Add {C}.\n"
        "{T}: Add one mana of any color. This land deals 1 damage to you.",
    )
    assert plugin_for(town).id == "starting_town"
    island = _land("Island", ["U"], "{T}: Add {U}.", "Basic Land — Island")
    ctx = build_deck_context(
        Deck(mainboard=[DeckEntry(town, 4), DeckEntry(island, 20)], format_name=FormatName.STANDARD)
    )
    state = BoardState(lands=[], turn=1, want_untapped=True, ctx=ctx)
    first = play_land(town, state)
    assert first.tapped is False
    state.lands.append(first)
    state.lands.append(play_land(island, state))
    state.lands.append(play_land(island, state))
    fourth = play_land(town, state)
    assert fourth.tapped is True
    assert plugin_for(town).produces(first, state) == frozenset("WUBRGC")


def test_passage_enables_verge_second_color():
    passage = _land(
        "Multiversal Passage",
        ["W", "U", "B", "R", "G"],
        "As Multiversal Passage enters, choose a basic land type. "
        "You may pay 2 life. If you don't, it enters tapped.\n"
        "{T}: Add one mana of the chosen type.",
    )
    verge = _land(
        "Floodfarm Verge",
        ["W", "U"],
        "{T}: Add {W}.\n"
        "{T}: Add {U}. Activate only if you control a Plains or an Island.",
    )
    opt = Card(
        oracle_id="opt",
        scryfall_id="opt",
        name="Opt",
        mana_cost=ManaCost.parse("{U}", 1),
        type_line="Instant",
        oracle_text="Draw a card.",
        colors=["U"],
        color_identity=["U"],
        produced_mana=None,
        legalities={"standard": "legal"},
        layout="normal",
    )
    ctx = build_deck_context(
        Deck(
            mainboard=[
                DeckEntry(passage, 4),
                DeckEntry(verge, 4),
                DeckEntry(opt, 4),
            ],
            format_name=FormatName.STANDARD,
        )
    )
    assert plugin_for(passage).id == "multiversal_passage"
    assert plugin_for(verge).id == "verge"
    state = BoardState(lands=[], turn=1, hand=[opt], want_untapped=True, ctx=ctx)
    p = play_land(passage, state)
    assert p.tapped is False
    assert p.chosen_basic == "Island"
    state.lands.append(p)
    v = play_land(verge, state)
    state.lands.append(v)
    colors = plugin_for(verge).produces(v, state)
    assert "U" in colors
    assert "W" in colors
    assert can_pay(sources_from_board(state, ignore_tapped=False), parse_payment(opt.mana_cost))


def test_fast_land_tapped_after_three_lands():
    canal = _land(
        "Spirebluff Canal",
        ["U", "R"],
        "This land enters tapped unless you control two or fewer other lands.\n"
        "{T}: Add {U} or {R}.",
    )
    assert plugin_for(canal).id == "fast_land"
    mountain = _land("Mountain", ["R"], "{T}: Add {R}.", "Basic Land — Mountain")
    state = BoardState(lands=[], turn=1, want_untapped=True)
    assert play_land(canal, state).tapped is False
    state.lands = [
        BattlefieldLand(mountain, False),
        BattlefieldLand(mountain, False),
        BattlefieldLand(mountain, False),
    ]
    assert play_land(canal, state).tapped is True
