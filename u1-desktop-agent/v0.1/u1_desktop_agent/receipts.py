from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from datetime import datetime, timezone

RECEIPT_DIR = Path.home() / ".u1" / "desktop-agent"
RECEIPT_FILE = RECEIPT_DIR / "receipts.jsonl"

class ReceiptLog:
    def __init__(self, path: Path = RECEIPT_FILE) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass

    def append(self, action: dict, status: str, detail: str = "") -> dict:
        # Never persist typed text or credentials. Keep only a digest and length.
        safe = dict(action)
        if safe.get("kind") == "type_text":
            value = safe.pop("text", "")
            safe["text_sha256"] = hashlib.sha256(value.encode()).hexdigest()
            safe["character_count"] = len(value)
        previous = "0" * 64
        if self.path.exists():
            try:
                last = self.path.read_text(encoding="utf-8").splitlines()[-1]
                previous = json.loads(last).get("hash", previous)
            except (OSError, ValueError, IndexError):
                previous = "CHAIN_READ_ERROR"
        body = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": safe,
            "status": status,
            "detail": detail[:240],
            "previous_hash": previous,
        }
        canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        body["hash"] = hashlib.sha256(canonical.encode()).hexdigest()
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(body, sort_keys=True, ensure_ascii=False) + "\\n")
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        return body
