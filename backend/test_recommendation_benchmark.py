"""Tests for reproducible synthetic recommendation benchmarks."""

import csv
import json
import tempfile
import unittest
from pathlib import Path

from ad_serving import ThompsonSamplingBandit
from recommendation_benchmark import (
    BenchmarkConfig,
    RunResult,
    Scenario,
    _aggregate,
    _mean_std_ci,
    make_scenarios,
    model_selection_summary,
    paired_comparisons,
    run_benchmark,
    run_once,
    write_artifacts,
)


class RecommendationBenchmarkTests(unittest.TestCase):
    def test_all_algorithms_run_and_use_current_candidate_state(self):
        config = BenchmarkConfig(num_ads=4, rounds=20, users=2, runs=2, seed=7, candidate_set_size=3)
        result = run_benchmark(config)
        self.assertEqual({row["algorithm"] for row in result["runs"]}, {"thompson_sampling", "epsilon_greedy", "ucb", "linucb", "contextual_thompson_sampling"})
        self.assertEqual(len(result["runs"]), len(make_scenarios(config)) * 5 * 2)
        self.assertTrue(all(point["candidate_state_count"] == point["candidate_count"] for group in result["round_metrics"] for point in group["points"]))
        self.assertTrue(all(0 <= row["simulated_ctr"] <= 1 for row in result["runs"]))

    def test_reproducibility_with_same_seed(self):
        config = BenchmarkConfig(num_ads=5, rounds=25, users=1, runs=2, seed=42)
        first = run_benchmark(config)
        second = run_benchmark(config)
        normalize = lambda rows: [
            {
                key: value
                for key, value in row.items()
                if key not in {"execution_seconds", "execution_seconds_mean", "execution_seconds_stddev"}
            }
            for row in rows
        ]
        self.assertEqual(normalize(first["runs"]), normalize(second["runs"]))
        self.assertEqual(
            normalize(first["aggregates"]),
            normalize(second["aggregates"]),
        )
        self.assertEqual(first["round_metrics"], second["round_metrics"])

    def test_expected_regret_uses_current_candidate_optimum(self):
        scenario = Scenario(
            "two-phase",
            "leader changes",
            lambda round_number, _user, ad_id: (0.9 if ad_id == 0 else 0.1) if round_number == 0 else (0.9 if ad_id == 1 else 0.1),
            (0.9, 0.1),
        )
        result = run_once(BenchmarkConfig(num_ads=2, rounds=2, seed=3), scenario, "ucb", 1, 3)
        self.assertGreaterEqual(result.cumulative_expected_regret, 0.0)
        self.assertEqual(len(result.round_metrics), 2)
        self.assertEqual(result.round_metrics[1]["optimal_expected_reward"], 0.9)

    def test_production_beta_state_update_semantics_are_used(self):
        bandit = ThompsonSamplingBandit(None)
        bandit._stats = {7: (4, 1)}
        self.assertEqual(bandit.beta_parameters(type("Ad", (), {"id": 7})()), (2, 4))

    def test_artifacts_are_machine_readable(self):
        with tempfile.TemporaryDirectory() as directory:
            artifacts = write_artifacts(run_benchmark(BenchmarkConfig(num_ads=3, rounds=5, runs=1)), directory)
            for path in artifacts.values():
                self.assertTrue(Path(path).exists())
            payload = json.loads(Path(artifacts["json"]).read_text())
            self.assertEqual(payload["metadata"]["base_seed"], 1729)
            with Path(artifacts["csv"]).open(newline="") as handle:
                rows = list(csv.DictReader(handle))
            self.assertEqual(len(rows), len(make_scenarios(BenchmarkConfig(num_ads=3, rounds=5, runs=1))) * 5)
            self.assertIn("Synthetic offline", Path(artifacts["report"]).read_text())

    def test_invalid_configuration_is_rejected(self):
        with self.assertRaises(ValueError):
            run_benchmark(BenchmarkConfig(num_ads=2, epsilon=1.1))
        with self.assertRaises(ValueError):
            run_benchmark(BenchmarkConfig(num_ads=2, candidate_set_size=1))

    def test_small_sample_confidence_interval_uses_t_critical_value(self):
        summary = _mean_std_ci([1.0, 2.0, 3.0])
        self.assertEqual(summary["n"], 3)
        self.assertAlmostEqual(summary["mean"], 2.0)
        self.assertGreater(summary["ci95"][1] - summary["mean"], 1.96 / 3**0.5)

    def test_paired_difference_and_inconclusive_selection(self):
        def result(algorithm, run, ctr):
            return RunResult(
                algorithm=algorithm,
                scenario="test",
                run=run,
                seed=run,
                rounds=10,
                users=1,
                total_selections=10,
                total_clicks=round(ctr * 10),
                simulated_ctr=ctr,
                cumulative_reward=round(ctr * 10),
                cumulative_expected_regret=1.0 - ctr,
                coverage=0.5,
                exploration_rate=0.2,
                execution_seconds=0.01,
                convergence_round=5,
                selection_frequency={"0": 5, "1": 5},
            )

        results = [
            result("thompson_sampling", 1, 0.5), result("epsilon_greedy", 1, 0.5), result("ucb", 1, 0.5),
            result("thompson_sampling", 2, 0.5), result("epsilon_greedy", 2, 0.6), result("ucb", 2, 0.4),
            result("thompson_sampling", 3, 0.5), result("epsilon_greedy", 3, 0.4), result("ucb", 3, 0.6),
        ]
        comparisons = paired_comparisons(results)
        ctr_comparison = next(row for row in comparisons if row["comparison"] == "epsilon_greedy" and row["metric"] == "simulated_ctr")
        self.assertEqual(ctr_comparison["n_pairs"], 3)
        self.assertTrue(ctr_comparison["inconclusive"])
        summary = model_selection_summary(_aggregate(results), comparisons)
        self.assertEqual(summary[0]["status"], "inconclusive")

    def test_sensitivity_results_are_recorded_separately(self):
        config = BenchmarkConfig(
            num_ads=3,
            rounds=8,
            runs=2,
            epsilon_values=(0.0, 0.2),
            ucb_exploration_values=(1.0, 2.0),
        )
        result = run_benchmark(config)
        labels = {row["parameter_label"] for row in result["sensitivity_runs"]}
        self.assertEqual(labels, {"epsilon=0", "epsilon=0.2", "ucb_exploration=1", "ucb_exploration=2"})
        self.assertTrue(result["paired_comparisons"])


if __name__ == "__main__":
    unittest.main()
