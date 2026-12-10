"""Local-first profile, memory, and audit state for the U1 harness.

The event chain is tamper-evident, not cryptographically signed and not an
authorization credential. Consequential actions still require the Sentinel
authority gate and explicit human authorization.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _event_digest(event: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(event).encode("utf-8")).hexdigest()


class StateStore:
    """SQLite-backed shared state, independent of any model provider."""

    def __init__(self, database_path: str | Path):
        self.path = Path(database_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._initialize()
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def _connection(self):
        conn = self._connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _initialize(self) -> None:
        with self._connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS profiles (
                    principal_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memories (
                    memory_id TEXT PRIMARY KEY,
                    principal_id TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    content TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS memories_principal_created
                    ON memories(principal_id, created_at);
                CREATE TABLE IF NOT EXISTS events (
                    sequence INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    previous_hash TEXT NOT NULL,
                    event_hash TEXT NOT NULL UNIQUE
                );
                """
            )

    def _append_event(
        self,
        conn: sqlite3.Connection,
        *,
        actor: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        if not actor.strip() or not event_type.strip():
            raise ValueError("Event actor and event_type are required.")
        previous = conn.execute(
            "SELECT sequence, event_hash FROM events ORDER BY sequence DESC LIMIT 1"
        ).fetchone()
        sequence = (int(previous["sequence"]) + 1) if previous else 1
        previous_hash = str(previous["event_hash"]) if previous else "GENESIS"
        event_id = str(uuid.uuid4())
        created_at = _now()
        payload_json = _canonical(payload)
        digest_input = {
            "sequence": sequence,
            "event_id": event_id,
            "created_at": created_at,
            "actor": actor,
            "event_type": event_type,
            "payload_json": payload_json,
            "previous_hash": previous_hash,
        }
        event_hash = _event_digest(digest_input)
        conn.execute(
            """
            INSERT INTO events
            (sequence, event_id, created_at, actor, event_type, payload_json,
             previous_hash, event_hash)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sequence, event_id, created_at, actor, event_type, payload_json,
                previous_hash, event_hash,
            ),
        )
        return event_id

    def get_profile(self, principal_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT profile_json FROM profiles WHERE principal_id = ?",
                (principal_id,),
            ).fetchone()
        return json.loads(row["profile_json"]) if row else None

    def set_profile(
        self,
        principal_id: str,
        profile: dict[str, Any],
        *,
        actor: str = "human",
    ) -> None:
        if not principal_id.strip():
            raise ValueError("principal_id is required.")
        if not isinstance(profile, dict):
            raise TypeError("profile must be a JSON object.")
        profile_copy = dict(profile)
        profile_copy.setdefault("schema_version", "1.0")
        profile_copy["principal_id"] = principal_id
        encoded = _canonical(profile_copy)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO profiles(principal_id, profile_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(principal_id) DO UPDATE SET
                    profile_json = excluded.profile_json,
                    updated_at = excluded.updated_at
                """,
                (principal_id, encoded, _now()),
            )
            self._append_event(
                conn,
                actor=actor,
                event_type="profile.updated",
                payload={"principal_id": principal_id, "schema_version": profile_copy["schema_version"]},
            )

    def append_memory(
        self,
        principal_id: str,
        kind: str,
        content: str,
        *,
        metadata: dict[str, Any] | None = None,
        actor: str = "human",
    ) -> str:
        if not principal_id.strip() or not kind.strip():
            raise ValueError("principal_id and memory kind are required.")
        if not isinstance(content, str) or not content.strip():
            raise ValueError("Memory content must be non-empty text.")
        metadata = metadata or {}
        if not isinstance(metadata, dict):
            raise TypeError("Memory metadata must be a JSON object.")
        memory_id = str(uuid.uuid4())
        created_at = _now()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO memories
                (memory_id, principal_id, kind, content, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (memory_id, principal_id, kind, content, _canonical(metadata), created_at),
            )
            self._append_event(
                conn,
                actor=actor,
                event_type="memory.created",
                payload={"principal_id": principal_id, "memory_id": memory_id, "kind": kind},
            )
        return memory_id

    def list_memories(self, principal_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000.")
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT memory_id, kind, content, metadata_json, created_at
                FROM memories WHERE principal_id = ?
                ORDER BY created_at DESC, memory_id DESC LIMIT ?
                """,
                (principal_id, limit),
            ).fetchall()
        return [
            {
                "memory_id": row["memory_id"],
                "kind": row["kind"],
                "content": row["content"],
                "metadata": json.loads(row["metadata_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def append_audit_event(
        self,
        actor: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> str:
        if not isinstance(payload, dict):
            raise TypeError("Event payload must be a JSON object.")
        with self._connect() as conn:
            return self._append_event(
                conn, actor=actor, event_type=event_type, payload=payload
            )

    def verify_event_chain(self) -> dict[str, Any]:
        expected_previous = "GENESIS"
        checked = 0
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM events ORDER BY sequence ASC").fetchall()
        for expected_sequence, row in enumerate(rows, start=1):
            if int(row["sequence"]) != expected_sequence:
                return {"valid": False, "checked": checked, "failed_sequence": expected_sequence}
            if row["previous_hash"] != expected_previous:
                return {"valid": False, "checked": checked, "failed_sequence": expected_sequence}
            digest_input = {
                "sequence": int(row["sequence"]),
                "event_id": row["event_id"],
                "created_at": row["created_at"],
                "actor": row["actor"],
                "event_type": row["event_type"],
                "payload_json": row["payload_json"],
                "previous_hash": row["previous_hash"],
            }
            actual = _event_digest(digest_input)
            if actual != row["event_hash"]:
                return {"valid": False, "checked": checked, "failed_sequence": expected_sequence}
            expected_previous = actual
            checked += 1
        return {"valid": True, "checked": checked, "head_hash": expected_previous}
