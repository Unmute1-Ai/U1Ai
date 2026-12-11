"""Per-conversation runtime state: config, history, and the tool-execution ledger.

Session is the state that survives across turns within one process: the
conversation history and a JSONL-shaped ledger of every tool execution —
the seed of future U1Si-Q receipts and eval traces, not the receipt chain
itself. With ``persist_dir`` (OD-10 D-B), the history and ledger mirror to
JSONL files in that directory and can be rebuilt on resume; persistence is
injectable and defaults off so offline harness scenarios stay hermetic.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from u1cli.governance import Governance
from u1cli.persistence import HistoryList, SessionStore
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
    persist_dir: Path | None = None  # OD-10 D-B: None = in-memory only
    governance: Governance | None = None  # built in __post_init__ when not injected

    def __post_init__(self) -> None:
        # The gate is mandatory: every session carries governance state
        # unless a caller injected its own (tests inject clocks and dirs).
        if self.governance is None:
            if self.persist_dir is not None:
                # A persisted session owns its named directory:
                # <workspace>/.u1/session-<id> (OD-10 D-4). Receipts,
                # replay state, and nonces must land beside the history
                # and ledger this session mirrors to.
                session_id = self.persist_dir.name.removeprefix("session-")
                self.governance = Governance(self.cfg, principal=self.principal, session_id=session_id)
            else:
                self.governance = Governance(self.cfg, principal=self.principal)
        # Persistence is opt-in (D-8): a sink only when a directory is
        # named, so harness scenarios write nothing they do not assert on.
        self.store = SessionStore(self.persist_dir) if self.persist_dir is not None else None
        self.history = HistoryList(
            self.history,
            sink=self.store.append_history if self.store else None,
            # /clear truncates the sink too, so the file and the in-memory
            # conversation never disagree (SessionStore.clear_history).
            clear_sink=self.store.clear_history if self.store else None,
        )
        if self.store is not None and not self.store.has_state():
            # Mirror programmatic state only into a fresh directory. A
            # resume loads records the store already holds — re-appending
            # them would duplicate the ledger file on every restart.
            for record in self.ledger:
                self.store.append_ledger(record)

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
        if self.store is not None:
            self.store.append_ledger(record)
        return record

    def ledger_jsonl(self) -> str:
        """The ledger as JSON Lines — one execution record per line."""
        return "\n".join(json.dumps(record, ensure_ascii=False) for record in self.ledger)
