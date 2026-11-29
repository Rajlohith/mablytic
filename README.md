# MABlytic

> **v4 update:** the frontend is now a React + TypeScript + Vite + Tailwind app in [`web/`](web/README.md) (the previous static site is preserved in `frontend-legacy/`). The backend gained articles, campaigns, ad scheduling/placement, a public ad endpoint and admin management endpoints. See `web/README.md` for run instructions.


![Python](https://img.shields.io/badge/Python-3.11-blue?logo=python)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Multi-Armed Bandit](https://img.shields.io/badge/Reinforcement_Learning-Multi--Armed_Bandit-blueviolet)
![Thompson Sampling](https://img.shields.io/badge/Algorithm-Thompson_Sampling-purple)
![Recommendation System](https://img.shields.io/badge/AI-Recommendation_System-success)
![PWA](https://img.shields.io/badge/PWA-Installable-5A0FC8?logo=pwa)
![License](https://img.shields.io/badge/License-Apache_2.0-blue.svg)

> A Full-Stack Advertisement Recommendation Platform featuring Personalized Ad Delivery, Real-Time Analytics, Progressive Web App Support, A/B Testing, and Multi-Armed Bandit Learning.

MABlytic is a modern advertisement recommendation system that demonstrates the complete lifecycle of personalized advertising. The platform combines user profiling, advertisement targeting, interaction tracking, analytics, and reinforcement learning concepts into a deployable full-stack web application.

The system currently utilizes user preference matching and Thompson Sampling based Multi-Armed Bandit learning to improve advertisement selection through user engagement data.

## Table of Contents

- [Live Demo](#live-demo)
- [Overview](#overview)
- [Key Features](#key-features)
- [Technology Stack](#technology-stack)
- [System Architecture](#system-architecture)
- [Production Deployment Architecture](#production-deployment-architecture)
- [Repository Structure](#repository-structure)
- [Recommendation Pipeline](#recommendation-pipeline)
- [Thompson Sampling Implementation](#thompson-sampling-implementation)
- [Database Design](#database-design)
- [Installation](#installation)
- [Demo Accounts](#demo-accounts)
- [Progressive Web App Features](#progressive-web-app-features)
- [Deployment](#deployment)
- [Project Evolution](#project-evolution)
- [Notable Milestones](#notable-milestones)
- [Research Applications](#research-applications)
- [License](#license)
- [Links](#links)

## Live Demo

**Website:** https://mablytic.web.app

**Repository:** https://github.com/Rajlohith/mablytic

## Overview

MABlytic was designed to explore how recommendation systems can improve advertisement relevance and engagement while providing a practical implementation of:

* Personalized Advertisement Delivery
* User Preference Modeling
* Click Through Rate Analytics
* A/B Advertisement Testing
* Progressive Web Applications
* Push Notifications
* Multi-Armed Bandit Learning
* Thompson Sampling

The project serves as both a production-ready web application and a research platform for studying adaptive recommendation systems.

## Key Features

### User Management

* User Registration
* Secure Authentication
* User Profiles
* Interest-Based Preferences

### Advertisement Recommendation

* Category-Based Ad Matching
* Personalized Feed Generation
* User Preference Filtering
* Thompson Sampling Ad Selection

### Analytics

* Advertisement View Tracking
* Advertisement Click Tracking
* CTR Calculation
* Performance Monitoring

### Administration

* User Management Dashboard
* Advertisement Management
* Analytics Dashboard
* Historical Interaction Logs

### Progressive Web App

* Installable Application
* Service Worker Support
* Offline Capability
* App Manifest
* Responsive Design
* Push Notifications

### Deployment

* Firebase Hosting Support
* Render Deployment Support
* Neon PostgreSQL Integration
* GitHub Actions Workflow

## Technology Stack

| Layer                  | Technology                             |
| ---------------------- | -------------------------------------- |
| Backend Framework      | FastAPI                                |
| Programming Language   | Python 3.11                            |
| ORM                    | SQLAlchemy                             |
| Database (Development) | PostgreSQL (Docker)                    |
| Database (Production)  | PostgreSQL (Neon)                      |
| Frontend               | HTML5                                  |
| Styling                | Tailwind CSS + CSS3                    |
| Client Logic           | Vanilla JavaScript (ES6+)              |
| Authentication         | SHA-256 Password Hashing               |
| Recommendation Engine  | Thompson Sampling (Multi-Armed Bandit) |
| Analytics              | CTR Tracking & Interaction Logging     |
| Progressive Web App    | Service Worker + Web App Manifest      |
| Cloud Database         | Neon PostgreSQL                        |
| Frontend Hosting       | Firebase Hosting                       |
| Backend Hosting        | Render                                 |
| CI/CD                  | GitHub Actions                         |
| Version Control        | Git & GitHub                           |

## System Architecture

```mermaid
flowchart TD

    U[Users]
    F[Frontend PWA<br/>HTML • CSS • JavaScript]
    B[FastAPI Backend]

    DB[(PostgreSQL - Local (Docker)<br/>Development<br/><br/>PostgreSQL - Neon<br/>Production)]

    subgraph BM[Backend Modules]
        direction TB
        ENTRY((" "))
        AUTH[Authentication<br/>User Management]
        RE[Recommendation Engine<br/>• Preference Matching<br/>• Thompson Sampling]
        AE[Analytics Engine<br/>• View & Click Tracking<br/>• CTR Calculation]
        API[REST API Endpoints]

        ENTRY --> AUTH
        ENTRY --> RE
        ENTRY --> AE
        ENTRY --> API
    end

    U --> F
    F --> B
    B --> DB
    B --> ENTRY

    style ENTRY fill:#0d1117,stroke:#1a1a2e,color:#1a1a2e
```

## Production Deployment Architecture

```mermaid
flowchart TD

    U[Users]

    FH[Firebase Hosting<br/>Frontend PWA]

    R[Render<br/>FastAPI Backend]

    DB[(Neon PostgreSQL<br/>Persistent Database)]

    U --> FH
    FH --> R
    R --> DB
```

### Infrastructure

| Component        | Service          |
| ---------------- | ---------------- |
| Frontend Hosting | Firebase Hosting |
| Backend Hosting  | Render           |
| Database         | Neon PostgreSQL  |
| CI/CD            | GitHub Actions   |
| Version Control  | GitHub           |

### Why Neon PostgreSQL?

MABlytic uses PostgreSQL in both environments: a local Docker container during development and Neon PostgreSQL in production, so behaviour is identical everywhere.

Since Render instances use ephemeral storage, file-based databases do not persist across service restarts or redeployments. To ensure reliable data persistence and production scalability, Neon PostgreSQL is used as the primary cloud database.

Benefits include:

* Persistent cloud storage
* PostgreSQL compatibility
* Automatic backups
* High availability
* Production-grade reliability

## Repository Structure

```text
mablytic/
│
├── .github/
│   └── workflows/
│       ├── firebase-hosting-merge.yml
│       └── firebase-hosting-pull-request.yml
│
├── backend/
│   ├── __init__.py
│   ├── ad_serving.py
│   ├── database.py
│   ├── main.py
│   ├── models.py
│   ├── schemas.py
│   ├── seed_data.py
│   ├── requirements.txt
│   └── ad_recommender.db
│
├── frontend/
│   ├── icons/
│   │   ├── icon-72.png
│   │   ├── icon-96.png
│   │   ├── icon-128.png
│   │   ├── icon-144.png
│   │   ├── icon-152.png
│   │   ├── icon-192.png
│   │   ├── icon-384.png
│   │   └── icon-512.png
│   │
│   ├── 404.html
│   ├── admin.html
│   ├── app.js
│   ├── feed.html
│   ├── icon_generator.html
│   ├── index.html
│   ├── manifest.json
│   ├── register.html
│   ├── robots.txt
│   ├── style.css
│   └── sw.js
│
├── .firebaserc
├── .gitignore
├── firebase.json
├── LICENSE
├── README.md
├── requirements.txt
└── skills-lock.json
```

## Recommendation Pipeline

### Current Workflow

1. User registers an account.
2. User selects personal interests.
3. Preferences are stored in the database.
4. Advertisements are categorized by topic.
5. Matching advertisements are identified.
6. Thompson Sampling evaluates candidate advertisements.
7. Advertisement is delivered to the user.
8. Views and clicks are recorded.
9. Analytics engine updates performance metrics.
10. Future recommendations adapt using engagement history.

## Thompson Sampling Implementation

MABlytic incorporates Multi-Armed Bandit learning through Thompson Sampling.

### Objective

Maximize user engagement while continuously learning advertisement effectiveness.

### Reward Model

```mermaid
flowchart LR
    A[User Interaction]

    B[Click]
    C[View Without Click]

    D[Success]
    E[Failure]

    A --> B
    A --> C
    B --> D
    C --> E
```

### Beta Distribution

```mermaid
flowchart TD

    Clicks[Clicks] --> A["α = Clicks + 1"]
    Failures[Failures] --> B["β = Failures + 1"]

    A --> C["Beta(α, β)"]
    B --> C
```

For every advertisement, a probability distribution is maintained.

Advertisements with higher expected engagement gradually receive more exposure while still allowing exploration of new advertisements.

## Database Design

### Users

| Column        | Description           |
| ------------- | --------------------- |
| id            | Primary Key           |
| username      | Unique Username       |
| email         | User Email            |
| age           | User Age              |
| gender        | User Gender           |
| preferences   | User Interests        |
| password_hash | SHA-256 Password Hash |

### Advertisements

| Column   | Description            |
| -------- | ---------------------- |
| id       | Primary Key            |
| title    | Advertisement Title    |
| category | Advertisement Category |
| variant  | A/B Testing Variant    |

### Interactions

| Column           | Description             |
| ---------------- | ----------------------- |
| id               | Primary Key             |
| user_id          | User Reference          |
| ad_id            | Advertisement Reference |
| interaction_type | View or Click           |
| timestamp        | Event Timestamp         |

## Installation

### Backend

Start the local PostgreSQL database (requires Docker):

```bash
docker compose up -d
```

Create `backend/.env` with a freshly generated JWT secret (PowerShell, run inside `backend`):

```powershell
$secret = python -c "import secrets; print(secrets.token_hex(32))"
@"
DATABASE_URL=postgresql://postgres:postgres@localhost:5432/mablytic
MABLYTIC_JWT_SECRET=$secret
"@ | Set-Content -Encoding ascii .env
```

Optional: add `GEMINI_API_KEY=your-key` to `.env` for the ad generator. To use the cloud database instead, set `DATABASE_URL` to your Neon connection string. On macOS/Linux, copy `backend/.env.example` to `backend/.env` and fill in the values.

```bash
cd backend

pip install -r requirements.txt

uvicorn main:app --reload --port 8001
```

Populate sample data:

```bash
MABLYTIC_SEED_DEMO=1 python seed_data.py
```

Backend URL:

```text
http://127.0.0.1:8001
```

API Documentation:

```text
http://127.0.0.1:8001/docs
```

### Frontend

```bash
cd frontend

python -m http.server 8081
```

Frontend URL:

```text
http://127.0.0.1:8081
```

## Demo Accounts (local/test only)

| Role  | Username | Password |
| ----- | -------- | -------- |
| Admin | admin    | Admin123 |
| User  | alice    | Tech12   |
| User  | bobfit   | Fit456   |
| User  | carol    | Food78   |
| User  | davidg   | Game12   |
| User  | emmaed   | Book34   |

## Progressive Web App Features

* Installable Web Application
* Offline Access
* Service Worker Support
* Application Manifest
* Background Caching
* Push Notifications
* Mobile-Friendly Design
* App Shortcuts

## Deployment

### Frontend

Firebase Hosting

```bash
firebase deploy --only hosting
```

### Backend

Render Deployment

### Database

Neon PostgreSQL

Production Architecture:

```mermaid
flowchart TD

    subgraph Frontend
        FH[Firebase Hosting]
    end

    subgraph Backend
        API[Render<br/>FastAPI Backend]
    end

    subgraph Database
        DB[(Neon PostgreSQL)]
    end

    FH --> API
    API --> DB
```

## Project Evolution

### Initial Development

* Backend API Structure
* SQLAlchemy Models
* Authentication System
* CRUD Operations

### User Experience Improvements

* Login System
* Registration Workflow
* Personalized Feed
* Admin Dashboard

### Progressive Web App

* Manifest Configuration
* Service Worker Integration
* Offline Support
* Installability

### Cloud Deployment

* Firebase Hosting
* Render Backend
* Neon PostgreSQL Integration
* Production API Integration

### Recommendation Engine

* Preference Matching
* Advertisement Analytics
* Thompson Sampling
* Multi-Armed Bandit Learning

## Notable Milestones

* Full FastAPI Backend Architecture
* Progressive Web App Support
* Firebase Hosting Integration
* Render Backend Deployment
* Neon PostgreSQL Integration
* PostgreSQL Compatibility
* Thompson Sampling Integration
* Multi-Armed Bandit Recommendation Engine
* Advertisement Analytics Dashboard
* Automated Firebase Deployment Workflows

## Research Applications

This project can be used to study:

* Recommendation Systems
* Multi-Armed Bandits
* Reinforcement Learning
* Online Learning Algorithms
* Click Through Rate Optimization
* User Personalization
* Digital Advertising Platforms

## License

Licensed under the Apache License 2.0.

## Links

Website:
https://mablytic.web.app

Repository:
https://github.com/Rajlohith/mablytic


## Live news (RSS + free APIs)

Articles are real stories pulled by `backend/news_ingest.py` (no paid services):

* **RSS, no key:** BBC News, NPR, The Guardian, Ars Technica, The Verge, NASA, ESPN, Grist.
* **Optional free APIs:** set `GUARDIAN_API_KEY` and/or `NYT_API_KEY` (see `backend/.env.example`).

Only headline, summary, a short excerpt, image URL and byline are stored; every article page links to the
publisher's original story. The backend refreshes on start-up and every `NEWS_REFRESH_MINUTES` (default 60);
admins can use **Articles -> Fetch latest news** or `POST /admin/news/refresh`; `GET /admin/news/status` shows
per-source results. Run once manually: `cd backend && python news_ingest.py`. The first successful refresh
(10+ real articles) deletes the old fictional demo articles. Check each publisher's terms before commercial use
(the Guardian developer key is non-commercial).
