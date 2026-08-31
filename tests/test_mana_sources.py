from app.analysis.etb import classify_etb
from app.analysis.mana_sources import analyze_mana_sources
from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost


def _land(
    name: str,
    produces: list[str],
    *,
    oracle: str | None = None,
    tapped: bool = False,
    utility_text: str = "",
) -> Card:
    if oracle is None:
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


def test_classify_etb_modes():
    assert classify_etb("This land enters tapped.\n{T}: Add {W} or {U}.") == "always"
    assert (
        classify_etb(
            "This land enters tapped unless you control a basic land.\n"
            "{T}: Add {W}."
        )
        == "conditional"
    )
    assert (
        classify_etb(
            "As Multiversal Passage enters, choose a basic land type. "
            "You may pay 2 life. If you don't, it enters tapped.\n"
            "{T}: Add one mana of the chosen type."
        )
        == "conditional"
    )
    assert classify_etb("{T}: Add {W}.\n{T}: Add {U}. Activate only if…") == "never"
    assert (
        classify_etb(
            "This land enters tapped if you have 3 or more other lands.\n"
            "{T}: Add {C}."
        )
        == "conditional"
    )


def test_conditional_lands_not_counted_as_taplands():
    temple = _land(
        "Abandoned Air Temple",
        ["W"],
        oracle=(
            "This land enters tapped unless you control a basic land.\n"
            "{T}: Add {W}."
        ),
    )
    passage = _land(
        "Multiversal Passage",
        ["W", "U", "B", "R", "G"],
        oracle=(
            "As Multiversal Passage enters, choose a basic land type. "
            "You may pay 2 life. If you don't, it enters tapped.\n"
            "{T}: Add one mana of the chosen type."
        ),
    )
    verge = _land(
        "Floodfarm Verge",
        ["W", "U"],
        oracle=(
            "{T}: Add {W}.\n"
            "{T}: Add {U}. Activate only if you control a Plains or an Island."
        ),
    )
    plain_tap = _land(
        "Restless Anchorage",
        ["W", "U"],
        oracle=(
            "Restless Anchorage enters tapped.\n"
            "{T}: Add {W} or {U}."
        ),
    )
    deck = Deck(
        mainboard=[
            DeckEntry(temple, 2),
            DeckEntry(passage, 2),
            DeckEntry(verge, 4),
            DeckEntry(plain_tap, 2),
            DeckEntry(_land("Island", ["U"]), 8),
        ],
        format_name=FormatName.STANDARD,
    )
    report = analyze_mana_sources(deck)
    by_name = {s.name: s for s in report.sources}

    assert by_name["Abandoned Air Temple"].etb_mode == "conditional"
    assert by_name["Abandoned Air Temple"].enters_tapped is False
    assert "conditional_etb" in by_name["Abandoned Air Temple"].tags

    assert by_name["Multiversal Passage"].etb_mode == "conditional"
    assert by_name["Multiversal Passage"].enters_tapped is False
    assert by_name["Multiversal Passage"].pain is True

    assert by_name["Floodfarm Verge"].etb_mode == "never"
    assert by_name["Floodfarm Verge"].enters_tapped is False

    assert by_name["Restless Anchorage"].etb_mode == "always"
    assert by_name["Restless Anchorage"].enters_tapped is True

    # Only the unconditional tapland copies count
    assert report.tapland_count == 2
    payload = by_name["Abandoned Air Temple"].to_dict()
    assert payload["etb_mode"] == "conditional"
    assert "unless" in payload["oracle_snippet"].lower()
