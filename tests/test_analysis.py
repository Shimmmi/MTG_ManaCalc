from app.analysis import karsten_land_count
from app.domain import ManaCost


def test_mana_cost_pips():
    cost = ManaCost.parse("{1}{U}{U}")
    assert cost.generic == 1
    assert cost.pips["U"] == 2
    assert cost.colored_pip_count == 2


def test_mana_cost_empty():
    cost = ManaCost.parse(None, 0)
    assert cost.cmc == 0
    assert cost.colored_pip_count == 0


def test_karsten_formula_midrange():
    # avg MV 2.8, no cheap draw/ramp → ~24.9
    result = karsten_land_count(2.8, 0, 0)
    assert 24.0 < result < 26.0


def test_karsten_formula_with_cantrips():
    base = karsten_land_count(2.8, 0, 0)
    with_draw = karsten_land_count(2.8, 4, 0)
    assert with_draw < base
    assert abs((base - with_draw) - 1.12) < 0.01
