from app.analysis import analyze_deck
from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost
from app.ingest import parse_decklist_text


def test_parse_bare_names_qty_one():
    parsed = parse_decklist_text("Lightning Bolt\nCounterspell\nIsland\n")
    assert [(l.quantity, l.name) for l in parsed.lines] == [
        (1, "Lightning Bolt"),
        (1, "Counterspell"),
        (1, "Island"),
    ]


def test_parse_suffix_qty():
    parsed = parse_decklist_text("Shock x4\nMountain x20\n")
    assert parsed.lines[0].quantity == 4
    assert parsed.lines[0].name == "Shock"
    assert parsed.lines[1].quantity == 20


def test_parse_comma_qty_list_keeps_legendary():
    parsed = parse_decklist_text("Ragavan, Nimble Pilferer\n4 Shock, 4 Bolt\n")
    names = [l.name for l in parsed.lines]
    assert "Ragavan, Nimble Pilferer" in names
    assert "Shock" in names
    assert "Bolt" in names
    shock = next(l for l in parsed.lines if l.name == "Shock")
    assert shock.quantity == 4


def test_parse_simple_list():
    text = """
4 Lightning Bolt
2 Counterspell
20 Island
Sideboard
2 Negate
"""
    parsed = parse_decklist_text(text)
    assert len(parsed.lines) == 4
    main = [l for l in parsed.lines if l.board == "main"]
    side = [l for l in parsed.lines if l.board == "side"]
    assert sum(l.quantity for l in main) == 26
    assert sum(l.quantity for l in side) == 2
    assert main[0].name == "Lightning Bolt"


def test_parse_arena_format():
    text = """
Deck
4 Shock
4 Monastery Swiftspear
16 Mountain
Sideboard
2 Abrade
"""
    parsed = parse_decklist_text(text)
    assert any(l.name == "Shock" for l in parsed.lines)
    assert any(l.board == "side" and l.name == "Abrade" for l in parsed.lines)


def test_parse_with_set_code():
    text = "1 Ragavan, Nimble Pilferer (MH2) 138\n"
    parsed = parse_decklist_text(text)
    assert len(parsed.lines) == 1
    assert parsed.lines[0].name == "Ragavan, Nimble Pilferer"
    assert parsed.lines[0].set_code == "MH2"


def _sixty_fifteen(*, blank_separator: bool) -> str:
    """Build a minimal 60+15 list (names don't need to be real for parse counts)."""
    main = "\n".join([f"4 Card{i}" for i in range(15)])  # 15*4 = 60
    side = "\n".join([f"3 Side{i}" for i in range(5)])  # 5*3 = 15
    if blank_separator:
        return f"{main}\n\n{side}\n"
    return f"{main}\nSIDEBOARD\n{side}\n"


def test_parse_60_15_with_sideboard_header():
    parsed = parse_decklist_text(_sixty_fifteen(blank_separator=False))
    main = sum(l.quantity for l in parsed.lines if l.board == "main")
    side = sum(l.quantity for l in parsed.lines if l.board == "side")
    assert main == 60
    assert side == 15
    assert any("60 + Sideboard 15" in n for n in parsed.notes)


def test_parse_60_15_with_blank_line():
    parsed = parse_decklist_text(_sixty_fifteen(blank_separator=True))
    main = sum(l.quantity for l in parsed.lines if l.board == "main")
    side = sum(l.quantity for l in parsed.lines if l.board == "side")
    assert main == 60
    assert side == 15
    assert any("60 + Sideboard 15" in n for n in parsed.notes)


def test_parse_75_without_separator_stays_main():
    # 60 + 15 all in one block, no blank / no header
    main = "\n".join([f"4 Card{i}" for i in range(15)])
    side = "\n".join([f"3 Side{i}" for i in range(5)])
    parsed = parse_decklist_text(f"{main}\n{side}\n")
    assert sum(l.quantity for l in parsed.lines if l.board == "main") == 75
    assert sum(l.quantity for l in parsed.lines if l.board == "side") == 0
    assert any("75 карт" in n for n in parsed.notes)


def test_parse_side_board_spaced_header():
    text = "4 Shock\n20 Mountain\nside board\n2 Abrade\n"
    parsed = parse_decklist_text(text)
    assert sum(l.quantity for l in parsed.lines if l.board == "side") == 2


def _card(name: str, land: bool = False) -> Card:
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse("" if land else "{R}", 0 if land else 1),
        type_line="Basic Land — Mountain" if land else "Instant",
        oracle_text="",
        colors=[] if land else ["R"],
        color_identity=["R"],
        produced_mana=["R"] if land else None,
        legalities={"standard": "legal"},
        layout="normal",
    )


def test_analyze_uses_mainboard_only():
    main = [DeckEntry(_card(f"M{i}"), 4) for i in range(10)]  # 40
    main += [DeckEntry(_card("Mountain", land=True), 20)]  # 60
    side = [DeckEntry(_card(f"S{i}"), 3) for i in range(5)]  # 15
    deck = Deck(mainboard=main, sideboard=side, format_name=FormatName.STANDARD)
    report = analyze_deck(deck)
    assert report.deck_size == 60
    assert report.sideboard_size == 15
    assert report.land_count == 20
    assert any("60 + Sideboard 15" in n for n in report.board_notes)
