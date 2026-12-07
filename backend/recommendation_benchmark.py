"""Reproducible offline benchmarks for the recommendation policies.

This module is deliberately separate from request-time recommendation code. It
uses the production ``recommendation_models.select_ad`` dispatcher and the
production ``ThompsonSamplingBandit`` state/update semantics, while replacing
the database with an in-memory reward environment.

Run from ``backend/`` with ``python run_recommendation_benchmark.py``. The
results are synthetic measurements and must not be interpreted as production
recommendation performance.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import random
import statistics
import time
from dataclasses import dataclass, field
from itertools import combinations
from pathlib import Path
from typing import Callable, Iterable
from xml.sax.saxutils import escape

from ad_serving import ThompsonSamplingBandit
from recommendation_models import select_ad


AlgorithmName = str
RewardFunction = Callable[[int, int, int], float]


@dataclass(frozen=True)
class BenchmarkConfig:
    """Configuration shared by all runs in one benchmark invocation."""

    num_ads: int = 10
    rounds: int = 500
    users: int = 1
    runs: int = 5
    seed: int = 1729
    epsilon: float = 0.1
    candidate_set_size: int | None = None
    epsilon_values: tuple[float, ...] = (0.01, 0.05, 0.1, 0.2, 0.4)
    ucb_exploration_values: tuple[float, ...] = (0.5, 1.0, 2.0, 3.0)

    def validate(self) -> None:
        if self.num_ads < 2:
            raise ValueError("num_ads must be at least 2")
        if self.rounds < 1 or self.users < 1 or self.runs < 1:
            raise ValueError("rounds, users, and runs must be positive")
        if not 0 <= self.epsilon <= 1:
            raise ValueError("epsilon must be between 0 and 1")
        if not self.epsilon_values or any(not 0 <= value <= 1 for value in self.epsilon_values):
            raise ValueError("epsilon_values must contain values between 0 and 1")
        if not self.ucb_exploration_values or any(value < 0 for value in self.ucb_exploration_values):
            raise ValueError("ucb_exploration_values must be non-negative")
        if self.candidate_set_size is not None and not 2 <= self.candidate_set_size <= self.num_ads:
            raise ValueError("candidate_set_size must be between 2 and num_ads")


@dataclass(frozen=True)
class Scenario:
    """Synthetic environment definition.

    ``reward_probability`` is evaluated only for the current round and action;
    it is never passed to a policy. ``candidate_schedule`` is generated once
    per run and shared by every algorithm in that run.
    """

    name: str
    description: str
    reward_probability: RewardFunction
    base_probabilities: tuple[float, ...]
    candidate_set_size: int | None = None


@dataclass
class RunResult:
    algorithm: AlgorithmName
    scenario: str
    run: int
    seed: int
    rounds: int
    users: int
    total_selections: int
    total_clicks: int
    simulated_ctr: float
    cumulative_reward: int
    cumulative_expected_regret: float
    coverage: float
    exploration_rate: float
    execution_seconds: float
    convergence_round: int | None
    selection_frequency: dict[str, int]
    round_metrics: list[dict[str, float | int]] = field(default_factory=list)
    parameter_label: str = "default"

    def summary_dict(self) -> dict:
        return {
            "algorithm": self.algorithm,
            "scenario": self.scenario,
            "run": self.run,
            "seed": self.seed,
            "parameter_label": self.parameter_label,
            "rounds": self.rounds,
            "users": self.users,
            "total_selections": self.total_selections,
            "total_clicks": self.total_clicks,
            "simulated_ctr": self.simulated_ctr,
            "cumulative_reward": self.cumulative_reward,
            "cumulative_expected_regret": self.cumulative_expected_regret,
            "coverage": self.coverage,
            "exploration_rate": self.exploration_rate,
            "execution_seconds": self.execution_seconds,
            "convergence_round": self.convergence_round,
            "selection_frequency": self.selection_frequency,
        }


def _validate_probabilities(probabilities: Iterable[float], num_ads: int) -> tuple[float, ...]:
    values = tuple(float(value) for value in probabilities)
    if len(values) != num_ads:
        raise ValueError("scenario probability count must equal num_ads")
    if any(value < 0 or value > 1 for value in values):
        raise ValueError("reward probabilities must be between 0 and 1")
    return values


def make_scenarios(config: BenchmarkConfig) -> list[Scenario]:
    """Create the required benchmark scenarios for ``config``."""

    n = config.num_ads
    similar = tuple(0.20 + ((index % 5) * 0.01) for index in range(n))
    superior = tuple(0.85 if index == 0 else 0.10 + ((index % 4) * 0.01) for index in range(n))
    stationary = tuple(0.05 + (((index * 17) % 80) / 100) for index in range(n))
    sparse = tuple(0.01 + ((index % 4) * 0.005) for index in range(n))

    def stationary_reward(probabilities: tuple[float, ...]) -> RewardFunction:
        return lambda _round, _user, ad_id: probabilities[ad_id]

    def changing_reward(_round: int, _user: int, ad_id: int) -> float:
        phase = (_round // max(1, config.rounds // 3)) % 3
        if phase == 0:
            return 0.78 if ad_id == 0 else 0.12 + ((ad_id % 3) * 0.01)
        if phase == 1:
            return 0.78 if ad_id == min(1, n - 1) else 0.12 + ((ad_id % 3) * 0.01)
        return 0.78 if ad_id == min(2, n - 1) else 0.12 + ((ad_id % 3) * 0.01)

    scenarios = [
        Scenario("stationary", "Stationary, varied click probabilities.", stationary_reward(stationary), stationary),
        Scenario("similar_probabilities", "Advertisements have similar click probabilities.", stationary_reward(similar), similar),
        Scenario("superior_ad", "One advertisement is clearly superior.", stationary_reward(superior), superior),
        Scenario("changing_performance", "The leading advertisement changes by time phase.", changing_reward, superior),
        Scenario("sparse_feedback", "Low click probabilities and a short feedback horizon.", stationary_reward(sparse), sparse),
    ]
    if n >= 4:
        scenarios.append(
            Scenario(
                "reduced_candidate_sets",
                "Each round exposes a smaller candidate pool.",
                stationary_reward(stationary),
                stationary,
                candidate_set_size=max(2, n // 2),
            )
        )
    return scenarios


def _candidate_schedule(config: BenchmarkConfig, scenario: Scenario, rng: random.Random) -> list[list[int]]:
    size = scenario.candidate_set_size or config.candidate_set_size or config.num_ads
    return [sorted(rng.sample(range(config.num_ads), size)) for _ in range(config.rounds * config.users)]


def _candidate_schedule_for_rounds(config: BenchmarkConfig, scenario: Scenario, rng: random.Random) -> list[list[int]]:
    """Create one candidate list per user-round, independent of policy RNG."""
    return _candidate_schedule(config, scenario, rng)


def _empirical_best(states: dict[int, tuple[int, int]], candidate_ids: list[int]) -> int:
    return max(
        candidate_ids,
        key=lambda ad_id: (
            states[ad_id][1] / states[ad_id][0] if states[ad_id][0] else 0.0,
            -ad_id,
        ),
    )


def _select_ucb_with_exploration(ads: list[_SyntheticAd], bandit: ThompsonSamplingBandit, exploration: float):
    """Benchmark-only UCB sensitivity mirror.

    The production implementation has a fixed ``sqrt(2 * log(T) / n)``
    constant. The default benchmark uses that implementation directly. This
    mirror exists only for non-default sensitivity points and is deliberately
    labeled in output as benchmark sensitivity, never as a production model.
    """
    states = []
    total_views = sum(bandit.get_ad_stats(ad)[0] for ad in ads)
    for ad in ads:
        views, clicks = bandit.get_ad_stats(ad)
        score = float("inf") if views == 0 else clicks / views + math.sqrt(
            exploration * math.log(max(total_views, 1)) / views
        )
        states.append((ad, views, clicks, score))
    best_score = max(item[3] for item in states)
    selected = next(item[0] for item in states if item[3] == best_score)
    return selected, {
        "candidate_states": [
            {
                "ad_id": ad.id,
                "views": views,
                "clicks": clicks,
                "ctr": clicks / views if views else 0.0,
                "ucb_score": "infinity" if score == float("inf") else score,
            }
            for ad, views, clicks, score in states
        ],
        "selected_ad_id": selected.id,
        "tie_breaking": "deterministic_candidate_order",
        "propensity": 1.0,
        "propensity_status": "deterministic_selection",
        "benchmark_sensitivity": True,
    }


def _convergence_round(round_values: dict[int, tuple[float, float]]) -> int | None:
    """First round whose cumulative expected reward reaches 90% of oracle."""
    selected_total = 0.0
    oracle_total = 0.0
    for round_number in sorted(round_values):
        selected, oracle = round_values[round_number]
        selected_total += selected
        oracle_total += oracle
        if oracle_total and selected_total / oracle_total >= 0.9:
            return round_number
    return None


def run_once(
    config: BenchmarkConfig,
    scenario: Scenario,
    algorithm: AlgorithmName,
    run: int,
    seed: int,
    *,
    parameter_label: str = "default",
    ucb_exploration: float = 2.0,
) -> RunResult:
    """Run one algorithm/scenario pair without exposing future rewards."""
    if algorithm not in {"thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling"}:
        raise ValueError(f"unsupported algorithm: {algorithm}")
    algorithm_rng = random.Random(seed)
    schedule_rng = random.Random(seed ^ 0x5EED5EED)
    candidates_by_round = _candidate_schedule_for_rounds(config, scenario, schedule_rng)
    # Production policy functions use the Python random module. Saving and
    # restoring it prevents a benchmark from altering a caller's RNG state.
    global_state = random.getstate()
    random.setstate(algorithm_rng.getstate())
    bandit = ThompsonSamplingBandit(None)
    stats = {ad_id: (0, 0) for ad_id in range(config.num_ads)}
    bandit._stats = stats  # benchmark adapter for the production bandit class
    frequencies = {str(ad_id): 0 for ad_id in range(config.num_ads)}
    rows: list[dict[str, float | int]] = []
    clicks = 0
    expected_regret = 0.0
    exploration_count = 0
    round_values: dict[int, tuple[float, float]] = {}
    started = time.perf_counter()
    try:
        for index, candidate_ids in enumerate(candidates_by_round):
            round_number = index // config.users
            user_id = index % config.users
            ads = [_SyntheticAd(ad_id) for ad_id in candidate_ids]
            if algorithm == "ucb" and ucb_exploration != 2.0:
                selected, state = _select_ucb_with_exploration(ads, bandit, ucb_exploration)
            elif algorithm in {"linucb", "contextual_thompson_sampling"}:
                # Contextual benchmark runs use the production contextual
                # model with a temporary SQLite state store. Synthetic rewards
                # never enter the production database.
                if "contextual_model" not in locals():
                    from sqlalchemy import create_engine
                    from sqlalchemy.orm import sessionmaker
                    from database import Base
                    from contextual_bandits import ContextualBandit
                    contextual_engine = create_engine("sqlite:///:memory:")
                    Base.metadata.create_all(contextual_engine)
                    contextual_db = sessionmaker(bind=contextual_engine)()
                    contextual_model = ContextualBandit(
                        contextual_db,
                        model_name=algorithm,
                        model_version="benchmark-v1",
                        configuration={"alpha": 1.0, "posterior_noise": 1.0},
                        rng=random.Random(seed),
                    )
                from contextual_features import build_feature_vector
                selected, state = contextual_model.select(
                    ads,
                    context_builder=lambda ad, round_number=round_number, user_id=user_id: build_feature_vector(
                        ad=ad,
                        placement="any",
                        position=0,
                        preferences={"tech"} if user_id % 2 == 0 else {"food"},
                        authenticated=True,
                    ),
                )
            else:
                selected, state = select_ad(
                    algorithm,
                    ads,
                    bandit,
                    {"epsilon": config.epsilon},
                )
            selected_id = selected.id
            probability = max(0.0, min(1.0, scenario.reward_probability(round_number, user_id, selected_id)))
            optimal = max(scenario.reward_probability(round_number, user_id, ad_id) for ad_id in candidate_ids)
            reward = 1 if random.random() < probability else 0
            views, prior_clicks = stats[selected_id]
            stats[selected_id] = (views + 1, prior_clicks + reward)
            if algorithm in {"linucb", "contextual_thompson_sampling"}:
                contextual_model.update(selected_id, state["feature_vector"], reward)
            frequencies[str(selected_id)] += 1
            clicks += reward
            expected_regret += optimal - probability
            previous_selected, previous_optimal = round_values.get(round_number + 1, (0.0, 0.0))
            round_values[round_number + 1] = (
                previous_selected + probability,
                previous_optimal + optimal,
            )
            current_states = state.get("candidate_states", [])
            best_id = _empirical_best(stats, candidate_ids)
            if state.get("mode") == "exploration" or selected_id != best_id:
                exploration_count += 1
            rows.append({
                "round": round_number + 1,
                "user": user_id,
                "selected_ad_id": selected_id,
                "reward": reward,
                "reward_probability": probability,
                "optimal_expected_reward": optimal,
                "cumulative_reward": clicks,
                "cumulative_expected_regret": expected_regret,
                "candidate_count": len(candidate_ids),
                "candidate_state_count": len(current_states),
            })
    finally:
        elapsed = time.perf_counter() - started
        random.setstate(global_state)
        if "contextual_db" in locals():
            contextual_db.close()
            contextual_engine.dispose()
    total = config.rounds * config.users
    return RunResult(
        algorithm=algorithm,
        scenario=scenario.name,
        run=run,
        seed=seed,
        rounds=config.rounds,
        users=config.users,
        total_selections=total,
        total_clicks=clicks,
        simulated_ctr=clicks / total if total else 0.0,
        cumulative_reward=clicks,
        cumulative_expected_regret=expected_regret,
        coverage=sum(value > 0 for value in frequencies.values()) / config.num_ads,
        exploration_rate=exploration_count / total if total else 0.0,
        execution_seconds=elapsed,
        convergence_round=_convergence_round(round_values),
        selection_frequency=frequencies,
        round_metrics=rows,
        parameter_label=parameter_label,
    )


@dataclass(frozen=True)
class _SyntheticAd:
    id: int

    @property
    def category(self) -> str:
        return "tech" if self.id % 2 == 0 else "food"

    placement = "any"
    campaign_id = None


def _mean_std_ci(values: list[float]) -> dict[str, float | int | list[float]]:
    """Return a small-sample-aware descriptive 95% t interval."""
    if not values:
        return {"n": 0, "mean": 0.0, "stddev": 0.0, "ci95": [0.0, 0.0]}
    count = len(values)
    average = statistics.mean(values)
    deviation = statistics.stdev(values) if count > 1 else 0.0
    # Student-t critical values for common small samples. At larger n, 1.96
    # is a close approximation and avoids importing a statistics dependency.
    critical = {
        2: 12.706, 3: 4.303, 4: 3.182, 5: 2.776, 6: 2.571,
        7: 2.447, 8: 2.365, 9: 2.306, 10: 2.262, 11: 2.228,
        12: 2.201, 13: 2.179, 14: 2.160, 15: 2.145, 16: 2.131,
        17: 2.120, 18: 2.110, 19: 2.101, 20: 2.093, 21: 2.086,
        22: 2.080, 23: 2.074, 24: 2.069, 25: 2.064, 26: 2.060,
        27: 2.056, 28: 2.052, 29: 2.048, 30: 2.045,
    }.get(count, 1.96)
    margin = critical * deviation / math.sqrt(count) if count > 1 else 0.0
    return {
        "n": count,
        "mean": average,
        "stddev": deviation,
        "ci95": [average - margin, average + margin],
    }


def _aggregate(results: list[RunResult]) -> list[dict]:
    groups: dict[tuple[str, str, str], list[RunResult]] = {}
    for result in results:
        groups.setdefault((result.scenario, result.algorithm, result.parameter_label), []).append(result)
    output = []
    for (scenario, algorithm, parameter_label), group in sorted(groups.items()):
        ctr = _mean_std_ci([item.simulated_ctr for item in group])
        reward = _mean_std_ci([float(item.cumulative_reward) for item in group])
        regret = _mean_std_ci([item.cumulative_expected_regret for item in group])
        coverage = _mean_std_ci([item.coverage for item in group])
        exploration = _mean_std_ci([item.exploration_rate for item in group])
        execution = _mean_std_ci([item.execution_seconds for item in group])
        convergence = [item.convergence_round for item in group if item.convergence_round is not None]
        output.append({
            "scenario": scenario,
            "algorithm": algorithm,
            "parameter_label": parameter_label,
            "runs": len(group),
            "simulated_ctr_mean": ctr["mean"],
            "simulated_ctr_stddev": ctr["stddev"],
            "simulated_ctr_ci95": [max(0.0, ctr["ci95"][0]), min(1.0, ctr["ci95"][1])],
            "cumulative_reward_mean": reward["mean"],
            "cumulative_reward_stddev": reward["stddev"],
            "cumulative_reward_ci95": reward["ci95"],
            "cumulative_expected_regret_mean": regret["mean"],
            "cumulative_expected_regret_stddev": regret["stddev"],
            "cumulative_expected_regret_ci95": regret["ci95"],
            "coverage_mean": coverage["mean"],
            "exploration_rate_mean": exploration["mean"],
            "execution_seconds_mean": execution["mean"],
            "execution_seconds_stddev": execution["stddev"],
            "convergence_round_mean": statistics.mean(convergence) if convergence else None,
            "convergence_observed_runs": len(convergence),
        })
    return output


def paired_comparisons(results: list[RunResult], baseline_algorithms: tuple[str, ...] = ("thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling")) -> list[dict]:
    """Compare algorithms using paired run seeds and common environments.

    Differences are comparison minus baseline for reward/CTR, and baseline
    minus comparison for regret (positive means less regret).
    The reported interval is a paired t interval over run-level differences.
    """
    grouped: dict[tuple[str, int, str], dict[str, RunResult]] = {}
    for result in results:
        if result.algorithm in baseline_algorithms and result.parameter_label == "default":
            grouped.setdefault((result.scenario, result.run, result.parameter_label), {})[result.algorithm] = result
    by_scenario: dict[str, list[dict[str, RunResult]]] = {}
    for (scenario, _run, _label), algorithms in grouped.items():
        by_scenario.setdefault(scenario, []).append(algorithms)
    comparisons = []
    for scenario, runs in sorted(by_scenario.items()):
        for baseline_name, target in combinations(baseline_algorithms, 2):
            pairs = [pair for pair in runs if baseline_name in pair and target in pair]
            for metric, direction in (("simulated_ctr", "target_minus_baseline"), ("cumulative_reward", "target_minus_baseline"), ("cumulative_expected_regret", "baseline_minus_target"), ("execution_seconds", "target_minus_baseline")):
                values = []
                for pair in pairs:
                    baseline = getattr(pair[baseline_name], metric)
                    target_value = getattr(pair[target], metric)
                    values.append((baseline - target_value) if metric == "cumulative_expected_regret" else (target_value - baseline))
                summary = _mean_std_ci(values)
                comparisons.append({
                    "scenario": scenario,
                    "baseline": baseline_name,
                    "comparison": target,
                    "metric": metric,
                    "difference_direction": direction,
                    "n_pairs": len(values),
                    "difference_mean": summary["mean"],
                    "difference_stddev": summary["stddev"],
                    "difference_ci95": summary["ci95"],
                    "inconclusive": summary["ci95"][0] <= 0 <= summary["ci95"][1],
                })
    return comparisons


def model_selection_summary(aggregates: list[dict], comparisons: list[dict]) -> list[dict]:
    """Select scenario leaders without turning noisy synthetic results into claims."""
    baseline = [row for row in aggregates if row["parameter_label"] == "default"]
    by_scenario: dict[str, list[dict]] = {}
    for row in baseline:
        by_scenario.setdefault(row["scenario"], []).append(row)
    output = []
    for scenario, rows in sorted(by_scenario.items()):
        leader = max(rows, key=lambda row: row["simulated_ctr_mean"])
        leader_comparisons = [
            row for row in comparisons
            if row["scenario"] == scenario
            and row["metric"] == "simulated_ctr"
            and (row["baseline"] == leader["algorithm"] or row["comparison"] == leader["algorithm"])
        ]
        supported = bool(leader_comparisons) and all(
            not row["inconclusive"]
            and ((row["comparison"] == leader["algorithm"] and row["difference_mean"] > 0)
                 or (row["baseline"] == leader["algorithm"] and row["difference_mean"] < 0))
            for row in leader_comparisons
        )
        output.append({
            "scenario": scenario,
            "strongest_algorithm_by_mean_ctr": leader["algorithm"],
            "mean_ctr": leader["simulated_ctr_mean"],
            "status": "supported_by_paired_ci" if supported else "inconclusive",
            "explanation": "The mean CTR leader is not statistically separated from every comparator under the paired 95% intervals." if not supported else "The leader's paired CTR intervals exclude zero against the available comparators.",
            "tradeoffs": {
                row["algorithm"]: {
                    "ctr": row["simulated_ctr_mean"],
                    "regret": row["cumulative_expected_regret_mean"],
                    "exploration": row["exploration_rate_mean"],
                    "execution_seconds": row["execution_seconds_mean"],
                }
                for row in rows
            },
        })
    return output


def run_benchmark(config: BenchmarkConfig, scenarios: list[Scenario] | None = None) -> dict:
    config.validate()
    scenarios = scenarios or make_scenarios(config)
    algorithms = ["thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling"]
    results: list[RunResult] = []
    for scenario in scenarios:
        _validate_probabilities(scenario.base_probabilities, config.num_ads)
        for algorithm in algorithms:
            for run in range(config.runs):
                seed = config.seed + run
                results.append(run_once(config, scenario, algorithm, run + 1, seed))
    sensitivity_results: list[RunResult] = []
    for scenario in scenarios:
        for epsilon in config.epsilon_values:
            for run in range(config.runs):
                seed = config.seed + run
                # run_once reads config.epsilon, so sensitivity must use a
                # narrow copy rather than mutating shared benchmark config.
                sensitivity_results.append(run_once(
                    BenchmarkConfig(
                        num_ads=config.num_ads,
                        rounds=config.rounds,
                        users=config.users,
                        runs=config.runs,
                        seed=config.seed,
                        epsilon=epsilon,
                        candidate_set_size=config.candidate_set_size,
                        epsilon_values=config.epsilon_values,
                        ucb_exploration_values=config.ucb_exploration_values,
                    ),
                    scenario,
                    "epsilon_greedy",
                    run + 1,
                    seed,
                    parameter_label=f"epsilon={epsilon:g}",
                ))
        for exploration in config.ucb_exploration_values:
            for run in range(config.runs):
                seed = config.seed + run
                sensitivity_results.append(
                    run_once(
                        config,
                        scenario,
                        "ucb",
                        run + 1,
                        seed,
                        parameter_label=f"ucb_exploration={exploration:g}",
                        ucb_exploration=exploration,
                    )
                )
    comparisons = paired_comparisons(results)
    return {
        "metadata": {
            "kind": "synthetic_recommendation_benchmark",
            "methodology": "Production recommendation_models.select_ad with an isolated synthetic reward environment.",
            "algorithms": algorithms,
            "algorithm_versions": {
                "thompson_sampling": "ad_serving.ThompsonSamplingBandit/current",
                "epsilon_greedy": "recommendation_models._epsilon_greedy/current",
                "ucb": "recommendation_models._ucb/current",
                "linucb": "contextual_bandits.ContextualBandit/linucb",
                "contextual_thompson_sampling": "contextual_bandits.ContextualBandit/contextual_thompson_sampling",
            },
            "config": config.__dict__,
            "base_seed": config.seed,
            "scenarios": [
                {
                    "name": scenario.name,
                    "description": scenario.description,
                    "base_probabilities": list(scenario.base_probabilities),
                    "candidate_set_size": scenario.candidate_set_size or config.candidate_set_size or config.num_ads,
                }
                for scenario in scenarios
            ],
            "metric_definitions": {
                "simulated_ctr": "Bernoulli rewards divided by total selections.",
                "cumulative_reward": "Sum of simulated click rewards.",
                "cumulative_expected_regret": "Sum over rounds of the best current candidate probability minus selected candidate probability.",
                "coverage": "Unique advertisements selected divided by total advertisements.",
                "exploration_rate": "Selections not equal to the current empirical best; epsilon exploration is also marked explicitly by the policy.",
                "confidence_interval": "Normal 95% interval across independent run-level metric values; descriptive only.",
                "paired_difference": "For each shared seed and scenario, target algorithm metric minus Thompson Sampling; regret uses the reverse sign so positive means regret reduction.",
                "convergence_round": "First round where cumulative selected expected reward reaches 90% of cumulative oracle expected reward; null means not reached.",
            },
            "limitations": [
                "Synthetic rewards are not production CTR or causal evidence.",
                "The benchmark does not use historical observational data as counterfactual data.",
                "Thompson Sampling sampled scores are not treated as propensities.",
                "Non-default UCB sensitivity points use a benchmark-only parameterized mirror because production UCB has a fixed exploration constant; the production baseline remains unchanged.",
            ],
        },
        "runs": [result.summary_dict() for result in results],
        "aggregates": _aggregate(results),
        "paired_comparisons": comparisons,
        "model_selection": model_selection_summary(_aggregate(results), comparisons),
        "universal_winner": None,
        "sensitivity_runs": [result.summary_dict() for result in sensitivity_results],
        "sensitivity_aggregates": _aggregate(sensitivity_results),
        "round_metrics": [
            {"algorithm": result.algorithm, "scenario": result.scenario, "run": result.run, "points": result.round_metrics}
            for result in results
        ],
    }


def _flatten_csv(benchmark: dict) -> list[dict]:
    rows = []
    for run in benchmark["runs"]:
        row = {key: value for key, value in run.items() if key != "selection_frequency"}
        row["selection_frequency"] = json.dumps(run["selection_frequency"], sort_keys=True)
        rows.append(row)
    return rows


def write_artifacts(benchmark: dict, output_dir: str | Path) -> dict[str, str]:
    """Write JSON, CSV, SVG comparison charts, and a Markdown report."""
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    json_path = directory / "benchmark_results.json"
    csv_path = directory / "benchmark_runs.csv"
    svg_path = directory / "benchmark_ctr.svg"
    regret_svg_path = directory / "benchmark_regret.svg"
    sensitivity_svg_path = directory / "benchmark_sensitivity.svg"
    report_path = directory / "benchmark_report.md"
    json_path.write_text(json.dumps(benchmark, indent=2, sort_keys=True), encoding="utf-8")
    csv_rows = _flatten_csv(benchmark)
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(csv_rows[0]) if csv_rows else ["algorithm", "scenario"])
        writer.writeheader()
        writer.writerows(csv_rows)
    _write_ctr_svg(benchmark["aggregates"], svg_path)
    _write_metric_svg(
        benchmark["aggregates"],
        regret_svg_path,
        metric="cumulative_expected_regret_mean",
        title="Synthetic benchmark expected regret by scenario",
        y_label="Cumulative expected regret",
    )
    _write_sensitivity_svg(benchmark["sensitivity_aggregates"], sensitivity_svg_path)
    _write_report(benchmark, report_path)
    return {
        "json": str(json_path),
        "csv": str(csv_path),
        "chart": str(svg_path),
        "regret_chart": str(regret_svg_path),
        "sensitivity_chart": str(sensitivity_svg_path),
        "report": str(report_path),
    }


def _write_ctr_svg(aggregates: list[dict], path: Path) -> None:
    width, height = 1000, 520
    scenarios = sorted({item["scenario"] for item in aggregates})
    algorithms = ["thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling"]
    colors = {"thompson_sampling": "#1f2937", "epsilon_greedy": "#2563eb", "ucb": "#b45309", "linucb": "#047857", "contextual_thompson_sampling": "#7c3aed"}
    max_value = max((item["simulated_ctr_mean"] for item in aggregates), default=1.0) or 1.0
    bar_width = 24
    group_width = max(120, (width - 80) / max(1, len(scenarios)))
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">', '<rect width="100%" height="100%" fill="white"/>', '<text x="40" y="30" font-family="sans-serif" font-size="20" font-weight="bold">Synthetic benchmark CTR by scenario</text>']
    for index, scenario in enumerate(scenarios):
        x0 = 60 + index * group_width
        parts.append(f'<text x="{x0:.1f}" y="{height - 28}" font-family="sans-serif" font-size="11">{escape(scenario)}</text>')
        for algorithm_index, algorithm in enumerate(algorithms):
            match = next((item for item in aggregates if item["scenario"] == scenario and item["algorithm"] == algorithm), None)
            if not match:
                continue
            value = match["simulated_ctr_mean"]
            bar_height = (value / max_value) * (height - 100)
            x = x0 + algorithm_index * (bar_width + 4)
            y = height - 55 - bar_height
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width}" height="{bar_height:.1f}" fill="{colors[algorithm]}"/>')
    for index, algorithm in enumerate(algorithms):
        x = 60 + index * 180
        parts.append(f'<rect x="{x}" y="55" width="14" height="14" fill="{colors[algorithm]}"/><text x="{x + 20}" y="67" font-family="sans-serif" font-size="12">{algorithm}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def _write_metric_svg(aggregates: list[dict], path: Path, *, metric: str, title: str, y_label: str) -> None:
    width, height = 1000, 520
    scenarios = sorted({item["scenario"] for item in aggregates})
    algorithms = ["thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling"]
    colors = {"thompson_sampling": "#1f2937", "epsilon_greedy": "#2563eb", "ucb": "#b45309", "linucb": "#047857", "contextual_thompson_sampling": "#7c3aed"}
    max_value = max((item[metric] for item in aggregates), default=1.0) or 1.0
    bar_width = 24
    group_width = max(120, (width - 80) / max(1, len(scenarios)))
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="40" y="30" font-family="sans-serif" font-size="20" font-weight="bold">{escape(title)}</text>',
        f'<text x="16" y="290" transform="rotate(-90 16 290)" font-family="sans-serif" font-size="12">{escape(y_label)}</text>',
        '<line x1="50" y1="55" x2="50" y2="465" stroke="#374151"/><line x1="50" y1="465" x2="970" y2="465" stroke="#374151"/>',
    ]
    for index, scenario in enumerate(scenarios):
        x0 = 60 + index * group_width
        parts.append(f'<text x="{x0:.1f}" y="495" font-family="sans-serif" font-size="11">{escape(scenario)}</text>')
        for algorithm_index, algorithm in enumerate(algorithms):
            match = next((item for item in aggregates if item["scenario"] == scenario and item["algorithm"] == algorithm and item["parameter_label"] == "default"), None)
            if not match:
                continue
            value = max(0.0, match[metric])
            bar_height = (value / max_value) * 400
            x = x0 + algorithm_index * (bar_width + 4)
            y = 465 - bar_height
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_width}" height="{bar_height:.1f}" fill="{colors[algorithm]}"/>')
    for index, algorithm in enumerate(algorithms):
        x = 60 + index * 180
        parts.append(f'<rect x="{x}" y="55" width="14" height="14" fill="{colors[algorithm]}"/><text x="{x + 20}" y="67" font-family="sans-serif" font-size="12">{algorithm}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def _write_sensitivity_svg(aggregates: list[dict], path: Path) -> None:
    width, height = 1000, 520
    colors = {"epsilon_greedy": "#2563eb", "ucb": "#b45309"}
    groups = [row for row in aggregates if row["algorithm"] in colors]
    max_value = max((row["simulated_ctr_mean"] for row in groups), default=1.0) or 1.0
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        '<text x="40" y="30" font-family="sans-serif" font-size="20" font-weight="bold">Parameter sensitivity: simulated CTR</text>',
        '<text x="40" y="50" font-family="sans-serif" font-size="12">Benchmark-only sensitivity; not production parameter validation</text>',
    ]
    scenarios = sorted({row["scenario"] for row in groups})
    group_width = max(170, (width - 80) / max(1, len(scenarios)))
    for scenario_index, scenario in enumerate(scenarios):
        x0 = 60 + scenario_index * group_width
        parts.append(f'<text x="{x0:.1f}" y="495" font-family="sans-serif" font-size="11">{escape(scenario)}</text>')
        scenario_rows = [row for row in groups if row["scenario"] == scenario]
        for index, row in enumerate(sorted(scenario_rows, key=lambda item: item["parameter_label"])):
            x = x0 + (index % 5) * 28
            bar_height = row["simulated_ctr_mean"] / max_value * 390
            y = 465 - bar_height
            parts.append(f'<rect x="{x:.1f}" y="{y:.1f}" width="22" height="{bar_height:.1f}" fill="{colors[row["algorithm"]]}"/>')
            parts.append(f'<text x="{x:.1f}" y="480" transform="rotate(-45 {x:.1f} 480)" font-family="sans-serif" font-size="9">{escape(row["parameter_label"].replace("epsilon=", "ε").replace("ucb_exploration=", "u="))}</text>')
    for index, algorithm in enumerate(colors):
        x = 60 + index * 180
        parts.append(f'<rect x="{x}" y="65" width="14" height="14" fill="{colors[algorithm]}"/><text x="{x + 20}" y="77" font-family="sans-serif" font-size="12">{algorithm}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def _write_report(benchmark: dict, path: Path) -> None:
    metadata = benchmark["metadata"]
    lines = ["# Recommendation algorithm benchmark", "", "Synthetic offline comparison of the existing Thompson Sampling policy, Epsilon-Greedy, and UCB.", "", "## Reproduction", "", f"- Base seed: `{metadata['base_seed']}`", f"- Configuration: `{json.dumps(metadata['config'], sort_keys=True)}`", f"- Algorithm versions: `{json.dumps(metadata['algorithm_versions'], sort_keys=True)}`", "- Each algorithm receives the same pre-generated candidate schedule for each scenario/run.", "- Reward is sampled only after selection from the current round's probability.", "- Production algorithm version is represented by the current shared dispatcher; non-default UCB sensitivity is explicitly benchmark-only.", "", "## Interpretation", "", "These results are simulated and are not evidence of production recommendation quality, causal lift, or advertiser value. Confidence intervals describe variation across independent runs; they do not account for all model or environment uncertainty.", "", "## Aggregate results", "", "| Scenario | Algorithm | Parameter | CTR mean | CTR 95% CI | Expected regret mean | Convergence round | Coverage | Exploration |", "|---|---|---|---:|---|---:|---:|---:|---:|"]
    for row in benchmark["aggregates"]:
        ci = row["simulated_ctr_ci95"]
        convergence = "—" if row["convergence_round_mean"] is None else f"{row['convergence_round_mean']:.1f}"
        lines.append(f"| {row['scenario']} | {row['algorithm']} | {row['parameter_label']} | {row['simulated_ctr_mean']:.4f} | {ci[0]:.4f}–{ci[1]:.4f} | {row['cumulative_expected_regret_mean']:.3f} | {convergence} | {row['coverage_mean']:.3f} | {row['exploration_rate_mean']:.3f} |")
    lines += ["", "## Paired comparisons", "", "Differences use the same scenario and run seed. CTR and reward are comparison minus baseline; regret is baseline minus comparison, so positive means regret reduction.", "", "| Scenario | Baseline | Comparison | Metric | Mean difference | 95% CI | Interpretation |", "|---|---|---|---|---:|---|---|"]
    for row in benchmark["paired_comparisons"]:
        ci = row["difference_ci95"]
        interpretation = "inconclusive" if row["inconclusive"] else "interval excludes zero"
        lines.append(f"| {row['scenario']} | {row['baseline']} | {row['comparison']} | {row['metric']} | {row['difference_mean']:.5f} | {ci[0]:.5f}–{ci[1]:.5f} | {interpretation} |")
    lines += ["", "## Model-selection summary", "", "This section reports the mean-CTR leader per scenario. A leader is marked inconclusive unless paired CTR intervals separate it from the relevant comparators. No universal winner is selected.", "", "| Scenario | Mean leader | Status | Explanation |", "|---|---|---|---|"]
    for row in benchmark["model_selection"]:
        lines.append(f"| {row['scenario']} | {row['strongest_algorithm_by_mean_ctr']} | {row['status']} | {row['explanation']} |")
    lines += ["", "## Parameter sensitivity", "", "Epsilon-Greedy values use the production implementation with different benchmark configuration values. Non-default UCB values use a benchmark-only parameterized mirror because production UCB has a fixed exploration constant.", "", "| Scenario | Algorithm | Parameter | CTR mean | Regret mean |", "|---|---|---|---:|---:|"]
    for row in benchmark["sensitivity_aggregates"]:
        lines.append(f"| {row['scenario']} | {row['algorithm']} | {row['parameter_label']} | {row['simulated_ctr_mean']:.4f} | {row['cumulative_expected_regret_mean']:.3f} |")
    lines += ["", "## Metric definitions", ""] + [f"- **{name}:** {definition}" for name, definition in metadata["metric_definitions"].items()] + ["", "## Limitations", ""] + [f"- {item}" for item in metadata["limitations"]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run synthetic recommendation algorithm benchmarks.")
    parser.add_argument("--output-dir", default="benchmark_results")
    parser.add_argument("--ads", type=int, default=10)
    parser.add_argument("--rounds", type=int, default=500)
    parser.add_argument("--users", type=int, default=1)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--seed", type=int, default=1729)
    parser.add_argument("--epsilon", type=float, default=0.1)
    parser.add_argument("--epsilon-values", default="0.01,0.05,0.1,0.2,0.4", help="Comma-separated Epsilon-Greedy sensitivity values.")
    parser.add_argument("--ucb-exploration-values", default="0.5,1,2,3", help="Comma-separated benchmark-only UCB sensitivity values.")
    parser.add_argument("--candidate-set-size", type=int)
    args = parser.parse_args(argv)

    def csv_floats(value: str) -> tuple[float, ...]:
        try:
            return tuple(float(item.strip()) for item in value.split(",") if item.strip())
        except ValueError as exc:
            raise SystemExit(f"Invalid sensitivity values: {value}") from exc

    config = BenchmarkConfig(
        num_ads=args.ads,
        rounds=args.rounds,
        users=args.users,
        runs=args.runs,
        seed=args.seed,
        epsilon=args.epsilon,
        candidate_set_size=args.candidate_set_size,
        epsilon_values=csv_floats(args.epsilon_values),
        ucb_exploration_values=csv_floats(args.ucb_exploration_values),
    )
    artifacts = write_artifacts(run_benchmark(config), args.output_dir)
    print(json.dumps(artifacts, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
