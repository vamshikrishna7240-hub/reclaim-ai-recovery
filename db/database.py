import json
import os
import secrets
import sqlite3
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from pydantic import BaseModel

import core.config as app_config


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
    status: str  # PENDING_VERIFICATION | MANUAL_REVIEW_REQUIRED | VERIFIED | REJECTED | RECOVERED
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


def _get_database_url() -> str:
    return (os.getenv("DATABASE_URL", "") or app_config.DATABASE_URL).strip()


def is_postgres_url(url: Optional[str] = None) -> bool:
    target = (url if url is not None else _get_database_url()).strip().lower()
    return target.startswith("postgresql://") or target.startswith("postgres://")


def _is_postgres_conn(conn: Any) -> bool:
    return not isinstance(conn, sqlite3.Connection)


def _adapt_sql(sql: str, is_pg: bool) -> str:
    if not is_pg:
        return sql
    return sql.replace("?", "%s")


def _exec(cursor: Any, sql: str, params: Any = (), is_pg: bool = False) -> Any:
    return cursor.execute(_adapt_sql(sql, is_pg), params)


def _begin_atomic(conn: Any, cursor: Any, is_pg: bool) -> None:
    if not is_pg:
        conn.isolation_level = None
        cursor.execute("BEGIN IMMEDIATE")


def _commit_atomic(conn: Any, is_pg: bool) -> None:
    if is_pg:
        conn.commit()
    else:
        conn.execute("COMMIT")


def _rollback_atomic(conn: Any, is_pg: bool) -> None:
    try:
        if is_pg:
            conn.rollback()
        else:
            conn.execute("ROLLBACK")
    except Exception:
        pass


def get_connection() -> Any:
    """
    Get a database connection.
    Uses PostgreSQL (psycopg with dict_row) when DATABASE_URL is configured,
    otherwise falls back to local SQLite.
    """
    db_url = _get_database_url()
    if is_postgres_url(db_url):
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(db_url, row_factory=dict_row)

    sqlite_path = "/tmp/lost_found.db" if os.getenv("VERCEL") else "lost_found.db"
    conn = sqlite3.connect(
        sqlite_path,
        check_same_thread=False,
        detect_types=sqlite3.PARSE_DECLTYPES,
    )
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    """Initialize database schema and safe incremental migrations for SQLite or PostgreSQL."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()

    try:
        if is_pg:
            cursor.execute("SELECT pg_advisory_xact_lock(948271)")
            audit_id_col = "id SERIAL PRIMARY KEY"
            rate_limit_id_col = "id SERIAL PRIMARY KEY"
            rate_limit_ts_col = "created_at DOUBLE PRECISION NOT NULL"
        else:
            audit_id_col = "id INTEGER PRIMARY KEY AUTOINCREMENT"
            rate_limit_id_col = "id INTEGER PRIMARY KEY AUTOINCREMENT"
            rate_limit_ts_col = "created_at REAL NOT NULL"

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
                handoff_pin TEXT,
                claim_token TEXT,
                confidential_evidence TEXT,
                private_image_b64 TEXT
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
                created_at TEXT NOT NULL,
                recovery_token TEXT,
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked INTEGER NOT NULL DEFAULT 0,
                pin_expires_at TEXT,
                pin_redeemed INTEGER NOT NULL DEFAULT 0,
                pin_redeemed_at TEXT,
                pin_redeemed_by TEXT,
                manual_review_reason TEXT,
                manual_reviewed_by TEXT,
                manual_reviewed_at TEXT,
                recovered_at TEXT
            )
        """)

        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS audit_logs (
                {audit_id_col},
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

        cursor.execute(f"""
            CREATE TABLE IF NOT EXISTS rate_limits (
                {rate_limit_id_col},
                scope_key TEXT NOT NULL,
                {rate_limit_ts_col}
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_rate_limits_scope_time ON rate_limits (scope_key, created_at)"
        )

        # Safe incremental migrations for pre-existing tables
        if is_pg:
            pg_migrations = [
                "ALTER TABLE items ADD COLUMN IF NOT EXISTS claim_token TEXT",
                "ALTER TABLE items ADD COLUMN IF NOT EXISTS confidential_evidence TEXT",
                "ALTER TABLE items ADD COLUMN IF NOT EXISTS private_image_b64 TEXT",
                "ALTER TABLE verification_challenges ADD COLUMN IF NOT EXISTS claim_token_hash TEXT",
                "ALTER TABLE verification_challenges ADD COLUMN IF NOT EXISTS expires_at TEXT",
                "ALTER TABLE verification_challenges ADD COLUMN IF NOT EXISTS used INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS recovery_token TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS failed_attempts INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS locked INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS pin_expires_at TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS pin_redeemed INTEGER NOT NULL DEFAULT 0",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS pin_redeemed_at TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS pin_redeemed_by TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS manual_review_reason TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS manual_reviewed_by TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS manual_reviewed_at TEXT",
                "ALTER TABLE matches ADD COLUMN IF NOT EXISTS recovered_at TEXT",
                "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'SUCCESS'",
                "ALTER TABLE audit_logs ADD COLUMN IF NOT EXISTS detail TEXT NOT NULL DEFAULT ''",
            ]
            for stmt in pg_migrations:
                cursor.execute(stmt)
        else:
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
    finally:
        conn.close()


def serialize_public_item(row: Any) -> dict:
    """
    Serialize item row to public dict, strictly excluding
    hidden_verification_facts, confidential_evidence, private_image_b64,
    embedding_json, handoff_pin, contact_email, claim_token, and raw distinguishing_marks.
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


def _insert_item_with_cursor(cursor: Any, item: dict, is_pg: bool) -> str:
    item_id = str(uuid.uuid4())
    _exec(
        cursor,
        """
        INSERT INTO items (
            id, report_type, item_name, category, brand, primary_color,
            distinguishing_marks, public_summary, hidden_verification_facts,
            location_zone, reported_at, contact_email, image_b64,
            embedding_json, status, handoff_pin, claim_token,
            confidential_evidence, private_image_b64
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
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
        ),
        is_pg,
    )
    return item_id


def insert_item(item: dict) -> str:
    """Insert an item record. Returns the item ID."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()

    try:
        item_id = _insert_item_with_cursor(cursor, item, is_pg)
        conn.commit()
    finally:
        conn.close()
    return item_id


def get_item_by_id(item_id: str) -> Optional[Any]:
    """Get item by ID, returns None if not found."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM items WHERE id = ?", (item_id,), is_pg)
        return cursor.fetchone()
    finally:
        conn.close()


def list_open_item_rows(report_type: str) -> list[dict]:
    """Return full open item dicts for a given report_type ('LOST' or 'FOUND')."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            "SELECT * FROM items WHERE status = 'OPEN' AND report_type = ?",
            (report_type,),
            is_pg,
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def list_open_items(report_type: Optional[str] = None) -> list[PublicItem]:
    """
    List all open items (status = 'OPEN').
    If report_type is provided, filter by 'LOST' or 'FOUND'.
    Returns public-only records.
    """
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        if report_type:
            _exec(
                cursor,
                "SELECT * FROM items WHERE status = 'OPEN' AND report_type = ?",
                (report_type,),
                is_pg,
            )
        else:
            _exec(cursor, "SELECT * FROM items WHERE status = 'OPEN'", (), is_pg)
        rows = cursor.fetchall()
        return [PublicItem(**serialize_public_item(row)) for row in rows]
    finally:
        conn.close()


def update_item_status(item_id: str, status: str) -> bool:
    """Update item status. Returns True if updated, False if not found."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "UPDATE items SET status = ? WHERE id = ?", (status, item_id), is_pg)
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    finally:
        conn.close()


def set_item_handoff_pin(item_id: str, handoff_pin: str) -> bool:
    """Persist handoff_pin and mark found item RECOVERED."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            "UPDATE items SET handoff_pin = ?, status = 'RECOVERED' WHERE id = ?",
            (handoff_pin, item_id),
            is_pg,
        )
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    finally:
        conn.close()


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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            INSERT INTO matches (
                id, lost_item_id, found_item_id, confidence_score,
                visual_match_notes, spatial_temporal_notes, match_reasoning,
                status, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                match_id,
                lost_item_id,
                found_item_id,
                confidence_score,
                visual_match_notes,
                spatial_temporal_notes,
                match_reasoning,
                "PENDING_VERIFICATION",
                created_at,
            ),
            is_pg,
        )
        conn.commit()
    finally:
        conn.close()
    return match_id


def find_existing_match(lost_item_id: str, found_item_id: str) -> Optional[Match]:
    """Return existing match for a lost/found pair if present."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            "SELECT * FROM matches WHERE lost_item_id = ? AND found_item_id = ?",
            (lost_item_id, found_item_id),
            is_pg,
        )
        row = cursor.fetchone()
        if row:
            return Match(**dict(row))
        return None
    finally:
        conn.close()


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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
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
            is_pg,
        )
        conn.commit()
    finally:
        conn.close()


def get_verification_challenge(match_id: str) -> Optional[dict]:
    """Retrieve stored challenge questions, binding hash, expiry, and usage status for a match."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM verification_challenges WHERE match_id = ?", (match_id,), is_pg)
        row = cursor.fetchone()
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
    finally:
        conn.close()


def consume_verification_challenge_atomic(
    match_id: str,
    challenge_token: str,
    claim_token_hash: str,
) -> tuple[int, Optional[dict], str]:
    """
    Atomically validate and consume a verification challenge token.
    Uses BEGIN IMMEDIATE on SQLite and SELECT ... FOR UPDATE on PostgreSQL.
    Returns (http_status, challenge_dict_or_none, error_detail).
    """
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    try:
        cursor = conn.cursor()
        _begin_atomic(conn, cursor, is_pg)
        select_sql = (
            "SELECT * FROM verification_challenges WHERE match_id = %s FOR UPDATE"
            if is_pg
            else "SELECT * FROM verification_challenges WHERE match_id = ?"
        )
        cursor.execute(select_sql, (match_id,))
        row = cursor.fetchone()
        if not row:
            _rollback_atomic(conn, is_pg)
            return 403, None, "No active verification challenge exists for this match."
        if row["used"]:
            _rollback_atomic(conn, is_pg)
            return 409, None, "Challenge token has already been used. Request new questions."
        if not secrets.compare_digest(challenge_token, row["challenge_token"]):
            _rollback_atomic(conn, is_pg)
            return 403, None, "Invalid verification challenge token for this match."
        if not row["claim_token_hash"] or not secrets.compare_digest(claim_token_hash, row["claim_token_hash"]):
            _rollback_atomic(conn, is_pg)
            return 403, None, "Challenge token does not belong to this claimant."

        exp_str = row["expires_at"]
        if exp_str:
            try:
                exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00"))
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if datetime.now(timezone.utc) > exp_dt:
                    _rollback_atomic(conn, is_pg)
                    return 410, None, "Verification challenge token has expired."
            except ValueError:
                pass

        _exec(
            cursor,
            "UPDATE verification_challenges SET used = 1 WHERE match_id = ? AND used = 0",
            (match_id,),
            is_pg,
        )
        if cursor.rowcount != 1:
            _rollback_atomic(conn, is_pg)
            return 409, None, "Challenge token has already been used."

        _commit_atomic(conn, is_pg)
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
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()


def increment_match_failed_attempts(match_id: str, max_total_attempts: int = 5) -> tuple[int, bool]:
    """Increment failed verification counter for a match and lock if threshold reached."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _begin_atomic(conn, cursor, is_pg)
        sql = (
            "SELECT failed_attempts, locked FROM matches WHERE id = %s FOR UPDATE"
            if is_pg
            else "SELECT failed_attempts, locked FROM matches WHERE id = ?"
        )
        cursor.execute(sql, (match_id,))
        row = cursor.fetchone()
        if not row:
            _rollback_atomic(conn, is_pg)
            return 0, False
        new_count = (row["failed_attempts"] or 0) + 1
        locked = 1 if new_count >= max_total_attempts else (row["locked"] or 0)
        _exec(
            cursor,
            "UPDATE matches SET failed_attempts = ?, locked = ? WHERE id = ?",
            (new_count, locked, match_id),
            is_pg,
        )
        _commit_atomic(conn, is_pg)
        return new_count, bool(locked)
    except Exception:
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()


def is_match_locked(match_id: str) -> bool:
    """Check whether a match has been locked due to failed verification attempts."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT locked FROM matches WHERE id = ?", (match_id,), is_pg)
        row = cursor.fetchone()
        return bool(row and row["locked"])
    finally:
        conn.close()


def set_match_recovery_details(match_id: str, recovery_token: str, pin_expires_at: str) -> None:
    """Store recovery token and PIN expiry timestamp on a verified match."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            UPDATE matches
            SET recovery_token = ?, pin_expires_at = ?, pin_redeemed = 0, pin_redeemed_at = NULL, pin_redeemed_by = NULL
            WHERE id = ?
            """,
            (recovery_token, pin_expires_at, match_id),
            is_pg,
        )
        conn.commit()
    finally:
        conn.close()


def redeem_match_pin_atomic(match_id: str, staff_id: str) -> Optional[str]:
    """
    Atomically redeem a verified match's single-use PIN, mark match and both items
    as RECOVERED, and reject competing pending matches on those items.
    Uses BEGIN IMMEDIATE on SQLite and SELECT ... FOR UPDATE on PostgreSQL.
    Returns redeemed_at ISO timestamp on success, or None if already redeemed/not verified.
    """
    redeemed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    try:
        cursor = conn.cursor()
        _begin_atomic(conn, cursor, is_pg)
        select_match_sql = (
            "SELECT lost_item_id, found_item_id FROM matches WHERE id = %s FOR UPDATE"
            if is_pg
            else "SELECT lost_item_id, found_item_id FROM matches WHERE id = ?"
        )
        cursor.execute(select_match_sql, (match_id,))
        row = cursor.fetchone()
        if not row:
            _rollback_atomic(conn, is_pg)
            return None

        lost_id = row["lost_item_id"]
        found_id = row["found_item_id"]
        if is_pg:
            cursor.execute(
                "SELECT id FROM items WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
                (lost_id, found_id),
            )
            cursor.fetchall()
            cursor.execute(
                """
                SELECT id FROM matches
                WHERE id != %s AND (lost_item_id = %s OR found_item_id = %s)
                ORDER BY id FOR UPDATE
                """,
                (match_id, lost_id, found_id),
            )
            cursor.fetchall()

        _exec(
            cursor,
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
            is_pg,
        )
        if cursor.rowcount != 1:
            _rollback_atomic(conn, is_pg)
            return None

        _exec(cursor, "UPDATE items SET status = 'RECOVERED' WHERE id IN (?, ?)", (lost_id, found_id), is_pg)
        _exec(
            cursor,
            """
            UPDATE matches
            SET status = 'REJECTED',
                manual_review_reason = COALESCE(manual_review_reason, 'Closed automatically after competing match recovery')
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
            """,
            (match_id, lost_id, found_id),
            is_pg,
        )
        _commit_atomic(conn, is_pg)
        return redeemed_at
    except Exception:
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()


def has_competing_active_claim(match_id: str, lost_item_id: str, found_item_id: str) -> bool:
    """Return True if either item is already verified or recovered in another match."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            SELECT 1 AS present FROM matches
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('VERIFIED', 'RECOVERED')
            LIMIT 1
            """,
            (match_id, lost_item_id, found_item_id),
            is_pg,
        )
        return cursor.fetchone() is not None
    finally:
        conn.close()


def reject_competing_matches(match_id: str, lost_item_id: str, found_item_id: str) -> int:
    """Reject competing pending/manual-review matches once a match is verified/approved."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            UPDATE matches
            SET status = 'REJECTED',
                manual_review_reason = COALESCE(manual_review_reason, 'Superseded by verified claim on same item')
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
            """,
            (match_id, lost_item_id, found_item_id),
            is_pg,
        )
        count = cursor.rowcount
        conn.commit()
        return count
    finally:
        conn.close()


def record_manual_review_decision(
    match_id: str,
    status: str,
    audit_reason: str,
    staff_id: str,
) -> str:
    """Persist staff manual review decision and metadata."""
    reviewed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            UPDATE matches
            SET status = ?, manual_review_reason = ?, manual_reviewed_by = ?, manual_reviewed_at = ?
            WHERE id = ?
            """,
            (status, audit_reason, staff_id, reviewed_at, match_id),
            is_pg,
        )
        conn.commit()
        return reviewed_at
    finally:
        conn.close()


def approve_manual_review_atomic(
    match_id: str,
    audit_reason: str,
    staff_id: str,
    handoff_pin: str,
    recovery_token: str,
    pin_expires_at: str,
) -> tuple[int, Optional[str], str]:
    """
    Atomically approve a match under manual review inside BEGIN IMMEDIATE (SQLite)
    or SELECT ... FOR UPDATE (PostgreSQL), preventing competing claims concurrently.
    Returns (http_status, reviewed_at_or_none, error_detail).
    """
    reviewed_at = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    try:
        cursor = conn.cursor()
        _begin_atomic(conn, cursor, is_pg)
        select_match_sql = (
            "SELECT * FROM matches WHERE id = %s FOR UPDATE"
            if is_pg
            else "SELECT * FROM matches WHERE id = ?"
        )
        cursor.execute(select_match_sql, (match_id,))
        row = cursor.fetchone()
        if not row:
            _rollback_atomic(conn, is_pg)
            return 404, None, "Match not found"
        if row["status"] not in ("MANUAL_REVIEW_REQUIRED", "PENDING_VERIFICATION"):
            _rollback_atomic(conn, is_pg)
            return 409, None, f"Cannot manually review match in status '{row['status']}'."

        lost_id = row["lost_item_id"]
        found_id = row["found_item_id"]
        if is_pg:
            cursor.execute(
                "SELECT id FROM items WHERE id IN (%s, %s) ORDER BY id FOR UPDATE",
                (lost_id, found_id),
            )
            cursor.fetchall()
            cursor.execute(
                """
                SELECT id FROM matches
                WHERE id != %s AND (lost_item_id = %s OR found_item_id = %s)
                ORDER BY id FOR UPDATE
                """,
                (match_id, lost_id, found_id),
            )
            cursor.fetchall()

        _exec(
            cursor,
            """
            SELECT 1 AS present FROM matches
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('VERIFIED', 'RECOVERED')
            LIMIT 1
            """,
            (match_id, lost_id, found_id),
            is_pg,
        )
        if cursor.fetchone() is not None:
            _rollback_atomic(conn, is_pg)
            return 409, None, "Cannot approve: item already claimed or recovered in another match."

        _exec(
            cursor,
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
            is_pg,
        )
        if cursor.rowcount != 1:
            _rollback_atomic(conn, is_pg)
            return 409, None, "Match status changed concurrently."

        _exec(cursor, "UPDATE items SET handoff_pin = ?, status = 'RECOVERED' WHERE id = ?", (handoff_pin, found_id), is_pg)
        _exec(cursor, "UPDATE items SET status = 'RECOVERED' WHERE id = ?", (lost_id,), is_pg)
        _exec(
            cursor,
            """
            UPDATE matches
            SET status = 'REJECTED',
                manual_review_reason = COALESCE(manual_review_reason, 'Superseded by verified claim on same item')
            WHERE id != ?
              AND (lost_item_id = ? OR found_item_id = ?)
              AND status IN ('PENDING_VERIFICATION', 'MANUAL_REVIEW_REQUIRED')
            """,
            (match_id, lost_id, found_id),
            is_pg,
        )
        _commit_atomic(conn, is_pg)
        return 200, reviewed_at, ""
    except Exception:
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()


def _batch_fetch_public_items(cursor: Any, item_ids: set[str], is_pg: bool = False) -> dict[str, dict]:
    """Fetch public serialized item dicts for a set of IDs in one query (eliminates N+1)."""
    if not item_ids:
        return {}
    placeholders = ", ".join(["?"] * len(item_ids))
    _exec(cursor, f"SELECT * FROM items WHERE id IN ({placeholders})", list(item_ids), is_pg)
    return {row["id"]: serialize_public_item(row) for row in cursor.fetchall()}


def list_matches_with_items() -> list[dict]:
    """List all matches enriched with public item summaries in 2 queries total."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM matches", (), is_pg)
        match_rows = cursor.fetchall()
        item_ids = {r["lost_item_id"] for r in match_rows} | {r["found_item_id"] for r in match_rows}
        items_by_id = _batch_fetch_public_items(cursor, item_ids, is_pg)
    finally:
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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM matches ORDER BY created_at DESC", (), is_pg)
        rows = cursor.fetchall()
        item_ids = {r["lost_item_id"] for r in rows} | {r["found_item_id"] for r in rows}
        items_by_id = _batch_fetch_public_items(cursor, item_ids, is_pg)
    finally:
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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM matches WHERE id = ?", (match_id,), is_pg)
        match_row = cursor.fetchone()
        if not match_row:
            return None
        _exec(cursor, "SELECT id, handoff_pin, status FROM items WHERE id = ?", (match_row["found_item_id"],), is_pg)
        found_row = cursor.fetchone()
        _exec(cursor, "SELECT id, claim_token, contact_email FROM items WHERE id = ?", (match_row["lost_item_id"],), is_pg)
        lost_row = cursor.fetchone()
        return {
            "match": dict(match_row),
            "found_item": dict(found_row) if found_row else None,
            "lost_item": dict(lost_row) if lost_row else None,
        }
    finally:
        conn.close()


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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            INSERT INTO notifications (id, recipient_email, item_id, match_id, title, message, is_read, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 0, ?)
            """,
            (notif_id, recipient_email.lower().strip(), item_id, match_id, title, message, created_at),
            is_pg,
        )
        conn.commit()
    finally:
        conn.close()
    return notif_id


def list_notifications_for_claim_tokens(claim_tokens: list[str]) -> list[dict]:
    """Return notifications strictly belonging to items owned by the given claim tokens."""
    clean_tokens = [t.strip() for t in claim_tokens if t and t.strip()]
    if not clean_tokens:
        return []
    placeholders = ", ".join(["?"] * len(clean_tokens))
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            f"""
            SELECT n.id, n.item_id, n.match_id, n.title, n.message, n.is_read, n.created_at
            FROM notifications n
            INNER JOIN items i ON n.item_id = i.id
            WHERE i.claim_token IN ({placeholders})
            ORDER BY n.created_at DESC
            LIMIT 30
            """,
            clean_tokens,
            is_pg,
        )
        return [dict(r) for r in cursor.fetchall()]
    finally:
        conn.close()


def mark_notification_read(notification_id: str, claim_tokens: list[str]) -> bool:
    """Mark a notification as read only if owned by one of the caller's claim tokens."""
    clean_tokens = [t.strip() for t in claim_tokens if t and t.strip()]
    if not clean_tokens:
        return False
    placeholders = ", ".join(["?"] * len(clean_tokens))
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            f"""
            UPDATE notifications
            SET is_read = 1
            WHERE id = ?
              AND item_id IN (SELECT id FROM items WHERE claim_token IN ({placeholders}))
            """,
            [notification_id, *clean_tokens],
            is_pg,
        )
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    finally:
        conn.close()


def list_matches() -> list[Match]:
    """List all matches."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM matches", (), is_pg)
        return [Match(**dict(row)) for row in cursor.fetchall()]
    finally:
        conn.close()


def get_match_by_id(match_id: str) -> Optional[Match]:
    """Get match by ID, returns None if not found."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "SELECT * FROM matches WHERE id = ?", (match_id,), is_pg)
        row = cursor.fetchone()
        if row:
            return Match(**dict(row))
        return None
    finally:
        conn.close()


def update_match_status(match_id: str, status: str) -> bool:
    """Update match status. Returns True if updated, False if not found."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "UPDATE matches SET status = ? WHERE id = ?", (status, match_id), is_pg)
        updated = cursor.rowcount > 0
        conn.commit()
        return updated
    finally:
        conn.close()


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
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(
            cursor,
            """
            INSERT INTO audit_logs (item_id, agent_name, action, latency_ms, status, detail, timestamp)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, agent_name, action, latency_ms, status, detail[:300], timestamp),
            is_pg,
        )
        conn.commit()
    finally:
        conn.close()


def list_audit_logs(item_id: Optional[str] = None) -> list[AuditLog]:
    """List audit logs, optionally filtered by item_id."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        if item_id:
            _exec(
                cursor,
                "SELECT * FROM audit_logs WHERE item_id = ? ORDER BY timestamp",
                (item_id,),
                is_pg,
            )
        else:
            _exec(cursor, "SELECT * FROM audit_logs ORDER BY timestamp", (), is_pg)
        return [AuditLog(**dict(row)) for row in cursor.fetchall()]
    finally:
        conn.close()


def check_and_record_rate_limit(
    scope_key: str,
    max_attempts: int,
    window_seconds: int,
    record: bool = True,
) -> tuple[bool, int]:
    """
    Atomically enforce a database-backed sliding-window rate limit.
    Works across serverless invocations in PostgreSQL (pg_advisory_xact_lock)
    and across threads locally in SQLite (BEGIN IMMEDIATE).
    Returns (allowed, remaining_attempts_after_op).
    """
    now = time.time()
    cutoff = now - window_seconds
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    try:
        cursor = conn.cursor()
        _begin_atomic(conn, cursor, is_pg)
        if is_pg:
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (scope_key,))

        _exec(
            cursor,
            "DELETE FROM rate_limits WHERE scope_key = ? AND created_at <= ?",
            (scope_key, cutoff),
            is_pg,
        )
        _exec(
            cursor,
            "SELECT COUNT(*) AS cnt FROM rate_limits WHERE scope_key = ?",
            (scope_key,),
            is_pg,
        )
        row = cursor.fetchone()
        count = int(row["cnt"] if row else 0)
        if count >= max_attempts:
            _commit_atomic(conn, is_pg)
            return False, 0

        if record:
            _exec(
                cursor,
                "INSERT INTO rate_limits (scope_key, created_at) VALUES (?, ?)",
                (scope_key, now),
                is_pg,
            )
            _commit_atomic(conn, is_pg)
            return True, max(0, max_attempts - (count + 1))

        _commit_atomic(conn, is_pg)
        return True, max(0, max_attempts - count)
    except Exception:
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()


def clear_rate_limits(prefix: Optional[str] = None) -> None:
    """Clear persisted sliding-window rate limit entries (all or matching prefix)."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        if prefix:
            _exec(cursor, "DELETE FROM rate_limits WHERE scope_key LIKE ?", (f"{prefix}%",), is_pg)
        else:
            _exec(cursor, "DELETE FROM rate_limits", (), is_pg)
        conn.commit()
    finally:
        conn.close()


def reset_all_tables() -> None:
    """Delete all rows across tables prior to re-seeding demo data."""
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()
    try:
        _exec(cursor, "DELETE FROM notifications", (), is_pg)
        _exec(cursor, "DELETE FROM verification_challenges", (), is_pg)
        _exec(cursor, "DELETE FROM audit_logs", (), is_pg)
        _exec(cursor, "DELETE FROM matches", (), is_pg)
        _exec(cursor, "DELETE FROM items", (), is_pg)
        _exec(cursor, "DELETE FROM rate_limits", (), is_pg)
        conn.commit()
    finally:
        conn.close()


def _insert_match_with_cursor(
    cursor: Any,
    lost_item_id: str,
    found_item_id: str,
    confidence_score: int,
    visual_match_notes: str,
    spatial_temporal_notes: str,
    match_reasoning: str,
    is_pg: bool,
) -> str:
    match_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    _exec(
        cursor,
        """
        INSERT INTO matches (
            id, lost_item_id, found_item_id, confidence_score,
            visual_match_notes, spatial_temporal_notes, match_reasoning,
            status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            match_id,
            lost_item_id,
            found_item_id,
            confidence_score,
            visual_match_notes,
            spatial_temporal_notes,
            match_reasoning,
            "PENDING_VERIFICATION",
            created_at,
        ),
        is_pg,
    )
    return match_id


def seed_demo_data() -> None:
    """
    Seed 4 realistic campus cases when the database is empty.
    Executes check-and-insert atomically inside one advisory-locked / immediate
    transaction so concurrent serverless cold starts cannot double-seed.
    """
    now = datetime.now(timezone.utc).isoformat()
    conn = get_connection()
    is_pg = _is_postgres_conn(conn)
    cursor = conn.cursor()

    try:
        _begin_atomic(conn, cursor, is_pg)
        if is_pg:
            cursor.execute("SELECT pg_advisory_xact_lock(948272)")

        _exec(cursor, "SELECT COUNT(*) AS cnt FROM items", (), is_pg)
        existing_count = int((cursor.fetchone() or {"cnt": 0})["cnt"])
        if existing_count > 0:
            # Sanitize any legacy public wording without clobbering live workflow states
            _exec(
                cursor,
                "UPDATE items SET item_name = ? WHERE item_name = ?",
                (
                    "Black Over-Ear Sony Headphones in Hard Case",
                    "Black Over-Ear Sony Headphones with custom sticker inside case",
                ),
                is_pg,
            )
            _exec(
                cursor,
                """
                UPDATE matches
                SET visual_match_notes = ?, match_reasoning = ?
                WHERE LOWER(visual_match_notes) LIKE ?
                """,
                (
                    "Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern.",
                    "Item category, brand, color, and overall accessory profile align closely.",
                    "%astronaut%",
                ),
                is_pg,
            )
            _commit_atomic(conn, is_pg)
            return

        # Insert the 4 baseline campus items + 1 pre-linked Sony match atomically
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
                "Slight scuff mark on left earcup hinge",
            ],
            "location_zone": "Central Library",
            "reported_at": now,
            "contact_email": "vamshi.student@campus.edu",
            "embedding_json": _generate_fallback_embedding(8),
            "status": "OPEN",
        }
        lost_headphone_id = _insert_item_with_cursor(cursor, lost_headphones, is_pg)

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
                "Slight scuff mark on left earcup hinge",
            ],
            "location_zone": "Library Reading Hall",
            "reported_at": now,
            "contact_email": "found.by.student@campus.edu",
            "embedding_json": _generate_fallback_embedding(8),
            "status": "OPEN",
        }
        found_headphone_id = _insert_item_with_cursor(cursor, found_headphones, is_pg)

        _insert_match_with_cursor(
            cursor,
            lost_item_id=lost_headphone_id,
            found_item_id=found_headphone_id,
            confidence_score=91,
            visual_match_notes="Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern.",
            spatial_temporal_notes="Central Library and Library Reading Hall are adjacent areas within the Library zone.",
            match_reasoning="Item category, brand, color, and overall accessory profile align closely.",
            is_pg=is_pg,
        )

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
                "Custom engraving 'Vamshi 2024' on bottom of laptop",
            ],
            "location_zone": "Cafeteria",
            "reported_at": now,
            "contact_email": "vamshi.student@campus.edu",
            "embedding_json": [0.2, 0.4, 0.6, 0.8, 0.1, 0.3, 0.5, 0.7],
            "status": "OPEN",
        }
        _insert_item_with_cursor(cursor, macbook, is_pg)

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
                "Scratch on side from gym bag zipper",
            ],
            "location_zone": "Indoor Play Area",
            "reported_at": now,
            "contact_email": "found.by.jane@campus.edu",
            "embedding_json": [0.3, 0.6, 0.9, 0.2, 0.5, 0.8, 0.1, 0.4],
            "status": "OPEN",
        }
        _insert_item_with_cursor(cursor, water_bottle, is_pg)

        _commit_atomic(conn, is_pg)
    except Exception:
        _rollback_atomic(conn, is_pg)
        raise
    finally:
        conn.close()
