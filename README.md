# MABlytic

MABlytic is an AI-assisted adaptive advertising platform built around a real-time news application. It combines advertisement eligibility and campaign delivery, multi-armed-bandit recommendation, authenticated and anonymous attribution, experimentation, performance guardrails, administrator analytics, and optional Gemini-powered advertisement copy generation.

The repository contains a React web application and a Python/FastAPI backend. Recommendation results and analytics are backed by PostgreSQL in the intended deployment and SQLite in applicable local tests. Synthetic benchmark results are kept separate from production recommendation data.

## Table of contents

- [Capabilities](#capabilities)
- [Technology stack](#technology-stack)
- [Architecture](#architecture)
- [Recommendation and AI/ML](#recommendation-and-aiml)
- [Experiments and evaluation](#experiments-and-evaluation)
- [Adaptive performance guardrails](#adaptive-performance-guardrails)
- [Advertisements and campaigns](#advertisements-and-campaigns)
- [News integration](#news-integration)
- [Backend API](#backend-api)
- [Frontend](#frontend)
- [Repository structure](#repository-structure)
- [Local setup](#local-setup)
- [Testing](#testing)
- [Deployment configuration](#deployment-configuration)
- [Known limitations](#known-limitations)
- [License and links](#license-and-links)

## Capabilities

- Personalized advertisement delivery using user preference categories.
- Five selectable recommendation algorithms: Thompson Sampling, Epsilon-Greedy, UCB, LinUCB, and Contextual Thompson Sampling.
- Placement-aware batch and individual recommendation endpoints.
- Campaign, status, schedule, and placement eligibility checks.
- Recommendation decision logging with candidate-set and context snapshots.
- Impression and click attribution with authenticated and anonymous actors.
- Stable experiment assignment and model-variant metadata.
- Attributed analytics by model/version, experiment/variant, placement, actor type, campaign, and day.
- Configurable advertisement performance guardrails with administrator overrides.
- React administrator pages for ads, campaigns, experiments, recommendation analytics, and performance guardrails.
- RSS and free-news-API ingestion with provider-specific configuration and fallback behavior.
- Optional Google Gemini advertisement-copy generation for administrators.

## Technology stack

| Area | Implementation |
|---|---|
| Frontend | React 18, TypeScript, Vite, React Router 6 |
| Styling | Tailwind CSS 3, PostCSS, project UI components |
| Backend | Python 3.11.11, FastAPI 0.115.6, Uvicorn 0.34.0 |
| Persistence | SQLAlchemy 2.0.37; PostgreSQL support via psycopg2; SQLite for applicable tests/local development |
| Validation | Pydantic 2.12.5 |
| Authentication | JWT bearer tokens, Argon2id password hashing, legacy password-hash upgrade support |
| News | RSS/Atom feeds and configured free-news providers in `backend/news_ingest.py` |
| Optional AI | `google-genai` in `backend/requirements-ai.txt`, used by the admin ad-copy endpoint |
| Frontend tests | Vitest, Testing Library, jsdom, axe-core |
| Backend tests | Python `unittest`, isolated SQLite fixtures, optional PostgreSQL integration tests |
| Hosting configuration | Firebase Hosting for `web/dist`; Render service configuration in `render.yaml` |

The backend dependency source of truth is `backend/requirements.txt` plus the optional `backend/requirements-ai.txt`. The repository does not contain a `pyproject.toml` or `uv.lock`; `uv` can install those requirements directly, but it is not a locked project-management workflow.

## Architecture

```mermaid
flowchart LR
    Browser[React + TypeScript frontend]
    API[FastAPI API]
    Auth[JWT and anonymous session attribution]
    Eligibility[Eligibility and guardrails]
    Models[Recommendation model registry]
    Decisions[Decision, impression, and click records]
    Analytics[Evaluation analytics]
    DB[(PostgreSQL or test SQLite)]
    News[RSS and free news providers]
    Gemini[Optional Gemini copy generation]

    Browser --> API
    API --> Auth
    API --> Eligibility
    Eligibility --> Models
    Models --> Decisions
    Decisions --> Analytics
    Auth --> DB
    Eligibility --> DB
    Decisions --> DB
    Analytics --> DB
    News --> DB
    Gemini --> API
```

Recommendation selection is separate from attribution reporting. A returned decision is not automatically an impression: an impression is recorded when the frontend visibility threshold is met, and clicks must reference a valid impression.

## Recommendation and AI/ML

The recommendation registry in `backend/recommendation_models.py` supports five models:

| Model | Behavior | State and diagnostics |
|---|---|---|
| Thompson Sampling | Existing non-contextual Beta-Bernoulli baseline. Each candidate receives a Beta sample and the highest sample is selected. | `alpha = 1 + clicks`; `beta = 1 + max(0, views - clicks)`; sampled scores are diagnostics, not propensities. |
| Epsilon-Greedy | Exploits the highest observed click rate or explores uniformly with configured epsilon. | Exact policy probability is recorded when applicable. |
| UCB | Selects the candidate with the highest empirical CTR plus an exploration confidence term. | Deterministic candidate-order tie breaking is recorded. |
| LinUCB | Disjoint per-ad linear model using contextual upper-confidence scores. | Persistent `A` and `b` sufficient statistics; configurable regularization and alpha. |
| Contextual Thompson Sampling | Disjoint Bayesian linear model sampling parameter vectors from a Gaussian posterior. | Persistent posterior sufficient statistics; sampled contextual scores are not represented as propensities. |

Existing candidate eligibility, placement filtering, preference-first behavior, fallback behavior, guardrails, ordering, and batch selection are shared by all models. The original Beta-Bernoulli Thompson Sampling implementation remains the baseline and is not replaced by contextual Thompson Sampling.

### Contextual feature schema

`backend/contextual_features.py` defines deterministic feature schema `contextual_v1`. It produces a fixed 16-dimensional vector containing:

- Bias and authenticated-actor indicators.
- Normalized selection position.
- One-hot placement encoding for `any`, `banner`, `sidebar`, `inline`, and `feed`.
- Preference/category match and campaign-presence indicators.
- Hashed advertisement-category features.
- Hashed article-category features, only when article context is explicitly supplied.

Feature names, values, and schema version are stored in recommendation decision context snapshots. Missing article context is encoded as missing rather than invented. Sensitive demographic attributes are not used.

### State, feedback, and cold start

`ContextualBanditState` stores per-model, per-version, per-ad sufficient statistics. `ContextualFeedback` provides one-time processing protection for matured feedback. Valid attributed clicks provide reward `1`; valid attributed impressions without a click provide reward `0` only after the default 24-hour maturation window. Recent impressions are not treated as negative feedback prematurely.

New ads begin with regularized prior state. LinUCB and contextual Thompson Sampling therefore have an explicit cold-start prior rather than silently falling back to global popularity. State is isolated by model name and model version.

## Experiments and evaluation

Administrators can create and manage experiments through `/console/experiments` and the `/admin/experiments` API. Variants include allocation percentage, model name, model version, configuration, lifecycle status, date range, and assignment scope.

Supported lifecycle states are `scheduled`, `active`, `paused`, and `completed`. Assignment is deterministic and persisted using keyed actor hashes:

- Authenticated actors use their user identity and experiment.
- Anonymous actors use their signed anonymous session and experiment.
- Placement-scoped experiments include placement in the assignment key.
- Existing assignments remain stable across requests and login transitions.

Every recommendation decision records model/version, experiment/variant where applicable, placement, position, actor attribution, candidate snapshots, contextual features, and model diagnostics.

### Attribution and evaluation metrics

The attributed evaluation population consists of:

- Valid recommendation-attributed impressions linked to matching decisions and actors.
- Valid impression-attributed clicks linked to matching impressions, decisions, ads, and actors.

The main CTR definition is attributed clicks divided by attributed impressions, with zero for a zero denominator. Legacy and historical interactions remain separate. Evaluation breakdowns are available through:

```text
GET /admin/analytics/recommendations
```

The response supports model/version, experiment/variant, placement, actor type, campaign, and daily breakdowns, including CTR confidence intervals and experiment-level coverage/diversity fields where data is available. Date filters use event timestamps and are not exposure-cohort analyses.

Synthetic comparisons are implemented in `backend/recommendation_benchmark.py`. They use paired seeds and common candidate schedules, calculate reward/CTR, expected regret, coverage, exploration, convergence, execution time, confidence intervals, and paired differences, and generate JSON, CSV, SVG, and Markdown artifacts. Synthetic results are not mixed with production analytics and do not establish causal or production-quality improvements.

## Adaptive performance guardrails

`backend/performance_guardrails.py` evaluates ads using the attributed population only. The configurable policy includes:

- Minimum attributed impressions.
- CTR threshold.
- Confidence level.
- Evaluation window.
- Required repeated exclusion and recovery evaluations.
- Exclusion cooldown.

Wilson confidence intervals distinguish insufficient evidence from performance that is not proven underperforming. Persisted states include `insufficient_data`, `performing_adequately`, `underperforming`, `temporarily_excluded`, and `recovered_performance`.

When an ad is excluded, normal candidate retrieval omits it while retaining the existing recommendation algorithm for remaining eligible ads. Alternative candidates are recorded after placement, ad schedule, campaign status, and campaign schedule checks. Administrators can inspect evidence and apply `include`, `exclude`, or `clear` overrides through `/console/ad-performance`.

Representative guardrail endpoints are:

```text
GET  /admin/ad-performance
PUT  /admin/ad-performance/policy
POST /admin/ad-performance/evaluate
POST /admin/ad-performance/{ad_id}/override
```

## Advertisements and campaigns

Advertisements support title/content, category, variant, advertiser, destination URL, placement, active/paused/draft status, schedule dates, and optional campaign association. Campaigns support name, active/paused/draft status, budget, start/end dates, attached ads, and attributed performance summaries.

Delivery eligibility checks advertisement status and schedule, campaign status and schedule, placement compatibility, configured exclusion IDs, and performance guardrail exclusions. Individual and multi-placement batch APIs preserve placement-local positions and decision IDs.

Administrator API groups include:

```text
GET/POST/PUT/DELETE /admin/ads...
GET/POST/PUT/DELETE /admin/campaigns...
```

The optional ad-copy service is:

```text
POST /admin/ads/generate
```

It requires `GEMINI_API_KEY`, tries the configured primary Gemini model and fallback model, and returns generated copy for administrator review. It does not silently create an advertisement when generation fails.

## News integration

RSS/Atom ingestion lives in `backend/news_ingest.py`. Six news API providers live in `backend/news_providers.py`: GNews, Mediastack, NewsAPI, WorldNewsAPI, NewsData.io and the public GDELT Project DOC 2.0 API (no key; not GDELT Cloud). The hosted app is quota-first: every provider has its own interval, sends one HTTP request per run (no pagination or retries) and records that request.

| Provider | Variable | Default | Approx. requests / 30 days | Free-plan limit (published) |
|---|---|---|---|---|
| GNews | `GNEWS_REFRESH_HOURS` | 48 h | 15 | 100 requests/day, non-commercial |
| Mediastack | `MEDIASTACK_REFRESH_HOURS` | 72 h | 10 | 100 requests/month, non-commercial |
| NewsAPI | `NEWSAPI_REFRESH_HOURS` | 72 h | 10 | 100 requests/day, development only |
| WorldNewsAPI | `WORLDNEWS_REFRESH_HOURS` | 72 h | 10 (about 11 points) | 50 points/day |
| NewsData.io | `NEWSDATA_REFRESH_HOURS` | 72 h | 10 credits | 200 credits/day |
| GDELT | `GDELT_REFRESH_HOURS` | 72 h | 10 | none published; rate-limited |

- Schedules are stored per provider in the database (`last_attempt_at`, `last_success_at`, `next_eligible_fetch_at`). The slot is claimed atomically before the request, so restarts and several workers cannot repeat it. Failures and HTTP 429 set a cooldown (Retry-After is honoured). The old shared `NEWS_API_REFRESH_HOURS` no longer exists.
- Page views, the admin provider page and manual RSS refresh never call these APIs. Only the background scheduler does.
- A local quota guard (far below the published limits) stops a provider if its interval is set too short. Requests are logged in `news_provider_requests`; WorldNewsAPI points are tracked, not just requests.
- GDELT sends one combined query (`GDELT_QUERY`), at most `GDELT_MAX_RECORDS` (default 10) articles, starting from the last success minus 2 hours, and always waits at least 5 seconds between requests (coordinated through the database). GDELT publishes no daily or monthly allowance, so none is assumed. Headlines link to the original publisher and the footer credits the [GDELT Project](https://www.gdeltproject.org/).
- Production policy (`MABLYTIC_ENV=production`, the default and the Render setting): a provider on `<NAME>_PLAN=free` does not run. After you check the provider's current terms set `free_verified` or `paid`. NewsAPI's free Developer plan never runs in production. `NEWSAPI_ENABLED` is off by default. The admin page shows why a provider is disabled.

Administrators inspect status at `/console/providers` (`GET /admin/news/providers`), and RSS status with:

```text
GET  /admin/news/status
POST /admin/news/refresh
```

### Environment configuration

`backend/.env.example` lists every backend variable the code reads (required ones are marked); `web/.env.example` lists the only browser variable, `VITE_API_BASE_URL`. Copy to `.env`, never commit it. On Render set the backend variables in the service environment (`render.yaml` lists them; keys are `sync: false`). For Firebase, set the GitHub repository variable `VITE_API_BASE_URL` to the Render URL so the build points at the API.

## Backend API

The FastAPI application is assembled in `backend/main.py` and the v4 router in `backend/routes_v4.py`. Representative endpoint groups include:

| Area | Representative endpoints |
|---|---|
| Health | `GET /health` |
| Authentication | `POST /auth/register`, `POST /auth/login`, `GET /auth/me`, `PUT /auth/preferences` |
| Public recommendation | `GET /public/ads`, `POST /public/ads/batch` |
| Authenticated recommendation | `GET /serve-ads/{user_id}`, `POST /serve-ads/{user_id}/batch` |
| Attribution | `POST /impressions/`, `POST /clicks/`, legacy `POST /interactions/` compatibility |
| Experiments | `GET/POST /admin/experiments`, `GET /admin/experiments/{id}`, `PUT /admin/experiments/{id}/status` |
| Recommendation analytics | `GET /admin/analytics/recommendations` |
| Ad performance | `/admin/ad-performance...` |
| General administration | `/admin/dashboard-stats`, `/admin/analytics`, `/admin/history`, `/admin/users`, `/admin/ads` |
| News administration | `/admin/news/status`, `/admin/news/refresh`, `/admin/articles...` |

Admin routes require a valid bearer token for a user with administrator privileges. Authenticated attribution writes validate bearer credentials and tracking origin rules. Anonymous sessions use signed, cryptographically random first-party cookies with server-side expiry; cookies are kept separate from authenticated user attribution.

## Frontend

The React application is under `web/` and is served from `/console` for administrators. Confirmed pages include:

- Dashboard overview: `/console`.
- Advertisement list and editor: `/console/ads`, `/console/ads/new`, `/console/ads/:id/edit`.
- Campaigns: `/console/campaigns`.
- Articles: `/console/articles`, including creation and editing.
- Users: `/console/users`.
- Targeting: `/console/targeting`.
- General analytics: `/console/analytics`.
- Experiment management: `/console/experiments`.
- Recommendation analytics: `/console/recommendation-analytics`.
- Advertisement performance guardrails: `/console/ad-performance`.
- Settings: `/console/settings`.

Reader pages include the home/news feed, article pages, search, account preferences, account security, login, and registration. `AdSlot` and `useAdPool` handle placement rendering, visibility-based impression tracking, click attribution, bounded retries, lifecycle cancellation, and cross-placement deduplication.

## Repository structure

```text
mablytic/
├── backend/
│   ├── main.py                    FastAPI app and legacy/admin routes
│   ├── routes_v4.py               recommendations, attribution, experiments, analytics
│   ├── models.py                  SQLAlchemy models
│   ├── migrations.py              additive startup schema changes
│   ├── ad_serving.py              existing Beta-Bernoulli Thompson Sampling
│   ├── recommendation_models.py   selectable model registry
│   ├── contextual_features.py     contextual_v1 feature extraction
│   ├── contextual_bandits.py      LinUCB and contextual Thompson state/updates
│   ├── evaluation_analytics.py    reusable attributed analytics queries
│   ├── performance_guardrails.py  ad performance evaluation and exclusion policy
│   ├── news_ingest.py              RSS/API ingestion
│   ├── recommendation_benchmark.py synthetic model benchmark
│   └── test*.py                    backend regression and integration tests
├── web/
│   ├── src/pages/                  reader and administrator pages
│   ├── src/api/                   typed API client/services
│   ├── src/components/             layouts, ad slots, admin and UI components
│   ├── package.json                frontend scripts and dependencies
│   └── README.md                   frontend-specific setup notes
├── firebase.json                  Firebase Hosting configuration
├── render.yaml                    Render backend configuration
├── docker-compose.yml             local PostgreSQL 16 service
└── README.md
```

## Local setup

### Prerequisites

- Python 3.11.11, matching `backend/runtime.txt` and `render.yaml`.
- Node.js and npm compatible with the project’s Vite toolchain.
- PostgreSQL for normal local backend development, or SQLite for applicable development/tests.
- Docker is convenient for the repository’s local PostgreSQL service.

### Backend dependencies and database

The repository has no `pyproject.toml` or `uv.lock`. Install the pinned requirements directly. With `uv`:

```bash
uv venv backend/.venv
. backend/.venv/bin/activate
uv pip install -r backend/requirements.txt
# Optional Gemini integration:
uv pip install -r backend/requirements-ai.txt
```

With standard virtualenv/pip, use the equivalent `python -m venv`, activation, and `pip install -r` commands.

Start local PostgreSQL if desired:

```bash
docker compose up -d
```

Create local configuration from the committed example. Do not commit secrets:

```bash
cp backend/.env.example backend/.env
```

At minimum, set a strong `MABLYTIC_JWT_SECRET` and a development `DATABASE_URL`, for example:

```text
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/mablytic
MABLYTIC_JWT_SECRET=replace-with-a-random-development-secret
```

For SQLite-only local work, `DATABASE_URL=sqlite:///./dev.db` is supported for development/tests. Startup creates fresh tables and runs additive schema initialization; it does not replace production migration management.

Run the backend from `backend/`:

```bash
cd backend
python -m uvicorn main:app --reload --port 8000
```

Demo seeding is explicitly opt-in:

```bash
MABLYTIC_SEED_DEMO=1 python seed_data.py
```

### Frontend

```bash
cd web
npm install
npm run dev
```

The Vite development server runs on port 5173 and proxies API requests to `http://127.0.0.1:8000` by default. Set `VITE_DEV_API` to change the proxy target. For a separately hosted frontend, set `VITE_API_BASE_URL` to the backend origin without a trailing slash.

To build the frontend:

```bash
npm run build
```

The generated application is written to `web/dist`; FastAPI serves that build when present.

## Testing

Backend tests use Python `unittest`. For an isolated SQLite run from `backend/`:

```bash
DATABASE_URL=sqlite:////tmp/mablytic-test.db python -m unittest discover -s . -p 'test*.py'
```

The repository includes real-local-Uvicorn HTTP test infrastructure and an optional PostgreSQL integration suite. PostgreSQL tests use `MABLYTIC_TEST_POSTGRES_URL` and skip clearly when a test PostgreSQL service is unavailable.

Frontend commands from `web/`:

```bash
npm test -- --run
npm run typecheck
npm run build
```

## Deployment configuration

`render.yaml` defines a Python Render web service rooted at `backend/`, installs both backend requirement files, runs Uvicorn on Render’s `$PORT`, and health-checks `/health`. Production secrets such as `DATABASE_URL`, `MABLYTIC_JWT_SECRET`, and `GEMINI_API_KEY` are configured externally.

`firebase.json` serves `web/dist` and rewrites frontend routes to `index.html`. The Firebase Hosting workflow builds with npm and requires the repository variable `VITE_API_BASE_URL`; it does not embed a backend secret. The configured architecture is Firebase Hosting → Render API → PostgreSQL/Neon. This repository documentation describes configuration only; it does not claim that a deployment was performed by this working tree.

## Known limitations

- PostgreSQL application-level integration verification remains incomplete in the latest reported test environment; SQLite results do not substitute for it.
- Contextual feedback processing is currently lazy and request-triggered rather than background-worker based.
- Exact Contextual Thompson Sampling action propensities are not recorded. Sampled Gaussian scores are explicitly not propensities.
- Article context is not automatically available to every recommendation request.
- An impression represents a frontend visibility event, not proof of attention.
- Failed frontend tracking requests are absent from the impression denominator.
- Daily metrics are event-date metrics, not exposure-cohort metrics.
- Anonymous user/session counts depend on session-token lifecycle.
- Campaign analytics use current ad-to-campaign relationships and do not reconstruct historical reassignment.
- Conversion and advertiser-value tracking are not implemented.
- Synthetic benchmark outcomes do not establish real-world recommendation quality, causal lift, or a universal model winner.
- Browser-level cookie behavior across hosted Firebase/Render deployments still requires deployment-specific verification.

## Latest reported verification

The latest reported verification status is:

- Backend: 195 passed, 1 skipped.
- Frontend: 53 passed, 13 skipped.
- TypeScript typecheck: passed.
- Production frontend build: passed.
- `git diff --check`: passed.

These are reported results from the implementation work and are not presented as a fresh execution of every command during this documentation-only change.

## License and links

Licensed under the Apache License 2.0; see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).

- Website: <https://mablytic.web.app>
- Repository: <https://github.com/Rajlohith/mablytic>
- Frontend-specific notes: [`web/README.md`](web/README.md)
