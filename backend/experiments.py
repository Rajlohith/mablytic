"""Experiment validation and deterministic assignment helpers."""

import hashlib
import hmac
from dataclasses import dataclass
from datetime import UTC, datetime

import models
from auth import JWT_SECRET
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

EXPERIMENT_STATUSES = {"scheduled", "active", "paused", "completed"}
ASSIGNMENT_SCOPES = {"actor", "placement"}
SUPPORTED_MODELS = {"thompson_sampling", "epsilon_greedy", "ucb"}
_EXPERIMENT_CACHE: dict[object, list[models.Experiment]] = {}


@dataclass(frozen=True)
class Assignment:
    experiment_id: str | None
    variant_id: str | None
    model_name: str
    model_version: str
    configuration: dict


def validate_experiment_config(status, assignment_scope, start_date, end_date, variants):
    if status not in EXPERIMENT_STATUSES:
        raise ValueError("status must be scheduled, active, paused, or completed")
    if assignment_scope not in ASSIGNMENT_SCOPES:
        raise ValueError("assignment_scope must be actor or placement")
    if start_date and end_date and end_date < start_date:
        raise ValueError("end_date must be on or after start_date")
    if not variants:
        raise ValueError("at least one experiment variant is required")
    total = 0.0
    seen = set()
    for variant in variants:
        variant_id = variant["variant_id"]
        if not variant_id or variant_id in seen:
            raise ValueError("variant IDs must be non-empty and unique")
        seen.add(variant_id)
        if variant["model_name"] not in SUPPORTED_MODELS:
            raise ValueError("variant model is not supported")
        configuration = variant.get("configuration") or {}
        if variant["model_name"] == "epsilon_greedy":
            epsilon = float(configuration.get("epsilon", 0.1))
            if not 0 <= epsilon <= 1:
                raise ValueError("epsilon must be between 0 and 1")
        allocation = float(variant["allocation"])
        if allocation < 0 or allocation > 100:
            raise ValueError("variant allocation must be between 0 and 100")
        total += allocation
    if abs(total - 100.0) > 1e-6:
        raise ValueError("variant allocations must total 100")


def _bucket(actor_key: str, experiment_id: str) -> float:
    payload = f"{actor_key}:{experiment_id}".encode("utf-8")
    digest = hmac.new(JWT_SECRET.encode("utf-8"), payload, hashlib.sha256).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 * 100


def refresh_experiment_cache(db):
    """Load active experiments once per engine; called at startup and after admin changes."""
    key = db.get_bind()
    _EXPERIMENT_CACHE[key] = (
        db.query(models.Experiment)
        .options(joinedload(models.Experiment.variants))
        .filter(models.Experiment.status == "active")
        .order_by(models.Experiment.id)
        .all()
    )
    return _EXPERIMENT_CACHE[key]


def _active_experiment(experiments, now: datetime):
    for experiment in experiments:
        if experiment.start_date and _utc(experiment.start_date) > now:
            continue
        if experiment.end_date and _utc(experiment.end_date) < now:
            continue
        return experiment
    return None


def _utc(value):
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def assignment_for(db, *, user_id, anonymous_session_id, placement, now=None):
    """Return a stable assignment, or baseline Thompson Sampling metadata."""
    now = now or datetime.now(UTC)
    experiments = _EXPERIMENT_CACHE.get(db.get_bind(), ())
    experiment = _active_experiment(experiments, now)
    if experiment is None:
        return Assignment(None, None, "thompson_sampling", "1", {})
    if user_id is not None:
        actor_key = f"user:{user_id}"
    elif anonymous_session_id:
        actor_key = f"session:{anonymous_session_id}"
    else:
        return Assignment(None, None, "thompson_sampling", "1", {})
    if experiment.assignment_scope == "placement":
        actor_key = f"{actor_key}:placement:{placement}"
        assignment_placement = placement
    else:
        assignment_placement = ""
    actor_key_hash = hashlib.sha256(actor_key.encode("utf-8")).hexdigest()
    existing = (
        db.query(models.ExperimentAssignment)
        .filter_by(
            experiment_id=experiment.id,
            actor_key_hash=actor_key_hash,
            placement=assignment_placement,
        )
        .first()
    )
    if existing:
        variant = next(
            variant for variant in experiment.variants if variant.variant_id == existing.variant_id
        )
        return Assignment(
            experiment.experiment_id,
            variant.variant_id,
            variant.model_name,
            variant.model_version,
            variant.configuration or {},
        )
    bucket = _bucket(actor_key, experiment.experiment_id)
    cursor = 0.0
    for variant in experiment.variants:
        cursor += variant.allocation
        if bucket < cursor:
            assignment = Assignment(
                experiment.experiment_id,
                variant.variant_id,
                variant.model_name,
                variant.model_version,
                variant.configuration or {},
            )
            _persist_assignment(db, experiment, actor_key_hash, assignment_placement, assignment.variant_id)
            return assignment
    variant = experiment.variants[-1]
    assignment = Assignment(
        experiment.experiment_id,
        variant.variant_id,
        variant.model_name,
        variant.model_version,
        variant.configuration or {},
    )
    _persist_assignment(db, experiment, actor_key_hash, assignment_placement, assignment.variant_id)
    return assignment


def _persist_assignment(db, experiment, actor_key_hash, placement, variant_id):
    assignment = models.ExperimentAssignment(
        experiment_id=experiment.id,
        actor_key_hash=actor_key_hash,
        placement=placement,
        variant_id=variant_id,
    )
    db.add(assignment)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
