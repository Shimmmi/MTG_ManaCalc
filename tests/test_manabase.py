from app.analysis import AnalysisReport, analyze_deck
from app.catalog.manabase import apply_ai_swaps, build_manabase, format_decklist_text
from app.db.models import LandCatalogEntry
from app.domain import Archetype, Card, Deck, DeckEntry, FormatName, ManaCost


def _card(name: str, mana: str, cmc: float, colors: list[str], land: bool = False) -> Card:
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse(mana, cmc),
        type_line="Basic Land" if land else "Instant",
        oracle_text="",
        colors=[] if land else colors,
        color_identity=colors,
        produced_mana=colors if land else None,
        legalities={"standard": "legal"},
        layout="normal",
    )


def _entry(
    name: str,
    *,
    produces: list[str],
    tags: list[str] | None = None,
    utility: bool = False,
    basic: bool = False,
    tapped: bool = False,
) -> LandCatalogEntry:
    return LandCatalogEntry(
        scryfall_id=name,
        oracle_id=name,
        name=name,
        type_line="Basic Land" if basic else "Land",
        oracle_text="",
        produces=produces,
        tags=tags or [],
        enters_tapped=tapped,
        is_utility=utility,
        is_basic=basic,
        legal_standard=True,
    )


def _ur_spell_deck(n_spells: int = 36) -> Deck:
    """UR burn-ish spells only (no lands)."""
    # Mix U and R pips
    bolts = DeckEntry(_card("Shock", "{R}", 1, ["R"]), 8)
    counters = DeckEntry(_card("Negate", "{1}{U}", 2, ["U"]), 8)
    burn = DeckEntry(_card("Expressive Iteration", "{U}{R}", 2, ["U", "R"]), 4)
    rest_qty = n_spells - 20
    filler = DeckEntry(_card("Consider", "{U}", 1, ["U"]), rest_qty)
    return Deck(
        mainboard=[bolts, counters, burn, filler],
        format_name=FormatName.STANDARD,
    )


def test_manabase_spell_only_ur_fills_to_60():
    deck = _ur_spell_deck(36)
    report = analyze_deck(deck)
    assert report.land_count == 0
    assert report.nonland_count == 36

    catalog = [
        _entry("Steam Vents", produces=["U", "R"], tags=["dual", "pain_or_shock"]),
        _entry("Spirebluff Canal", produces=["U", "R"], tags=["dual"]),
        _entry("White Lotus Hideout", produces=["B", "C", "G", "R", "U", "W"], tags=["utility"], utility=True),
        _entry("Island", produces=["U"], tags=["basic"], basic=True),
        _entry("Mountain", produces=["R"], tags=["basic"], basic=True),
        _entry("Secluded Courtyard", produces=["B", "C", "G", "R", "U", "W"], tags=["utility"], utility=True),
    ]
    plan = build_manabase(deck, report, catalog)
    assert plan.target_lands == 24  # 60 - 36
    assert sum(q for _, q in plan.picks) == 24
    names = {n for n, _ in plan.picks}
    assert "White Lotus Hideout" not in names
    assert "Secluded Courtyard" not in names
    assert any("Steam" in n or "Spirebluff" in n for n in names)
    assert "Island" in names and "Mountain" in names

    text = format_decklist_text(deck, plan)
    # Count cards in main (before Sideboard)
    main_lines = []
    for line in text.splitlines():
        if line.strip().lower() == "sideboard":
            break
        if line.strip():
            main_lines.append(line)
    total = sum(int(line.split()[0]) for line in main_lines)
    assert total == 60


def test_manabase_picks_duals_even_if_mis_tagged_utility():
    """Prod bug: shocks tagged is_utility=True must still be dual candidates."""
    deck = _ur_spell_deck(39)
    report = analyze_deck(deck)
    catalog = [
        _entry(
            "Steam Vents",
            produces=["U", "R"],
            tags=["dual", "pain_or_shock", "utility"],
            utility=True,
        ),
        _entry(
            "Spirebluff Canal",
            produces=["U", "R"],
            tags=["dual", "check", "utility"],
            utility=True,
        ),
        _entry(
            "Restless Spire",
            produces=["U", "R"],
            tags=["dual", "manland", "utility"],
            utility=True,
        ),
        _entry(
            "White Lotus Hideout",
            produces=["B", "C", "G", "R", "U", "W"],
            tags=["utility"],
            utility=True,
        ),
        _entry("Island", produces=["U"], tags=["basic"], basic=True),
        _entry("Mountain", produces=["R"], tags=["basic"], basic=True),
    ]
    plan = build_manabase(deck, report, catalog)
    assert plan.target_lands == 21
    assert sum(q for _, q in plan.picks) == 21
    names = {n for n, _ in plan.picks}
    assert "Steam Vents" in names or "Spirebluff Canal" in names
    dual_qty = sum(q for n, q in plan.picks if n in ("Steam Vents", "Spirebluff Canal"))
    assert dual_qty >= 8
    assert "Restless Spire" not in names
    assert "White Lotus Hideout" not in names
    assert "Island" in names and "Mountain" in names


def test_manabase_keeps_existing_lands():
    deck = Deck(
        mainboard=[
            DeckEntry(_card("Shock", "{R}", 1, ["R"]), 20),
            DeckEntry(_card("Mountain", "", 0, ["R"], land=True), 20),
        ],
        format_name=FormatName.STANDARD,
        archetype=Archetype.AGGRO,
    )
    report = analyze_deck(deck)
    catalog = [
        _entry("Mountain", produces=["R"], tags=["basic"], basic=True),
        _entry("Island", produces=["U"], tags=["basic"], basic=True),
    ]
    plan = build_manabase(deck, report, catalog)
    assert plan.existing_lands == 20
    # Need more lands toward 60: nonlands 20 → L=40, need 20 more
    assert plan.target_lands == 40
    assert sum(q for _, q in plan.picks) == 20


def test_apply_ai_swaps_cut_tapland_add_verge():
    verge = _card("Floodfarm Verge", "", 0, ["W", "U"], land=True)
    deck = Deck(
        mainboard=[
            DeckEntry(_card("Island", "", 0, ["U"], land=True), 4),
            DeckEntry(_card("Meticulous Archive", "", 0, ["W", "U"], land=True), 2),
            DeckEntry(_card("Consider", "{U}", 1, ["U"]), 4),
        ],
        format_name=FormatName.STANDARD,
    )
    out = apply_ai_swaps(
        deck,
        [{"cut": "Meticulous Archive", "add": "Floodfarm Verge", "qty": 2}],
        card_by_name={"Floodfarm Verge": verge},
    )
    qtys = {e.card.name: e.quantity for e in out.mainboard}
    assert qtys.get("Island") == 4
    assert "Meticulous Archive" not in qtys
    assert qtys.get("Floodfarm Verge") == 2
    assert qtys.get("Consider") == 4


def test_apply_ai_swaps_missing_cut_still_adds():
    deck = Deck(
        mainboard=[
            DeckEntry(_card("Island", "", 0, ["U"], land=True), 4),
        ],
        format_name=FormatName.STANDARD,
    )
    out = apply_ai_swaps(
        deck,
        [{"cut": "Not In Deck", "add": "Floodfarm Verge", "qty": 1}],
        card_by_name={"Floodfarm Verge": _card("Floodfarm Verge", "", 0, ["W", "U"], land=True)},
    )
    qtys = {e.card.name: e.quantity for e in out.mainboard}
    assert qtys.get("Island") == 4
    assert qtys.get("Floodfarm Verge") == 1
