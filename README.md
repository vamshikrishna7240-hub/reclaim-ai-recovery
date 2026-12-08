# reclaim. — Lost & Found Recovery Platform

*Lost doesn't mean gone.*

**reclaim.** is a multi-agent Lost & Found intake, matching, ownership verification, and recovery handoff application built with FastAPI, PostgreSQL (Neon) with SQLite local fallback, and the Google Gemini API (`google-genai`).

## Architecture

```
Browser UI (static/index.html)
        │
        ▼
FastAPI API Layer (main.py)
  ├── Security Middleware (headers, HTML sanitization, image validation, rate limiter)
  ├── Token & Staff Authorization (claim_token, challenge_token, recovery_token, staff/admin tokens)
  └── OrchestratorAgent (agents/orchestrator.py)
        ├── 1. IntakeAgent           ──► Gemini structured extraction + multimodal photo analysis + gemini-embedding-001
        ├── 2. DetectiveMatcherAgent ──► Vector cosine + lexical + zone + timestamp ranking + multimodal Gemini match scoring
        ├── 3. VerificationAgent     ──► Privacy-safe 3-question challenge & semantic grading from private finder clues
        └── 4. RecoveryAgent         ──► Expiring single-use 6-digit handoff PIN + scoped notifications + staff redemption
        │
        ▼
PostgreSQL (Neon via DATABASE_URL) / Local SQLite Fallback (db/database.py)
```

### Agent Responsibilities

| Agent | Module | Responsibility |
| --- | --- | --- |
| `OrchestratorAgent` | `agents/orchestrator.py` | Coordinates the report, verification, and recovery pipelines; enforces privacy-safe execution traces and audit logging. |
| `IntakeAgent` | `agents/intake_agent.py` | Extracts structured fields from text and uploaded images, isolates genuinely private verification clues from `public_summary`, normalizes timestamps to UTC, and generates embeddings. |
| `DetectiveMatcherAgent` | `agents/matcher_agent.py` | Evaluates opposite-type open items (`LOST` ↔ `FOUND` in either submission order) using embeddings, lexical overlap, zone proximity, timestamps, and multimodal photo comparison; persists matches (`>= 65%`) and dispatches scoped notifications. |
| `VerificationAgent` | `agents/verifier_agent.py` | Generates 3 ownership questions strictly from private finder clues (flagging `MANUAL_REVIEW_REQUIRED` if private evidence is insufficient) and grades answers without leaking secrets. |
| `RecoveryAgent` | `agents/recovery_agent.py` | Issues a 24-hour expiring, single-use 6-digit handoff PIN and `recovery_token`, updates item/match statuses, and sends scoped in-app recovery notifications. |

## Google Services & Cloud Stack

- **Google Gemini (`gemini-3.5-flash-lite`)** via `google-genai`: Multimodal structured JSON extraction, cross-item visual/attribute matching, ownership challenge generation, and semantic answer grading.
- **Google Gemini Embeddings (`gemini-embedding-001`)**: Semantic vector embeddings with in-memory LRU caching (`core/gemini_client.py`) and cosine similarity scoring.
- **Vercel Python Serverless (`api/index.py` + `vercel.json`)**: Production ASGI hosting on Vercel.
- **Neon Serverless PostgreSQL (`DATABASE_URL`)**: Persistent database storage with row-level `FOR UPDATE` locking and advisory-locked sliding-window rate limits.

## Security Controls

- **Public Redaction**: `/api/items` and `/api/matches` strip `hidden_verification_facts`, `embedding_json`, `handoff_pin`, `contact_email`, `claim_token`, `recovery_token`, and raw `distinguishing_marks`. Match explanations and audit reasons pass through deterministic clue redaction (`redact_private_clues`).
- **Private Evidence Enforcement**: Ownership questions exclude public brand/color/category/zone fields. Found items with fewer than 2 genuine private clues transition to `MANUAL_REVIEW_REQUIRED`.
- **Untrusted Input Isolation**: User descriptions, answers, and uploaded images are delimited in `<untrusted_*>` blocks with system-instruction guardrails against prompt injection.
- **Rate Limiting & Lockout**: 3 verification attempts per 10 minutes per client (`429`), plus per-match cumulative lockout after 5 failed attempts and `409` replay prevention after verification.
- **Expiring Single-Use PIN Redemption**: Staff redeem PINs once via `POST /api/matches/{match_id}/redeem` with `X-Staff-Token` (`409` on replay, `410` if expired, `403` on wrong PIN).
- **Protected Admin Endpoints**: `POST /api/demo/run` and `POST /api/demo/reset` require `X-Admin-Token` matching `DEMO_ADMIN_TOKEN`.

## Local Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
# Edit .env and set GEMINI_API_KEY, STAFF_AUTH_TOKEN, DEMO_ADMIN_TOKEN,
# and optionally DATABASE_URL for Neon PostgreSQL (omit DATABASE_URL for local SQLite)

uvicorn main:app --host 0.0.0.0 --port 8080 --reload
```

Open `http://localhost:8080`.

## Running Tests

- **Offline Deterministic Mocked Suite** (runs with no API key / no network):

```bash
pytest tests/test_unit_mocked.py -v
```

- **Live Gemini Integration Suite** (requires valid `GEMINI_API_KEY` in `.env` and network access):

```bash
pytest tests/test_suite.py -v
```

## Vercel + Neon PostgreSQL Deployment

Configure the following environment variables in Vercel Project Settings (Production & Preview):

- `GEMINI_API_KEY`: Google Gemini API key
- `DATABASE_URL`: Neon PostgreSQL connection string (`postgresql://...?sslmode=require`)
- `STAFF_AUTH_TOKEN`: Secret token required by the Security Desk staff endpoints
- `DEMO_ADMIN_TOKEN`: Secret token protecting `/api/demo/run` and `/api/demo/reset`

```bash
# Deploy to Vercel production
npx vercel --prod
```
