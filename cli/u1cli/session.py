"""Per-conversation runtime state: config, history, and the tool-execution ledger.

Session is the state that survives across turns within one process: the
conversation history and a JSONL-shaped ledger of every tool execution —
the seed of future U1Si-Q receipts and eval traces, not the receipt chain
itself. Cross-process persistence stays out of scope for Phase 0.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from u1cli.workspace import tty_approver


class Approver(Protocol):
    """Decides whether a potentially destructive action may proceed."""

    def __call__(self, action: str) -> bool: ...


def hash_arguments(args: Any) -> str:
    """SHA-256 of the canonical JSON form of tool arguments.

    Non-dict arguments (e.g. a raw malformed argument string) hash via repr
    so every attempted execution is still ledgered.
    """
    if isinstance(args, dict):
        payload = json.dumps(args, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    else:
        payload = repr(args)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass
class Session:
    """Holds everything a tool execution may read, decide against, or record."""

    cfg: dict[str, Any]
    history: list[dict[str, Any]] = field(default_factory=list)
    ledger: list[dict[str, Any]] = field(default_factory=list)
    approver: Approver = tty_approver

    def approve(self, action: str) -> bool:
        return self.approver(action)

    def record_execution(self, tool: str, args: Any, outcome: str, duration_ms: float) -> dict[str, Any]:
        """Append one execution record to the ledger and return it."""
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "args_sha256": hash_arguments(args),
            "outcome": outcome,
            "duration_ms": round(duration_ms, 3),
        }
        self.ledger.append(record)
        return record

    def ledger_jsonl(self) -> str:
        """The ledger as JSON Lines — one execution record per line."""
        return "\n".join(json.dumps(record, ensure_ascii=False) for record in self.ledger)
