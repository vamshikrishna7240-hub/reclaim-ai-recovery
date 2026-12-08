import secrets
import time
from typing import Optional

from pydantic import BaseModel

from core.gemini_client import GeminiService
from db import database as db
from db.database import (
    create_notification,
    set_match_recovery_token,
    update_item_status,
    update_match_status,
)


class HandoffReceipt(BaseModel):
    """Schema for handoff confirmation."""
    match_id: str
    handoff_pin: str
    recovery_token: str
    pickup_desk: str
    notification_dispatched: bool
    message: str


class RecoveryAgent:
    """
    Agent that handles the recovery handoff process,
    generating secure PINs, recovery tokens, and scoped notifications.
    """

    def __init__(self, gemini_service: Optional[GeminiService] = None):
        self.gemini = gemini_service or GeminiService()

    def initiate_handoff(self, match_id: str, lost_item: dict, found_item: dict) -> dict:
        """
        Initiate the recovery handoff process.
        Generates a 6-digit PIN and scoped recovery token, updates item/match statuses,
        and creates persisted in-app notifications.
        """
        start_time = time.time()

        handoff_pin = str(secrets.randbelow(900000) + 100000)
        recovery_token = secrets.token_urlsafe(24)

        update_match_status(match_id, "VERIFIED")
        set_match_recovery_token(match_id, recovery_token)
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

        # Dispatch persisted scoped notifications (never expose raw PIN in shared logs/notifications)
        lost_email = lost_item.get("contact_email") or ""
        found_email = found_item.get("contact_email") or ""
        dispatched = False

        if lost_email:
            create_notification(
                recipient_email=lost_email,
                item_id=lost_item["id"],
                match_id=match_id,
                title="Ownership verified — ready for pickup",
                message=f"Verification succeeded for '{lost_item.get('item_name', 'your item')}'. Present your issued handoff PIN at {pickup_desk}.",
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
            pickup_desk=pickup_desk,
            notification_dispatched=dispatched,
            message="Recovery authorized. Present your 6-digit PIN at the security desk to collect your item.",
        )

        return {
            **receipt.model_dump(),
            "latency_ms": latency_ms,
        }
