"""
Declarative database schema definitions and idempotent PostgreSQL/SQLite migrations.
"""

from typing import Any, Callable

from db.connection import PG_INIT_ADVISORY_LOCK_ID, db_session


def _base_table_statements(is_pg: bool) -> tuple[str, ...]:
    """Return CREATE TABLE / INDEX statements parameterized for PostgreSQL or SQLite."""
    id_col = "id SERIAL PRIMARY KEY" if is_pg else "id INTEGER PRIMARY KEY AUTOINCREMENT"
    ts_col = "created_at DOUBLE PRECISION NOT NULL" if is_pg else "created_at REAL NOT NULL"
    return (
        """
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
        """,
        """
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
        """,
        f"""
        CREATE TABLE IF NOT EXISTS audit_logs (
            {id_col},
            item_id TEXT NOT NULL,
            agent_name TEXT NOT NULL,
            action TEXT NOT NULL,
            latency_ms INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'SUCCESS',
            detail TEXT NOT NULL DEFAULT '',
            timestamp TEXT NOT NULL
        )
        """,
        """
        CREATE TABLE IF NOT EXISTS verification_challenges (
            match_id TEXT PRIMARY KEY,
            questions_json TEXT NOT NULL,
            challenge_token TEXT NOT NULL,
            claim_token_hash TEXT,
            expires_at TEXT,
            used INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """,
        """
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
        """,
        f"""
        CREATE TABLE IF NOT EXISTS rate_limits (
            {id_col},
            scope_key TEXT NOT NULL,
            {ts_col}
        )
        """,
        "CREATE INDEX IF NOT EXISTS idx_rate_limits_scope_time ON rate_limits (scope_key, created_at)",
    )


_INCREMENTAL_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    "items": (
        ("claim_token", "TEXT"),
        ("confidential_evidence", "TEXT"),
        ("private_image_b64", "TEXT"),
    ),
    "verification_challenges": (
        ("claim_token_hash", "TEXT"),
        ("expires_at", "TEXT"),
        ("used", "INTEGER NOT NULL DEFAULT 0"),
    ),
    "matches": (
        ("recovery_token", "TEXT"),
        ("failed_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("locked", "INTEGER NOT NULL DEFAULT 0"),
        ("pin_expires_at", "TEXT"),
        ("pin_redeemed", "INTEGER NOT NULL DEFAULT 0"),
        ("pin_redeemed_at", "TEXT"),
        ("pin_redeemed_by", "TEXT"),
        ("manual_review_reason", "TEXT"),
        ("manual_reviewed_by", "TEXT"),
        ("manual_reviewed_at", "TEXT"),
        ("recovered_at", "TEXT"),
    ),
    "audit_logs": (
        ("status", "TEXT NOT NULL DEFAULT 'SUCCESS'"),
        ("detail", "TEXT NOT NULL DEFAULT ''"),
    ),
}


def _apply_postgres_migrations(cursor: Any) -> None:
    """Apply idempotent ADD COLUMN IF NOT EXISTS statements for PostgreSQL."""
    for table, columns in _INCREMENTAL_COLUMNS.items():
        for col_name, col_def in columns:
            cursor.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col_name} {col_def}")


def _apply_sqlite_migrations(cursor: Any) -> None:
    """Inspect PRAGMA table_info and add any missing columns on existing SQLite DBs."""
    for table, columns in _INCREMENTAL_COLUMNS.items():
        existing = {row[1] for row in cursor.execute(f"PRAGMA table_info({table})").fetchall()}
        for col_name, col_def in columns:
            if col_name not in existing:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")


def run_init_db(conn_factory: Callable[[], Any]) -> None:
    """Initialize all application tables and incremental schema migrations safely."""
    with db_session(conn_factory=conn_factory, commit=True) as (_, cursor, is_pg):
        if is_pg:
            cursor.execute(f"SELECT pg_advisory_xact_lock({PG_INIT_ADVISORY_LOCK_ID})")
        for stmt in _base_table_statements(is_pg):
            cursor.execute(stmt)
        if is_pg:
            _apply_postgres_migrations(cursor)
        else:
            _apply_sqlite_migrations(cursor)
