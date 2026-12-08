"""
Baseline campus demo dataset seeding and legacy public-summary sanitization.
"""

from datetime import datetime, timezone
import json
import secrets
from typing import Any, Callable
import uuid

from db.connection import PG_SEED_ADVISORY_LOCK_ID, atomic_transaction, exec_sql


DEFAULT_EMBEDDING_DIM: int = 8
SONY_LOST_NAME: str = "Matte Black Sony WH-1000XM4 Headphones in Hard Case"
SONY_FOUND_LEGACY_NAME: str = "Black Over-Ear Sony Headphones with custom sticker inside case"
SONY_FOUND_CLEAN_NAME: str = "Black Over-Ear Sony Headphones in Hard Case"
SONY_VISUAL_NOTES: str = (
    "Both are black Sony over-ear wireless headphones with a matching hard carrying case and similar wear pattern."
)
SONY_MATCH_REASONING: str = "Item category, brand, color, and overall accessory profile align closely."


def generate_fallback_embedding(dim: int = DEFAULT_EMBEDDING_DIM) -> list[float]:
    """Generate a deterministic non-zero fallback vector for seeded demo data."""
    base = [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8][:dim]
    return [float(v) for v in base]


def _insert_seed_item(cursor: Any, item: dict, is_pg: bool) -> str:
    item_id = str(uuid.uuid4())
    exec_sql(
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


def _insert_seed_match(
    cursor: Any,
    lost_item_id: str,
    found_item_id: str,
    created_at: str,
    is_pg: bool,
) -> str:
    match_id = str(uuid.uuid4())
    exec_sql(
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
            91,
            SONY_VISUAL_NOTES,
            "Central Library and Library Reading Hall are adjacent areas within the Library zone.",
            SONY_MATCH_REASONING,
            "PENDING_VERIFICATION",
            created_at,
        ),
        is_pg,
    )
    return match_id


def _sanitize_existing_demo_copy(cursor: Any, is_pg: bool) -> None:
    """Clean up legacy public demo strings without altering active match or item states."""
    exec_sql(
        cursor,
        "UPDATE items SET item_name = ? WHERE item_name = ?",
        (SONY_FOUND_CLEAN_NAME, SONY_FOUND_LEGACY_NAME),
        is_pg,
    )
    exec_sql(
        cursor,
        """
        UPDATE matches
        SET visual_match_notes = ?, match_reasoning = ?
        WHERE LOWER(visual_match_notes) LIKE ?
        """,
        (SONY_VISUAL_NOTES, SONY_MATCH_REASONING, "%astronaut%"),
        is_pg,
    )


def _baseline_demo_items(now: str) -> tuple[dict, dict, dict, dict]:
    """Return the 4 baseline demo items (lost Sony, found Sony, lost MacBook, found Hydro Flask)."""
    fallback_vec = generate_fallback_embedding()
    return (
        {
            "report_type": "LOST",
            "item_name": SONY_LOST_NAME,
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
            "embedding_json": fallback_vec,
            "status": "OPEN",
        },
        {
            "report_type": "FOUND",
            "item_name": SONY_FOUND_CLEAN_NAME,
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
            "embedding_json": fallback_vec,
            "status": "OPEN",
        },
        {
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
        },
        {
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
        },
    )


def run_seed_demo_data(conn_factory: Callable[[], Any]) -> None:
    """
    Seed 4 realistic baseline campus cases when the items table is empty.
    Executes check-and-insert inside one atomic transaction to prevent duplicate seeding.
    """
    now = datetime.now(timezone.utc).isoformat()
    with atomic_transaction(conn_factory=conn_factory) as tx:
        if tx.is_pg:
            tx.cursor.execute(f"SELECT pg_advisory_xact_lock({PG_SEED_ADVISORY_LOCK_ID})")

        tx.execute("SELECT COUNT(*) AS cnt FROM items")
        existing_count = int((tx.cursor.fetchone() or {"cnt": 0})["cnt"])
        if existing_count > 0:
            _sanitize_existing_demo_copy(tx.cursor, tx.is_pg)
            return

        lost_sony, found_sony, macbook, bottle = _baseline_demo_items(now)
        lost_sony_id = _insert_seed_item(tx.cursor, lost_sony, tx.is_pg)
        found_sony_id = _insert_seed_item(tx.cursor, found_sony, tx.is_pg)
        _insert_seed_match(tx.cursor, lost_sony_id, found_sony_id, now, tx.is_pg)
        _insert_seed_item(tx.cursor, macbook, tx.is_pg)
        _insert_seed_item(tx.cursor, bottle, tx.is_pg)
