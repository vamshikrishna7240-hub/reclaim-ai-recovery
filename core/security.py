import html
import time
from typing import Dict, List
from core.config import ALLOWED_MIME_TYPES, MAX_IMAGE_BYTES


def validate_image_upload(content_type: str, data: bytes) -> None:
    """Validate image MIME type and size limit (max 4 MB). Raises ValueError on failure."""
    if not content_type or content_type.lower() not in ALLOWED_MIME_TYPES:
        raise ValueError(
            f"Invalid image type '{content_type}'. Allowed types: {', '.join(sorted(ALLOWED_MIME_TYPES))}"
        )
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(
            f"Image size ({len(data)} bytes) exceeds max permitted size of {MAX_IMAGE_BYTES} bytes."
        )


def sanitize_text(text: str, max_len: int = 1000) -> str:
    """Strips leading/trailing whitespace, truncates to max_len, and escapes HTML tags."""
    if not text:
        return ""
    stripped = text.strip()
    truncated = stripped[:max_len]
    return html.escape(truncated)


class SlidingWindowRateLimiter:
    """
    In-memory rate limiter tracking attempts per client_id:item_id
    with max attempts allowed within a sliding window (default 3 attempts per 10 minutes).
    """

    def __init__(self, max_attempts: int = 3, window_seconds: int = 600):
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.attempts: Dict[str, List[float]] = {}

    def _get_key(self, client_id: str, item_id: str) -> str:
        return f"{client_id}:{item_id}"

    def _clean_and_get(self, key: str, now: float) -> List[float]:
        cutoff = now - self.window_seconds
        timestamps = [t for t in self.attempts.get(key, []) if t > cutoff]
        if timestamps:
            self.attempts[key] = timestamps
        elif key in self.attempts:
            del self.attempts[key]
        return timestamps

    def is_allowed(self, client_id: str, item_id: str) -> bool:
        """Return True if an attempt is allowed under rate limits."""
        key = self._get_key(client_id, item_id)
        now = time.time()
        timestamps = self._clean_and_get(key, now)
        return len(timestamps) < self.max_attempts

    def record_attempt(self, client_id: str, item_id: str) -> bool:
        """Record an attempt. Returns True if attempt was allowed & recorded, False otherwise."""
        key = self._get_key(client_id, item_id)
        now = time.time()
        timestamps = self._clean_and_get(key, now)
        if len(timestamps) >= self.max_attempts:
            return False
        timestamps.append(now)
        self.attempts[key] = timestamps
        return True

    def check_rate_limit(self, client_id: str, item_id: str) -> bool:
        """Alias for record_attempt for convenience."""
        return self.record_attempt(client_id, item_id)

    def get_remaining_attempts(self, client_id: str, item_id: str) -> int:
        """Returns the number of remaining attempts in the current window."""
        key = self._get_key(client_id, item_id)
        now = time.time()
        timestamps = self._clean_and_get(key, now)
        return max(0, self.max_attempts - len(timestamps))
