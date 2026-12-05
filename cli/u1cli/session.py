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

from u1cli.governance import Governance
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
    principal: str = "u1-local"
    governance: Governance | None = None  # built in __post_init__ when not injected

    def __post_init__(self) -> None:
        # The gate is mandatory: every session carries governance state
        # unless a caller injected its own (tests inject clocks and dirs).
        if self.governance is None:
            self.governance = Governance(self.cfg, principal=self.principal)

    def approve(self, action: str) -> bool:
        return self.approver(action)

    def record_execution(  # noqa: PLR0913 — additive gate fields are spec D6
        self,
        tool: str,
        args: Any,
        outcome: str,
        duration_ms: float,
        *,
        gate_decision: str | None = None,
        gate_reason: str | None = None,
        receipt_hash: str | None = None,
    ) -> dict[str, Any]:
        """Append one execution record to the ledger and return it.

        The five Phase 0 fields are unchanged. The gate fields (OD-8 D6)
        are added only when the caller supplies them: success rows keep
        the Phase 0 shape, and rows recording a gate decision name it and
        link the receipt that carries the full evidence.
        """
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "tool": tool,
            "args_sha256": hash_arguments(args),
            "outcome": outcome,
            "duration_ms": round(duration_ms, 3),
        }
        if gate_decision is not None:
            record["gate_decision"] = gate_decision
            record["gate_reason"] = gate_reason
            record["receipt_hash"] = receipt_hash
        self.ledger.append(record)
        return record

    def ledger_jsonl(self) -> str:
        """The ledger as JSON Lines — one execution record per line."""
        return "\n".join(json.dumps(record, ensure_ascii=False) for record in self.ledger)
