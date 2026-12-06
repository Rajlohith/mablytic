"""Attributed advertisement performance guardrails.

This module evaluates only valid recommendation-attributed impressions and
impression-attributed clicks.  It does not alter any bandit formula; serving
receives a filtered candidate list before the existing model is invoked.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import models
from evaluation_analytics import _valid_click_predicate, _valid_impression_predicate
from sqlalchemy import func, or_
from sqlalchemy.orm import Session, joinedload


STATUS_INSUFFICIENT = "insufficient_data"
STATUS_ADEQUATE = "performing_adequately"
STATUS_UNDERPERFORMING = "underperforming"
STATUS_EXCLUDED = "temporarily_excluded"
STATUS_RECOVERED = "recovered_performance"
VALID_STATUSES = {
    STATUS_INSUFFICIENT,
    STATUS_ADEQUATE,
    STATUS_UNDERPERFORMING,
    STATUS_EXCLUDED,
    STATUS_RECOVERED,
}


@dataclass(frozen=True)
class GuardrailPolicy:
    min_impressions: int = 100
    ctr_threshold: float = 0.02
    confidence_level: float = 0.95
    evaluation_window_days: int = 30
    exclusion_evaluations: int = 2
    recovery_evaluations: int = 2
    exclusion_cooldown_hours: int = 24


def validate_policy(policy: GuardrailPolicy) -> None:
    if policy.min_impressions < 1:
        raise ValueError("min_impressions must be at least 1")
    if not 0 <= policy.ctr_threshold <= 1:
        raise ValueError("ctr_threshold must be between 0 and 1")
    if not 0.5 <= policy.confidence_level < 1:
        raise ValueError("confidence_level must be at least 0.5 and below 1")
    if policy.evaluation_window_days < 1:
        raise ValueError("evaluation_window_days must be at least 1")
    if policy.exclusion_evaluations < 1 or policy.recovery_evaluations < 1:
        raise ValueError("evaluation streak requirements must be at least 1")
    if policy.exclusion_cooldown_hours < 0:
        raise ValueError("exclusion_cooldown_hours cannot be negative")


def get_policy(db: Session) -> GuardrailPolicy:
    row = db.get(models.AdPerformancePolicy, 1)
    if row is None:
        row = models.AdPerformancePolicy(id=1)
        db.add(row)
        db.flush()
    policy = GuardrailPolicy(
        min_impressions=row.min_impressions,
        ctr_threshold=row.ctr_threshold,
        confidence_level=row.confidence_level,
        evaluation_window_days=row.evaluation_window_days,
        exclusion_evaluations=row.exclusion_evaluations,
        recovery_evaluations=row.recovery_evaluations,
        exclusion_cooldown_hours=row.exclusion_cooldown_hours,
    )
    validate_policy(policy)
    return policy


def set_policy(db: Session, values: dict) -> GuardrailPolicy:
    current = get_policy(db)
    policy = GuardrailPolicy(**{field: values.get(field, getattr(current, field)) for field in GuardrailPolicy.__dataclass_fields__})
    validate_policy(policy)
    row = db.get(models.AdPerformancePolicy, 1)
    for field in GuardrailPolicy.__dataclass_fields__:
        setattr(row, field, getattr(policy, field))
    db.commit()
    return policy


def wilson_interval(clicks: int, impressions: int, confidence_level: float) -> tuple[float, float]:
    if impressions <= 0:
        return 0.0, 0.0
    z = 1.96 if confidence_level >= 0.95 else 1.645
    p = clicks / impressions
    denominator = 1 + z * z / impressions
    centre = (p + z * z / (2 * impressions)) / denominator
    margin = z * math.sqrt(p * (1 - p) / impressions + z * z / (4 * impressions * impressions)) / denominator
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _counts(db: Session, ad_ids: list[int], start: datetime, end: datetime) -> tuple[dict[int, int], dict[int, int]]:
    impressions = {
        ad_id: count
        for ad_id, count in (
            db.query(models.AdImpression.ad_id, func.count(models.AdImpression.id))
            .join(models.RecommendationDecision, _valid_impression_predicate())
            .filter(
                models.AdImpression.ad_id.in_(ad_ids),
                models.AdImpression.timestamp.isnot(None),
                models.AdImpression.timestamp >= start,
                models.AdImpression.timestamp < end,
            )
            .group_by(models.AdImpression.ad_id)
            .all()
        )
    }
    clicks = {
        ad_id: count
        for ad_id, count in (
            db.query(models.Interaction.ad_id, func.count(models.Interaction.id))
            .join(models.AdImpression, models.AdImpression.impression_id == models.Interaction.impression_id)
            .join(models.RecommendationDecision, _valid_click_predicate())
            .filter(
                models.Interaction.ad_id.in_(ad_ids),
                models.Interaction.timestamp.isnot(None),
                models.Interaction.timestamp >= start,
                models.Interaction.timestamp < end,
            )
            .group_by(models.Interaction.ad_id)
            .all()
        )
    }
    return impressions, clicks


def _currently_available_alternatives(db: Session, ad: models.Ad, now: datetime) -> list[int]:
    ads = (
        db.query(models.Ad)
        .options(joinedload(models.Ad.campaign))
        .filter(models.Ad.id != ad.id, models.Ad.status == "active")
        .all()
    )
    result = []
    for candidate in ads:
        placement_ok = (candidate.placement or "any") in ("any", ad.placement or "any") or (ad.placement or "any") == "any"
        if not placement_ok:
            continue
        candidate_start = candidate.start_date.replace(tzinfo=UTC) if candidate.start_date and candidate.start_date.tzinfo is None else candidate.start_date
        candidate_end = candidate.end_date.replace(tzinfo=UTC) if candidate.end_date and candidate.end_date.tzinfo is None else candidate.end_date
        if candidate_start and candidate_start > now:
            continue
        if candidate_end and candidate_end < now:
            continue
        if candidate.campaign and candidate.campaign.status != "active":
            continue
        if candidate.campaign:
            campaign_start = candidate.campaign.start_date
            campaign_end = candidate.campaign.end_date
            if campaign_start and campaign_start.tzinfo is None:
                campaign_start = campaign_start.replace(tzinfo=UTC)
            if campaign_end and campaign_end.tzinfo is None:
                campaign_end = campaign_end.replace(tzinfo=UTC)
            if campaign_start and campaign_start > now:
                continue
            if campaign_end and campaign_end < now:
                continue
        result.append(candidate.id)
    return result


def _classify(impressions: int, upper: float, lower: float, policy: GuardrailPolicy) -> str:
    if impressions < policy.min_impressions:
        return STATUS_INSUFFICIENT
    if upper < policy.ctr_threshold:
        return STATUS_UNDERPERFORMING
    # A result whose interval overlaps the configured threshold is not
    # evidence for exclusion; retain it as adequate until stronger evidence
    # exists. The lower bound is persisted for administrator inspection.
    return STATUS_ADEQUATE


def evaluate_ads(db: Session, *, ad_ids: list[int] | None = None, now: datetime | None = None) -> list[models.AdPerformanceEvaluation]:
    now = now or datetime.now(UTC)
    policy = get_policy(db)
    ads = db.query(models.Ad).filter(models.Ad.id.in_(ad_ids)).all() if ad_ids else db.query(models.Ad).all()
    if not ads:
        return []
    start = now - timedelta(days=policy.evaluation_window_days)
    impressions, clicks = _counts(db, [ad.id for ad in ads], start, now)
    results = []
    for ad in ads:
        impression_count = int(impressions.get(ad.id, 0))
        click_count = int(clicks.get(ad.id, 0))
        ctr = click_count / impression_count if impression_count else 0.0
        lower, upper = wilson_interval(click_count, impression_count, policy.confidence_level)
        computed = _classify(impression_count, upper, lower, policy)
        row = db.query(models.AdPerformanceEvaluation).filter_by(ad_id=ad.id).one_or_none()
        if row is None:
            row = models.AdPerformanceEvaluation(ad_id=ad.id)
            db.add(row)
        previous = row.status
        signature = f"{start.isoformat()}|{now.isoformat()}|{impression_count}|{click_count}"
        changed_evidence = row.evaluation_signature != signature
        if computed == STATUS_UNDERPERFORMING:
            row.underperformance_streak = (row.underperformance_streak + 1) if previous in (STATUS_UNDERPERFORMING, STATUS_EXCLUDED) else 1
            row.recovery_streak = 0
            if previous == STATUS_EXCLUDED or row.underperformance_streak >= policy.exclusion_evaluations:
                computed = STATUS_EXCLUDED
        elif previous == STATUS_EXCLUDED:
            row.underperformance_streak = 0
            row.recovery_streak = row.recovery_streak + 1 if changed_evidence else row.recovery_streak
            transition_at = row.last_transition_at
            if transition_at is not None and transition_at.tzinfo is None:
                transition_at = transition_at.replace(tzinfo=UTC)
            cooldown_done = not transition_at or (now - transition_at).total_seconds() >= policy.exclusion_cooldown_hours * 3600
            if row.recovery_streak >= policy.recovery_evaluations and cooldown_done:
                computed = STATUS_RECOVERED
            else:
                computed = STATUS_EXCLUDED
        else:
            row.underperformance_streak = 0
            row.recovery_streak = 0
        if row.manual_override == "exclude":
            computed = STATUS_EXCLUDED
        elif row.manual_override == "include" and computed == STATUS_EXCLUDED:
            computed = STATUS_ADEQUATE
        if previous != computed:
            row.last_transition_at = now
        row.status = computed
        row.evaluated_at = now
        row.window_start = start
        row.window_end = now
        row.impressions = impression_count
        row.clicks = click_count
        row.ctr = ctr
        row.ctr_lower = lower
        row.ctr_upper = upper
        row.min_impressions = policy.min_impressions
        row.ctr_threshold = policy.ctr_threshold
        row.confidence_level = policy.confidence_level
        row.evaluation_signature = signature
        row.exclusion_reason = (
            f"{click_count}/{impression_count} attributed CTR confidence upper bound "
            f"{upper:.4f} is below threshold {policy.ctr_threshold:.4f}"
            if computed == STATUS_EXCLUDED and row.manual_override != "include"
            else None
        )
        alternatives = _currently_available_alternatives(db, ad, now) if computed == STATUS_EXCLUDED else []
        row.alternative_candidate_ids = alternatives
        row.alternative_delivered = bool(alternatives)
        results.append(row)
    db.commit()
    return results


def excluded_ad_ids(db: Session) -> set[int]:
    return {
        ad_id
        for ad_id, in db.query(models.AdPerformanceEvaluation.ad_id)
        .filter(
            models.AdPerformanceEvaluation.status == STATUS_EXCLUDED,
            or_(
                models.AdPerformanceEvaluation.manual_override.is_(None),
                models.AdPerformanceEvaluation.manual_override != "include",
            ),
        )
        .all()
    }


def override_ad(db: Session, ad_id: int, action: str) -> models.AdPerformanceEvaluation:
    if action not in {"include", "exclude", "clear"}:
        raise ValueError("action must be include, exclude, or clear")
    row = db.query(models.AdPerformanceEvaluation).filter_by(ad_id=ad_id).one_or_none()
    if row is None:
        evaluate_ads(db, ad_ids=[ad_id])
        row = db.query(models.AdPerformanceEvaluation).filter_by(ad_id=ad_id).one()
    row.manual_override = None if action == "clear" else action
    if action == "include":
        row.status = STATUS_ADEQUATE
        row.exclusion_reason = "Manually included by administrator"
    elif action == "exclude":
        row.status = STATUS_EXCLUDED
        row.exclusion_reason = "Manually excluded by administrator"
    db.commit()
    return row


def serialize_evaluation(row: models.AdPerformanceEvaluation) -> dict:
    return {
        "ad_id": row.ad_id,
        "status": row.status,
        "evaluated_at": row.evaluated_at.isoformat() if row.evaluated_at else None,
        "window_start": row.window_start.isoformat() if row.window_start else None,
        "window_end": row.window_end.isoformat() if row.window_end else None,
        "impressions": row.impressions,
        "clicks": row.clicks,
        "ctr": row.ctr,
        "ctr_lower": row.ctr_lower,
        "ctr_upper": row.ctr_upper,
        "min_impressions": row.min_impressions,
        "ctr_threshold": row.ctr_threshold,
        "confidence_level": row.confidence_level,
        "underperformance_streak": row.underperformance_streak,
        "recovery_streak": row.recovery_streak,
        "exclusion_reason": row.exclusion_reason,
        "alternative_candidate_ids": row.alternative_candidate_ids or [],
        "alternative_delivered": bool(row.alternative_delivered),
        "manual_override": row.manual_override,
        "effective_excluded": row.status == STATUS_EXCLUDED and row.manual_override != "include",
    }
