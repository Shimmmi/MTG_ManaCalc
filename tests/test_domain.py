from app.domain import ManaCost


def test_hybrid_and_phyrexian():
    cost = ManaCost.parse("{W/U}{B/P}")
    assert cost.hybrid_pairs == (("W", "U"),)
    assert cost.pips["W"] >= 1
    assert cost.pips["B"] >= 1
