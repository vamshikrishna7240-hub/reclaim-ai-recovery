# Project: Lost & Found Detective — Autonomous Multi-Agent Campus Recovery Engine (PS 01)

## Objective
Build a production-grade, #1-ranked AI Lost & Found platform for PromptWars x NIAT_KKH using `google-genai` (`gemini-2.5-flash` + `gemini-embedding-001`), FastAPI, SQLite, and a high-contrast accessible frontend.

## Strict Repository & Cloud Run Rules
- Repo size MUST stay under 5 MB (never commit `.env`, `*.db`, `__pycache__`, or large binary assets).
- Single `main` branch only.
- Production `Dockerfile` on `python:3.12-slim` listening on `$PORT` (default `8080`), single Uvicorn worker, with `/health` endpoint.

## Architecture (`agents/`, `core/`, `db/`, `routes/`, `tests/`, `static/`)
1. `core/config.py` & `core/security.py`:
   - Load `GEMINI_API_KEY` from environment (`os.getenv("GEMINI_API_KEY")`). Never hardcode secrets.
   - Strict image validation (MIME types `image/jpeg`, `image/png`, `image/webp`, max 4 MB), input sanitization (`html.escape`), sliding-window rate limiter on verification attempts (max 3 attempts per claim), and security headers middleware.
2. `core/gemini_client.py`:
   - Wrapper around `google.genai.Client()` supporting:
     - `generate_structured(prompt, schema, image_bytes=None, mime_type=None)` using `gemini-2.5-flash` with `response_mime_type="application/json"` and `response_schema`.
     - `embed_text(text)` using `gemini-embedding-001` returning float vector, plus `cosine_similarity(vec_a, vec_b)`.
3. `agents/` (5 specialized classes with docstrings, type hints, and Pydantic schemas):
   - `IntakeAgent` (`agents/intake_agent.py`): Multimodal extraction of `item_name`, `category`, `brand`, `primary_color`, `distinguishing_marks`, `public_summary`, `hidden_verification_facts` (list of 3 private details only the true owner knows), and generates semantic embedding vector via `gemini-embedding-001`.
   - `DetectiveMatcherAgent` (`agents/matcher_agent.py`): Pre-filters open opposite-type items using vector cosine similarity + campus zone proximity (Library, Cafeteria, Academic Block, Hostel, Indoor Play Area, Bus Bay) + chronological check (`found_time >= lost_time`), then runs `gemini-2.5-flash` in parallel (`asyncio.gather`) on top 3 candidates to produce `confidence_score` (0-100), `visual_match_notes`, `spatial_temporal_notes`, and `match_reasoning`.
   - `VerificationAgent` (`agents/verifier_agent.py`): Generates 3 targeted ownership challenge questions from `hidden_verification_facts` without exposing answers; evaluates claimant responses via `gemini-2.5-flash` returning `verified` (bool), `score` (0-100), and `audit_reason`.
   - `RecoveryAgent` (`agents/recovery_agent.py`): Generates a cryptographic 6-digit handoff PIN, campus security desk pickup instructions, QR/claim receipt payload, and dispatches a structured notification log.
   - `OrchestratorAgent` (`agents/orchestrator.py`): Coordinates Intake -> Matcher -> Verifier -> Recovery and records structured `AgentTraceEvent` steps (agent name, latency_ms, action, status) returned to the UI.
4. `db/database.py`:
   - SQLite with thread-safe connection helper and automatic startup seeding of 4 realistic campus records (including a high-confidence match pair: Lost "Matte Black Sony WH-1000XM4 Headphones in Hard Case" near Central Library vs Found "Black Over-Ear Sony Headphones with custom sticker inside case" at Library Reading Hall) with precomputed embeddings so judges immediately see matches and can test verification.
   - Public API responses MUST strip `hidden_verification_facts`, `embedding`, and `handoff_pin` until verified.
5. `static/index.html` (WCAG AA Accessible Single-Page App):
   - Semantic HTML5 (`<header>`, `<nav>`, `<main>`, `<section>`, `<article>`, `<form>`, `<footer>`), explicit `<label for>` on all controls, `aria-live="polite"` on the Live Multi-Agent Execution Trace, keyboard navigation, high contrast, and Tailwind CSS.
   - Features:
     - **One-Click "Run Live AI Demo"** button that submits a realistic Lost/Found item through the live Gemini pipeline so judges can watch the 5-agent swarm work immediately.
     - **Report Lost / Found Form** with drag-and-drop image preview and instant AI extraction breakdown.
     - **Smart Matches & Verification Modal/Panel** with confidence badges, AI reasoning breakdown, and interactive 3-question ownership challenge that unlocks the 6-digit Recovery PIN.
     - **Live Agent Swarm Trace** showing latency (ms) and output of each agent step.
6. `tests/` & `.github/workflows/ci.yml`:
   - Comprehensive `pytest` suite (`test_agents.py`, `test_security.py`, `test_api.py`) mocking Gemini calls to test cosine similarity, private field redaction, rate limiting, file upload validation, agent orchestration, and end-to-end API routes.
7. `README.md`:
   - Clean architecture overview with Mermaid diagram, scoring alignment table, local setup, `pytest` instructions, and `gcloud run deploy` command.
