from app.domain import Card, Deck, DeckEntry, FormatName, ManaCost
from app.simulation import SimConfig, format_sim_message, run_simulation


def _card(
    name: str,
    mana: str,
    cmc: float,
    type_line: str,
    produced=None,
    oracle: str | None = None,
    colors: list[str] | None = None,
) -> Card:
    land = "Land" in type_line
    if oracle is None:
        oracle = "Add {R}." if land else "Deal 3 damage."
    ident = list(produced or colors or [])
    ident = [c for c in ident if c in "WUBRG"]
    return Card(
        oracle_id=name,
        scryfall_id=name,
        name=name,
        mana_cost=ManaCost.parse(mana, cmc),
        type_line=type_line,
        oracle_text=oracle,
        colors=[] if land else list(colors or ident or ["R"]),
        color_identity=ident or (["R"] if not land else []),
        produced_mana=produced,
        legalities={"standard": "legal"},
        layout="normal",
    )


def _aggro_deck() -> Deck:
    bolt = _card("Shock", "{R}", 1, "Instant", colors=["R"])
    mountain = _card(
        "Mountain",
        "",
        0,
        "Basic Land — Mountain",
        produced=["R"],
        oracle="{T}: Add {R}.",
    )
    creature = _card("Swiftspear", "{R}", 1, "Creature — Human Monk", colors=["R"])
    main = [
        DeckEntry(bolt, 4),
        DeckEntry(creature, 4),
        DeckEntry(mountain, 20),
        DeckEntry(_card("Strike", "{1}{R}", 2, "Instant", colors=["R"]), 12),
        DeckEntry(_card("Burn", "{2}{R}", 3, "Sorcery", colors=["R"]), 20),
    ]
    return Deck(mainboard=main, format_name=FormatName.STANDARD)


def _fill(deck_cards: list[DeckEntry], filler: Card) -> list[DeckEntry]:
    n = sum(e.quantity for e in deck_cards)
    if n < 60:
        deck_cards.append(DeckEntry(filler, 60 - n))
    return deck_cards


def test_simulation_deterministic():
    deck = _aggro_deck()
    cfg = SimConfig(runs=200, on_the_play=True, seed=42, color_aware_mulligan=False)
    a = run_simulation(deck, cfg, karsten_lands=22.0)
    b = run_simulation(deck, cfg, karsten_lands=22.0)
    assert a.land_drop_rate == b.land_drop_rate
    assert a.avg_lands_in_hand_opener == b.avg_lands_in_hand_opener
    assert a.runs == 200
    assert a.land_drop_rate[1] > 0.5
    assert a.attempts > 0


def test_format_sim_message_has_failure_buckets():
    deck = _aggro_deck()
    result = run_simulation(
        deck, SimConfig(runs=80, on_the_play=True, seed=1, color_aware_mulligan=False)
    )
    text = format_sim_message(result)
    assert "curve" in text
    assert "color" in text
    assert "tapped" in text
    assert result.attempts > 0
    roundtrip = result.from_dict(result.to_dict())
    assert roundtrip.attempts == result.attempts
    assert roundtrip.curve_miss == result.curve_miss
    deck = Deck(
        mainboard=[
            DeckEntry(
                _card("Mountain", "", 0, "Basic Land — Mountain", produced=["R"]),
                3,
            )
        ]
    )
    result = run_simulation(deck, SimConfig(runs=10, seed=1))
    assert result.runs == 0


def test_karsten_one_pip_t1_otp_with_14_sources():
    """14 red sources, 4× {R} 1-drop: P(cast T1 | in hand) is ~80–90% OTP (Karsten band)."""
    shock = _card("Shock", "{R}", 1, "Instant", colors=["R"])
    mountain = _card(
        "Mountain", "", 0, "Basic Land — Mountain", produced=["R"], oracle="{T}: Add {R}."
    )
    filler = _card("Cluestone", "{3}", 3, "Artifact", colors=[])
    deck = Deck(
        mainboard=_fill(
            [DeckEntry(shock, 4), DeckEntry(mountain, 14)],
            filler,
        ),
        format_name=FormatName.STANDARD,
    )
    result = run_simulation(
        deck,
        SimConfig(
            runs=800,
            on_the_play=True,
            seed=7,
            color_aware_mulligan=False,
            max_mulligans=0,
            turns=1,
        ),
    )
    rate = result.per_spell["Shock"].cast_rate
    assert result.per_spell["Shock"].attempts > 50
    assert 0.75 <= rate <= 0.90


def test_ww_t2_more_sources_casts_more():
    spell = _card("Bear", "{W}{W}", 2, "Creature — Bear", colors=["W"])
    plains = _card(
        "Plains", "", 0, "Basic Land — Plains", produced=["W"], oracle="{T}: Add {W}."
    )
    filler = _card("Cluestone", "{3}", 3, "Artifact", colors=[])
    fat = run_simulation(
        Deck(
            mainboard=_fill([DeckEntry(spell, 4), DeckEntry(plains, 20)], filler),
            format_name=FormatName.STANDARD,
        ),
        SimConfig(
            runs=600,
            on_the_play=True,
            seed=3,
            color_aware_mulligan=False,
            max_mulligans=0,
            turns=2,
        ),
    )
    thin = run_simulation(
        Deck(
            mainboard=_fill([DeckEntry(spell, 4), DeckEntry(plains, 13)], filler),
            format_name=FormatName.STANDARD,
        ),
        SimConfig(
            runs=600,
            on_the_play=True,
            seed=3,
            color_aware_mulligan=False,
            max_mulligans=0,
            turns=2,
        ),
    )
    assert fat.per_spell["Bear"].cast_rate > thin.per_spell["Bear"].cast_rate + 0.12


def test_color_miss_not_curve_with_offcolor_lands():
    opt = _card("Opt", "{U}", 1, "Instant", colors=["U"])
    mountain = _card(
        "Mountain", "", 0, "Basic Land — Mountain", produced=["R"], oracle="{T}: Add {R}."
    )
    filler = _card("Cluestone", "{3}", 3, "Artifact", colors=[])
    deck = Deck(
        mainboard=_fill([DeckEntry(opt, 4), DeckEntry(mountain, 20)], filler),
        format_name=FormatName.STANDARD,
    )
    result = run_simulation(
        deck,
        SimConfig(runs=400, on_the_play=True, seed=11, color_aware_mulligan=False, turns=1),
    )
    stats = result.per_spell["Opt"]
    assert stats.attempts > 30
    assert stats.color_miss > stats.curve_miss
    assert stats.color_miss > stats.tapped_miss
    assert stats.cast_rate < 0.15


def test_taplands_increase_tapped_miss_on_t1():
    spell = _card("Pacifism", "{W}", 1, "Enchantment", colors=["W"])
    tap = _card(
        "Restless Anchorage",
        "",
        0,
        "Land",
        produced=["W", "U"],
        oracle="Restless Anchorage enters tapped.\n{T}: Add {W} or {U}.",
    )
    fountain = _card(
        "Hallowed Fountain",
        "",
        0,
        "Land — Plains Island",
        produced=["W", "U"],
        oracle="As Hallowed Fountain enters, you may pay 2 life. "
        "If you don't, it enters tapped.\n{T}: Add {W} or {U}.",
    )
    filler = _card("Cluestone", "{3}", 3, "Artifact", colors=[])
    tapped = run_simulation(
        Deck(
            mainboard=_fill([DeckEntry(spell, 4), DeckEntry(tap, 20)], filler),
            format_name=FormatName.STANDARD,
        ),
        SimConfig(runs=400, on_the_play=True, seed=5, color_aware_mulligan=False, turns=1),
    )
    shocks = run_simulation(
        Deck(
            mainboard=_fill([DeckEntry(spell, 4), DeckEntry(fountain, 20)], filler),
            format_name=FormatName.STANDARD,
        ),
        SimConfig(runs=400, on_the_play=True, seed=5, color_aware_mulligan=False, turns=1),
    )
    assert tapped.per_spell["Pacifism"].tapped_miss > shocks.per_spell["Pacifism"].tapped_miss
    assert shocks.per_spell["Pacifism"].cast_rate > tapped.per_spell["Pacifism"].cast_rate
