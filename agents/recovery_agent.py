import secrets
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from pydantic import BaseModel

from core.config import PICKUP_DESK, PIN_TTL_HOURS
from core.gemini_client import GeminiService
from db.database import (
    create_notification,
    set_item_handoff_pin,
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


def build_handoff_receipt(
    match_id: str,
    handoff_pin: str,
    recovery_token: str,
    pin_expires_at: str,
    notification_dispatched: bool = True,
    pickup_desk: str = PICKUP_DESK,
) -> dict:
    """Build standardized recovery handoff payload shared across agent and staff workflows."""
    return HandoffReceipt(
        match_id=match_id,
        handoff_pin=handoff_pin,
        recovery_token=recovery_token,
        pin_expires_at=pin_expires_at,
        pin_redeemed=False,
        pickup_desk=pickup_desk,
        notification_dispatched=notification_dispatched,
        message=(
            f"Recovery authorized. Present your single-use 6-digit PIN at "
            f"{pickup_desk} within {PIN_TTL_HOURS} hours."
        ),
    ).model_dump()


def notify_match_parties(
    lost_item: Optional[dict],
    found_item: Optional[dict],
    match_id: str,
    lost_title: str,
    lost_message: str,
    found_title: str,
    found_message: str,
) -> bool:
    """Dispatch scoped in-app notifications to the lost-item owner and/or finder."""
    dispatched = False
    if lost_item and lost_item.get("contact_email"):
        create_notification(
            recipient_email=lost_item["contact_email"],
            item_id=lost_item["id"],
            match_id=match_id,
            title=lost_title,
            message=lost_message,
        )
        dispatched = True
    if found_item and found_item.get("contact_email"):
        create_notification(
            recipient_email=found_item["contact_email"],
            item_id=found_item["id"],
            match_id=match_id,
            title=found_title,
            message=found_message,
        )
        dispatched = True
    return dispatched


class RecoveryAgent:
    """
    Agent that handles the recovery handoff process,
    generating expiring single-use PINs, recovery tokens, and scoped notifications.
    """

    def __init__(self, gemini_service: Optional[GeminiService] = None):
        """Initialize the recovery agent with an optional shared GeminiService."""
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
        set_item_handoff_pin(found_item["id"], handoff_pin)

        dispatched = notify_match_parties(
            lost_item=lost_item,
            found_item=found_item,
            match_id=match_id,
            lost_title="Ownership verified — ready for pickup",
            lost_message=(
                f"Verification succeeded for '{lost_item.get('item_name', 'your item')}'. "
                f"Present your single-use PIN at {PICKUP_DESK} before it expires."
            ),
            found_title="Item claimed by verified owner",
            found_message=(
                f"Ownership has been verified for '{found_item.get('item_name', 'found item')}'. "
                "Security desk handoff is authorized."
            ),
        )

        latency_ms = int((time.time() - start_time) * 1000)
        receipt = build_handoff_receipt(
            match_id=match_id,
            handoff_pin=handoff_pin,
            recovery_token=recovery_token,
            pin_expires_at=pin_expires_at,
            notification_dispatched=dispatched,
        )

        return {
            **receipt,
            "latency_ms": latency_ms,
        }
