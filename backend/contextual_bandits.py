"""Persistent disjoint linear contextual bandits.

The implementation deliberately uses small pure-Python matrix operations so
the production dependency set remains unchanged. LinUCB uses the standard
upper-confidence score. Contextual Thompson Sampling samples a parameter
vector from a Gaussian posterior. Its sampled score is diagnostic state, not
an exact propensity.
"""

from __future__ import annotations

import math
import random
from datetime import UTC, datetime, timedelta

import models
from contextual_features import FEATURE_NAMES, FEATURE_SCHEMA_VERSION, build_feature_vector
from evaluation_analytics import _valid_click_predicate, _valid_impression_predicate
from sqlalchemy.exc import IntegrityError


def _identity(size: int, value: float = 1.0) -> list[list[float]]:
    return [[value if row == col else 0.0 for col in range(size)] for row in range(size)]


def _zeros(size: int) -> list[float]:
    return [0.0] * size


def _mat_vec(matrix: list[list[float]], vector: list[float]) -> list[float]:
    return [sum(row[col] * vector[col] for col in range(len(vector))) for row in matrix]


def _dot(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right))


def _outer_add(matrix: list[list[float]], vector: list[float], scale: float = 1.0) -> None:
    for row in range(len(vector)):
        for col in range(len(vector)):
            matrix[row][col] += scale * vector[row] * vector[col]


def _invert(matrix: list[list[float]]) -> list[list[float]]:
    """Gauss-Jordan inversion with pivoting and a clear singularity error."""
    size = len(matrix)
    augmented = [list(row) + identity_row for row, identity_row in zip(matrix, _identity(size))]
    for col in range(size):
        pivot = max(range(col, size), key=lambda row: abs(augmented[row][col]))
        if abs(augmented[pivot][col]) < 1e-12:
            raise ValueError("contextual state matrix is singular")
        augmented[col], augmented[pivot] = augmented[pivot], augmented[col]
        divisor = augmented[col][col]
        augmented[col] = [value / divisor for value in augmented[col]]
        for row in range(size):
            if row == col:
                continue
            factor = augmented[row][col]
            if factor:
                augmented[row] = [
                    left - factor * right
                    for left, right in zip(augmented[row], augmented[col])
                ]
    return [row[size:] for row in augmented]


def _normal_sample(rng: random.Random) -> float:
    return rng.gauss(0.0, 1.0)


class ContextualBandit:
    model_name = "contextual"

    def __init__(self, db, *, model_name: str, model_version: str, configuration: dict | None = None, rng=None):
        self.db = db
        self.model_name = model_name
        self.model_version = model_version
        self.configuration = configuration or {}
        self.rng = rng or random
        self.regularization = float(self.configuration.get("regularization", 1.0))
        if not math.isfinite(self.regularization) or self.regularization <= 0:
            raise ValueError("regularization must be a positive finite number")
        self.dimension = 16
        self._states: dict[int, models.ContextualBanditState] = {}

    def _state(self, ad_id: int) -> models.ContextualBanditState:
        if ad_id in self._states:
            return self._states[ad_id]
        state = (
            self.db.query(models.ContextualBanditState)
            .filter_by(model_name=self.model_name, model_version=self.model_version, ad_id=ad_id)
            .one_or_none()
        )
        if state is None:
            state = models.ContextualBanditState(
                model_name=self.model_name,
                model_version=self.model_version,
                ad_id=ad_id,
                feature_dimension=self.dimension,
                regularization=self.regularization,
                a_matrix=_identity(self.dimension, self.regularization),
                b_vector=_zeros(self.dimension),
            )
            try:
                with self.db.begin_nested():
                    self.db.add(state)
                    self.db.flush()
            except IntegrityError:
                state = (
                    self.db.query(models.ContextualBanditState)
                    .filter_by(model_name=self.model_name, model_version=self.model_version, ad_id=ad_id)
                    .one()
                )
        self._states[ad_id] = state
        return state

    def _parameters(self, state):
        matrix = [[float(value) for value in row] for row in state.a_matrix]
        vector = [float(value) for value in state.b_vector]
        inverse = _invert(matrix)
        return inverse, _mat_vec(inverse, vector)

    def _score(self, ad, vector, state):
        inverse, theta = self._parameters(state)
        return theta, inverse

    def select(self, ads: list[models.Ad], *, context_builder) -> tuple[models.Ad, dict]:
        scored = []
        for ad in ads:
            vector = context_builder(ad)
            state = self._state(ad.id)
            theta, inverse = self._score(ad, vector, state)
            scored.append((ad, vector, state, theta, inverse))
        if self.model_name == "linucb":
            alpha = float(self.configuration.get("alpha", 1.0))
            if not math.isfinite(alpha) or alpha < 0:
                raise ValueError("alpha must be a finite non-negative number")
            values = [(item[0], item[1], item[2], _dot(item[3], item[1]) + alpha * math.sqrt(max(0.0, _dot(item[1], _mat_vec(item[4], item[1]))))) for item in scored]
            selected, vector, state, score = max(values, key=lambda item: (item[3], -ads.index(item[0])))
            states = [
                {"ad_id": ad.id, "score": score_value, "feature_vector": candidate_vector}
                for (ad, candidate_vector, _state, _theta, _inverse), (_, _, _, score_value) in zip(scored, values)
            ]
            return selected, {
                "candidate_states": states,
                "selected_ad_id": selected.id,
                "feature_vector": vector,
                "feature_names": list(FEATURE_NAMES),
                "feature_schema_version": FEATURE_SCHEMA_VERSION,
                "alpha": alpha,
                "regularization": self.regularization,
                "propensity": 1.0,
                "propensity_status": "deterministic_selection",
            }
        noise = float(self.configuration.get("posterior_noise", 1.0))
        if not math.isfinite(noise) or noise < 0:
            raise ValueError("posterior_noise must be a finite non-negative number")
        sampled = []
        for ad, vector, state, mean, inverse in scored:
            covariance_scale = math.sqrt(noise) if noise else 0.0
            # A diagonal approximation is not used: sample with a Cholesky
            # factor computed from the full posterior covariance.
            theta = _sample_gaussian(mean, inverse, covariance_scale, self.rng)
            sampled.append((ad, vector, theta, _dot(theta, vector)))
        selected, vector, _theta, score = max(sampled, key=lambda item: (item[3], -ads.index(item[0])))
        return selected, {
            "candidate_states": [
                {"ad_id": ad.id, "sampled_score": value, "feature_vector": candidate_vector}
                for ad, candidate_vector, _theta, value in sampled
            ],
            "selected_ad_id": selected.id,
            "feature_vector": vector,
            "feature_names": list(FEATURE_NAMES),
            "feature_schema_version": FEATURE_SCHEMA_VERSION,
            "posterior_noise": noise,
            "regularization": self.regularization,
            "propensity": None,
            "propensity_status": "not_recorded_contextual_sampling_probability",
        }

    def update(self, ad_id: int, feature: list[float], reward: float) -> None:
        """Apply one already-validated reward to the in-memory/session state.

        Production callers should use ``update_from_feedback`` so attribution,
        maturation, and idempotency are enforced before this operation.
        """
        if len(feature) != self.dimension or reward not in (0, 1):
            raise ValueError("contextual feedback has an invalid shape or reward")
        state = self._state(ad_id)
        matrix = [[float(value) for value in row] for row in state.a_matrix]
        vector = [float(value) for value in state.b_vector]
        _outer_add(matrix, feature)
        for index, value in enumerate(feature):
            vector[index] += reward * value
        state.a_matrix = matrix
        state.b_vector = vector
        state.update_count += 1


def _sample_gaussian(mean, covariance, scale, rng):
    size = len(mean)
    lower = [[0.0] * size for _ in range(size)]
    for row in range(size):
        for col in range(row + 1):
            value = covariance[row][col] - sum(lower[row][k] * lower[col][k] for k in range(col))
            if row == col:
                lower[row][col] = math.sqrt(max(value, 1e-12))
            else:
                lower[row][col] = value / lower[col][col]
    noise = [_normal_sample(rng) for _ in range(size)]
    return [mean[row] + scale * sum(lower[row][col] * noise[col] for col in range(row + 1)) for row in range(size)]


def update_from_feedback(db, *, now: datetime | None = None, maturation_hours: int = 24) -> int:
    """Apply each matured, valid contextual impression exactly once."""
    now = now or datetime.now(UTC)
    cutoff = now - timedelta(hours=maturation_hours)
    rows = (
        db.query(models.AdImpression, models.RecommendationDecision)
        .join(models.RecommendationDecision, _valid_impression_predicate())
        .filter(models.AdImpression.timestamp.isnot(None), models.AdImpression.timestamp <= cutoff)
        .all()
    )
    processed = 0
    for impression, decision in rows:
        if decision.model_name not in {"linucb", "contextual_thompson_sampling"}:
            continue
        if db.query(models.ContextualFeedback).filter_by(impression_id=impression.impression_id).first():
            continue
        context = decision.context_snapshot or {}
        feature = context.get("feature_vector")
        if not isinstance(feature, list) or len(feature) != 16:
            continue
        clicked = (
            db.query(models.Interaction.id)
            .join(models.AdImpression, models.AdImpression.impression_id == models.Interaction.impression_id)
            .join(models.RecommendationDecision, _valid_click_predicate())
            .filter(
                _valid_click_predicate(),
                models.Interaction.impression_id == impression.impression_id,
            )
            .first()
            is not None
        )
        state = (
            db.query(models.ContextualBanditState)
            .filter_by(model_name=decision.model_name, model_version=decision.model_version, ad_id=decision.ad_id)
            .with_for_update()
            .one_or_none()
        )
        if state is None:
            continue
        try:
            with db.begin_nested():
                matrix = [[float(value) for value in row] for row in state.a_matrix]
                vector = [float(value) for value in state.b_vector]
                _outer_add(matrix, feature)
                for index, value in enumerate(feature):
                    vector[index] += (1.0 if clicked else 0.0) * value
                state.a_matrix = matrix
                state.b_vector = vector
                state.update_count += 1
                db.add(models.ContextualFeedback(
                    impression_id=impression.impression_id,
                    model_name=decision.model_name,
                    model_version=decision.model_version,
                    reward=1.0 if clicked else 0.0,
                ))
                db.flush()
                processed += 1
        except IntegrityError:
            # Another worker won the unique impression claim. The savepoint
            # rollback also removes this worker's state update.
            continue
    if processed:
        db.commit()
    return processed
