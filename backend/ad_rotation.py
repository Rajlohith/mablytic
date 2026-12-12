"""Contextual rotation: randomise *which* eligible advertisements reach the existing picker.

Layering (one layer only, backend):
  1. eligibility  - deliverable_ads(): status, schedule, campaign, guardrails, demo gate (unchanged)
  2. rotation     - this module: relevance tiers -> recent-exposure order -> random order within a tier,
                    then a window of candidates is handed on
  3. selection    - the existing picker (Thompson sampling / contextual models / hybrid mix) chooses from the window

The frontend never reshuffles. Everything here is pure: the random source is injected so tests can pin it.

Guarantees
- Pools no larger than the window are returned untouched and the random source is not consulted, so small
  pools (and every legacy test that seeds the global RNG) behave exactly as before.
- A lower relevance tier is only used to top the window up to the number of ads the placement needs, so an
  irrelevant ad can never outrank, or share the window with, a sufficient set of relevant ones.
"""
from __future__ import annotations

import random
import re
from dataclasses import dataclass, field
from typing import Callable, Iterable, Sequence

MIN_WINDOW = 12
WINDOW_PER_SLOT = 4
_STOP = {"with", "from", "that", "this", "your", "after", "about", "into", "their", "what", "more", "have", "will", "news"}

# Ad categories -> article sections they fit (inverse of the existing preference mapping, kept in routes_v4).
def sections_by_ad_category(mapping: dict[str, list[str]]) -> dict[str, set[str]]:
    return {ad_cat: {s.lower() for s in sections} for ad_cat, sections in mapping.items()}


def _words(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOP}


@dataclass(frozen=True)
class RotationContext:
    """What the placement is about. All parts optional; an empty context means 'general' delivery."""
    section: str = ""            # article section / category name ("Technology")
    topic_text: str = ""         # article title + summary
    preferences: frozenset[str] = frozenset()   # signed-in user's preferred ad categories (lower-case)
    ad_sections: dict[str, set[str]] = field(default_factory=dict)  # ad category -> article sections
    # Article placements for signed-in readers also need preference-matching ads that are not article-relevant
    # (the fixed 2 relevant + 1 preference distribution); keep a few of them in the window.
    reserve_preferences: bool = False

    @property
    def is_empty(self) -> bool:
        return not (self.section or self.topic_text or self.preferences)


def relevance_tier(ad, ctx: RotationContext) -> int:
    """0 = strongly relevant (matches the section/article), 1 = matches the viewer's preferences, 2 = other."""
    category = (getattr(ad, "category", "") or "").lower()
    if ctx.section and ctx.section.lower() in ctx.ad_sections.get(category, set()):
        return 0
    if ctx.section and category == ctx.section.lower():
        return 0
    if ctx.topic_text and _words(ctx.topic_text) & _words(getattr(ad, "title", "")):
        return 0
    if category in ctx.preferences:
        return 1
    return 2


def window_size(count: int) -> int:
    return max(MIN_WINDOW, max(1, count) * WINDOW_PER_SLOT)


def narrow_pool(
    pool: Sequence,
    count: int,
    ctx: RotationContext | None = None,
    exposure: dict[int, int] | Callable[[], dict[int, int]] | None = None,
    rng: random.Random | None = None,
    avoid: Iterable[int] = (),
):
    """Return the randomised candidate window for one placement (or `pool` itself when it is small).

    pool      eligible advertisements for the placement
    count     ads the placement needs
    ctx       relevance context (tiers)
    exposure  {ad_id: recent impressions for this viewer} or a zero-arg callable returning it (called lazily,
              only when rotation actually happens, so small pools cost no extra query)
    avoid     ids already used by nearby slots on this page; deprioritised, never required
    """
    pool = list(pool)
    window = window_size(count)
    if len(pool) <= window:
        return pool
    rng = rng or random
    ctx = ctx or RotationContext()
    seen = exposure() if callable(exposure) else (exposure or {})
    avoid = set(avoid)

    tiers: dict[int, list] = {0: [], 1: [], 2: []}
    for ad in pool:
        tiers[relevance_tier(ad, ctx) if not ctx.is_empty else 2].append(ad)

    def ordered(ads: list) -> list:
        # fewest recent exposures first; ads on this page already sit last; ties broken at random
        keyed = [((ad.id in avoid), seen.get(ad.id, 0), rng.random(), ad) for ad in ads]
        keyed.sort(key=lambda item: item[:3])
        return [item[3] for item in keyed]

    chosen: list = []
    for tier in (0, 1, 2):
        if not tiers[tier]:
            continue
        ranked = ordered(tiers[tier])
        if tier == 0 or not chosen:
            take = window if len(ranked) >= window else len(ranked)
        else:
            take = 0
        chosen.extend(ranked[:take])
        if len(chosen) >= max(1, count):
            break
    window_ads = chosen[: window]
    if ctx.reserve_preferences and ctx.preferences:
        have = {ad.id for ad in window_ads}
        reserve = [ad for ad in ordered([a for a in tiers[1] if a.id not in have])][: max(count, 3)]
        if reserve:
            return window_ads + reserve
    if len(chosen) < count:  # top up from lower tiers, only as far as the slot needs
        have = {ad.id for ad in chosen}
        for tier in (1, 2):
            for ad in ordered([a for a in tiers[tier] if a.id not in have]):
                if len(chosen) >= count:
                    break
                chosen.append(ad)
                have.add(ad.id)
    return chosen[:window]
