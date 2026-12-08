"""
reclaim. (Lost & Found Detective) - FastAPI Application
"""

import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Optional

from fastapi import Body, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

import core.config as app_config
from core.security import SlidingWindowRateLimiter, sanitize_text, validate_image_upload
from db import database as db
from db.database import (
    get_item_by_id,
    get_match_by_id,
    get_match_recovery_record,
    get_verification_challenge,
    increment_match_failed_attempts,
    init_db,
    is_match_locked,
    list_audit_logs,
    list_matches,
    list_notifications_for_claim_tokens,
    list_open_items,
    log_agent_event,
    mark_match_pin_redeemed,
    mark_notification_read,
    seed_demo_data,
    serialize_public_item,
)
from agents.orchestrator import OrchestratorAgent


rate_limiter = SlidingWindowRateLimiter(max_attempts=3, window_seconds=600)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan - initialize database on startup."""
    init_db()
    seed_demo_data()
    yield


app = FastAPI(
    title="reclaim.",
    description="Lost doesn't mean gone.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="static"), name="static")


def _extract_bearer(authorization: Optional[str]) -> Optional[str]:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization.split(" ", 1)[1].strip()
    return None


def _require_admin_token(x_admin_token: Optional[str], authorization: Optional[str]) -> None:
    expected = (os.getenv("DEMO_ADMIN_TOKEN", "") or app_config.DEMO_ADMIN_TOKEN).strip()
    if not expected:
        raise HTTPException(
            status_code=403,
            detail="Administrative demo/reset endpoints are disabled unless DEMO_ADMIN_TOKEN is configured.",
        )
    provided = (x_admin_token or _extract_bearer(authorization) or "").strip()
    if not provided:
        raise HTTPException(status_code=401, detail="Admin token required.")
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid admin token.")


def _require_staff_token(x_staff_token: Optional[str], authorization: Optional[str]) -> None:
    expected = (os.getenv("STAFF_AUTH_TOKEN", "") or app_config.STAFF_AUTH_TOKEN).strip()
    if not expected:
        raise HTTPException(
            status_code=503,
            detail="Staff redemption is unavailable until STAFF_AUTH_TOKEN is configured.",
        )
    provided = (x_staff_token or _extract_bearer(authorization) or "").strip()
    if not provided:
        raise HTTPException(status_code=401, detail="Staff authorization token required.")
    if not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=403, detail="Invalid staff authorization token.")


def _parse_claim_tokens(x_claim_token: Optional[str], x_claim_tokens: Optional[str]) -> list[str]:
    tokens: list[str] = []
    if x_claim_token:
        tokens.append(x_claim_token.strip())
    if x_claim_tokens:
        tokens.extend([t.strip() for t in x_claim_tokens.split(",") if t.strip()])
    return list(dict.fromkeys(tokens))


def _authorize_claimant_for_match(
    match_lost_item_id: str,
    claimant_email: Optional[str],
    claim_tokens: list[str],
) -> None:
    """
    Validate claimant email or claim_token against the lost item owner when credentials are provided.
    Raises HTTPException(403) on mismatch.
    """
    if not claimant_email and not claim_tokens:
        return

    lost_row = get_item_by_id(match_lost_item_id)
    if not lost_row:
        raise HTTPException(status_code=404, detail="Lost item not found")

    if claim_tokens:
        stored_token = lost_row["claim_token"] or ""
        if stored_token and any(secrets.compare_digest(t, stored_token) for t in claim_tokens):
            return
        if not claimant_email:
            raise HTTPException(status_code=403, detail="Unauthorized claim token for this match.")

    if claimant_email:
        expected_email = (lost_row["contact_email"] or "").strip().lower()
        provided_email = claimant_email.strip().lower()
        if not expected_email or not secrets.compare_digest(provided_email, expected_email):
            raise HTTPException(status_code=403, detail="Claimant email does not match the lost report owner.")


@app.get("/")
async def serve_homepage():
    """Serve the main HTML page."""
    return FileResponse("static/index.html")


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "healthy", "service": "lost-found-detective"}


@app.get("/api/items")
async def get_items(report_type: Optional[str] = None):
    """
    Get public open items.
    Strictly redacts hidden_verification_facts, embedding_json, handoff_pin,
    contact_email, claim_token, and raw distinguishing_marks.
    """
    items = list_open_items(report_type=report_type)
    return [item.model_dump() for item in items]


@app.get("/api/matches")
async def get_matches():
    """Get all matches enriched with public item summaries."""
    matches = list_matches()
    result = []

    conn = db.get_connection()
    cursor = conn.cursor()

    for match in matches:
        match_dict = match.model_dump()

        cursor.execute("SELECT * FROM items WHERE id = ?", (match.lost_item_id,))
        lost_row = cursor.fetchone()

        cursor.execute("SELECT * FROM items WHERE id = ?", (match.found_item_id,))
        found_row = cursor.fetchone()

        if lost_row:
            match_dict["lost_item"] = serialize_public_item(lost_row)
        if found_row:
            match_dict["found_item"] = serialize_public_item(found_row)

        result.append(match_dict)

    conn.close()
    return result


@app.get("/api/audit-logs")
async def get_audit_logs():
    """Get latest 25 sanitized audit log entries."""
    logs = list_audit_logs()
    return logs[-25:] if len(logs) > 25 else logs


@app.post("/api/reports")
async def create_report(
    report_type: str = Form(...),
    description: str = Form(...),
    location_zone: str = Form(...),
    contact_email: str = Form(...),
    reported_at: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
):
    """
    Submit a new lost/found report.
    Runs the full Orchestrator -> Intake -> Matcher agent pipeline.
    """
    report_type = sanitize_text(report_type).upper()
    description = sanitize_text(description)
    location_zone = sanitize_text(location_zone)
    contact_email = sanitize_text(contact_email)
    reported_at_clean = sanitize_text(reported_at) if reported_at else None

    if report_type not in ("LOST", "FOUND"):
        raise HTTPException(status_code=400, detail=f"Invalid report_type: {report_type}. Must be 'LOST' or 'FOUND'")

    if not description:
        raise HTTPException(status_code=400, detail="Description is required.")

    image_bytes = None
    mime_type = None

    if image and image.filename:
        content = await image.read()
        if content:
            mime_type = image.content_type
            try:
                validate_image_upload(content_type=mime_type, data=content)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            image_bytes = content

    orchestrator = OrchestratorAgent()
    result = await orchestrator.process_new_report(
        report_type=report_type,
        description=description,
        location_zone=location_zone,
        contact_email=contact_email,
        image_bytes=image_bytes,
        mime_type=mime_type,
        reported_at=reported_at_clean,
    )

    if "error" in result:
        raise HTTPException(status_code=result.get("error_code", 502), detail=result["error"])

    item = result["item"]
    public_item = serialize_public_item({
        "id": item["id"],
        "report_type": item["report_type"],
        "item_name": item["item_name"],
        "category": item["category"],
        "brand": item["brand"],
        "primary_color": item["primary_color"],
        "distinguishing_marks": "",
        "public_summary": item["public_summary"],
        "location_zone": item["location_zone"],
        "reported_at": item["reported_at"],
        "image_b64": item.get("image_b64"),
        "status": "OPEN",
    })

    return {
        "item": public_item,
        "claim_token": result["claim_token"],
        "matches": result.get("matches", []),
        "trace": result.get("trace", []),
    }


@app.post("/api/matches/{match_id}/questions")
async def get_verification_questions(
    match_id: str,
    body: Optional[dict] = Body(None),
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """Generate and persist 3 privacy-safe verification questions from private finder clues."""
    match = get_match_by_id(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    if match.status == "VERIFIED":
        raise HTTPException(status_code=409, detail="This match has already been verified.")
    if match.status == "MANUAL_REVIEW_REQUIRED":
        raise HTTPException(
            status_code=422,
            detail="Insufficient private finder evidence for automated questions. Manual desk review required.",
        )

    if is_match_locked(match_id):
        raise HTTPException(status_code=429, detail="Verification locked due to repeated failed attempts.")

    claimant_email = (body or {}).get("claimant_email") if isinstance(body, dict) else None
    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens)
    _authorize_claimant_for_match(match.lost_item_id, claimant_email, tokens)

    orchestrator = OrchestratorAgent()
    result = await orchestrator.generate_verification_challenge(match_id)
    if "error" in result:
        raise HTTPException(status_code=result.get("error_code", 502), detail=result["error"])

    return {
        "match_id": match_id,
        "questions": result["questions"],
        "challenge_token": result["challenge_token"],
        "trace": result.get("trace", []),
    }


@app.post("/api/matches/{match_id}/verify")
async def verify_match(
    match_id: str,
    body: dict = Body(...),
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """
    Verify ownership against a match.
    Enforces rate limiting (max 3 attempts per 10 minutes per client),
    per-match lockout, and claimant/challenge authorization.
    """
    claimant_answers = body.get("claimant_answers", [])
    client_id = sanitize_text(str(body.get("client_id", "anonymous"))) or "anonymous"
    claimant_email = body.get("claimant_email")
    challenge_token = body.get("challenge_token")

    match = get_match_by_id(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    if match.status == "VERIFIED":
        raise HTTPException(status_code=409, detail="This match has already been verified.")
    if match.status == "MANUAL_REVIEW_REQUIRED":
        raise HTTPException(
            status_code=422,
            detail="Insufficient private finder evidence. This match requires manual staff review.",
        )

    if is_match_locked(match_id):
        raise HTTPException(
            status_code=429,
            detail="Verification for this match is locked due to repeated failed attempts.",
        )

    if not rate_limiter.is_allowed(client_id, match_id):
        raise HTTPException(
            status_code=429,
            detail="Too many verification attempts. Please try again later.",
        )

    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens)
    _authorize_claimant_for_match(match.lost_item_id, claimant_email, tokens)

    if challenge_token:
        stored_challenge = get_verification_challenge(match_id)
        if not stored_challenge or not secrets.compare_digest(str(challenge_token), stored_challenge["challenge_token"]):
            raise HTTPException(status_code=403, detail="Invalid or expired verification challenge token.")

    rate_limiter.record_attempt(client_id, match_id)

    sanitized_answers = [sanitize_text(ans) for ans in claimant_answers]

    orchestrator = OrchestratorAgent()
    result = await orchestrator.process_verification(match_id, sanitized_answers)

    if "error" in result:
        raise HTTPException(status_code=result.get("error_code", 502), detail=result["error"])

    if not result.get("verified", False):
        increment_match_failed_attempts(match_id)

    response_data = {
        "verified": result.get("verified", False),
        "score": result.get("score", 0),
        "audit_reason": result.get("audit_reason", ""),
        "questions": result.get("questions", []),
        "trace": result.get("trace", []),
    }

    if result.get("handoff"):
        response_data["handoff"] = result["handoff"]

    return response_data


@app.get("/api/matches/{match_id}/recovery")
async def get_match_recovery(
    match_id: str,
    authorization: Optional[str] = Header(None),
    x_recovery_token: Optional[str] = Header(None),
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """
    Retrieve the handoff PIN and pickup instructions for a verified match.
    Requires a valid recovery_token or the lost item's claim_token.
    Omit PIN once redeemed or expired.
    """
    provided_recovery = (x_recovery_token or _extract_bearer(authorization) or "").strip()
    claim_tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens)
    if not provided_recovery and not claim_tokens:
        raise HTTPException(status_code=401, detail="Authorization token required to access recovery PIN.")

    rec = get_match_recovery_record(match_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Match not found")

    match = rec["match"]
    expected_recovery = (match.get("recovery_token") or "").strip()
    lost_claim_token = ((rec.get("lost_item") or {}).get("claim_token") or "").strip()

    authorized = False
    if provided_recovery and expected_recovery and secrets.compare_digest(provided_recovery, expected_recovery):
        authorized = True
    elif lost_claim_token and any(secrets.compare_digest(t, lost_claim_token) for t in claim_tokens):
        authorized = True

    if not authorized:
        raise HTTPException(status_code=403, detail="Unauthorized access to recovery PIN.")

    if match.get("status") != "VERIFIED":
        raise HTTPException(status_code=409, detail="Match has not completed ownership verification.")

    pin_redeemed = bool(match.get("pin_redeemed"))
    expires_at = match.get("pin_expires_at")
    expired = False
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            expired = datetime.now(timezone.utc) > exp_dt
        except ValueError:
            expired = False

    found_item = rec.get("found_item") or {}
    return {
        "match_id": match_id,
        "handoff_pin": None if (pin_redeemed or expired) else found_item.get("handoff_pin"),
        "pin_expires_at": expires_at,
        "pin_redeemed": pin_redeemed,
        "pin_expired": expired,
        "pickup_desk": "Main Campus Security & Lost-Found Desk (Block A)",
        "status": match.get("status"),
    }


@app.post("/api/matches/{match_id}/redeem")
async def redeem_recovery_pin(
    match_id: str,
    body: dict = Body(...),
    authorization: Optional[str] = Header(None),
    x_staff_token: Optional[str] = Header(None),
):
    """
    Single-use, expiry-checked recovery PIN redemption by authorized campus staff.
    """
    _require_staff_token(x_staff_token, authorization)

    submitted_pin = sanitize_text(str(body.get("pin", ""))).strip()
    staff_id = sanitize_text(str(body.get("staff_id", "security-desk"))).strip() or "security-desk"
    if not submitted_pin:
        raise HTTPException(status_code=400, detail="6-digit recovery PIN is required.")

    rec = get_match_recovery_record(match_id)
    if not rec:
        raise HTTPException(status_code=404, detail="Match not found")

    match = rec["match"]
    if match.get("status") != "VERIFIED":
        raise HTTPException(status_code=409, detail="Match is not verified for PIN redemption.")

    if match.get("pin_redeemed"):
        raise HTTPException(status_code=409, detail="Recovery PIN has already been redeemed.")

    expires_at = match.get("pin_expires_at")
    if expires_at:
        try:
            exp_dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                raise HTTPException(status_code=410, detail="Recovery PIN has expired.")
        except ValueError:
            pass

    expected_pin = ((rec.get("found_item") or {}).get("handoff_pin") or "").strip()
    if not expected_pin or not secrets.compare_digest(submitted_pin, expected_pin):
        raise HTTPException(status_code=403, detail="Invalid recovery PIN.")

    redeemed_at = mark_match_pin_redeemed(match_id, staff_id)
    log_agent_event(match_id, "RecoveryAgent", "redeem_pin", 1)

    return {
        "redeemed": True,
        "match_id": match_id,
        "redeemed_at": redeemed_at,
        "redeemed_by": staff_id,
    }


@app.get("/api/notifications")
async def get_notifications(
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """
    Get scoped in-app notifications belonging strictly to the caller's submitted reports.
    """
    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens)
    if not tokens:
        raise HTTPException(status_code=401, detail="Claim token required to fetch user notifications.")
    return list_notifications_for_claim_tokens(tokens)


@app.post("/api/notifications/{notification_id}/read")
async def read_notification(
    notification_id: str,
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """Mark a scoped notification as read if owned by the caller."""
    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens)
    if not tokens:
        raise HTTPException(status_code=401, detail="Claim token required.")
    updated = mark_notification_read(notification_id, tokens)
    if not updated:
        raise HTTPException(status_code=404, detail="Notification not found or not authorized.")
    return {"status": "read", "id": notification_id}


@app.post("/api/demo/run")
async def run_demo(
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Protected endpoint to run an end-to-end sample scenario matching the seeded MacBook Air M2 Sleeve."""
    _require_admin_token(x_admin_token, authorization)

    now = datetime.now(timezone.utc).isoformat()
    demo_desc = (
        "Found Silver MacBook Air M2 13-inch protective sleeve and MagSafe 3 charger "
        "left on a booth table near the Cafeteria coffee counter. Has a small coding club "
        "sticker on the inner flap and a 67W dual USB-C adapter with blue tape on cable inside the side pouch."
    )

    orchestrator = OrchestratorAgent()
    result = await orchestrator.process_new_report(
        report_type="FOUND",
        description=demo_desc,
        location_zone="Cafeteria",
        contact_email="cafeteria.desk@campus.edu",
        image_bytes=None,
        mime_type=None,
        reported_at=now,
    )

    if "error" in result:
        raise HTTPException(status_code=result.get("error_code", 502), detail=result["error"])

    item = result["item"]
    public_item = serialize_public_item({
        "id": item["id"],
        "report_type": item["report_type"],
        "item_name": item["item_name"],
        "category": item["category"],
        "brand": item["brand"],
        "primary_color": item["primary_color"],
        "distinguishing_marks": "",
        "public_summary": item["public_summary"],
        "location_zone": item["location_zone"],
        "reported_at": item["reported_at"],
        "image_b64": item.get("image_b64"),
        "status": "OPEN",
    })

    return {
        "demo_scenario": "MacBook Air M2 Sleeve Recovery",
        "item": public_item,
        "claim_token": result["claim_token"],
        "matches": result.get("matches", []),
        "trace": result.get("trace", []),
    }


@app.post("/api/demo/reset")
async def reset_demo(
    authorization: Optional[str] = Header(None),
    x_admin_token: Optional[str] = Header(None),
):
    """Protected endpoint to reset database back to the clean 4 baseline seeded items."""
    _require_admin_token(x_admin_token, authorization)

    init_db()
    conn = db.get_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM notifications")
    cursor.execute("DELETE FROM verification_challenges")
    cursor.execute("DELETE FROM audit_logs")
    cursor.execute("DELETE FROM matches")
    cursor.execute("DELETE FROM items")
    conn.commit()
    conn.close()
    rate_limiter.attempts.clear()
    seed_demo_data()
    return {"status": "reset", "message": "Demo state reset to 4 baseline campus cases."}
