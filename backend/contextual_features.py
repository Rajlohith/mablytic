"""Deterministic, versioned features used by contextual recommenders."""

from __future__ import annotations

import hashlib

import models


FEATURE_SCHEMA_VERSION = "contextual_v1"
PLACEMENTS = ("any", "banner", "sidebar", "inline", "feed")
FEATURE_NAMES = (
    "bias",
    "authenticated",
    "position_normalized",
    "placement_any",
    "placement_banner",
    "placement_sidebar",
    "placement_inline",
    "placement_feed",
    "preference_match",
    "campaign_present",
    "ad_category_0",
    "ad_category_1",
    "ad_category_2",
    "ad_category_3",
    "article_category_0",
    "article_category_1",
)


def _bucket(value: str, size: int) -> int:
    digest = hashlib.sha256(value.strip().lower().encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") % size


def _hashed_one_hot(value: str | None, size: int) -> list[float]:
    vector = [0.0] * size
    if value:
        vector[_bucket(value, size)] = 1.0
    return vector


def build_feature_vector(
    *,
    ad: models.Ad,
    placement: str,
    position: int,
    preferences: set[str] | list[str] | tuple[str, ...] = (),
    authenticated: bool = False,
    article_category: str | None = None,
) -> list[float]:
    """Build the fixed 16-dimensional serving vector.

    Article context is intentionally all-zero unless the serving caller
    supplies it. No future interactions are used here.
    """
    normalized_preferences = {value.strip().lower() for value in preferences if value}
    normalized_category = (ad.category or "").strip().lower()
    placement = placement if placement in PLACEMENTS else "any"
    return [
        1.0,
        1.0 if authenticated else 0.0,
        min(max(position, 0), 10) / 10.0,
        *[1.0 if placement == value else 0.0 for value in PLACEMENTS],
        1.0 if normalized_category in normalized_preferences else 0.0,
        1.0 if ad.campaign_id is not None else 0.0,
        *_hashed_one_hot(normalized_category, 4),
        *_hashed_one_hot(article_category, 2),
    ]


def feature_snapshot(vector: list[float]) -> dict:
    return {
        "schema_version": FEATURE_SCHEMA_VERSION,
        "feature_names": list(FEATURE_NAMES),
        "values": [float(value) for value in vector],
    }
