# Recommendation Metric Contract

This document defines the populations used for MABlytic recommendation
evaluation. It describes the current implementation; it does not change
recommendation selection, attribution, or analytics behavior.

## Definitions

### Recommendation decision

An advertisement returned by a recommendation endpoint and persisted in
`recommendation_decisions`. A decision is not proof that the advertisement was
rendered or visible to a visitor.

The decision includes the model/version, actor attribution, advertisement,
placement, position, timestamp, and (for new decisions) candidate/context
snapshots.

### Attributed impression

An `ad_impressions` row is an attributed impression only when:

- `AdImpression.decision_id` matches `RecommendationDecision.decision_id`.
- `AdImpression.ad_id` matches the decision advertisement.
- The impression was accepted by the write endpoint's decision
  actor/session-ownership validation. Normal API-created impressions therefore
  undergo actor validation when they are recorded.

The reporting queries validate the decision and advertisement relationships but
do not independently compare:

- `AdImpression.user_id == RecommendationDecision.user_id`.
- `AdImpression.anonymous_session_id == RecommendationDecision.anonymous_session_id`.

Therefore, a malformed or manually inserted record could be included in
reporting if it satisfies the other attribution predicates. Analytics should
not be interpreted as independently guaranteeing actor consistency.

The impression represents the frontend visibility event recorded by the
tracking endpoint. It does not prove attention, reading, or advertiser value.

### Attributed click

An attributed click is an `interactions` row where:

- `interaction_type == "click"`.
- `attribution_source == "impression"`.
- `impression_id` identifies an existing `AdImpression`.
- The impression advertisement matches the interaction advertisement.
- The impression's recommendation decision exists and matches that
  advertisement.

The click endpoint also validates actor/session ownership before inserting the
row. Duplicate clicks are idempotent.

### Attributed CTR

```text
valid impression-attributed clicks /
valid recommendation-attributed impressions
```

When the denominator is zero, CTR is `0` rather than `NULL` or an exception.
This is the behavior of the current analytics responses.

### Legacy population

Historical and legacy interactions are separate from attributed evaluation:

- `attribution_source IS NULL` means historical data predating attribution.
- `attribution_source == "legacy"` means a legacy interaction.

These rows are reported by `_legacy_ad_stats()` and are not included in
attributed CTR. Combined compatibility fields are explicitly named
`combined_*` and must not be interpreted as attributed metrics.

## Current implementation mapping

- Attributed ad statistics: `routes_v4._ad_stats()`.
- Legacy ad statistics: `routes_v4._legacy_ad_stats()`.
- Global dashboard metrics: `/admin/dashboard-stats`.
- Advertisement metrics: `/admin/analytics` and `/admin/analytics/ad/{ad_id}`.
- Authenticated user metrics: `/admin/analytics/user/{user_id}`.
- Campaign metrics: `routes_v4._campaign_out()` and `/admin/campaigns`.
- Category/targeting metrics: `/admin/targeting`.
- Daily attributed overview metrics: `/admin/overview`.
- Reusable evaluation breakdowns: `/admin/analytics/recommendations`.
- Experiment management: `/admin/experiments` and its status endpoint. Active
  experiments assign a stable actor or placement-scoped variant using a keyed
  server-side hash; assignments are stored by a one-way actor-key hash.

The current overview and targeting responses label their attributed
populations. In `/admin/dashboard-stats`, the compatibility fields
`total_views`, `total_clicks`, and `global_ctr` currently represent the
attributed population. These three fields do not carry their own
`metric_population` label. Separate `attributed_*`, `legacy_*`, and
`combined_*` fields make the populations explicit.

The evaluation breakdown endpoint accepts optional inclusive `start_date` and
`end_date` filters. These are event-date filters: impression counts use
`AdImpression.timestamp`, while click counts use `Interaction.timestamp`.
They are not exposure-cohort filters.

Experiment evaluation compares only valid attributed impressions and clicks.
Decision rows without impressions are not exposures. Experiment rows include
model/version, variant, unique exposed authenticated users, unique anonymous
sessions, selected-ad coverage, and a descriptive 95% Wilson CTR interval.
These are observational summaries unless traffic was randomized and sample
size is adequate; the interval is not proof of causal improvement. Candidate
coverage is computed over eligible candidate IDs present in the exposed
decision snapshots, while recommendation diversity is the distinct selected-ad
count divided by impressions.
The current lightweight framework permits one active experiment at a time,
which prevents overlapping experiments from contaminating assignment or
comparison populations.

## Thompson Sampling state diagnostics

New recommendation decisions may include `model_diagnostic` with the ordered
candidate state used at each selection position. Each candidate entry records
its advertisement ID and the exact alpha and beta parameters used by the Beta
draw, along with the selected advertisement, placement, selection position,
selection policy, and preference stage. Historical decisions may have NULL
diagnostics.

The diagnostic is not a propensity. Sampled Beta values and normalized scores
are not selection probabilities. Propensity remains NULL because this phase
does not add or validate the numerical integration required to calculate the
probability that one candidate's independent Beta draw is the maximum under
each changing selection pool and preference stage. The captured state is
intended to make a future exact calculation possible without changing the
production selection policy.

The supported experiment models are `thompson_sampling`, `epsilon_greedy`, and
`ucb`. Thompson Sampling remains the baseline. Epsilon-Greedy records its
configured exploration probability and exact action probability. UCB uses
deterministic candidate-order tie breaking and records propensity `1.0` for its
selected action. These model-specific probabilities are policy probabilities,
not evidence of causal lift.

## Measurement limitations

- Failed frontend tracking requests are absent from the impression denominator.
- Daily metrics are event-date buckets, not necessarily exposure-cohort metrics;
  a click may occur on a different day from its impression.
- Anonymous unique-user/session counts depend on the signed session-token
  lifecycle and are not currently exposed as a dedicated analytics response.
- Campaign aggregation follows current advertisement-to-campaign relationships,
  so later campaign reassignment can affect historical campaign reporting.
- Conversion events and advertiser-value/revenue events are not implemented.
- A decision, impression, or click does not by itself establish recommendation
  quality or user attention.
