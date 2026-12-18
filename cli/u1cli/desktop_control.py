"""Local-first desktop control-plane state for the U1 universal harness.

This module owns durable task and notification metadata. It deliberately does
not execute desktop actions or grant authority; those remain separate host
services behind U1Si-Q/Sentinel and explicit human approval.
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DesktopControlStore:
    def __init__(self, database_path: str | Path):
        self.path = Path(database_path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS desktop_tasks (
                    task_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    status TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS desktop_tasks_updated
                    ON desktop_tasks(updated_at DESC);
                CREATE TABLE IF NOT EXISTS desktop_notifications (
                    notification_id TEXT PRIMARY KEY,
                    task_id TEXT,
                    title TEXT NOT NULL,
                    message TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    read_at TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES desktop_tasks(task_id)
                );
                CREATE INDEX IF NOT EXISTS desktop_notifications_unread
                    ON desktop_notifications(read_at, created_at DESC);
                CREATE TABLE IF NOT EXISTS desktop_chat_models (
                    conversation_id TEXT PRIMARY KEY,
                    model_id TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
            """)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        return db

    @staticmethod
    def _task(row: sqlite3.Row) -> dict[str, Any]:
        return dict(row)

    def create_task(self, title: str, description: str = "", model_id: str = "unconfigured") -> dict[str, Any]:
        title = title.strip()
        if not title or len(title) > 240:
            raise ValueError("Task title must contain 1 to 240 characters.")
        if len(description) > 8000:
            raise ValueError("Task description cannot exceed 8000 characters.")
        if not model_id.strip() or len(model_id) > 160:
            raise ValueError("A valid model identifier is required.")
        task_id, now = str(uuid.uuid4()), _now()
        with self._connect() as db:
            db.execute(
                """INSERT INTO desktop_tasks
                   (task_id,title,description,status,model_id,created_at,updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (task_id, title, description, "queued", model_id, now, now),
            )
            db.execute(
                """INSERT INTO desktop_notifications
                   (notification_id,task_id,title,message,severity,created_at)
                   VALUES (?,?,?,?,?,?)""",
                (str(uuid.uuid4()), task_id, "Task queued", title, "info", now),
            )
            row = db.execute("SELECT * FROM desktop_tasks WHERE task_id=?", (task_id,)).fetchone()
        return self._task(row)

    def update_task(self, task_id: str, status: str) -> dict[str, Any]:
        allowed = {"queued", "running", "waiting_approval", "completed", "failed", "cancelled"}
        if status not in allowed:
            raise ValueError("Unsupported task status.")
        now = _now()
        with self._connect() as db:
            changed = db.execute(
                "UPDATE desktop_tasks SET status=?,updated_at=? WHERE task_id=?",
                (status, now, task_id),
            ).rowcount
            if not changed:
                raise KeyError("Task not found.")
            row = db.execute("SELECT * FROM desktop_tasks WHERE task_id=?", (task_id,)).fetchone()
            if status in {"waiting_approval", "failed", "completed"}:
                title = {"waiting_approval": "Approval required", "failed": "Task failed", "completed": "Task completed"}[status]
                db.execute(
                    """INSERT INTO desktop_notifications
                       (notification_id,task_id,title,message,severity,created_at)
                       VALUES (?,?,?,?,?,?)""",
                    (str(uuid.uuid4()), task_id, title, row["title"],
                     "warning" if status == "waiting_approval" else ("error" if status == "failed" else "success"), now),
                )
        return self._task(row)

    def list_tasks(self, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 250))
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM desktop_tasks ORDER BY updated_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._task(row) for row in rows]

    def add_notification(self, title: str, message: str, severity: str = "info", task_id: str | None = None) -> str:
        if severity not in {"info", "warning", "error", "success"}:
            raise ValueError("Unsupported notification severity.")
        if not title.strip() or len(title) > 160 or len(message) > 2000:
            raise ValueError("Invalid notification title or message.")
        notification_id = str(uuid.uuid4())
        with self._connect() as db:
            db.execute(
                """INSERT INTO desktop_notifications
                   (notification_id,task_id,title,message,severity,created_at)
                   VALUES (?,?,?,?,?,?)""",
                (notification_id, task_id, title.strip(), message, severity, _now()),
            )
        return notification_id

    def list_notifications(self, unread_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 250))
        where = "WHERE read_at IS NULL" if unread_only else ""
        with self._connect() as db:
            rows = db.execute(
                f"SELECT * FROM desktop_notifications {where} ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def mark_notification_read(self, notification_id: str) -> None:
        with self._connect() as db:
            changed = db.execute(
                "UPDATE desktop_notifications SET read_at=? WHERE notification_id=?",
                (_now(), notification_id),
            ).rowcount
        if not changed:
            raise KeyError("Notification not found.")

    def set_chat_model(self, conversation_id: str, model_id: str) -> None:
        if not conversation_id.strip() or not model_id.strip():
            raise ValueError("Conversation and model identifiers are required.")
        with self._connect() as db:
            db.execute(
                """INSERT INTO desktop_chat_models(conversation_id,model_id,updated_at)
                   VALUES(?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET
                   model_id=excluded.model_id,updated_at=excluded.updated_at""",
                (conversation_id, model_id, _now()),
            )

    def get_chat_model(self, conversation_id: str) -> str | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT model_id FROM desktop_chat_models WHERE conversation_id=?",
                (conversation_id,),
            ).fetchone()
        return str(row["model_id"]) if row else None
