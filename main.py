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
from core.security import (
    SlidingWindowRateLimiter,
    hash_token,
    sanitize_text,
    validate_email,
    validate_image_upload,
)
from db import database as db
from db.database import (
    create_notification,
    get_item_by_id,
    get_match_by_id,
    get_match_recovery_record,
    get_verification_challenge,
    has_competing_active_claim,
    increment_match_failed_attempts,
    init_db,
    is_match_locked,
    list_audit_logs,
    list_matches,
    list_notifications_for_claim_tokens,
    list_open_items,
    list_staff_desk_matches,
    log_agent_event,
    mark_notification_read,
    record_manual_review_decision,
    redeem_match_pin_atomic,
    reject_competing_matches,
    seed_demo_data,
    serialize_public_item,
)
from agents.orchestrator import OrchestratorAgent
from agents.recovery_agent import RecoveryAgent


rate_limiter = SlidingWindowRateLimiter(max_attempts=3, window_seconds=600)
question_rate_limiter = SlidingWindowRateLimiter(max_attempts=5, window_seconds=600)
report_rate_limiter = SlidingWindowRateLimiter(max_attempts=10, window_seconds=600)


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


def _client_key(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return (request.client.host if request.client else "") or "unknown"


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


def _parse_claim_tokens(
    x_claim_token: Optional[str],
    x_claim_tokens: Optional[str],
    authorization: Optional[str] = None,
) -> list[str]:
    tokens: list[str] = []
    bearer = _extract_bearer(authorization)
    if bearer:
        tokens.append(bearer)
    if x_claim_token:
        tokens.append(x_claim_token.strip())
    if x_claim_tokens:
        tokens.extend([t.strip() for t in x_claim_tokens.split(",") if t.strip()])
    return list(dict.fromkeys(tokens))


def _require_claim_token_for_match(
    match_lost_item_id: str,
    claim_tokens: list[str],
) -> str:
    """
    Strictly require a valid lost-report claim token for verification operations.
    Anonymous and email-only authorization are rejected.
    """
    if not claim_tokens:
        raise HTTPException(
            status_code=401,
            detail="A valid lost-report claim token is required for ownership verification.",
        )

    lost_row = get_item_by_id(match_lost_item_id)
    if not lost_row:
        raise HTTPException(status_code=404, detail="Lost item not found")

    stored_token = (lost_row["claim_token"] or "").strip()
    if not stored_token:
        raise HTTPException(status_code=403, detail="Unauthorized: no claim token registered for this report.")

    for candidate in claim_tokens:
        if secrets.compare_digest(candidate, stored_token):
            return candidate

    raise HTTPException(status_code=403, detail="Unauthorized claim token for this match.")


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
    Strictly redacts hidden_verification_facts, confidential_evidence, private_image_b64,
    embedding_json, handoff_pin, contact_email, claim_token, and raw distinguishing_marks.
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
    request: Request,
    report_type: str = Form(...),
    description: str = Form(...),
    location_zone: str = Form(...),
    contact_email: str = Form(...),
    reported_at: Optional[str] = Form(None),
    confidential_evidence: Optional[str] = Form(None),
    image: Optional[UploadFile] = File(None),
    private_image: Optional[UploadFile] = File(None),
):
    """
    Submit a new lost/found report.
    Validates inputs, verifies real image bytes, rate-limits AI intake, and runs Orchestrator -> Intake -> Matcher.
    """
    client_ip = _client_key(request)
    if not report_rate_limiter.is_allowed(client_ip, "create_report"):
        raise HTTPException(
            status_code=429,
            detail="Too many report submissions from this client. Please wait before submitting again.",
        )

    report_type = sanitize_text(report_type).upper()
    description = sanitize_text(description)
    location_zone = sanitize_text(location_zone, max_len=120)
    try:
        clean_email = validate_email(sanitize_text(contact_email, max_len=254))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    reported_at_clean = sanitize_text(reported_at, max_len=64) if reported_at else None
    conf_clean = sanitize_text(confidential_evidence, max_len=1000) if confidential_evidence else None

    if report_type not in ("LOST", "FOUND"):
        raise HTTPException(status_code=400, detail=f"Invalid report_type: {report_type}. Must be 'LOST' or 'FOUND'")

    if not description or len(description) < 5:
        raise HTTPException(status_code=400, detail="A description of at least 5 characters is required.")

    if not location_zone:
        raise HTTPException(status_code=400, detail="Location zone is required.")

    image_bytes = None
    mime_type = None
    if image and image.filename:
        content = await image.read()
        if content:
            try:
                mime_type = validate_image_upload(content_type=image.content_type or "", data=content)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
            image_bytes = content

    private_image_bytes = None
    private_mime_type = None
    if private_image and private_image.filename:
        priv_content = await private_image.read()
        if priv_content:
            try:
                private_mime_type = validate_image_upload(content_type=private_image.content_type or "", data=priv_content)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=f"Private evidence photo invalid: {e}")
            private_image_bytes = priv_content

    report_rate_limiter.record_attempt(client_ip, "create_report")

    orchestrator = OrchestratorAgent()
    result = await orchestrator.process_new_report(
        report_type=report_type,
        description=description,
        location_zone=location_zone,
        contact_email=clean_email,
        image_bytes=image_bytes,
        mime_type=mime_type,
        reported_at=reported_at_clean,
        confidential_evidence=conf_clean,
        private_image_bytes=private_image_bytes,
        private_mime_type=private_mime_type,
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
    request: Request,
    body: Optional[dict] = Body(None),
    authorization: Optional[str] = Header(None),
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """
    Generate and persist 3 privacy-safe verification questions from private finder clues.
    Requires a valid lost-report claim token and rate-limits question generation.
    """
    match = get_match_by_id(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    if match.status in ("VERIFIED", "RECOVERED"):
        raise HTTPException(status_code=409, detail="This match has already been verified or recovered.")
    if match.status == "REJECTED":
        raise HTTPException(status_code=409, detail="This match has been closed.")
    if match.status == "MANUAL_REVIEW_REQUIRED":
        raise HTTPException(
            status_code=422,
            detail="Insufficient private finder evidence for automated questions. Manual desk review required.",
        )
    if has_competing_active_claim(match_id, match.lost_item_id, match.found_item_id):
        raise HTTPException(
            status_code=409,
            detail="This item has already been claimed or recovered in another match.",
        )

    if is_match_locked(match_id):
        raise HTTPException(status_code=429, detail="Verification locked due to repeated failed attempts.")

    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens, authorization)
    matched_claim_token = _require_claim_token_for_match(match.lost_item_id, tokens)

    client_ip = _client_key(request)
    if not question_rate_limiter.is_allowed(f"{client_ip}:{hash_token(matched_claim_token)[:12]}", match_id):
        raise HTTPException(status_code=429, detail="Too many verification challenge requests. Please wait.")
    question_rate_limiter.record_attempt(f"{client_ip}:{hash_token(matched_claim_token)[:12]}", match_id)

    orchestrator = OrchestratorAgent()
    result = await orchestrator.generate_verification_challenge(match_id, matched_claim_token)
    if "error" in result:
        raise HTTPException(status_code=result.get("error_code", 502), detail=result["error"])

    return {
        "match_id": match_id,
        "questions": result["questions"],
        "challenge_token": result["challenge_token"],
        "challenge_expires_at": result["challenge_expires_at"],
        "trace": result.get("trace", []),
    }


@app.post("/api/matches/{match_id}/verify")
async def verify_match(
    match_id: str,
    body: dict = Body(...),
    authorization: Optional[str] = Header(None),
    x_claim_token: Optional[str] = Header(None),
    x_claim_tokens: Optional[str] = Header(None),
):
    """
    Verify ownership against a match.
    Strictly requires a valid lost-report claim token AND an active, unexpired,
    claimant-bound, match-bound, single-use challenge_token.
    """
    claimant_answers = body.get("claimant_answers")
    client_id = sanitize_text(str(body.get("client_id", "anonymous"))) or "anonymous"
    challenge_token = str(body.get("challenge_token") or "").strip()

    match = get_match_by_id(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    if match.status in ("VERIFIED", "RECOVERED"):
        raise HTTPException(status_code=409, detail="This match has already been verified or recovered.")
    if match.status == "REJECTED":
        raise HTTPException(status_code=409, detail="This match has been closed.")
    if match.status == "MANUAL_REVIEW_REQUIRED":
        raise HTTPException(
            status_code=422,
            detail="Insufficient private finder evidence. This match requires manual staff review.",
        )
    if has_competing_active_claim(match_id, match.lost_item_id, match.found_item_id):
        raise HTTPException(
            status_code=409,
            detail="This item has already been claimed or recovered in another match.",
        )

    if is_match_locked(match_id):
        raise HTTPException(
            status_code=429,
            detail="Verification for this match is locked due to repeated failed attempts.",
        )

    tokens = _parse_claim_tokens(x_claim_token, x_claim_tokens, authorization)
    matched_claim_token = _require_claim_token_for_match(match.lost_item_id, tokens)

    if not challenge_token:
        raise HTTPException(status_code=401, detail="A valid challenge_token is required.")

    stored_challenge = get_verification_challenge(match_id)
    if not stored_challenge:
        raise HTTPException(status_code=403, detail="No active verification challenge exists for this match.")
    if stored_challenge.get("used"):
        raise HTTPException(status_code=409, detail="Challenge token has already been used. Request new questions.")
    if not secrets.compare_digest(challenge_token, stored_challenge["challenge_token"]):
        raise HTTPException(status_code=403, detail="Invalid verification challenge token for this match.")
    if not stored_challenge.get("claim_token_hash") or not secrets.compare_digest(
        hash_token(matched_claim_token), stored_challenge["claim_token_hash"]
    ):
        raise HTTPException(status_code=403, detail="Challenge token does not belong to this claimant.")

    exp_str = stored_challenge.get("expires_at")
    if exp_str:
        try:
            exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if datetime.now(timezone.utc) > exp_dt:
                raise HTTPException(status_code=410, detail="Verification challenge token has expired.")
        except ValueError:
            pass

    if not isinstance(claimant_answers, list) or len(claimant_answers) < 2:
        raise HTTPException(status_code=400, detail="Claimant answers must be provided for all verification questions.")

    # Enforce per-claimant and per-client rate limiting
    rate_key = f"{client_id}:{hash_token(matched_claim_token)[:12]}"
    if not rate_limiter.is_allowed(rate_key, match_id):
        raise HTTPException(
            status_code=429,
            detail="Too many verification attempts. Please try again later.",
        )
    rate_limiter.record_attempt(rate_key, match_id)

    sanitized_answers = [sanitize_text(str(ans), max_len=400) for ans in claimant_answers]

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

    if match.get("status") not in ("VERIFIED", "RECOVERED"):
        raise HTTPException(status_code=409, detail="Match has not completed ownership verification.")

    pin_redeemed = bool(match.get("pin_redeemed")) or match.get("status") == "RECOVERED"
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
    Atomic, single-use, expiry-checked recovery PIN redemption by authorized campus staff.
    Confirms physical handover, prevents duplicate redemption, and marks both items + match RECOVERED.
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
    if match.get("status") == "RECOVERED" or match.get("pin_redeemed"):
        raise HTTPException(status_code=409, detail="Recovery PIN has already been redeemed.")
    if match.get("status") != "VERIFIED":
        raise HTTPException(status_code=409, detail="Match is not verified for PIN redemption.")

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

    redeemed_at = redeem_match_pin_atomic(match_id, staff_id)
    if not redeemed_at:
        raise HTTPException(status_code=409, detail="Recovery PIN has already been redeemed.")

    lost_row = get_item_by_id(match["lost_item_id"])
    found_row = get_item_by_id(match["found_item_id"])
    if lost_row and lost_row["contact_email"]:
        create_notification(
            recipient_email=lost_row["contact_email"],
            item_id=lost_row["id"],
            match_id=match_id,
            title="Recovery completed",
            message=f"Physical handover confirmed for '{lost_row['item_name']}' at the Security Desk.",
        )
    if found_row and found_row["contact_email"]:
        create_notification(
            recipient_email=found_row["contact_email"],
            item_id=found_row["id"],
            match_id=match_id,
            title="Item returned to owner",
            message=f"Your found report '{found_row['item_name']}' has been marked RECOVERED after PIN redemption.",
        )

    log_agent_event(match_id, "RecoveryAgent", "redeem_pin", 1, status="SUCCESS", detail="PIN redeemed atomically; handover confirmed")
    log_agent_event(match_id, "OrchestratorAgent", "complete_recovery", 1, status="SUCCESS", detail="Match and items marked RECOVERED")

    return {
        "redeemed": True,
        "status": "RECOVERED",
        "match_id": match_id,
        "redeemed_at": redeemed_at,
        "redeemed_by": staff_id,
    }


@app.get("/api/staff/desk")
async def get_staff_desk(
    authorization: Optional[str] = Header(None),
    x_staff_token: Optional[str] = Header(None),
):
    """
    Authenticated Security Desk view returning pending claims, manual review queue,
    verified pickups, and recovered items (strictly excluding PINs, tokens, and private evidence).
    """
    _require_staff_token(x_staff_token, authorization)
    matches = list_staff_desk_matches()
    counts = {
        "pending": sum(1 for m in matches if m["status"] == "PENDING_VERIFICATION"),
        "manual_review": sum(1 for m in matches if m["status"] == "MANUAL_REVIEW_REQUIRED"),
        "verified": sum(1 for m in matches if m["status"] == "VERIFIED"),
        "recovered": sum(1 for m in matches if m["status"] == "RECOVERED"),
        "rejected": sum(1 for m in matches if m["status"] == "REJECTED"),
    }
    return {"matches": matches, "counts": counts}


@app.post("/api/matches/{match_id}/manual-review")
async def manual_review_match(
    match_id: str,
    body: dict = Body(...),
    authorization: Optional[str] = Header(None),
    x_staff_token: Optional[str] = Header(None),
):
    """
    Authorized staff approval or rejection for insufficient-evidence or pending matches
    with a mandatory audit reason. Never auto-approves insufficient evidence.
    """
    _require_staff_token(x_staff_token, authorization)

    decision = sanitize_text(str(body.get("decision", ""))).upper().strip()
    audit_reason = sanitize_text(str(body.get("audit_reason", "")), max_len=500).strip()
    staff_id = sanitize_text(str(body.get("staff_id", "security-desk"))).strip() or "security-desk"

    if decision not in ("APPROVE", "REJECT"):
        raise HTTPException(status_code=400, detail="Decision must be 'APPROVE' or 'REJECT'.")
    if len(audit_reason) < 5:
        raise HTTPException(status_code=400, detail="A mandatory audit reason (at least 5 characters) is required.")

    match = get_match_by_id(match_id)
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")

    if match.status not in ("MANUAL_REVIEW_REQUIRED", "PENDING_VERIFICATION"):
        raise HTTPException(status_code=409, detail=f"Cannot manually review match in status '{match.status}'.")

    lost_row = get_item_by_id(match.lost_item_id)
    found_row = get_item_by_id(match.found_item_id)
    if not lost_row or not found_row:
        raise HTTPException(status_code=404, detail="Associated item record not found.")

    lost_item = dict(lost_row)
    found_item = dict(found_row)

    if decision == "APPROVE":
        if has_competing_active_claim(match_id, match.lost_item_id, match.found_item_id):
            raise HTTPException(status_code=409, detail="Cannot approve: item already claimed or recovered in another match.")

        recovery = RecoveryAgent()
        handoff = recovery.initiate_handoff(match_id, lost_item, found_item)
        reviewed_at = record_manual_review_decision(match_id, "VERIFIED", audit_reason, staff_id)
        reject_competing_matches(match_id, match.lost_item_id, match.found_item_id)

        if lost_item.get("contact_email"):
            create_notification(
                recipient_email=lost_item["contact_email"],
                item_id=lost_item["id"],
                match_id=match_id,
                title="Manual review approved — ready for pickup",
                message=f"Security Desk approved claim for '{lost_item['item_name']}'. Check your recovery receipt for pickup PIN.",
            )
        if found_item.get("contact_email"):
            create_notification(
                recipient_email=found_item["contact_email"],
                item_id=found_item["id"],
                match_id=match_id,
                title="Manual review approved",
                message=f"Security Desk approved claimant verification for '{found_item['item_name']}'.",
            )

        log_agent_event(match_id, "VerificationAgent", "manual_review_approve", 1, status="SUCCESS", detail=f"Approved by {staff_id}")
        log_agent_event(match_id, "RecoveryAgent", "initiate_handoff", 1, status="SUCCESS", detail="Issued PIN after manual staff approval")
        log_agent_event(match_id, "OrchestratorAgent", "complete_manual_review", 1, status="SUCCESS", detail="Manual review approved")

        return {
            "match_id": match_id,
            "decision": "APPROVE",
            "status": "VERIFIED",
            "reviewed_by": staff_id,
            "reviewed_at": reviewed_at,
            "audit_reason": audit_reason,
            "handoff": handoff,
        }

    # REJECT
    reviewed_at = record_manual_review_decision(match_id, "REJECTED", audit_reason, staff_id)
    if lost_item.get("contact_email"):
        create_notification(
            recipient_email=lost_item["contact_email"],
            item_id=lost_item["id"],
            match_id=match_id,
            title="Manual review rejected",
            message=f"Security Desk declined match claim for '{lost_item['item_name']}': {audit_reason}",
        )
    if found_item.get("contact_email"):
        create_notification(
            recipient_email=found_item["contact_email"],
            item_id=found_item["id"],
            match_id=match_id,
            title="Match claim declined",
            message=f"Security Desk declined a claim on '{found_item['item_name']}'. Item remains open for valid owner.",
        )

    log_agent_event(match_id, "VerificationAgent", "manual_review_reject", 1, status="FAILED", detail=f"Rejected by {staff_id}")
    log_agent_event(match_id, "OrchestratorAgent", "complete_manual_review", 1, status="SUCCESS", detail="Manual review rejected")

    return {
        "match_id": match_id,
        "decision": "REJECT",
        "status": "REJECTED",
        "reviewed_by": staff_id,
        "reviewed_at": reviewed_at,
        "audit_reason": audit_reason,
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
        "left on a booth table near the Cafeteria coffee counter."
    )
    demo_conf = (
        "Small coding club sticker on the inner flap; "
        "67W dual USB-C adapter with blue tape on cable inside side pouch; "
        "custom engraving Vamshi 2024 on bottom of laptop."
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
        confidential_evidence=demo_conf,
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
    question_rate_limiter.attempts.clear()
    report_rate_limiter.attempts.clear()
    seed_demo_data()
    return {"status": "reset", "message": "Demo state reset to 4 baseline campus cases."}
