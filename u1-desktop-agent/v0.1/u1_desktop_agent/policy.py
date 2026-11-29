from __future__ import annotations

from dataclasses import dataclass
from secrets import token_urlsafe
from time import time
from urllib.parse import urlparse

ALLOWED_KEYS = {"tab", "escape", "left", "right", "up", "down"}
APPROVAL_TTL_SECONDS = 60

@dataclass
class PendingAction:
    token: str
    action: dict
    expires_at: float

class Policy:
    def __init__(self) -> None:
        self.pending: dict[str, PendingAction] = {}
        self.paused = False

    def validate(self, action: dict) -> dict:
        kind = action.get("kind")
        if kind == "open_url":
            raw = action.get("url", "")
            parsed = urlparse(raw)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.username or parsed.password:
                raise ValueError("Only well-formed HTTP(S) URLs without embedded credentials are allowed.")
            if len(raw) > 2048:
                raise ValueError("URL is too long.")
            return {"kind": kind, "url": raw}
        if kind == "type_text":
            value = action.get("text", "")
            if not isinstance(value, str) or not value or len(value) > 2000:
                raise ValueError("Text must contain 1–2,000 characters.")
            if "\\x00" in value:
                raise ValueError("Null characters are not allowed.")
            return {"kind": kind, "text": value}
        if kind == "press_key":
            key = str(action.get("key", "")).lower()
            if key not in ALLOWED_KEYS:
                raise ValueError("That key is not in the non-submitting navigation allowlist.")
            return {"kind": kind, "key": key}
        raise ValueError("Action type is not permitted in v0.1.")

    def propose(self, action: dict) -> PendingAction:
        if self.paused:
            raise PermissionError("U1 Desktop Agent is paused.")
        clean = self.validate(action)
        token = token_urlsafe(24)
        pending = PendingAction(token, clean, time() + APPROVAL_TTL_SECONDS)
        self.pending[token] = pending
        return pending

    def consume(self, token: str) -> dict:
        if self.paused:
            raise PermissionError("U1 Desktop Agent is paused.")
        pending = self.pending.pop(token, None)
        if pending is None or pending.expires_at < time():
            raise PermissionError("Approval is missing, expired, or already used. Preview the action again.")
        return pending.action
