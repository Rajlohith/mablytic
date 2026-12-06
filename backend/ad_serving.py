"""Ad serving logic using Thompson Sampling Bandit algorithm."""

import random

import models
from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session


def user_preference_categories(user: models.User) -> list[str]:
    """Extract and normalize user preference categories."""
    return [p.strip().lower() for p in (user.preferences or "").split(",") if p.strip()]


class ThompsonSamplingBandit:
    """A simple Thompson Sampling bandit for ad selection."""

    def __init__(self, db: Session):
        self.db = db
        self._stats: dict[int, tuple[int, int]] = {}

    def load_stats(self, ads: list[models.Ad]) -> None:
        """Load interaction totals for a candidate pool in one grouped query.

        The sampling algorithm is unchanged; this only replaces the two
        per-ad COUNT queries with one query for the current candidate pool.
        Already-loaded IDs are retained so personalized top-up selection can
        reuse the same request-local statistics.
        """
        ids = {ad.id for ad in ads if ad.id is not None} - self._stats.keys()
        if not ids:
            return

        rows = (
            self.db.query(
                models.Interaction.ad_id,
                models.Interaction.interaction_type,
                func.count(models.Interaction.id),
            )
            .filter(
                models.Interaction.ad_id.in_(ids),
                or_(
                    models.Interaction.interaction_type == "view",
                    and_(
                        models.Interaction.interaction_type == "click",
                        models.Interaction.attribution_source == "impression",
                    ),
                ),
            )
            .group_by(
                models.Interaction.ad_id,
                models.Interaction.interaction_type,
            )
            .all()
        )
        stats = {ad_id: [0, 0] for ad_id in ids}
        for ad_id, interaction_type, total in rows:
            stats[ad_id][0 if interaction_type == "view" else 1] = total
        self._stats.update({ad_id: (values[0], values[1]) for ad_id, values in stats.items()})

    def get_ad_stats(self, ad: models.Ad) -> tuple[int, int]:
        """Get view and click counts for an ad."""
        if ad.id in self._stats:
            return self._stats[ad.id]

        views = (
            self.db.query(func.count(models.Interaction.id))
            .filter(
                models.Interaction.ad_id == ad.id,
                models.Interaction.interaction_type == "view",
            )
            .scalar()
            or 0
        )
        clicks = (
            self.db.query(func.count(models.Interaction.id))
            .filter(
                models.Interaction.ad_id == ad.id,
                models.Interaction.interaction_type == "click",
                models.Interaction.attribution_source == "impression",
            )
            .scalar()
            or 0
        )
        self._stats[ad.id] = (views, clicks)
        return self._stats[ad.id]

    def score(self, ad: models.Ad) -> float:
        """Score an ad using Thompson Sampling."""
        alpha, beta = self.beta_parameters(ad)
        return random.betavariate(alpha, beta)

    def beta_parameters(self, ad: models.Ad) -> tuple[int, int]:
        """Return the exact Beta parameters used for this advertisement."""
        views, clicks = self.get_ad_stats(ad)
        return 1 + clicks, 1 + max(0, views - clicks)

    def choose(self, ads: list[models.Ad]) -> models.Ad:
        """Select the best ad from a list using Thompson Sampling."""
        best_ad = None
        best_score = -1.0
        for ad in ads:
            score = self.score(ad)
            if score > best_score:
                best_score = score
                best_ad = ad
        return best_ad
