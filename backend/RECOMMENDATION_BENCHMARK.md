# Recommendation algorithm benchmarking

`recommendation_benchmark.py` is a synthetic, offline benchmark for the five
policies currently supported by the recommendation model layer:

- `thompson_sampling` — the existing production baseline, using the same
  `ThompsonSamplingBandit.beta_parameters()` and `choose()` implementation.
- `epsilon_greedy` — the existing policy implementation, including its exact
  action probability calculation.
- `ucb` — the existing policy implementation, including deterministic
  candidate-order tie breaking.
- `linucb` — the production contextual disjoint LinUCB implementation with
  synthetic context vectors and an isolated SQLite state store.
- `contextual_thompson_sampling` — the production disjoint Bayesian linear
  contextual implementation. Its sampled scores are not propensities.

The benchmark does not call production HTTP endpoints, mutate a production database, or
use historical observational events as counterfactual evidence. The contextual
algorithms use a disposable SQLite state store and the same production
`ContextualBandit` implementation; the non-contextual policies use an isolated
in-memory view/click state.

## Running

From `backend/`:

```bash
python run_recommendation_benchmark.py --output-dir /tmp/mablytic-recommendation-benchmark
```

Useful controls include `--ads`, `--rounds`, `--users`, `--runs`, `--seed`,
`--epsilon`, and `--candidate-set-size`. The command writes:

- `benchmark_results.json` — configuration, run summaries, round-level data,
  aggregates, paired comparisons, model-selection summaries, sensitivity runs,
  and limitations.
- `benchmark_runs.csv` — one machine-readable row per algorithm/scenario/run.
- `benchmark_ctr.svg` — comparative simulated CTR chart.
- `benchmark_regret.svg` — comparative cumulative expected-regret chart.
- `benchmark_sensitivity.svg` — Epsilon-Greedy and benchmark-only UCB
  sensitivity chart.
- `benchmark_report.md` — comparative evaluation, paired differences, model
  selection, sensitivity, methodology, and limitations.

## Methodology

The benchmark pre-generates a candidate schedule with a separate seed-derived
random generator. Every algorithm receives the same candidate list at every
user-round. Rewards are Bernoulli samples drawn after selection from the
current scenario probability, so no future reward information is available to
the policy. Each selected advertisement receives one view; a click increments
the reward count. This matches the production Beta update convention:
`alpha = 1 + clicks` and `beta = 1 + max(0, views - clicks)`.

Scenarios cover varied stationary probabilities, similar probabilities, a
clearly superior advertisement, changing leaders, and sparse feedback. The
default run executes five independent seeds per algorithm and scenario.

Epsilon-Greedy exposes its production `epsilon` parameter through the CLI.
UCB intentionally uses the fixed exploration constant in the existing
production implementation; changing that constant would benchmark a different
algorithm and is therefore outside this harness.

Expected regret is the sum of the current candidate pool's best expected click
probability minus the selected advertisement's current expected click
probability. Coverage is unique selected advertisements divided by the total
advertisement count. Exploration is the fraction of selections that were not
the current empirical best; it is a descriptive proxy for Thompson Sampling
and UCB, while Epsilon-Greedy also records its exact policy mode internally.

## Statistical comparison

Each algorithm/scenario pair uses the same run seed, candidate schedule, and
round count. All algorithm pairs match the run number and calculate a paired
95% Student-t interval for CTR, reward, regret, and execution time. For the
selection summary, the mean CTR leader is considered supported only when its
paired CTR intervals exclude zero against the available comparators. Otherwise
the scenario is explicitly marked `inconclusive`.

The run-level aggregate intervals are also Student-t intervals, with a normal
approximation only after 30 runs. A one-run interval has zero width and should
not be interpreted as evidence of certainty. These are descriptive simulation
intervals, not causal confidence intervals or production guarantees.

## Sensitivity

Epsilon-Greedy sensitivity runs use the production implementation with the
configured epsilon values. Production UCB currently has a fixed exploration
constant of 2. Non-default UCB settings therefore use a benchmark-only mirror
of the same UCB formula and are labeled `ucb_exploration=...`; the production
baseline and its defaults remain untouched. Thompson Sampling sampled Beta
values are never reported as propensities.
