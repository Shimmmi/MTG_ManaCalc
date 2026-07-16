"""Metagame land-rate ingestion (magic.gg) and staple priors."""

from app.meta.magicgg import fetch_standard_meta_decklists
from app.meta.priors import load_staple_priors, prior_weight
from app.meta.service import (
    color_key_from_identity,
    land_rates_for_colors,
    latest_ok_snapshot,
    maybe_sync_meta_background,
    peer_staples,
    spell_rates_for_colors,
    sync_meta,
)
from app.meta.spicerack import format_http_error

__all__ = [
    "color_key_from_identity",
    "fetch_standard_meta_decklists",
    "format_http_error",
    "land_rates_for_colors",
    "latest_ok_snapshot",
    "load_staple_priors",
    "maybe_sync_meta_background",
    "peer_staples",
    "prior_weight",
    "spell_rates_for_colors",
    "sync_meta",
]
