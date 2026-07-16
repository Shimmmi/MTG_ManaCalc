from app.analysis.mana_sources import analyze_mana_sources
from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost


def _land(name: str, produces: list[str], *, tapped: bool = False, utility_text: str = "") -> Card:
    oracle = f"Add {{{produces[0]}}}." if produces else ""
    if tapped:
        oracle = "This land enters tapped.\n" + oracle
    if utility_text:
        oracle += "\n" + utility_text
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse("", 0),
        type_line="Basic Land — Mountain" if name == "Mountain" else "Land",
        oracle_text=oracle,
        colors=[],
        color_identity=produces,
        produced_mana=produces,
        legalities={"standard": "legal"},
        layout="normal",
    )


def _spell(name: str, mana: str, cmc: float, colors: list[str]) -> Card:
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse(mana, cmc),
        type_line="Creature",
        oracle_text="",
        colors=colors,
        color_identity=colors,
        produced_mana=None,
        legalities={"standard": "legal"},
        layout="normal",
    )


def test_mana_sources_counts_untapped_and_taplands():
    deck = Deck(
        mainboard=[
            DeckEntry(_spell("Goblin", "{R}", 1, ["R"]), 20),
            DeckEntry(_land("Mountain", ["R"]), 10),
            DeckEntry(_land("Tapland", ["R"], tapped=True), 10),
        ],
        format_name=FormatName.STANDARD,
    )
    report = analyze_mana_sources(deck)
    assert report.land_count == 20
    assert report.tapland_count == 10
    assert report.sources_per_color["R"] == 20
    assert report.untapped_per_color["R"] == 10


def test_curve_pressure_flags_thin_double_pip():
    deck = Deck(
        mainboard=[
            DeckEntry(_spell("Double Red", "{R}{R}", 2, ["R"]), 4),
            DeckEntry(_land("Mountain", ["R"]), 4),
            DeckEntry(_spell("Filler", "{1}", 1, []), 32),
        ],
        format_name=FormatName.STANDARD,
    )
    report = analyze_mana_sources(deck)
    assert any(p.color == "R" and p.note in ("thin", "critical") for p in report.curve_pressure)
