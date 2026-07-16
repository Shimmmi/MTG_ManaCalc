"""Closed tag ontology for card intelligence v2.

Unknown AI tags are dropped (with optional logging by callers).
Aliases normalize synonyms to canonical tags.
"""

from __future__ import annotations

from typing import Any

# --- Canonical sets by category ---

ROLES: frozenset[str] = frozenset(
    {
        "threat",
        "finisher",
        "enabler",
        "removal",
        "interaction",
        "draw",
        "ramp",
        "discard",
        "counter",
        "pump",
        "protection",
        "recursion",
        "tutor",
        "land",
        "utility",
    }
)

ARCHETYPES: frozenset[str] = frozenset(
    {"aggro", "midrange", "control", "tempo", "ramp", "combo"}
)

INTERACTION_SUBTYPES: frozenset[str] = frozenset(
    {
        "spot_removal",
        "sweeper",
        "bounce",
        "exile_removal",
        "fight_bite",
        "discard",
        "counterspell",
        "tax",
        "hate_artifact",
        "hate_enchantment",
        "hate_graveyard",
        "hate_creature_tokens",
    }
)

ENGINE_TAGS: frozenset[str] = frozenset(
    {
        "tokens",
        "go_wide",
        "go_tall",
        "combat_tricks",
        "connect_damage",
        "etb_value",
        "death_trigger",
        "sacrifice",
        "aristocrats",
        "treasure",
        "artifacts_matter",
        "enchantments_matter",
        "historic",
        "spells_matter",
        "prowess",
        "flash",
        "blink",
        "bounce_own",
        "self_mill",
        "mill_opp",
        "graveyard",
        "reanimate",
        "escape_cast_from_gy",
        "threshold_delirium",
        "landfall",
        "party_types",
        "lifegain",
        "lifegain_payoff",
        "drain",
        "stun_tap",
        "transform_mdfc",
        "adventure",
        "room",
        "plot",
        "craft",
        "casually_castable",
    }
)

CURVE_TAGS: frozenset[str] = frozenset(
    {
        "cheap_creature",
        "two_drop",
        "three_drop",
        "top_end",
        "x_spell",
        "convoke_improvise",
        "alternate_cost",
        "flash_speed",
        "sorcery_speed",
    }
)

NEED_TAGS: frozenset[str] = frozenset(
    {
        "need_instant_sorcery_gy",
        "need_creatures",
        "need_tokens",
        "need_artifacts",
        "need_enchantments",
        "need_graveyard_fuel",
        "need_lifegain",
        "need_sacrifice_outlets",
        "need_combat",
        "need_high_curve_support",
        "need_counters_backup",
        # Legacy freeform that map into needs via aliases
        "instant",
        "sorcery",
        "creature",
        "self_mill",
    }
)

ANTI_TAGS: frozenset[str] = frozenset(
    {
        "anti_go_wide",
        "anti_graveyard",
        "anti_slow_etb",
        "anti_high_curve",
        "anti_no_creatures",
        "anti_few_instants_sorceries",
        "anti_legend_rule_clash",
        "anti_sweeper_meta",
    }
)

# Provides / synergy may use interaction + engine + curve (+ a few role-like tags)
PROVIDES_ALLOWED: frozenset[str] = (
    INTERACTION_SUBTYPES
    | ENGINE_TAGS
    | CURVE_TAGS
    | frozenset({"removal", "interaction", "creature", "flash", "instant", "sorcery"})
)

SYNERGY_ALLOWED: frozenset[str] = ENGINE_TAGS | CURVE_TAGS | INTERACTION_SUBTYPES | frozenset(
    {"graveyard", "spells", "combat", "tokens", "artifacts", "enchantments"}
)

COST_MODIFIERS_HINTS: frozenset[str] = frozenset(
    {
        "reduce_per_instant_sorcery_in_gy",
        "reduce_per_creature",
        "alternate_cost",
        "convoke",
        "delve",
        "escape",
        "plot",
        "warp",
    }
)

ALIASES: dict[str, str] = {
    "mill": "self_mill",
    "selfmill": "self_mill",
    "counter": "counterspell",
    "counters": "counterspell",
    "counterspells": "counterspell",
    "wrath": "sweeper",
    "board_wipe": "sweeper",
    "boardwipe": "sweeper",
    "spot": "spot_removal",
    "kill_spell": "spot_removal",
    "removal_spell": "spot_removal",
    "bounce_spell": "bounce",
    "exile": "exile_removal",
    "path": "exile_removal",
    "fight": "fight_bite",
    "bite": "fight_bite",
    "hand_hate": "discard",
    "thoughtseize": "discard",
    "cantrip": "draw",
    "card_draw": "draw",
    "card_advantage": "draw",
    "mana_ramp": "ramp",
    "acceleration": "ramp",
    "combat_trick": "combat_tricks",
    "pump_spell": "pump",
    "buff": "pump",
    "gy": "graveyard",
    "yard": "graveyard",
    "reanimation": "reanimate",
    "etb": "etb_value",
    "sac": "sacrifice",
    "sac_outlet": "need_sacrifice_outlets",
    "tokens_matter": "tokens",
    "wide": "go_wide",
    "tall": "go_tall",
    "one_drop": "cheap_creature",
    "1_drop": "cheap_creature",
    "two_drop_creature": "two_drop",
    "three_drop_creature": "three_drop",
    "finisher_threat": "finisher",
    "few_instants_sorceries": "anti_few_instants_sorceries",
    "no_creatures": "anti_no_creatures",
    "sweeper_meta": "anti_sweeper_meta",
    # needs aliases
    "instants_sorceries_in_gy": "need_instant_sorcery_gy",
    "gy_setup": "need_instant_sorcery_gy",
    "need_gy": "need_graveyard_fuel",
}


def _slug(raw: str) -> str:
    return str(raw).strip().lower().replace(" ", "_").replace("-", "_")[:64]


def canonicalize(tag: str) -> str:
    slug = _slug(tag)
    return ALIASES.get(slug, slug)


def clamp_weight(value: Any, *, default: float = 0.6) -> float:
    try:
        w = float(value)
    except (TypeError, ValueError):
        w = default
    return max(0.05, min(1.0, w))


def parse_weighted_list(
    raw: Any,
    *,
    allowed: frozenset[str],
    default_w: float = 0.6,
    max_items: int = 16,
) -> list[dict[str, Any]]:
    """Parse AI list of strings or {tag,w} into canonical weighted tags."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        tag: str | None = None
        w = default_w
        if isinstance(item, dict):
            tag = canonicalize(str(item.get("tag") or item.get("name") or ""))
            if "w" in item or "weight" in item:
                w = clamp_weight(item.get("w", item.get("weight")), default=default_w)
            else:
                w = 1.0
        else:
            tag = canonicalize(str(item))
            w = 1.0
        if not tag or tag not in allowed or tag in seen:
            continue
        seen.add(tag)
        out.append({"tag": tag, "w": w})
        if len(out) >= max_items:
            break
    return out


def tag_names(items: Any) -> set[str]:
    """Extract tag names from v1 strings or v2 {tag,w} lists."""
    if not items:
        return set()
    names: set[str] = set()
    for item in items:
        if isinstance(item, dict):
            t = item.get("tag") or item.get("name")
            if t:
                names.add(canonicalize(str(t)))
        else:
            names.add(canonicalize(str(item)))
    return names


def tag_weights(items: Any, *, default: float = 1.0) -> dict[str, float]:
    """Map tag -> weight; v1 strings get default weight."""
    if not items:
        return {}
    out: dict[str, float] = {}
    for item in items:
        if isinstance(item, dict):
            t = item.get("tag") or item.get("name")
            if not t:
                continue
            key = canonicalize(str(t))
            out[key] = clamp_weight(item.get("w", item.get("weight", default)), default=default)
        else:
            out[canonicalize(str(item))] = default
    return out


def flatten_tags(items: Any) -> list[str]:
    return sorted(tag_names(items))


def ontology_prompt_block() -> dict[str, Any]:
    """Compact schema fragment for the AI prompt."""
    return {
        "roles_allowed": sorted(ROLES),
        "archetypes_allowed": sorted(ARCHETYPES),
        "provides_examples": sorted(INTERACTION_SUBTYPES | CURVE_TAGS)[:24],
        "needs_allowed": sorted(NEED_TAGS),
        "anti_allowed": sorted(ANTI_TAGS),
        "weight_rules": (
            "Each tag is {tag, w} with w in [0.05,1]. "
            "1-drop aggressive creature aggro/threat w≈0.95–1.0; "
            "combat pump aggro≈0.4–0.6 + provides combat_tricks; "
            "flexible removal midrange/control ≈0.5 each; "
            "max ~12–16 weighted tags total across lists."
        ),
    }
