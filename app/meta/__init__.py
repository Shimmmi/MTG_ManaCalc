"""Metagame land-rate ingestion (Spicerack) and staple priors."""

from app.meta.priors import load_staple_priors, prior_weight
from app.meta.service import (
    color_key_from_identity,
    land_rates_for_colors,
    latest_ok_snapshot,
    maybe_sync_meta_background,
    peer_staples,
    sync_meta,
)

__all__ = [
    "color_key_from_identity",
    "land_rates_for_colors",
    "latest_ok_snapshot",
    "load_staple_priors",
    "maybe_sync_meta_background",
    "peer_staples",
    "prior_weight",
    "sync_meta",
]
