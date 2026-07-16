from app.catalog import classify_land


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
    assert "dual" in meta["tags"]
    assert "pain_or_shock" in meta["tags"]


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
    assert "dual" in meta["tags"]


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
