import html
import re
import time
from typing import Dict, Iterable, List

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
    """Strips control chars/whitespace, truncates to max_len, and escapes HTML tags."""
    if not text:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", str(text))
    stripped = cleaned.strip()
    truncated = stripped[:max_len]
    return html.escape(truncated)


def wrap_untrusted_text(label: str, text: str, max_len: int = 1000) -> str:
    """
    Wrap untrusted user input inside explicit XML-style delimiters after stripping
    closing tag spoofing so LLM prompts treat it strictly as data.
    """
    safe = (text or "")[:max_len]
    safe = re.sub(r"</?\s*untrusted_[a-z0-9_]+\s*>", " ", safe, flags=re.IGNORECASE)
    return f"<untrusted_{label}>\n{safe}\n</untrusted_{label}>"


def redact_private_clues(text: str, hidden_facts: Iterable[str]) -> str:
    """
    Remove exact private clue phrases or distinctive multi-word segments
    from public-facing explanations or audit reasons.
    """
    if not text:
        return ""
    sanitized = str(text)
    for fact in hidden_facts or []:
        clean_fact = (fact or "").strip()
        if len(clean_fact) < 4:
            continue
        sanitized = re.sub(re.escape(clean_fact), "[redacted detail]", sanitized, flags=re.IGNORECASE)
        # Also redact significant 3+ word subphrases from the private fact
        words = [w for w in re.findall(r"[A-Za-z0-9'-]+", clean_fact) if len(w) > 2]
        if len(words) >= 3:
            for idx in range(len(words) - 2):
                phrase = r"\s+".join(re.escape(w) for w in words[idx:idx + 3])
                sanitized = re.sub(phrase, "[redacted detail]", sanitized, flags=re.IGNORECASE)
    return sanitized


def filter_genuinely_private_facts(
    hidden_facts: Iterable[str],
    public_fields: Iterable[str],
) -> list[str]:
    """
    Keep only hidden verification facts that are specific and NOT already exposed
    in publicly visible fields (brand, primary_color, category, item_name, public_summary).
    """
    public_blob = " ".join((f or "").lower() for f in public_fields)
    public_tokens = {w for w in re.findall(r"[a-z0-9]+", public_blob) if len(w) > 2}

    private_facts: list[str] = []
    for fact in hidden_facts or []:
        f_clean = (fact or "").strip()
        if len(f_clean) < 6:
            continue
        if f_clean.lower() in public_blob:
            continue
        fact_tokens = {w for w in re.findall(r"[a-z0-9]+", f_clean.lower()) if len(w) > 2}
        if not fact_tokens:
            continue
        # Reject facts whose informative tokens are completely contained in public text
        novel_tokens = fact_tokens - public_tokens
        if not novel_tokens:
            continue
        private_facts.append(f_clean)
    return private_facts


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
