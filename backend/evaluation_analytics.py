"""Reusable attributed recommendation evaluation queries.

The functions in this module intentionally keep impressions and clicks in
separate grouped queries.  This prevents a join from multiplying either event
population and gives every breakdown the same attribution predicates.
"""

import math
from datetime import UTC, date, datetime, time, timedelta

import models
from sqlalchemy import and_, case, func, or_
from sqlalchemy.orm import Session


def _same_actor(left_user, left_session, right_user, right_session):
    """Null-safe actor equality for authenticated and anonymous attribution."""
    return or_(
        and_(
            left_user.isnot(None),
            right_user.isnot(None),
            left_user == right_user,
            left_session.is_(None),
            right_session.is_(None),
        ),
        and_(
            left_user.is_(None),
            right_user.is_(None),
            left_session.isnot(None),
            right_session.isnot(None),
            left_session == right_session,
        ),
    )


def _valid_impression_predicate():
    impression = models.AdImpression
    decision = models.RecommendationDecision
    return and_(
        impression.decision_id == decision.decision_id,
        impression.ad_id == decision.ad_id,
        _same_actor(
            impression.user_id,
            impression.anonymous_session_id,
            decision.user_id,
            decision.anonymous_session_id,
        ),
    )


def _valid_click_predicate():
    interaction = models.Interaction
    impression = models.AdImpression
    decision = models.RecommendationDecision
    return and_(
        interaction.interaction_type == "click",
        interaction.attribution_source == "impression",
        impression.impression_id == interaction.impression_id,
        impression.ad_id == interaction.ad_id,
        impression.decision_id == decision.decision_id,
        impression.ad_id == decision.ad_id,
        _same_actor(
            impression.user_id,
            impression.anonymous_session_id,
            decision.user_id,
            decision.anonymous_session_id,
        ),
        _same_actor(
            interaction.user_id,
            interaction.anonymous_session_id,
            impression.user_id,
            impression.anonymous_session_id,
        ),
        _same_actor(
            interaction.user_id,
            interaction.anonymous_session_id,
            decision.user_id,
            decision.anonymous_session_id,
        ),
    )


def _date_bounds(
    start_date: date | None, end_date: date | None
) -> tuple[datetime | None, datetime | None]:
    if start_date and end_date and end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    start = (
        datetime.combine(start_date, time.min, tzinfo=UTC) if start_date else None
    )
    end = (
        datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=UTC)
        if end_date
        else None
    )
    return start, end


def _dimension_columns(name: str, event_timestamp, *, dialect_name: str | None = None):
    if name == "model_version":
        return [
            models.RecommendationDecision.model_name,
            models.RecommendationDecision.model_version,
        ]
    if name == "experiment":
        return [
            models.RecommendationDecision.experiment_id,
            models.RecommendationDecision.experiment_variant,
        ]
    if name == "placement":
        return [models.RecommendationDecision.placement]
    if name == "actor_type":
        return [
            case(
                (models.RecommendationDecision.user_id.isnot(None), "authenticated"),
                else_="anonymous",
            )
        ]
    if name == "campaign":
        return [models.Ad.campaign_id, models.Campaign.name]
    if name == "daily":
        if dialect_name == "postgresql":
            # PostgreSQL casts timestamptz to date in the session timezone.
            # Normalize first so daily evaluation remains UTC regardless of
            # the connection/session timezone.
            return [func.date(func.timezone("UTC", event_timestamp))]
        return [func.date(event_timestamp)]
    raise ValueError(f"Unknown evaluation dimension: {name}")


def _group_impressions(
    db: Session,
    dimension: str,
    start: datetime | None,
    end: datetime | None,
):
    timestamp = models.AdImpression.timestamp
    columns = _dimension_columns(
        dimension, timestamp, dialect_name=db.get_bind().dialect.name
    )
    query = (
        db.query(*columns, func.count(models.AdImpression.id))
        .join(models.RecommendationDecision, _valid_impression_predicate())
        .join(models.Ad, models.Ad.id == models.AdImpression.ad_id)
        .outerjoin(models.Campaign, models.Campaign.id == models.Ad.campaign_id)
        .filter(models.AdImpression.timestamp.isnot(None))
    )
    if start is not None:
        query = query.filter(timestamp >= start)
    if end is not None:
        query = query.filter(timestamp < end)
    return columns, query.group_by(*columns).all()


def _group_clicks(
    db: Session,
    dimension: str,
    start: datetime | None,
    end: datetime | None,
):
    timestamp = models.Interaction.timestamp
    columns = _dimension_columns(
        dimension, timestamp, dialect_name=db.get_bind().dialect.name
    )
    query = (
        db.query(*columns, func.count(models.Interaction.id))
        .join(
            models.AdImpression,
            and_(
                models.AdImpression.impression_id == models.Interaction.impression_id,
                models.AdImpression.ad_id == models.Interaction.ad_id,
            ),
        )
        .join(models.RecommendationDecision, _valid_click_predicate())
        .join(models.Ad, models.Ad.id == models.Interaction.ad_id)
        .outerjoin(models.Campaign, models.Campaign.id == models.Ad.campaign_id)
        .filter(models.Interaction.timestamp.isnot(None))
    )
    if start is not None:
        query = query.filter(timestamp >= start)
    if end is not None:
        query = query.filter(timestamp < end)
    return columns, query.group_by(*columns).all()


def _row_key(row, column_count: int):
    return tuple(row[index] for index in range(column_count))


def _ctr_interval(clicks: int, impressions: int) -> list[float]:
    if not impressions:
        return [0, 0]
    z = 1.96
    p = clicks / impressions
    denominator = 1 + z * z / impressions
    centre = (p + z * z / (2 * impressions)) / denominator
    margin = z * math.sqrt(
        p * (1 - p) / impressions + z * z / (4 * impressions * impressions)
    ) / denominator
    return [round(max(0, centre - margin) * 100, 2), round(min(1, centre + margin) * 100, 2)]


def _format_row(
    dimension: str,
    key: tuple,
    impressions: int,
    clicks: int,
    unique_authenticated_users: int = 0,
    unique_anonymous_sessions: int = 0,
    unique_ads: int | None = None,
    candidate_ads: int | None = None,
) -> dict:
    result = {
        "impressions": impressions,
        "clicks": clicks,
        "ctr": round(clicks / impressions * 100, 2) if impressions else 0,
        "ctr_confidence_interval_95": _ctr_interval(clicks, impressions),
        "metric_population": "attributed",
    }
    if dimension == "model_version":
        result.update(model_name=key[0], model_version=key[1])
    elif dimension == "experiment":
        result.update(experiment_id=key[0], experiment_variant=key[1])
    elif dimension == "placement":
        result["placement"] = key[0]
    elif dimension == "actor_type":
        result["actor_type"] = key[0]
    elif dimension == "campaign":
        result.update(campaign_id=key[0], campaign_name=key[1])
    elif dimension == "daily":
        result["date"] = key[0]
    if dimension == "experiment":
        result.update(
            unique_authenticated_users=unique_authenticated_users,
            unique_anonymous_sessions=unique_anonymous_sessions,
            unique_ads=unique_ads or 0,
            candidate_coverage=(
                round((unique_ads or 0) / candidate_ads, 4)
                if candidate_ads
                else 0
            ),
            recommendation_diversity=(
                round((unique_ads or 0) / impressions, 4) if impressions else 0
            ),
        )
    return result


def _group_unique_actors(db: Session, start, end):
    decision = models.RecommendationDecision
    impression = models.AdImpression
    columns = _dimension_columns(
        "experiment", impression.timestamp, dialect_name=db.get_bind().dialect.name
    )
    query = (
        db.query(
            *columns,
            func.count(func.distinct(case((decision.user_id.isnot(None), decision.user_id)))),
            func.count(func.distinct(case((decision.user_id.is_(None), decision.anonymous_session_id)))),
        )
        .select_from(impression)
        .join(decision, _valid_impression_predicate())
        .filter(impression.timestamp.isnot(None))
    )
    if start is not None:
        query = query.filter(impression.timestamp >= start)
    if end is not None:
        query = query.filter(impression.timestamp < end)
    return query.group_by(*columns).all()


def _group_candidate_metrics(db: Session, start, end):
    decision = models.RecommendationDecision
    impression = models.AdImpression
    rows = (
        db.query(
            decision.experiment_id,
            decision.experiment_variant,
            decision.ad_id,
            decision.candidate_set_snapshot,
        )
        .join(impression, _valid_impression_predicate())
        .filter(impression.timestamp.isnot(None))
    )
    if start is not None:
        rows = rows.filter(impression.timestamp >= start)
    if end is not None:
        rows = rows.filter(impression.timestamp < end)
    metrics = {}
    for experiment_id, variant, selected_ad_id, snapshot in rows.all():
        key = (experiment_id, variant)
        state = metrics.setdefault(key, {"selected": set(), "candidates": set()})
        state["selected"].add(selected_ad_id)
        if isinstance(snapshot, dict):
            state["candidates"].update(snapshot.get("eligible_candidate_ids", []))
    return metrics


def _breakdown(
    db: Session,
    dimension: str,
    start: datetime | None,
    end: datetime | None,
) -> list[dict]:
    impression_columns, impression_rows = _group_impressions(db, dimension, start, end)
    click_columns, click_rows = _group_clicks(db, dimension, start, end)
    column_count = len(impression_columns)
    totals: dict[tuple, list[int]] = {}
    for row in impression_rows:
        key = _row_key(row, column_count)
        totals.setdefault(key, [0, 0])[0] = row[column_count]
    for row in click_rows:
        key = _row_key(row, len(click_columns))
        totals.setdefault(key, [0, 0])[1] = row[len(click_columns)]
    actor_totals = {}
    candidate_totals = {}
    if dimension == "experiment":
        for row in _group_unique_actors(db, start, end):
            actor_totals[_row_key(row, 2)] = (row[2], row[3])
        candidate_totals = _group_candidate_metrics(db, start, end)
    return [
        _format_row(
            dimension,
            key,
            values[0],
            values[1],
            *(actor_totals.get(key, (0, 0))),
            len(candidate_totals.get(key, {}).get("selected", set()))
            if dimension == "experiment"
            else None,
            len(candidate_totals.get(key, {}).get("candidates", set()))
            if dimension == "experiment"
            else None,
        )
        for key, values in totals.items()
    ]


def recommendation_evaluation_breakdowns(
    db: Session,
    *,
    start_date: date | None = None,
    end_date: date | None = None,
) -> dict:
    """Return attributed event-date breakdowns for recommendation evaluation."""
    start, end = _date_bounds(start_date, end_date)
    return {
        "metric_population": "attributed",
        "date_filter": {
            "start_date": start_date.isoformat() if start_date else None,
            "end_date": end_date.isoformat() if end_date else None,
            "timestamp_basis": "impression timestamp for impressions and interaction timestamp for clicks",
        },
        "model_version": _breakdown(db, "model_version", start, end),
        "experiment": _breakdown(db, "experiment", start, end),
        "placement": _breakdown(db, "placement", start, end),
        "actor_type": _breakdown(db, "actor_type", start, end),
        "campaign": _breakdown(db, "campaign", start, end),
        "daily": _breakdown(db, "daily", start, end),
    }
