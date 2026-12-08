import json
import secrets
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Optional

from pydantic import BaseModel


# Pydantic models for internal vs public records
class InternalItem(BaseModel):
    """Full item record including private fields."""
    id: str
    report_type: str  # LOST | FOUND
    item_name: str
    category: str
    brand: str
    primary_color: str
    distinguishing_marks: str
    public_summary: str
    hidden_verification_facts: list[str]
    location_zone: str
    reported_at: str
    contact_email: str
    image_b64: Optional[str]
    embedding_json: str
    status: str  # OPEN | MATCHED | RECOVERED
    handoff_pin: Optional[str]


class PublicItem(BaseModel):
    """Public item record without private fields."""
    id: str
    report_type: str  # LOST | FOUND
    item_name: str
    category: str
    brand: str
    primary_color: str
    distinguishing_marks: str
    public_summary: str
    location_zone: str
    reported_at: str
    image_b64: Optional[str]
    status: str  # OPEN | MATCHED | RECOVERED


class Match(BaseModel):
    """Match record."""
    id: str
    lost_item_id: str
    found_item_id: str
    confidence_score: int
    visual_match_notes: str
    spatial_temporal_notes: str
    match_reasoning: str
    status: str  # PENDING_VERIFICATION | VERIFIED | REJECTED
    created_at: str


class AuditLog(BaseModel):
    """Sanitized audit log entry."""
    id: int
    item_id: str
    agent_name: str
    action: str
    latency_ms: int
    status: str = "SUCCESS"
    detail: str = ""
    timestamp: str


def get_connection() -> sqlite3.Connection:
    """Get a thread-safe SQLite connection with Row factory."""
    conn = sqlite3.connect(
        "lost_found.db",
        check_same_thread=False,
        detect_types=sqlite3.PARSE_DECLTYPES
    )
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initialize database with items, matches, and audit_logs tables."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id TEXT PRIMARY KEY,
            report_type TEXT NOT NULL,
            item_name TEXT NOT NULL,
            category TEXT NOT NULL,
            brand TEXT NOT NULL,
            primary_color TEXT NOT NULL,
            distinguishing_marks TEXT NOT NULL,
            public_summary TEXT NOT NULL,
            hidden_verification_facts TEXT NOT NULL,
            location_zone TEXT NOT NULL,
            reported_at TEXT NOT NULL,
            contact_email TEXT NOT NULL,
            image_b64 TEXT,
            embedding_json TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN',
            handoff_pin TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id TEXT PRIMARY KEY,
            lost_item_id TEXT NOT NULL,
            found_item_id TEXT NOT NULL,
            confidence_score INTEGER NOT NULL,
            visual_match_notes TEXT NOT NULL,
            spatial_temporal_notes TEXT NOT NULL,
            match_reasoning TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'PENDING_VERIFICATION',
            created_at TEXT NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            item_id TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            action TEXT NOT NULL,
            latency_ms INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'SUCCESS',
            detail TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS verification_challenges (
            match_id TEXT PRIMARY KEY,
            questions_json TEXT NOT NULL,
            challenge_token TEXT NOT NULL,
            claim_token_hash TEXT,
            expires_at TEXT,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            recipient_email TEXT NOT NULL,
            item_id TEXT NOT NULL,
            match_id TEXT NOT NULL,
            title TEXT NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """)

    # Safe incremental migrations for existing databases
    item_cols = {r[1] for r in cursor.execute("PRAGMA table_info(items)").fetchall()}
    if "claim_token" not in item_cols:
        cursor.execute("ALTER TABLE items ADD COLUMN claim_token TEXT")
    if "confidential_evidence" not in item_cols:
        cursor.execute("ALTER TABLE items ADD COLUMN confidential_evidence TEXT")
    if "private_image_b64" not in item_cols:
        cursor.execute("ALTER TABLE items ADD COLUMN private_image_b64 TEXT")

    chal_cols = {r[1] for r in cursor.execute("PRAGMA table_info(verification_challenges)").fetchall()}
    if "claim_token_hash" not in chal_cols:
        cursor.execute("ALTER TABLE verification_challenges ADD COLUMN claim_token_hash TEXT")
    if "expires_at" not in chal_cols:
        cursor.execute("ALTER TABLE verification_challenges ADD COLUMN expires_at TEXT")
    if "used" not in chal_cols:
        cursor.execute("ALTER TABLE verification_challenges ADD COLUMN used INTEGER NOT NULL DEFAULT 0")

    match_cols = {r[1] for r in cursor.execute("PRAGMA table_info(matches)").fetchall()}
    if "recovery_token" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN recovery_token TEXT")
    if "failed_attempts" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN failed_attempts INTEGER NOT NULL DEFAULT 0")
    if "locked" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN locked INTEGER NOT NULL DEFAULT 0")
    if "pin_expires_at" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN pin_expires_at TEXT")
    if "pin_redeemed" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN pin_redeemed INTEGER NOT NULL DEFAULT 0")
    if "pin_redeemed_at" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN pin_redeemed_at TEXT")
    if "pin_redeemed_by" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN pin_redeemed_by TEXT")
    if "manual_review_reason" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN manual_review_reason TEXT")
    if "manual_reviewed_by" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN manual_reviewed_by TEXT")
    if "manual_reviewed_at" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN manual_reviewed_at TEXT")
    if "recovered_at" not in match_cols:
        cursor.execute("ALTER TABLE matches ADD COLUMN recovered_at TEXT")

    audit_cols = {r[1] for r in cursor.execute("PRAGMA table_info(audit_logs)").fetchall()}
    if "status" not in audit_cols:
        cursor.execute("ALTER TABLE audit_logs ADD COLUMN status TEXT NOT NULL DEFAULT 'SUCCESS'")
    if "detail" not in audit_cols:
        cursor.execute("ALTER TABLE audit_logs ADD COLUMN detail TEXT NOT NULL DEFAULT ''")

    conn.commit()
    conn.close()


def serialize_public_item(row: sqlite3.Row) -> dict:
    """
    Serialize item row to public dict, strictly excluding
    hidden_verification_facts, embedding_json, handoff_pin, contact_email,
    claim_token, and raw distinguishing_marks.
    """
    return {
        "id": row["id"],
        "report_type": row["report_type"],
        "item_name": row["item_name"],
        "category": row["category"],
        "brand": row["brand"],
        "primary_color": row["primary_color"],
        "distinguishing_marks": "",
        "public_summary": row["public_summary"],
        "location_zone": row["location_zone"],
        "reported_at": row["reported_at"],
        "image_b64": row["image_b64"],
        "status": row["status"],
    }


def _generate_fallback_embedding(dim: int = 8) -> list[float]:
    """Generate a deterministic non-zero fallback vector for demo data."""
    base = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8][:dim]
    return [float(v) for v in base]


def insert_item(
    item: dict,
) -> str:
    """Insert an item record. Returns the item ID."""
    item_id = str(uuid.uuid4())

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO items (
            id, report_type, item_name, category, brand, primary_color,
            distinguishing_marks, public_summary, hidden_verification_facts,
            location_zone, reported_at, contact_email, image_b64,
            embedding_json, status, handoff_pin, claim_token,
            confidential_evidence, private_image_b64
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        item_id,
        item["report_type"],
        item["item_name"],
        item["category"],
        item["brand"],
        item["primary_color"],
        item["distinguishing_marks"],
        item["public_summary"],
        json.dumps(item["hidden_verification_facts"]),
        item["location_zone"],
        item["reported_at"],
        item["contact_email"],
        item.get("image_b64"),
        json.dumps(item["embedding_json"]),
        item.get("status", "OPEN"),
        item.get("handoff_pin"),
        item.get("claim_token") or secrets.token_urlsafe(24),
        item.get("confidential_evidence"),
        item.get("private_image_b64"),
    ))

    conn.commit()
    conn.close()
    return item_id


def get_item_by_id(item_id: str) -> Optional[sqlite3.Row]:
    """Get item by ID, returns None if not found."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM items WHERE id = ?", (item_id,))
    row = cursor.fetchone()
    conn.close()
    return row


def list_open_items(report_type: Optional[str] = None) -> list[PublicItem]:
    """
    List all open items (status = 'OPEN').
    If report_type is provided, filter by 'LOST' or 'FOUND'.
    Returns public-only records.
    """
    conn = get_connection()
    cursor = conn.cursor()

    if report_type:
        cursor.execute(
            "SELECT * FROM items WHERE status = 'OPEN' AND report_type = ?",
            (report_type,)
        )
    else:
        cursor.execute("SELECT * FROM items WHERE status = 'OPEN'")

    rows = cursor.fetchall()
    conn.close()

    return [PublicItem(**serialize_public_item(row)) for row in rows]


def update_item_status(item_id: str, status: str) -> bool:
    """Update item status. Returns True if updated, False if not found."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        "UPDATE items SET status = ? WHERE id = ?",
        (status, item_id)
    )

    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def insert_match(
    lost_item_id: str,
    found_item_id: str,
    confidence_score: int,
    visual_match_notes: str,
    spatial_temporal_notes: str,
    match_reasoning: str,
) -> str:
    """Insert a match record. Returns the match ID."""
    match_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO matches (
            id, lost_item_id, found_item_id, confidence_score,
            visual_match_notes, spatial_temporal_notes, match_reasoning,
            status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        match_id,
        lost_item_id,
        found_item_id,
        confidence_score,
        visual_match_notes,
        spatial_temporal_notes,
        match_reasoning,
        "PENDING_VERIFICATION",
        created_at,
    ))

    conn.commit()
    conn.close()
    return match_id


def find_existing_match(lost_item_id: str, found_item_id: str) -> Optional[Match]:
    """Return existing match for a lost/found pair if present."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM matches WHERE lost_item_id = ? AND found_item_id = ?",
        (lost_item_id, found_item_id),
    )
    row = cursor.fetchone()
    conn.close()
    if row:
        return Match(**dict(row))
    return None


def save_verification_challenge(
    match_id: str,
    questions: list[str],
    challenge_token: str,
    claim_token_hash: str,
    expires_at: str,
) -> None:
    """Persist the 3 challenge questions bound to match_id, claimant claim_token_hash, and expiry."""
    created_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO verification_challenges (
            match_id, questions_json, challenge_token, claim_token_hash, expires_at, used, created_at
        )
        VALUES (?, ?, ?, ?, ?, 0, ?)
        ON CONFLICT(match_id) DO UPDATE SET
            questions_json = excluded.questions_json,
            challenge_token = excluded.challenge_token,
            claim_token_hash = excluded.claim_token_hash,
            expires_at = excluded.expires_at,
            used = 0,
            created_at = excluded.created_at
        """,
        (match_id, json.dumps(questions), challenge_token, claim_token_hash, expires_at, created_at),
    )
    conn.commit()
    conn.close()


def get_verification_challenge(match_id: str) -> Optional[dict]:
    """Retrieve stored challenge questions, binding hash, expiry, and usage status for a match."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM verification_challenges WHERE match_id = ?", (match_id,))
    row = cursor.fetchone()
    conn.close()
    if not row:
        return None
    return {
        "match_id": row["match_id"],
        "questions": json.loads(row["questions_json"]),
        "challenge_token": row["challenge_token"],
        "claim_token_hash": row["claim_token_hash"],
        "expires_at": row["expires_at"],
        "used": bool(row["used"]),
        "created_at": row["created_at"],
    }


def consume_verification_challenge_atomic(
    match_id: str,
    challenge_token: str,
    claim_token_hash: str,
) -> tuple[int, Optional[dict], str]:
    """
    Atomically validate and consume a verification challenge token using BEGIN IMMEDIATE.
    Returns (http_status, challenge_dict_or_none, error_detail).
    """
    conn = get_connection()
    try:
        conn.isolation_level = None
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("SELECT * FROM verification_challenges WHERE match_id = ?", (match_id,))
        row = cursor.fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return 403, None, "No active verification challenge exists for this match."
        if row["used"]:
            conn.execute("ROLLBACK")
            return 409, None, "Challenge token has already been used. Request new questions."
        if not secrets.compare_digest(challenge_token, row["challenge_token"]):
            conn.execute("ROLLBACK")
            return 403, None, "Invalid verification challenge token for this match."
        if not row["claim_token_hash"] or not secrets.compare_digest(claim_token_hash, row["claim_token_hash"]):
            conn.execute("ROLLBACK")
            return 403, None, "Challenge token does not belong to this claimant."

        exp_str = row["expires_at"]
        if exp_str:
            try:
                exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > exp_dt:
                    conn.execute("ROLLBACK")
                    return 410, None, "Verification challenge token has expired."
            except ValueError:
                pass

        cursor.execute(
            "UPDATE verification_challenges SET used = 1 WHERE match_id = ? AND used = 0",
            (match_id,),
        )
        if cursor.rowcount != 1:
            conn.execute("ROLLBACK")
            return 409, None, "Challenge token has already been used."

        conn.execute("COMMIT")
        return 200, {
            "match_id": row["match_id"],
            "questions": json.loads(row["questions_json"]),
            "challenge_token": row["challenge_token"],
            "claim_token_hash": row["claim_token_hash"],
            "expires_at": row["expires_at"],
            "used": True,
            "created_at": row["created_at"],
        }, ""
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def increment_match_failed_attempts(match_id: str, max_total_attempts: int = 5) -> tuple[int, bool]:
    """Increment failed verification counter for a match and lock if threshold reached."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT failed_attempts, locked FROM matches WHERE id = ?", (match_id,))
    row = cursor.fetchone()
    if not row:
        conn.close()
        return 0, False
    new_count = (row["failed_attempts"] or 0) + 1
    locked = 1 if new_count >= max_total_attempts else (row["locked"] or 0)
    cursor.execute(
        "UPDATE matches SET failed_attempts = ?, locked = ? WHERE id = ?",
        (new_count, locked, match_id),
    )
    conn.commit()
    conn.close()
    return new_count, bool(locked)


def is_match_locked(match_id: str) -> bool:
    """Check whether a match has been locked due to failed verification attempts."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT locked FROM matches WHERE id = ?", (match_id,))
    row = cursor.fetchone()
    conn.close()
    return bool(row and row["locked"])


def set_match_recovery_details(match_id: str, recovery_token: str, pin_expires_at: str) -> None:
    """Store recovery token and PIN expiry timestamp on a verified match."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE matches
        SET recovery_token = ?, pin_expires_at = ?, pin_redeemed = 0, pin_redeemed_at = NULL, pin_redeemed_by = NULL
        WHERE id = ?
        """,
        (recovery_token, pin_expires_at, match_id),
    )
    conn.commit()
    conn.close()


def redeem_match_pin_atomic(match_id: str, staff_id: str) -> Optional[str]:
    """
    Atomically redeem a verified match's single-use PIN, mark match and both items
    as RECOVERED, and reject competing pending matches on those items.
    Returns redeemed_at ISO timestamp on success, or None if already redeemed/not verified.
    """
    redeemed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    try:
        conn.isolation_level = None
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("SELECT lost_item_id, found_item_id FROM matches WHERE id = ?", (match_id,))
        row = cursor.fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return None

        cursor.execute(
            """
            UPDATE matches
            SET status = 'RECOVERED',
                pin_redeemed = 1,
                pin_redeemed_at = ?,
                pin_redeemed_by = ?,
                recovered_at = ?
            WHERE id = ? AND status = 'VERIFIED' AND COALESCE(pin_redeemed, 0) = 0
            """,
            (redeemed_at, staff_id, redeemed_at, match_id),
        )
        if cursor.rowcount != 1:
            conn.execute("ROLLBACK")
            return None

        lost_id = row["lost_item_id"]
        found_id = row["found_item_id"]
        cursor.execute("UPDATE items SET status = 'RECOVERED' WHERE id IN (?, ?)", (lost_id, found_id))
        cursor.execute(
            """
            UPDATE matches
            SET status = 'REJECTED',
                manual_review_reason = COALESCE(manual_review_reason, 'Closed automatically after competing match recovery')
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
            """,
            (match_id, lost_id, found_id),
        )
        conn.execute("COMMIT")
        return redeemed_at
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def has_competing_active_claim(match_id: str, lost_item_id: str, found_item_id: str) -> bool:
    """Return True if either item is already verified or recovered in another match."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        SELECT 1 FROM matches
        WHERE id != ?
          AND (lost_item_id = ? OR found_item_id = ?)
          AND status IN ('VERIFIED', 'RECOVERED')
        LIMIT 1
        """,
        (match_id, lost_item_id, found_item_id),
    )
    row = cursor.fetchone()
    conn.close()
    return row is not None


def reject_competing_matches(match_id: str, lost_item_id: str, found_item_id: str) -> int:
    """Reject competing pending/manual-review matches once a match is verified/approved."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE matches
        SET status = 'REJECTED',
            manual_review_reason = COALESCE(manual_review_reason, 'Superseded by verified claim on same item')
        WHERE id != ?
          AND (lost_item_id = ? OR found_item_id = ?)
          AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
        """,
        (match_id, lost_item_id, found_item_id),
    )
    count = cursor.rowcount
    conn.commit()
    conn.close()
    return count


def record_manual_review_decision(
    match_id: str,
    status: str,
    audit_reason: str,
    staff_id: str,
) -> str:
    """Persist staff manual review decision and metadata."""
    reviewed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        UPDATE matches
        SET status = ?, manual_review_reason = ?, manual_reviewed_by = ?, manual_reviewed_at = ?
        WHERE id = ?
        """,
        (status, audit_reason, staff_id, reviewed_at, match_id),
    )
    conn.commit()
    conn.close()
    return reviewed_at


def approve_manual_review_atomic(
    match_id: str,
    audit_reason: str,
    staff_id: str,
    handoff_pin: str,
    recovery_token: str,
    pin_expires_at: str,
) -> tuple[int, Optional[str], str]:
    """
    Atomically approve a match under manual review inside BEGIN IMMEDIATE,
    preventing competing claims from both being approved concurrently.
    Returns (http_status, reviewed_at_or_none, error_detail).
    """
    reviewed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    try:
        conn.isolation_level = None
        cursor = conn.cursor()
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute("SELECT * FROM matches WHERE id = ?", (match_id,))
        row = cursor.fetchone()
        if not row:
            conn.execute("ROLLBACK")
            return 404, None, "Match not found"
        if row["status"] not in ("MANUAL_REVIEW_REQUIRED", "PENDING_VERIFICATION"):
            conn.execute("ROLLBACK")
            return 409, None, f"Cannot manually review match in status '{row['status']}'."

        lost_id = row["lost_item_id"]
        found_id = row["found_item_id"]
        cursor.execute(
            """
            SELECT 1 FROM matches
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('VERIFIED', 'RECOVERED')
            LIMIT 1
            """,
            (match_id, lost_id, found_id),
        )
        if cursor.fetchone() is not None:
            conn.execute("ROLLBACK")
            return 409, None, "Cannot approve: item already claimed or recovered in another match."

        cursor.execute(
            """
            UPDATE matches
            SET status = 'VERIFIED',
                recovery_token = ?,
                pin_expires_at = ?,
                pin_redeemed = 0,
                pin_redeemed_at = NULL,
                pin_redeemed_by = NULL,
                manual_review_reason = ?,
                manual_reviewed_by = ?,
                manual_reviewed_at = ?
            WHERE id = ? AND status IN ('MANUAL_REVIEW_REQUIRED', 'PENDING_VERIFICATION')
            """,
            (recovery_token, pin_expires_at, audit_reason, staff_id, reviewed_at, match_id),
        )
        if cursor.rowcount != 1:
            conn.execute("ROLLBACK")
            return 409, None, "Match status changed concurrently."

        cursor.execute("UPDATE items SET handoff_pin = ?, status = 'RECOVERED' WHERE id = ?", (handoff_pin, found_id))
        cursor.execute("UPDATE items SET status = 'RECOVERED' WHERE id = ?", (lost_id,))
        cursor.execute(
            """
            UPDATE matches
            SET status = 'REJECTED',
                manual_review_reason = COALESCE(manual_review_reason, 'Superseded by verified claim on same item')
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
            """,
            (match_id, lost_id, found_id),
        )
        conn.execute("COMMIT")
        return 200, reviewed_at, ""
    except Exception:
        try:
            conn.execute("ROLLBACK")
        except Exception:
            pass
        raise
    finally:
        conn.close()


def _batch_fetch_public_items(cursor: sqlite3.Cursor, item_ids: set[str]) -> dict[str, dict]:
    """Fetch public serialized item dicts for a set of IDs in one query (eliminates N+1)."""
    if not item_ids:
        return {}
    placeholders = ", ".join(["?"] * len(item_ids))
    cursor.execute(f"SELECT * FROM items WHERE id IN ({placeholders})", list(item_ids))
    return {row["id"]: serialize_public_item(row) for row in cursor.fetchall()}


def list_matches_with_items() -> list[dict]:
    """List all matches enriched with public item summaries in 2 queries total."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM matches")
    match_rows = cursor.fetchall()
    item_ids = {r["lost_item_id"] for r in match_rows} | {r["found_item_id"] for r in match_rows}
    items_by_id = _batch_fetch_public_items(cursor, item_ids)
    conn.close()

    result = []
    for row in match_rows:
        m = Match(**dict(row)).model_dump()
        if row["lost_item_id"] in items_by_id:
            m["lost_item"] = items_by_id[row["lost_item_id"]]
        if row["found_item_id"] in items_by_id:
            m["found_item"] = items_by_id[row["found_item_id"]]
        result.append(m)
    return result


def list_staff_desk_matches() -> list[dict]:
    """
    Return matches enriched with public item summaries and desk metadata in 2 queries total
    (strictly excluding PINs, recovery/claim tokens, and private evidence).
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM matches ORDER BY created_at DESC")
    rows = cursor.fetchall()
    item_ids = {r["lost_item_id"] for r in rows} | {r["found_item_id"] for r in rows}
    items_by_id = _batch_fetch_public_items(cursor, item_ids)
    conn.close()

    result: list[dict] = []
    for row in rows:
        m = {
            "id": row["id"],
            "lost_item_id": row["lost_item_id"],
            "found_item_id": row["found_item_id"],
            "confidence_score": row["confidence_score"],
            "visual_match_notes": row["visual_match_notes"],
            "spatial_temporal_notes": row["spatial_temporal_notes"],
            "match_reasoning": row["match_reasoning"],
            "status": row["status"],
            "created_at": row["created_at"],
            "pin_expires_at": row["pin_expires_at"],
            "pin_redeemed": bool(row["pin_redeemed"]),
            "pin_redeemed_at": row["pin_redeemed_at"],
            "pin_redeemed_by": row["pin_redeemed_by"],
            "manual_review_reason": row["manual_review_reason"],
            "manual_reviewed_by": row["manual_reviewed_by"],
            "manual_reviewed_at": row["manual_reviewed_at"],
            "recovered_at": row["recovered_at"],
        }
        if row["lost_item_id"] in items_by_id:
            m["lost_item"] = items_by_id[row["lost_item_id"]]
        if row["found_item_id"] in items_by_id:
            m["found_item"] = items_by_id[row["found_item_id"]]
        result.append(m)
    return result


def get_match_recovery_record(match_id: str) -> Optional[dict]:
    """Fetch internal match + found item PIN + lost item claim token for authorized recovery access."""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM matches WHERE id = ?", (match_id,))
    match_row = cursor.fetchone()
    if not match_row:
        conn.close()
        return None
    cursor.execute("SELECT id, handoff_pin, status FROM items WHERE id = ?", (match_row["found_item_id"],))
    found_row = cursor.fetchone()
    cursor.execute("SELECT id, claim_token, contact_email FROM items WHERE id = ?", (match_row["lost_item_id"],))
    lost_row = cursor.fetchone()
    conn.close()
    return {
        "match": dict(match_row),
        "found_item": dict(found_row) if found_row else None,
        "lost_item": dict(lost_row) if lost_row else None,
    }


def create_notification(
    recipient_email: str,
    item_id: str,
    match_id: str,
    title: str,
    message: str,
) -> str:
    """Create a scoped in-app notification record."""
    notif_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO notifications (id, recipient_email, item_id, match_id, title, message, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (notif_id, recipient_email.lower().strip(), item_id, match_id, title, message, created_at),
    )
    conn.commit()
    conn.close()
    return notif_id


def list_notifications_for_claim_tokens(claim_tokens: list[str]) -> list[dict]:
    """Return notifications strictly belonging to items owned by the given claim tokens."""
    clean_tokens = [t.strip() for t in claim_tokens if t and t.strip()]
    if not clean_tokens:
        return []
    placeholders = ", ".join(["?"] * len(clean_tokens))
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"""
        SELECT n.id, n.item_id, n.match_id, n.title, n.message, n.is_read, n.created_at
        FROM notifications n
        INNER JOIN items i ON n.item_id = i.id
        WHERE i.claim_token IN ({placeholders})
        ORDER BY n.created_at DESC
        LIMIT 30
        """,
        clean_tokens,
    )
    rows = cursor.fetchall()
    conn.close()
    return [dict(r) for r in rows]


def mark_notification_read(notification_id: str, claim_tokens: list[str]) -> bool:
    """Mark a notification as read only if owned by one of the caller's claim tokens."""
    clean_tokens = [t.strip() for t in claim_tokens if t and t.strip()]
    if not clean_tokens:
        return False
    placeholders = ", ".join(["?"] * len(clean_tokens))
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        f"""
        UPDATE notifications
        SET is_read = 1
        WHERE id = ?
          AND item_id IN (SELECT id FROM items WHERE claim_token IN ({placeholders}))
        """,
        [notification_id, *clean_tokens],
    )
    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def list_matches() -> list[Match]:
    """List all matches."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM matches")
    rows = cursor.fetchall()
    conn.close()

    return [Match(**dict(row)) for row in rows]


def get_match_by_id(match_id: str) -> Optional[Match]:
    """Get match by ID, returns None if not found."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT * FROM matches WHERE id = ?", (match_id,))
    row = cursor.fetchone()
    conn.close()

    if row:
        return Match(**dict(row))
    return None


def update_match_status(match_id: str, status: str) -> bool:
    """Update match status. Returns True if updated, False if not found."""
    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute(
        "UPDATE matches SET status = ? WHERE id = ?",
        (status, match_id)
    )

    updated = cursor.rowcount > 0
    conn.commit()
    conn.close()
    return updated


def log_agent_event(
    item_id: str,
    agent_name: str,
    action: str,
    latency_ms: int,
    status: str = "SUCCESS",
    detail: str = "",
) -> None:
    """Log a sanitized agent execution event."""
    timestamp = datetime.now(timezone.utc).isoformat()

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO audit_logs (item_id, agent_name, action, latency_ms, status, detail, timestamp)
        VALUES (?, ?, ?, ?, ?, ?, ?)
    """, (item_id, agent_name, action, latency_ms, status, detail[:300], timestamp))

    conn.commit()
    conn.close()


def list_audit_logs(item_id: Optional[str] = None) -> list[AuditLog]:
    """List audit logs, optionally filtered by item_id."""
    conn = get_connection()
    cursor = conn.cursor()

    if item_id:
        cursor.execute(
            "SELECT * FROM audit_logs WHERE item_id = ? ORDER BY timestamp",
            (item_id,)
        )
    else:
        cursor.execute("SELECT * FROM audit_logs ORDER BY timestamp")

    rows = cursor.fetchall()
    conn.close()

    return [AuditLog(**dict(row)) for row in rows]


def seed_demo_data() -> None:
    """
    Seed 4 realistic campus cases with deterministic 8-dim fallback vectors.
    Includes 1 pre-linked high-confidence match (confidence_score=91):
    - Lost Sony WH-1000XM4 Headphones at Central Library
    - Found Black Sony Headphones at Library Reading Hall
    """
    now = datetime.now(timezone.utc).isoformat()

    # Check if we already have the pre-seeded demo items
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT id FROM items WHERE item_name = ?",
        ("Matte Black Sony WH-1000XM4 Headphones in Hard Case",)
    )
    lost_row = cursor.fetchone()

    cursor.execute(
        "SELECT id FROM items WHERE item_name IN (?, ?)",
        (
            "Black Over-Ear Sony Headphones in Hard Case",
            "Black Over-Ear Sony Headphones with custom sticker inside case",
        ),
    )
    found_row = cursor.fetchone()

    # If we have the exact demo items, sanitize any legacy public wording & handle pre-linked match
    if lost_row and found_row:
        lost_id = lost_row["id"]
        found_id = found_row["id"]

        cursor.execute(
            "UPDATE items SET item_name = ? WHERE id = ? AND item_name = ?",
            (
                "Black Over-Ear Sony Headphones in Hard Case",
                found_id,
                "Black Over-Ear Sony Headphones with custom sticker inside case",
            ),
        )

        # Reset item statuses to OPEN for fresh demo
        cursor.execute(
            "UPDATE items SET status = 'OPEN' WHERE id IN (?, ?) AND status != 'OPEN'",
            (lost_id, found_id)
        )

        # Check if match exists and reset if VERIFIED + sanitize legacy match notes
        cursor.execute(
            "SELECT id, status, visual_match_notes FROM matches WHERE lost_item_id = ? AND found_item_id = ?",
            (lost_id, found_id)
        )
        match_row = cursor.fetchone()

        if match_row:
            if "astronaut" in (match_row["visual_match_notes"] or "").lower():
                cursor.execute(
                    """
                    UPDATE matches
                    SET visual_match_notes = ?, match_reasoning = ?
                    WHERE id = ?
                    """,
                    (
                        "Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern.",
                        "Item category, brand, color, and overall accessory profile align closely.",
                        match_row["id"],
                    ),
                )
            if match_row["status"] in ("VERIFIED", "MANUAL_REVIEW_REQUIRED"):
                cursor.execute(
                    """
                    UPDATE matches
                    SET status = 'PENDING_VERIFICATION', failed_attempts = 0, locked = 0,
                        recovery_token = NULL, pin_expires_at = NULL, pin_redeemed = 0,
                        pin_redeemed_at = NULL, pin_redeemed_by = NULL
                    WHERE id = ?
                    """,
                    (match_row["id"],)
                )
            conn.commit()
        else:
            # No match exists - create it
            match_id = str(uuid.uuid4())
            cursor.execute("""
                INSERT INTO matches (
                    id, lost_item_id, found_item_id, confidence_score,
                    visual_match_notes, spatial_temporal_notes, match_reasoning,
                    status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                match_id,
                lost_id,
                found_id,
                91,
                "Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern.",
                "Central Library and Library Reading Hall are adjacent areas within the Library zone.",
                "Item category, brand, color, and overall accessory profile align closely.",
                "PENDING_VERIFICATION",
                now,
            ))
            conn.commit()
        conn.close()
        return
    conn.close()

    fallback_vec = _generate_fallback_embedding(8)

    # Item 1: Lost Sony WH-1000XM4 Headphones at Central Library
    lost_headphones = {
        "report_type": "LOST",
        "item_name": "Matte Black Sony WH-1000XM4 Headphones in Hard Case",
        "category": "Electronics",
        "brand": "Sony",
        "primary_color": "Matte Black",
        "distinguishing_marks": "Holographic astronaut sticker on case lid, silver braided 3.5mm aux cable in mesh pocket, slight scuff mark on left earcup hinge",
        "public_summary": "Lost premium Sony WH-1000XM4 noise-cancelling headphones in a hard storage case near Central Library.",
        "hidden_verification_facts": [
            "Holographic astronaut sticker inside the lid",
            "Silver braided 3.5mm aux cable in mesh pocket",
            "Slight scuff mark on left earcup hinge"
        ],
        "location_zone": "Central Library",
        "reported_at": now,
        "contact_email": "vamshi.student@campus.edu",
        "embedding_json": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8],
        "status": "OPEN",
    }
    lost_headphone_id = insert_item(lost_headphones)

    # Item 2: Found Black Sony Headphones at Library Reading Hall (will match above)
    found_headphones = {
        "report_type": "FOUND",
        "item_name": "Black Over-Ear Sony Headphones in Hard Case",
        "category": "Electronics",
        "brand": "Sony",
        "primary_color": "Black",
        "distinguishing_marks": "Holographic astronaut sticker inside lid, silver braided aux cable, scuff on left hinge",
        "public_summary": "Found black Sony over-ear wireless headphones with carrying case at Library Reading Hall.",
        "hidden_verification_facts": [
            "Holographic astronaut sticker inside the lid",
            "Silver braided 3.5mm aux cable in mesh pocket",
            "Slight scuff mark on left earcup hinge"
        ],
        "location_zone": "Library Reading Hall",
        "reported_at": now,
        "contact_email": "found.by.student@campus.edu",
        "embedding_json": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8],
        "status": "OPEN",
    }
    found_headphone_id = insert_item(found_headphones)

    # Create pre-linked high-confidence match
    match_id = str(uuid.uuid4())

    conn = get_connection()
    cursor = conn.cursor()

    cursor.execute("""
        INSERT INTO matches (
            id, lost_item_id, found_item_id, confidence_score,
            visual_match_notes, spatial_temporal_notes, match_reasoning,
            status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        match_id,
        lost_headphone_id,
        found_headphone_id,
        91,
        "Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern.",
        "Central Library and Library Reading Hall are adjacent areas within the Library zone.",
        "Item category, brand, color, and overall accessory profile align closely.",
        "PENDING_VERIFICATION",
        now,
    ))

    conn.commit()
    conn.close()

    # Item 3: Lost MacBook Air at Cafeteria
    macbook = {
        "report_type": "LOST",
        "item_name": "Silver MacBook Air M2 13-inch Sleeve & Charger",
        "category": "Electronics",
        "brand": "Apple",
        "primary_color": "Silver",
        "distinguishing_marks": "67W dual USB-C adapter with blue tape on cable, small coffee stain on bottom-left corner of grey felt sleeve",
        "public_summary": "Lost MacBook Air M2 13-inch laptop with charger and grey felt sleeve in Cafeteria.",
        "hidden_verification_facts": [
            "67W dual USB-C adapter with blue tape on cable",
            "Small coffee stain on bottom-left corner of grey felt sleeve",
            "Custom engraving 'Vamshi 2024' on bottom of laptop"
        ],
        "location_zone": "Cafeteria",
        "reported_at": now,
        "contact_email": "vamshi.student@campus.edu",
        "embedding_json": [0.2, 0.4, 0.6, 0.8, 0.1, 0.3, 0.5, 0.7],
        "status": "OPEN",
    }
    insert_item(macbook)

    # Item 4: Found Hydro Flask at Indoor Play Area
    water_bottle = {
        "report_type": "FOUND",
        "item_name": "Blue Hydro Flask 32oz Water Bottle",
        "category": "Accessories",
        "brand": "Hydro Flask",
        "primary_color": "Blue",
        "distinguishing_marks": "Dented bottom rim, campus coding club sticker near cap",
        "public_summary": "Found blue Hydro Flask 32oz water bottle with coding club sticker at Indoor Play Area.",
        "hidden_verification_facts": [
            "Dented bottom rim",
            "Campus coding club sticker near cap",
            "Scratch on side from gym bag zipper"
        ],
        "location_zone": "Indoor Play Area",
        "reported_at": now,
        "contact_email": "found.by.jane@campus.edu",
        "embedding_json": [0.3, 0.6, 0.9, 0.2, 0.5, 0.8, 0.1, 0.4],
        "status": "OPEN",
    }
    insert_item(water_bottle)