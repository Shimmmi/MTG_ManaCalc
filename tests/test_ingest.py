from app.ingest import parse_decklist_text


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
