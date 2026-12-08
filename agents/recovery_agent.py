import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel

from core.config import PIN_TTL_HOURS
from core.gemini_client import GeminiService
from db import database as db
from db.database import (
    create_notification,
    set_match_recovery_details,
    update_item_status,
    update_match_status,
)


class HandoffReceipt(BaseModel):
    """Schema for handoff confirmation."""
    match_id: str
    handoff_pin: str
    recovery_token: str
    pin_expires_at: str
    pin_redeemed: bool
    pickup_desk: str
    notification_dispatched: bool
    message: str


class RecoveryAgent:
    """
    Agent that handles the recovery handoff process,
    generating expiring single-use PINs, recovery tokens, and scoped notifications.
    """

    def __init__(self, gemini_service: Optional[GeminiService] = None):
        self.gemini = gemini_service or GeminiService()

    def initiate_handoff(self, match_id: str, lost_item: dict, found_item: dict) -> dict:
        """
        Initiate the recovery handoff process.
        Generates an expiring 6-digit single-use PIN and scoped recovery token,
        updates item/match statuses, and creates persisted in-app notifications.
        """
        start_time = time.time()

        handoff_pin = str(secrets.randbelow(900000) + 100000)
        recovery_token = secrets.token_urlsafe(24)
        pin_expires_at = (datetime.now(timezone.utc) + timedelta(hours=PIN_TTL_HOURS)).isoformat()

        update_match_status(match_id, "VERIFIED")
        set_match_recovery_details(match_id, recovery_token, pin_expires_at)
        update_item_status(lost_item["id"], "RECOVERED")
        update_item_status(found_item["id"], "RECOVERED")

        conn = db.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "UPDATE items SET handoff_pin = ?, status = 'RECOVERED' WHERE id = ?",
            (handoff_pin, found_item["id"]),
        )
        conn.commit()
        conn.close()

        pickup_desk = "Main Campus Security & Lost-Found Desk (Block A)"

        lost_email = lost_item.get("contact_email") or ""
        found_email = found_item.get("contact_email") or ""
        dispatched = False

        if lost_email:
            create_notification(
                recipient_email=lost_email,
                item_id=lost_item["id"],
                match_id=match_id,
                title="Ownership verified — ready for pickup",
                message=f"Verification succeeded for '{lost_item.get('item_name', 'your item')}'. Present your single-use PIN at {pickup_desk} before it expires.",
            )
            dispatched = True

        if found_email:
            create_notification(
                recipient_email=found_email,
                item_id=found_item["id"],
                match_id=match_id,
                title="Item claimed by verified owner",
                message=f"Ownership has been verified for '{found_item.get('item_name', 'found item')}'. Security desk handoff is authorized.",
            )
            dispatched = True

        latency_ms = int((time.time() - start_time) * 1000)

        receipt = HandoffReceipt(
            match_id=match_id,
            handoff_pin=handoff_pin,
            recovery_token=recovery_token,
            pin_expires_at=pin_expires_at,
            pin_redeemed=False,
            pickup_desk=pickup_desk,
            notification_dispatched=dispatched,
            message=f"Recovery authorized. Present your single-use 6-digit PIN at {pickup_desk} within {PIN_TTL_HOURS} hours.",
        )

        return {
            **receipt.model_dump(),
            "latency_ms": latency_ms,
        }
