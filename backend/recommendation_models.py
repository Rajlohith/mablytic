"""Selectable recommendation policies used by experiments.

The Thompson Sampling branch delegates to the existing bandit implementation.
The other policies use the same interaction counts and candidate list but do
not alter eligibility or preference filtering.
"""

import math
import random


SUPPORTED_MODELS = {
    "thompson_sampling",
    "epsilon_greedy",
    "ucb",
    "linucb",
    "contextual_thompson_sampling",
}


def _candidate_stats(ads, bandit):
    return [
        {
            "ad_id": ad.id,
            "views": views,
            "clicks": clicks,
            "ctr": clicks / views if views else 0.0,
        }
        for ad in ads
        for views, clicks in [bandit.get_ad_stats(ad)]
    ]


def _thompson(ads, bandit):
    candidate_states = []
    for ad in ads:
        alpha, beta = bandit.beta_parameters(ad)
        candidate_states.append({"ad_id": ad.id, "alpha": alpha, "beta": beta})
    selected = bandit.choose(ads)
    return selected, {
        "candidate_states": candidate_states,
        "selected_ad_id": selected.id,
        "propensity": None,
        "propensity_status": "not_recorded",
    }


def _epsilon_greedy(ads, bandit, configuration):
    epsilon = float((configuration or {}).get("epsilon", 0.1))
    if not 0 <= epsilon <= 1:
        raise ValueError("epsilon must be between 0 and 1")
    states = _candidate_stats(ads, bandit)
    best = max(state["ctr"] for state in states)
    best_ad = next(ad for ad, state in zip(ads, states) if state["ctr"] == best)
    exploring = random.random() < epsilon
    selected = random.choice(ads) if exploring else best_ad
    probability = epsilon / len(ads)
    if selected.id == best_ad.id:
        probability += 1 - epsilon
    return selected, {
        "candidate_states": states,
        "selected_ad_id": selected.id,
        "epsilon": epsilon,
        "mode": "exploration" if exploring else "exploitation",
        "propensity": probability,
        "propensity_status": "exact_policy_probability",
    }


def _ucb(ads, bandit, configuration):
    states = _candidate_stats(ads, bandit)
    total_views = sum(state["views"] for state in states)
    for state in states:
        if state["views"] == 0:
            state["ucb_score"] = "infinity"
        else:
            state["ucb_score"] = state["ctr"] + math.sqrt(
                2 * math.log(max(total_views, 1)) / state["views"]
            )
    best_score = max(
        float("inf") if state["ucb_score"] == "infinity" else state["ucb_score"]
        for state in states
    )
    selected = next(
        ad
        for ad, state in zip(ads, states)
        if (
            float("inf") if state["ucb_score"] == "infinity" else state["ucb_score"]
        )
        == best_score
    )
    return selected, {
        "candidate_states": states,
        "selected_ad_id": selected.id,
        "tie_breaking": "deterministic_candidate_order",
        "propensity": 1.0,
        "propensity_status": "deterministic_selection",
    }


def select_ad(model_name, ads, bandit, configuration=None):
    """Select one ad and return model-specific state without changing pools."""
    if not ads:
        raise ValueError("Cannot select from an empty candidate list")
    if model_name == "thompson_sampling":
        return _thompson(ads, bandit)
    if model_name == "epsilon_greedy":
        return _epsilon_greedy(ads, bandit, configuration)
    if model_name == "ucb":
        return _ucb(ads, bandit, configuration)
    if model_name in {"linucb", "contextual_thompson_sampling"}:
        from contextual_bandits import ContextualBandit
        from contextual_features import build_feature_vector

        configuration = dict(configuration or {})
        request_context = configuration.pop("__context", {})
        position = int(configuration.pop("__context_position", 0))
        preferences = request_context.get("preferences", ())
        placement = request_context.get("placement", "any")
        authenticated = bool(request_context.get("authenticated", False))
        article_category = request_context.get("article_category")
        builder = lambda ad: build_feature_vector(
            ad=ad,
            placement=placement,
            position=position,
            preferences=preferences,
            authenticated=authenticated,
            article_category=article_category,
        )
        model = ContextualBandit(
            bandit.db,
            model_name=model_name,
            model_version=str(request_context.get("model_version", "1")),
            configuration=configuration,
        )
        return model.select(ads, context_builder=builder)
    raise ValueError(f"Unsupported recommendation model: {model_name}")
