# MABlytic

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black)
![TypeScript](https://img.shields.io/badge/TypeScript-5-3178C6?logo=typescript&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)

> An AI-assisted adaptive advertising platform built around a real-time news application, with multi-armed-bandit ad recommendation, impression and click attribution, experiments, guardrails and an admin console.

Readers browse news from RSS feeds and news APIs, with ads chosen by a selectable bandit algorithm. Administrators manage ads, campaigns, articles, users and experiments, and see how each model performs.

- Website: <https://mablytic.web.app>
- Repository: <https://github.com/Rajlohith/mablytic>

## Table of contents

- [Quick start](#quick-start)
- [Installation with Docker Compose](#installation-with-docker-compose)
- [Local development without the app container](#local-development-without-the-app-container)
- [Configuration reference](#configuration-reference)
- [Managing data](#managing-data)
- [Troubleshooting](#troubleshooting)
- [Capabilities](#capabilities)
- [Technology stack](#technology-stack)
- [Architecture](#architecture)
- [Repository structure](#repository-structure)
- [Recommendation and AI/ML](#recommendation-and-aiml)
- [Experiments and evaluation](#experiments-and-evaluation)
- [Adaptive performance guardrails](#adaptive-performance-guardrails)
- [Advertisements and campaigns](#advertisements-and-campaigns)
- [News integration](#news-integration)
- [Backend API](#backend-api)
- [Web application](#web-application)
- [Testing](#testing)
- [Deployment](#deployment)
- [Known limitations](#known-limitations)
- [License](#license)

## Quick start

With Docker already installed:

```bash
git clone https://github.com/Rajlohith/mablytic.git
cd mablytic
cp backend/.env.example backend/.env
# edit backend/.env: set MABLYTIC_JWT_SECRET, and MABLYTIC_SEED_DEMO=1 for demo accounts
docker compose up -d --build
```

Open <http://localhost:8000>.

## Installation with Docker Compose

This is the recommended way. It runs PostgreSQL, the API and the built web app; you don't need Python or Node.js on your machine.

### 1. Install the tools

You need [Git](https://git-scm.com/downloads) and Docker with the Compose plugin.

| System | How to install Docker |
|---|---|
| Fedora | [Docker Engine for Fedora](https://docs.docker.com/engine/install/fedora/) |
| Ubuntu / Debian | [Docker Engine](https://docs.docker.com/engine/install/) |
| Windows / macOS | [Docker Desktop](https://docs.docker.com/desktop/), and start it before continuing |

On Linux, start the service and allow your user to run Docker (log out and back in afterwards):

```bash
sudo systemctl enable --now docker
sudo usermod -aG docker $USER
```

Check the installation:

```bash
docker --version
docker compose version
```

### 2. Get the code

```bash
git clone https://github.com/Rajlohith/mablytic.git
cd mablytic
```

### 3. Create the backend configuration

```bash
cp backend/.env.example backend/.env        # Windows: copy backend\.env.example backend\.env
```

Generate a secret for login tokens:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

Then set these in `backend/.env`:

```text
MABLYTIC_JWT_SECRET=<the generated value>
MABLYTIC_SEED_DEMO=1          # demo users and ads; keep 0 online
```

API keys are optional (see [Configuration reference](#configuration-reference)). Never commit `.env`.

### 4. Choose the database port (only if 5432 is busy)

If PostgreSQL is already installed on your machine, port 5432 is taken. Create a `.env` file in the **project root** (not in `backend/`):

```bash
echo "POSTGRES_PORT=5433" >> .env
```

### 5. Build and start

```bash
docker compose up -d --build
```

The first build takes a few minutes. Check that both services are up:

```bash
docker compose ps
docker compose logs -f app       # Ctrl+C stops following
```

### 6. Open the app

| What | Address |
|---|---|
| Reader site | <http://localhost:8000> |
| Admin console | <http://localhost:8000/console> |
| Health check | <http://localhost:8000/health> |

With `MABLYTIC_SEED_DEMO=1` on an empty database, these accounts are created:

| Role | Username | Password |
|---|---|---|
| Admin | `admin` | `Admin123` |
| User | `alice` | `Tech12` |

These passwords are public. Use them for local work only.

Without demo data, register on the site and then promote your account:

```bash
docker compose exec db psql -U postgres -d mablytic -c "UPDATE users SET is_admin = TRUE WHERE username = 'YOUR_NAME';"
```

### 7. Check that tracking works

Open the reader site, keep an ad on screen for a moment, click it, then open **Recommendation analytics** in the admin console. The impression and click should be counted.

### Everyday commands

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Stop (data is kept) | `docker compose down` |
| Rebuild after code changes | `docker compose up -d --build` |
| Apply changes in `backend/.env` | `docker compose up -d` |
| Logs | `docker compose logs app db` |
| Database shell | `docker compose exec db psql -U postgres -d mablytic` |

## Local development without the app container

Use this for hot reload. PostgreSQL still runs in Docker.

**Prerequisites:** Python 3.11, Node.js 22, Docker.

```bash
# 1. Database
docker compose up -d db

# 2. Backend (terminal 1)
python3.11 -m venv backend/.venv
source backend/.venv/bin/activate           # Windows: backend\.venv\Scripts\activate
pip install -r backend/requirements.txt
cd backend
python -m uvicorn main:app --reload --port 8000

# 3. Frontend (terminal 2, from the project root)
cd web
npm ci
npm run dev
```

Open <http://localhost:5173>. Vite proxies API calls to `http://127.0.0.1:8000`.

If your system has a different Python version, `uv venv --python 3.11 backend/.venv` followed by `uv pip install -r backend/requirements.txt` works too.

In `backend/.env`, `DATABASE_URL` must use the same port as the database: `postgresql://postgres:postgres@localhost:5432/mablytic` (or `5433`). Stop the app container first (`docker compose stop app`), since it also uses port 8000.

## Configuration reference

`backend/.env.example` lists every backend variable with comments. The main ones:

| Variable | Purpose | Local value |
|---|---|---|
| `MABLYTIC_JWT_SECRET` | **Required.** Signs login tokens | a long random string |
| `DATABASE_URL` | PostgreSQL connection (Compose overrides it for the app container) | see above |
| `MABLYTIC_ENV` | `development`, `test` or `production` | `development` |
| `MABLYTIC_ALLOWED_ORIGINS` | Browser origins allowed to record impressions and clicks | **leave blank** |
| `MABLYTIC_SEED_DEMO` | Creates demo users and ads | `0` or `1` |
| `GEMINI_API_KEY` | AI Lab and ad-copy generation | optional |
| `GUARDIAN_API_KEY` | [Guardian Open Platform](https://open-platform.theguardian.com/access/) | optional |
| `NYT_API_KEY` | [NYT Top Stories](https://developer.nytimes.com/) | optional |
| `NEWS_AUTO_REFRESH` | Background news fetching | `1` |

RSS feeds need no key. The other news API variables are described under [News integration](#news-integration).

Two other files:

- `.env` in the project root: only Compose settings such as `POSTGRES_PORT`.
- `web/.env`: only `VITE_API_BASE_URL`, needed for a separately hosted frontend. It is baked into the build and is public.

Inside Docker, Compose sets `DATABASE_URL`, `MABLYTIC_ENV=development`, the allowed origins and the cookie settings itself. The included Compose file is for local use, not production.

## Managing data

Data lives in the Docker volume `mablytic_pgdata` and survives restarts.

```bash
# Back up
docker compose exec -T db pg_dump -U postgres mablytic > backup.sql

# Erase everything and start fresh (permanent)
docker compose down -v
```

### Copying an old SQLite database into PostgreSQL

`backend/copy_sqlite_to_postgres.py` adds the data from an older SQLite file without deleting anything in PostgreSQL. Preview first with `--dry-run`, then run it again without:

```bash
docker compose stop app
docker compose run --rm --build -v "${PWD}/backend/dev.db:/tmp/dev.db:ro,z" app \
  python copy_sqlite_to_postgres.py /tmp/dev.db --dry-run
docker compose up -d
```

Rows already in PostgreSQL are kept. Add `--prefer-sqlite` to overwrite users, campaigns, ads and ad preferences with the SQLite values. On PowerShell, write the command on one line.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `address already in use` on port 5432 | Set `POSTGRES_PORT=5433` in the root `.env` ([step 4](#4-choose-the-database-port-only-if-5432-is-busy)). |
| `address already in use` on port 8000 | Stop the other server, such as a local `uvicorn`. |
| `permission denied` on the Docker socket | Add your user to the `docker` group, then log out and in. |
| `MABLYTIC_JWT_SECRET must be set` | Set it in `backend/.env`, then `docker compose up -d`. |
| Impressions and clicks not recorded (`403`) | Leave `MABLYTIC_ALLOWED_ORIGINS` blank for local work and restart. |
| `DATABASE_URL points to SQLite` | A variable in your shell overrides `.env`. Run `unset DATABASE_URL` (PowerShell: `Remove-Item Env:DATABASE_URL`). |
| Cannot log in as `admin` | Demo accounts are only created with `MABLYTIC_SEED_DEMO=1` on a database that has no users. |
| NYT or Guardian shows "API key missing" | Add the key to `backend/.env` and run `docker compose up -d`. |
| Changes to code don't appear | Rebuild with `docker compose up -d --build`. |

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
| Backend | Python 3.11, FastAPI 0.115.6, Uvicorn 0.34.0 |
| Persistence | SQLAlchemy 2.0.37; PostgreSQL support via psycopg2; SQLite for applicable tests/local development |
| Validation | Pydantic 2.12.5 |
| Authentication | JWT bearer tokens, Argon2id password hashing, legacy password-hash upgrade support |
| News | RSS/Atom feeds and configured free-news providers in `backend/news_ingest.py` |
| Optional AI | `google-genai` in `backend/requirements-ai.txt`, used by the admin ad-copy endpoint |
| Frontend tests | Vitest, Testing Library, jsdom, axe-core |
| Backend tests | pytest / `unittest`, isolated SQLite fixtures, optional PostgreSQL integration tests |
| Containers | Docker Compose: PostgreSQL 16 and one app image (API + built web app) |
| Hosting configuration | Firebase Hosting for `web/dist`; Render service configuration in `render.yaml` |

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
│   ├── news_ingest.py             RSS, Guardian and NYT ingestion
│   ├── news_providers.py          scheduled news API providers
│   ├── copy_sqlite_to_postgres.py one-off data copy
│   ├── .env.example               configuration template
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
├── Dockerfile                     builds the web app and API image
├── docker-compose.yml             local PostgreSQL and app services
└── README.md
```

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

## Web application

Reader pages include the news feed, sections, articles, search, login, registration and account preferences. `AdSlot` and `useAdPool` handle placement rendering, visibility-based impression tracking, click attribution, bounded retries and cross-placement deduplication.

Administrator pages live under `/console`:

| Page | Path |
|---|---|
| Dashboard | `/console` |
| Ads and ad editor | `/console/ads` |
| Campaigns | `/console/campaigns` |
| Articles | `/console/articles` |
| Users | `/console/users` |
| Targeting and targeting sources | `/console/targeting`, `/console/targeting-sources` |
| Analytics | `/console/analytics` |
| Experiments | `/console/experiments` |
| Recommendation analytics | `/console/recommendation-analytics` |
| Performance guardrails | `/console/ad-performance` |
| AI Lab | `/console/ai-lab` |
| News providers | `/console/providers` |
| Settings | `/console/settings` |

## Testing

Backend, with the virtual environment active:

```bash
pip install pytest
cd backend
NEWS_AUTO_REFRESH=0 python -m pytest -q
```

Tests use SQLite and read `backend/.env`; changing the cookie settings there can affect them. The optional PostgreSQL suite uses `MABLYTIC_TEST_POSTGRES_URL`, which must point to a disposable database.

Frontend:

```bash
cd web
npm test
npm run typecheck
npm run build
```

## Deployment

The intended hosting is Firebase Hosting (web) → Render (API) → PostgreSQL such as Neon.

- `render.yaml` defines the API service rooted at `backend/`, with a `/health` check. Set `DATABASE_URL`, `MABLYTIC_JWT_SECRET`, `MABLYTIC_ENV=production` and any API keys in Render.
- `firebase.json` serves `web/dist`. The GitHub workflow needs the repository variable `VITE_API_BASE_URL` set to the Render URL.
- In production, a news provider on a `free` plan does not run until you check its terms and set `free_verified` or `paid`.

## Known limitations

- The automated test suite runs on SQLite; the PostgreSQL integration test is skipped by default.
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

## License

Licensed under the Apache License 2.0; see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE).