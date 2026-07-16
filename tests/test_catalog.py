from app.catalog import classify_land
from app.catalog.standard_sets import (
    filter_premiere_set_codes,
    pick_premiere_printing,
)
from app.bot.keyboards import set_picker_keyboard, SET_PICKER_PAGE_SIZE


def test_classify_basic():
    data = {
        "name": "Island",
        "type_line": "Basic Land — Island",
        "oracle_text": "({T}: Add {U}.)",
        "produced_mana": ["U"],
        "layout": "normal",
    }
    meta = classify_land(data)
    assert meta["is_basic"] is True
    assert meta["is_utility"] is False
    assert "basic" in meta["tags"]


def test_classify_shock_dual_not_utility():
    data = {
        "name": "Steam Vents",
        "type_line": "Land — Island Mountain",
        "oracle_text": (
            "As Steam Vents enters, you may pay 2 life. "
            "If you don't, it enters tapped.\n"
            "{T}: Add {U} or {R}."
        ),
        "produced_mana": ["U", "R"],
        "layout": "normal",
    }
    meta = classify_land(data)
    assert meta["is_utility"] is False
    assert meta["enters_tapped"] is False
    assert "dual" in meta["tags"]
    assert "pain_or_shock" in meta["tags"]
    assert "conditional_etb" in meta["tags"]


def test_classify_fast_dual_not_utility():
    data = {
        "name": "Spirebluff Canal",
        "type_line": "Land",
        "oracle_text": (
            "Spirebluff Canal enters tapped unless you control two or "
            "fewer other lands.\n"
            "{T}: Add {U} or {R}."
        ),
        "produced_mana": ["U", "R"],
        "layout": "normal",
    }
    meta = classify_land(data)
    assert meta["is_utility"] is False
    assert meta["enters_tapped"] is False
    assert "dual" in meta["tags"]
    assert "conditional_etb" in meta["tags"]


def test_classify_manland():
    data = {
        "name": "Restless Anchorage",
        "type_line": "Land",
        "oracle_text": (
            "Restless Anchorage enters tapped.\n"
            "{T}: Add {W} or {U}.\n"
            "{2}{W}{U}: Until end of turn, Restless Anchorage becomes a "
            "2/3 white and blue Bird creature with flying."
        ),
        "produced_mana": ["W", "U"],
        "layout": "normal",
    }
    meta = classify_land(data)
    assert meta["enters_tapped"] is True
    assert meta["is_utility"] is True
    assert "manland" in meta["tags"] or "utility" in meta["tags"]


def test_filter_premiere_drops_commander_and_sparse_reprints():
    counts = {
        "WOE": 258,
        "FDN": 400,
        "BIG": 30,
        "EOC": 8,
        "CMM": 1,
        "M19": 2,
        "AFR": 1,
        "DDG": 1,
    }
    sets_by_code = {
        "WOE": {"set_type": "expansion", "released_at": "2023-09-08"},
        "FDN": {"set_type": "core", "released_at": "2024-11-15"},
        "BIG": {"set_type": "expansion", "released_at": "2024-04-19"},
        "EOC": {"set_type": "commander", "released_at": "2025-01-01"},
        "CMM": {"set_type": "masters", "released_at": "2023-08-04"},
        "M19": {"set_type": "core", "released_at": "2018-07-13"},
        "AFR": {"set_type": "expansion", "released_at": "2021-07-23"},
        "DDG": {"set_type": "duel_deck", "released_at": "2011-09-02"},
    }
    codes = filter_premiere_set_codes(counts, sets_by_code)
    assert codes == ["FDN", "BIG", "WOE"]
    assert "EOC" not in codes
    assert "CMM" not in codes
    assert "M19" not in codes


def test_pick_premiere_printing_newest_expansion():
    prints = [
        {"set": "m19", "set_type": "core", "released_at": "2018-07-13", "digital": False},
        {"set": "cmm", "set_type": "masters", "released_at": "2023-08-04", "digital": False},
        {"set": "fdn", "set_type": "core", "released_at": "2024-11-15", "digital": False},
        {"set": "eoc", "set_type": "commander", "released_at": "2025-08-01", "digital": False},
    ]
    best = pick_premiere_printing(prints)
    assert best is not None
    assert best["set"] == "fdn"


def test_set_picker_keyboard_paginates():
    codes = [f"S{i:02d}" for i in range(30)]
    kb0 = set_picker_keyboard(codes, page=0)
    flat0 = [b.callback_data for row in kb0.inline_keyboard for b in row]
    assert f"aset:S{SET_PICKER_PAGE_SIZE - 1:02d}" in flat0 or any(
        (b.text or "").startswith("1/") for row in kb0.inline_keyboard for b in row
    )
    assert any(b.callback_data == "asetpage:1" for row in kb0.inline_keyboard for b in row)
    kb1 = set_picker_keyboard(codes, page=1)
    flat1 = [b.callback_data for row in kb1.inline_keyboard for b in row]
    assert "aset:S24" in flat1
    assert "asetpage:0" in flat1
