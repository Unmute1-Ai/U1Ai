"""U1 RailBank account-access and card-control primitives.

This module manages internal access assignments and issuer-neutral card intents.
It never creates PAN/CVV data, authorizes a payment, or contacts a card processor.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any


class CardControlError(Exception):
    pass


class AccessDenied(CardControlError):
    pass


class InvalidTransition(CardControlError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


class AccountCardControl:
    """Additive control plane over an existing RailBank SQLite connection."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self._schema()

    def _schema(self) -> None:
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS account_access (
          account_id TEXT NOT NULL REFERENCES accounts(account_id),
          member_id TEXT NOT NULL,
          access_role TEXT NOT NULL CHECK(access_role IN ('OWNER','ADMIN','VIEWER','CARDHOLDER')),
          assigned_by TEXT NOT NULL,
          assigned_at TEXT NOT NULL,
          revoked_at TEXT,
          PRIMARY KEY(account_id, member_id)
        );
        CREATE TABLE IF NOT EXISTS card_requests (
          request_id TEXT PRIMARY KEY,
          account_id TEXT NOT NULL REFERENCES accounts(account_id),
          requested_by TEXT NOT NULL,
          cardholder_id TEXT NOT NULL,
          card_kind TEXT NOT NULL CHECK(card_kind IN ('VIRTUAL','PHYSICAL')),
          spend_limit_minor INTEGER NOT NULL CHECK(spend_limit_minor > 0),
          denomination TEXT NOT NULL,
          status TEXT NOT NULL CHECK(status IN
            ('PENDING_APPROVAL','READY_FOR_ISSUER','ISSUER_PENDING','ACTIVE','FROZEN','DECLINED','CANCELLED')),
          requested_at TEXT NOT NULL,
          approved_by TEXT,
          approved_at TEXT,
          issuer_reference TEXT,
          card_token_ref TEXT
        );
        CREATE TABLE IF NOT EXISTS card_events (
          sequence INTEGER PRIMARY KEY AUTOINCREMENT,
          event_id TEXT NOT NULL UNIQUE,
          request_id TEXT NOT NULL REFERENCES card_requests(request_id),
          actor_id TEXT NOT NULL,
          event_type TEXT NOT NULL,
          event_json TEXT NOT NULL,
          previous_hash TEXT NOT NULL,
          event_hash TEXT NOT NULL UNIQUE,
          created_at TEXT NOT NULL
        );
        CREATE TRIGGER IF NOT EXISTS card_events_no_update
          BEFORE UPDATE ON card_events BEGIN SELECT RAISE(ABORT,'card events are append-only'); END;
        CREATE TRIGGER IF NOT EXISTS card_events_no_delete
          BEFORE DELETE ON card_events BEGIN SELECT RAISE(ABORT,'card events are append-only'); END;
        """)
        self.db.commit()

    def _account(self, account_id: str):
        row = self.db.execute("SELECT * FROM accounts WHERE account_id=?", (account_id,)).fetchone()
        if not row or row["status"] != "OPEN":
            raise AccessDenied("Account does not exist or is not open")
        return row

    def _role(self, account_id: str, member_id: str) -> str | None:
        row = self.db.execute(
            "SELECT access_role FROM account_access WHERE account_id=? AND member_id=? AND revoked_at IS NULL",
            (account_id, member_id),
        ).fetchone()
        return row["access_role"] if row else None

    def _event(self, request_id: str, actor_id: str, event_type: str, details: dict[str, Any]) -> None:
        last = self.db.execute("SELECT event_hash FROM card_events ORDER BY sequence DESC LIMIT 1").fetchone()
        previous = last["event_hash"] if last else "0" * 64
        body = {
            "event_id": str(uuid.uuid4()), "request_id": request_id, "actor_id": actor_id,
            "event_type": event_type, "details": details, "previous_hash": previous, "created_at": _now(),
        }
        digest = hashlib.sha256(_canonical(body)).hexdigest()
        self.db.execute(
            """INSERT INTO card_events(event_id,request_id,actor_id,event_type,event_json,
               previous_hash,event_hash,created_at) VALUES(?,?,?,?,?,?,?,?)""",
            (body["event_id"], request_id, actor_id, event_type,
             json.dumps(details, sort_keys=True), previous, digest, body["created_at"]),
        )

    def assign_account(self, account_id: str, owner_id: str, member_id: str, role: str) -> None:
        account = self._account(account_id)
        if account["owner_id"] != owner_id:
            raise AccessDenied("Only the account owner can assign account access")
        if role not in {"ADMIN", "VIEWER", "CARDHOLDER"} or not member_id or member_id == owner_id:
            raise ValueError("Invalid member or access role")
        with self.db:
            self.db.execute(
                """INSERT INTO account_access(account_id,member_id,access_role,assigned_by,assigned_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(account_id,member_id) DO UPDATE SET
                   access_role=excluded.access_role,assigned_by=excluded.assigned_by,
                   assigned_at=excluded.assigned_at,revoked_at=NULL""",
                (account_id, member_id, role, owner_id, _now()),
            )

    def revoke_account_access(self, account_id: str, owner_id: str, member_id: str) -> None:
        account = self._account(account_id)
        if account["owner_id"] != owner_id:
            raise AccessDenied("Only the account owner can revoke account access")
        with self.db:
            self.db.execute(
                "UPDATE account_access SET revoked_at=? WHERE account_id=? AND member_id=? AND revoked_at IS NULL",
                (_now(), account_id, member_id),
            )

    def request_card(self, account_id: str, requester_id: str, cardholder_id: str,
                     card_kind: str, spend_limit_minor: int, denomination: str) -> str:
        account = self._account(account_id)
        role = self._role(account_id, requester_id)
        if requester_id != account["owner_id"] and role not in {"OWNER", "ADMIN"}:
            raise AccessDenied("Requester lacks card-management access")
        if self._role(account_id, cardholder_id) not in {"CARDHOLDER", "ADMIN", "OWNER"} and cardholder_id != account["owner_id"]:
            raise AccessDenied("Cardholder must have an active account assignment")
        if card_kind not in {"VIRTUAL", "PHYSICAL"}:
            raise ValueError("card_kind must be VIRTUAL or PHYSICAL")
        if not isinstance(spend_limit_minor, int) or isinstance(spend_limit_minor, bool) or spend_limit_minor <= 0:
            raise ValueError("spend_limit_minor must be a positive integer")
        if denomination != account["denomination"]:
            raise ValueError("Card denomination must match account denomination")
        request_id = "u1card_" + uuid.uuid4().hex
        with self.db:
            self.db.execute(
                """INSERT INTO card_requests(request_id,account_id,requested_by,cardholder_id,card_kind,
                   spend_limit_minor,denomination,status,requested_at)
                   VALUES(?,?,?,?,?,?,?,'PENDING_APPROVAL',?)""",
                (request_id, account_id, requester_id, cardholder_id, card_kind,
                 spend_limit_minor, denomination, _now()),
            )
            self._event(request_id, requester_id, "CARD_REQUESTED", {
                "card_kind": card_kind, "spend_limit_minor": spend_limit_minor,
                "denomination": denomination, "cardholder_id": cardholder_id,
            })
        return request_id

    def approve_card(self, request_id: str, approver_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM card_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise ValueError("Card request not found")
        account = self._account(row["account_id"])
        if approver_id == row["requested_by"]:
            raise AccessDenied("Requester cannot approve their own card request")
        if approver_id != account["owner_id"] and self._role(row["account_id"], approver_id) not in {"OWNER", "ADMIN"}:
            raise AccessDenied("Approver lacks card-management access")
        if row["status"] != "PENDING_APPROVAL":
            raise InvalidTransition("Only pending card requests can be approved")
        # This is an internal issuer-ready intent, not an issued payment card.
        with self.db:
            self.db.execute(
                """UPDATE card_requests SET status='READY_FOR_ISSUER',approved_by=?,approved_at=?
                   WHERE request_id=? AND status='PENDING_APPROVAL'""",
                (approver_id, _now(), request_id),
            )
            self._event(request_id, approver_id, "CARD_REQUEST_APPROVED", {
                "result": "READY_FOR_ISSUER", "external_issuance": False,
            })
        return self.get_card_request(request_id)

    def set_issuer_result(self, request_id: str, issuer_reference: str,
                          token_reference: str, actor_id: str) -> dict[str, Any]:
        """Record a processor-confirmed result; references only, never PAN/CVV."""
        row = self.db.execute("SELECT * FROM card_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise ValueError("Card request not found")
        if row["status"] != "READY_FOR_ISSUER" or not issuer_reference or not token_reference:
            raise InvalidTransition("A ready request and non-empty issuer/token references are required")
        with self.db:
            self.db.execute(
                """UPDATE card_requests SET status='ACTIVE',issuer_reference=?,card_token_ref=?
                   WHERE request_id=? AND status='READY_FOR_ISSUER'""",
                (issuer_reference, token_reference, request_id),
            )
            self._event(request_id, actor_id, "ISSUER_CONFIRMED_ACTIVE", {
                "issuer_reference": issuer_reference, "token_reference": token_reference,
            })
        return self.get_card_request(request_id)

    def freeze_card(self, request_id: str, actor_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM card_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise ValueError("Card request not found")
        if actor_id != row["cardholder_id"] and actor_id != row["approved_by"]:
            raise AccessDenied("Only the cardholder or approving account administrator can freeze this card")
        if row["status"] not in {"ACTIVE", "READY_FOR_ISSUER"}:
            raise InvalidTransition("Only active or issuer-ready cards can be frozen")
        with self.db:
            self.db.execute("UPDATE card_requests SET status='FROZEN' WHERE request_id=?", (request_id,))
            self._event(request_id, actor_id, "CARD_FROZEN", {})
        return self.get_card_request(request_id)

    def get_card_request(self, request_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM card_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise ValueError("Card request not found")
        return dict(row)

    def verify_event_chain(self) -> dict[str, Any]:
        previous = "0" * 64
        count = 0
        for row in self.db.execute("SELECT * FROM card_events ORDER BY sequence"):
            body = {
                "event_id": row["event_id"], "request_id": row["request_id"],
                "actor_id": row["actor_id"], "event_type": row["event_type"],
                "details": json.loads(row["event_json"]), "previous_hash": row["previous_hash"],
                "created_at": row["created_at"],
            }
            digest = hashlib.sha256(_canonical(body)).hexdigest()
            if row["previous_hash"] != previous or row["event_hash"] != digest:
                raise CardControlError(f"Card event chain failed at sequence {row['sequence']}")
            previous = row["event_hash"]
            count += 1
        return {"valid": True, "events": count, "head": previous}
