"""Cross-process session persistence: JSONL state, verify-on-open chains.

OD-10 D-4/D-5: a session's conversation history, execution ledger, and
consumed consent nonces live as JSONL beside the receipt chain in the
session directory. Persistence is a sink, never a transform: the five-field
ledger record shape is frozen, and history rows are stored exactly as held
in memory. Resume rebuilds state and verifies the receipt chain on open —
a broken or unreadable chain refuses the resume (fail closed), the same
doctrine as an unreadable ReplayStore.

The resuming receipt writer and the nonce-persisting consent service live
in the runtime tree, not u1-companion: ``ReceiptWriter`` stays append-only
and genesis-started, and ``ConsentService`` keeps its in-memory semantics;
both are extended here, never changed.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from u1_companion.consent import ConsentService, ConsentToken
from u1_companion.receipts import GENESIS_HASH, ReceiptWriter, verify_chain

HISTORY_FILE = "history.jsonl"
LEDGER_FILE = "ledger.jsonl"
NONCES_FILE = "nonces.jsonl"

# Send-time retention (OD-10 D-B): keep-last-N user turns plus the system
# prompt. Tenant config (D-C) names the N; this is the default.
DEFAULT_RETENTION_TURNS = 20


class SessionResumeError(RuntimeError):
    """Raised when a persisted session cannot be safely resumed."""


def _dump(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False)


def append_jsonl(path: Path, record: dict[str, Any]) -> None:
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(_dump(record) + "\n")


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    """Read a JSONL file; a malformed line fails the resume (fail closed)."""
    records: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as handle:
        for index, raw_line in enumerate(handle):
            line = raw_line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise SessionResumeError(f"{path.name}: malformed JSON at line {index}") from exc
    return records


class SessionStore:
    """JSONL sinks for one session directory; loads state back on resume."""

    def __init__(self, session_dir: Path) -> None:
        self.session_dir = session_dir
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.history_path = session_dir / HISTORY_FILE
        self.ledger_path = session_dir / LEDGER_FILE

    def has_state(self) -> bool:
        """Whether this directory holds a previously written session."""
        return self.history_path.exists() or self.ledger_path.exists()

    def load_history(self) -> list[dict[str, Any]]:
        if not self.history_path.exists():
            return []
        return load_jsonl(self.history_path)

    def load_ledger(self) -> list[dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        return load_jsonl(self.ledger_path)

    def append_history(self, message: dict[str, Any]) -> None:
        append_jsonl(self.history_path, message)

    def clear_history(self) -> None:
        self.history_path.write_text("", encoding="utf-8")

    def append_ledger(self, record: dict[str, Any]) -> None:
        append_jsonl(self.ledger_path, record)


class HistoryList(list):
    """A history list that mirrors appends into a JSONL sink.

    What a turn appends is the line that lands in ``history.jsonl`` —
    persistence adds nothing and strips nothing. ``clear`` truncates the
    sink so ``/clear`` and the file never disagree.
    """

    def __init__(
        self,
        items: Any = (),
        *,
        sink: Any = None,
        clear_sink: Any = None,
    ) -> None:
        super().__init__(items)
        self._sink = sink
        self._clear_sink = clear_sink

    def append(self, message: dict[str, Any]) -> None:
        super().append(message)
        if self._sink is not None:
            self._sink(message)

    def extend(self, messages: Any) -> None:  # type: ignore[override]
        for message in messages:
            self.append(message)

    def clear(self) -> None:
        super().clear()
        if self._clear_sink is not None:
            self._clear_sink()


def _chain_tip(path: Path) -> tuple[str, int]:
    """The verified chain's last receipt hash and sequence number."""
    prev_hash, sequence = GENESIS_HASH, 0
    with open(path, encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            record = json.loads(line)
            prev_hash = record["receipt_hash"]
            sequence = record["body"]["sequence"]
    return prev_hash, sequence


class ResumingReceiptWriter(ReceiptWriter):
    """Verify-on-open receipt writer for persisted sessions (OD-10 D-5).

    On open, an existing chain is verified in full; a break refuses the
    resume before any state is loaded. Appends continue the verified chain
    from the stored tip — ``ReceiptWriter`` itself stays append-only and
    genesis-started; this subclass only recovers its state.
    """

    def __init__(self, path: str) -> None:
        super().__init__(path)
        if not os.path.exists(path) or os.path.getsize(path) == 0:
            return
        ok, index = verify_chain(path)
        if not ok:
            raise SessionResumeError(f"receipt chain verification failed at line {index} of {path}")
        self._prev_hash, self._sequence = _chain_tip(Path(path))


class PersistedConsentService(ConsentService):
    """ConsentService whose consumed nonces survive restarts (OD-10 D-5).

    Nonces append to ``nonces.jsonl`` as they burn and load on open, so a
    token consumed before a restart cannot be replayed after it. TTL
    semantics are unchanged: ``validate`` still rejects an expired token
    before the nonce is ever consulted.
    """

    def __init__(self, signing_key: bytes, nonce_path: str | Path) -> None:
        super().__init__(signing_key)
        self._nonce_path = Path(nonce_path)
        # ConsentService keeps nonces in memory; persistence adds the
        # cross-process set without touching validate/consume ordering.
        self._used_nonces.update(load_nonces(self._nonce_path))

    def consume(self, token: ConsentToken) -> tuple[bool, str | None]:
        ok, reason = super().consume(token)
        if ok:
            append_jsonl(self._nonce_path, {"nonce": token.nonce})
        return ok, reason


def load_nonces(path: Path) -> set[str]:
    if not path.exists():
        return set()
    return {str(row["nonce"]) for row in load_jsonl(path)}


def retained_history(history: list[dict[str, Any]], keep_turns: int) -> list[dict[str, Any]]:
    """The send-time retention window (OD-10 D-B): the last N user turns.

    A turn starts at a user message and runs to the next one, so the
    window never opens mid-tool-exchange. The stored history is untouched —
    retention shapes the wire payload only. At least one turn is kept.
    """
    keep = max(1, keep_turns)
    turn_starts = [i for i, msg in enumerate(history) if msg.get("role") == "user"]
    if len(turn_starts) <= keep:
        return list(history)
    return history[turn_starts[-keep] :]
