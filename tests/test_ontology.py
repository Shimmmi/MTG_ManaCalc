from app.intelligence.ontology import canonicalize, parse_weighted_list, PROVIDES_ALLOWED, ROLES


def test_aliases():
    assert canonicalize("mill") == "self_mill"
    assert canonicalize("wrath") == "sweeper"
    assert canonicalize("counter") == "counterspell"
    assert canonicalize("few_instants_sorceries") == "anti_few_instants_sorceries"


def test_parse_weighted_clamps_and_filters():
    items = parse_weighted_list(
        [
            {"tag": "threat", "w": 2.0},
            {"tag": "not_a_role", "w": 0.5},
            "removal",
        ],
        allowed=ROLES,
        default_w=0.6,
    )
    by = {i["tag"]: i["w"] for i in items}
    assert by["threat"] == 1.0
    assert by["removal"] == 1.0
    assert "not_a_role" not in by


def test_provides_spot_removal_allowed():
    items = parse_weighted_list(
        [{"tag": "spot_removal", "w": 0.8}],
        allowed=PROVIDES_ALLOWED,
    )
    assert items[0]["tag"] == "spot_removal"
    assert items[0]["w"] == 0.8
