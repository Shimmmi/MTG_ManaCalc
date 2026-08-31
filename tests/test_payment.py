from app.domain import ManaCost
from app.simulation.payment import can_pay, missing_pip_colors, parse_payment


def test_dual_is_one_mana_not_two():
    vents = frozenset({"U", "R"})
    ur = parse_payment(ManaCost.parse("{U}{R}", 2))
    uu = parse_payment(ManaCost.parse("{U}{U}", 2))
    assert not can_pay([vents], ur)
    assert not can_pay([vents], uu)
    island = frozenset({"U"})
    mountain = frozenset({"R"})
    assert can_pay([island, vents], uu)
    assert can_pay([island, vents], ur)
    assert not can_pay([mountain, vents], uu)
    assert can_pay([mountain, vents], ur)


def test_hybrid_or_not_and():
    cost = parse_payment(ManaCost.parse("{W/U}", 1))
    assert can_pay([frozenset({"W"})], cost)
    assert can_pay([frozenset({"U"})], cost)
    assert not can_pay([frozenset({"R"})], cost)
    assert cost.strict == ()
    assert len(cost.hybrid) == 1


def test_phyrexian_life_with_zero_sources():
    cost = parse_payment(ManaCost.parse("{W/P}", 1))
    assert can_pay([], cost)
    assert can_pay([frozenset({"W"})], cost)


def test_generic_needs_total_mana():
    cost = parse_payment(ManaCost.parse("{2}{U}", 3))
    u = frozenset({"U"})
    w = frozenset({"W"})
    assert not can_pay([u, w], cost)
    assert can_pay([u, w, w], cost)
    assert not can_pay([w, w, w], cost)


def test_missing_pip_colors_reports_blue():
    cost = parse_payment(ManaCost.parse("{U}", 1))
    missing = missing_pip_colors([frozenset({"R"})], cost)
    assert "U" in missing
