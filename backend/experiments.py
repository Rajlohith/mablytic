"""Experiment validation and deterministic assignment helpers."""

import hashlib
import hmac
import math
from dataclasses import dataclass
from datetime import UTC, datetime

import models
from auth import JWT_SECRET
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

EXPERIMENT_STATUSES = {"scheduled", "active", "paused", "completed"}
ASSIGNMENT_SCOPES = {"actor", "placement"}
SUPPORTED_MODELS = {
    "thompson_sampling",
    "epsilon_greedy",
    "ucb",
    "linucb",
    "contextual_thompson_sampling",
}
EXPERIMENT_TRANSITIONS = {
    "scheduled": {"scheduled", "active", "paused", "completed"},
    "active": {"active", "paused", "completed"},
    "paused": {"paused", "active", "completed"},
    "completed": {"completed"},
}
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
    if status == "active" and end_date and _utc(end_date) <= datetime.now(UTC):
        raise ValueError("an expired experiment cannot be active")
    if not variants:
        raise ValueError("at least one experiment variant is required")
    total = 0.0
    seen = set()
    for variant in variants:
        variant_id = variant["variant_id"]
        if (
            not isinstance(variant_id, str)
            or not variant_id.strip()
            or variant_id != variant_id.strip()
            or variant_id in seen
        ):
            raise ValueError("variant IDs must be non-empty and unique")
        seen.add(variant_id)
        if variant["model_name"] not in SUPPORTED_MODELS:
            raise ValueError("variant model is not supported")
        configuration = variant.get("configuration") or {}
        if not isinstance(configuration, dict):
            raise ValueError("variant configuration must be an object")
        if variant["model_name"] == "epsilon_greedy":
            try:
                epsilon = float(configuration.get("epsilon", 0.1))
            except (TypeError, ValueError) as exc:
                raise ValueError("epsilon must be a finite number between 0 and 1") from exc
            if not math.isfinite(epsilon) or not 0 <= epsilon <= 1:
                raise ValueError("epsilon must be between 0 and 1")
        if variant["model_name"] == "linucb":
            _validate_positive_parameter(configuration, "regularization")
            _validate_nonnegative_parameter(configuration, "alpha")
        if variant["model_name"] == "contextual_thompson_sampling":
            _validate_positive_parameter(configuration, "regularization")
            _validate_nonnegative_parameter(configuration, "posterior_noise")
        try:
            allocation = float(variant["allocation"])
        except (TypeError, ValueError) as exc:
            raise ValueError("variant allocation must be a finite number") from exc
        if not math.isfinite(allocation) or allocation < 0 or allocation > 100:
            raise ValueError("variant allocation must be between 0 and 100")
        total += allocation
    if abs(total - 100.0) > 1e-6:
        raise ValueError("variant allocations must total 100")


def validate_experiment_transition(current_status: str, next_status: str) -> None:
    if next_status not in EXPERIMENT_STATUSES:
        raise ValueError("status must be scheduled, active, paused, or completed")
    if next_status not in EXPERIMENT_TRANSITIONS.get(current_status, set()):
        raise ValueError(f"cannot transition experiment from {current_status} to {next_status}")


def _validate_positive_parameter(configuration, name):
    try:
        value = float(configuration.get(name, 1.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive finite number") from exc
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be a positive finite number")


def _validate_nonnegative_parameter(configuration, name):
    try:
        value = float(configuration.get(name, 1.0))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a finite non-negative number") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a finite non-negative number")


def _bucket(actor_key: str, experiment_id: str) -> float:
    payload = f"{actor_key}:{experiment_id}".encode("utf-8")
    digest = hmac.new(JWT_SECRET.encode("utf-8"), payload, hashlib.sha256).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 * 100


def refresh_experiment_cache(db):
    """Load active experiments once per engine; called at startup and after admin changes."""
    key = db.get_bind()
    configured = (
        db.query(models.Experiment)
        .options(joinedload(models.Experiment.variants))
        .filter(models.Experiment.status == "active")
        .order_by(models.Experiment.id)
        .all()
    )
    usable = []
    for experiment in configured:
        try:
            validate_experiment_config(
                experiment.status,
                experiment.assignment_scope,
                experiment.start_date,
                experiment.end_date,
                [
                    {
                        "variant_id": variant.variant_id,
                        "allocation": variant.allocation,
                        "model_name": variant.model_name,
                        "model_version": variant.model_version,
                        "configuration": variant.configuration or {},
                    }
                    for variant in experiment.variants
                ],
            )
        except (TypeError, ValueError):
            # A malformed persisted experiment must never break ad delivery;
            # it is omitted and the caller falls back to baseline TS.
            continue
        usable.append(experiment)
    _EXPERIMENT_CACHE[key] = usable
    return _EXPERIMENT_CACHE[key]


def _active_experiment(experiments, now: datetime):
    for experiment in experiments:
        if experiment.start_date and _utc(experiment.start_date) > now:
            continue
        if experiment.end_date and _utc(experiment.end_date) <= now:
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
    if user_id is None and not anonymous_session_id:
        return Assignment(None, None, "thompson_sampling", "1", {})
    assignment_placement = placement if experiment.assignment_scope == "placement" else ""
    def actor_hash(prefix: str, value: object) -> str:
        actor_key = f"{prefix}:{value}"
        if experiment.assignment_scope == "placement":
            actor_key = f"{actor_key}:placement:{placement}"
        return hashlib.sha256(actor_key.encode("utf-8")).hexdigest()

    user_hash = actor_hash("user", user_id) if user_id is not None else None
    anonymous_hash = actor_hash("session", anonymous_session_id) if anonymous_session_id else None
    existing = None
    # A pre-login anonymous assignment is adopted once, then copied to the
    # authenticated actor key. If a user assignment already exists, it wins
    # and remains stable; no request silently changes an established variant.
    for candidate_hash in (user_hash, anonymous_hash):
        if candidate_hash is None:
            continue
        existing = _find_assignment(db, experiment.id, candidate_hash, assignment_placement)
        if existing is not None:
            break
    if existing:
        variant = next((item for item in experiment.variants if item.variant_id == existing.variant_id), None)
        if variant is None:
            return Assignment(None, None, "thompson_sampling", "1", {})
        if user_hash and existing.actor_key_hash != user_hash:
            existing = _persist_assignment(
                db, experiment, user_hash, assignment_placement, existing.variant_id
            )
            variant = next(
                (item for item in experiment.variants if item.variant_id == existing.variant_id),
                None,
            )
            if variant is None:
                return Assignment(None, None, "thompson_sampling", "1", {})
        return Assignment(
            experiment.experiment_id,
            variant.variant_id,
            variant.model_name,
            variant.model_version,
            variant.configuration or {},
        )
    actor_key = f"user:{user_id}" if user_id is not None else f"session:{anonymous_session_id}"
    if experiment.assignment_scope == "placement":
        actor_key = f"{actor_key}:placement:{placement}"
    actor_key_hash = user_hash or anonymous_hash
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
            persisted = _persist_assignment(
                db, experiment, actor_key_hash, assignment_placement, assignment.variant_id
            )
            variant = next(item for item in experiment.variants if item.variant_id == persisted.variant_id)
            return Assignment(
                experiment.experiment_id,
                variant.variant_id,
                variant.model_name,
                variant.model_version,
                variant.configuration or {},
            )
    variant = experiment.variants[-1]
    assignment = Assignment(
        experiment.experiment_id,
        variant.variant_id,
        variant.model_name,
        variant.model_version,
        variant.configuration or {},
    )
    persisted = _persist_assignment(
        db, experiment, actor_key_hash, assignment_placement, assignment.variant_id
    )
    variant = next(item for item in experiment.variants if item.variant_id == persisted.variant_id)
    return Assignment(
        experiment.experiment_id,
        variant.variant_id,
        variant.model_name,
        variant.model_version,
        variant.configuration or {},
    )


def _find_assignment(db, experiment_id, actor_key_hash, placement):
    return (
        db.query(models.ExperimentAssignment)
        .filter_by(
            experiment_id=experiment_id,
            actor_key_hash=actor_key_hash,
            placement=placement,
        )
        .first()
    )


def _persist_assignment(db, experiment, actor_key_hash, placement, variant_id):
    existing = _find_assignment(db, experiment.id, actor_key_hash, placement)
    if existing is not None:
        return existing
    assignment = models.ExperimentAssignment(
        experiment_id=experiment.id,
        actor_key_hash=actor_key_hash,
        placement=placement,
        variant_id=variant_id,
    )
    db.add(assignment)
    try:
        # A savepoint limits a uniqueness race to this insert and leaves any
        # request-local work in the SQLAlchemy session usable.
        with db.begin_nested():
            db.add(assignment)
            db.flush()
    except IntegrityError:
        db.rollback()
        assignment = _find_assignment(db, experiment.id, actor_key_hash, placement)
        if assignment is None:
            raise
    return assignment
