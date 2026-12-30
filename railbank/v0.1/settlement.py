"""Provider-authenticated settlement boundary for RailBank.

This module verifies signed provider confirmations. It does not initiate transfers,
hold funds, connect to a bank, or make an internal ledger balance redeemable.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives import serialization

DOMAIN = b"U1-RAILBANK-EXTERNAL-SETTLEMENT-v1\x00"
ALLOWED_STATUSES = {"POSTED", "RETURNED", "REJECTED"}


class SettlementError(Exception):
    """Base settlement verification error."""


class ProviderTrustError(SettlementError):
    """Provider identity or signature could not be trusted."""


class ReconciliationError(SettlementError):
    """Provider event does not reconcile to the expected instruction."""


def canonical_bytes(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(
        dict(payload), sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False,
    ).encode("utf-8")


def _utc_timestamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str):
        raise ReconciliationError(f"{field} must be an ISO-8601 string")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ReconciliationError(f"{field} must be a valid ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ReconciliationError(f"{field} must include a timezone")
    return parsed


def sign_provider_confirmation(private_key: Ed25519PrivateKey, payload: Mapping[str, Any]) -> str:
    """Provider-side helper used by provider implementations and tests."""
    import base64
    return base64.b64encode(private_key.sign(DOMAIN + canonical_bytes(payload))).decode("ascii")


class ProviderKeyRegistry:
    """Trust anchors supplied by deployment configuration, never by the event."""

    def __init__(self, keys: Mapping[tuple[str, str], bytes]):
        self._keys: dict[tuple[str, str], Ed25519PublicKey] = {}
        for identity, raw in keys.items():
            if not isinstance(raw, bytes) or len(raw) != 32:
                raise ValueError("provider public keys must be 32 raw Ed25519 bytes")
            self._keys[identity] = Ed25519PublicKey.from_public_bytes(raw)

    def verify(self, provider_id: str, key_id: str, payload: Mapping[str, Any], signature: str) -> None:
        import base64
        key = self._keys.get((provider_id, key_id))
        if key is None:
            raise ProviderTrustError("provider signing key is not trusted")
        try:
            raw_signature = base64.b64decode(signature, validate=True)
            key.verify(raw_signature, DOMAIN + canonical_bytes(payload))
        except (InvalidSignature, ValueError, TypeError) as exc:
            raise ProviderTrustError("provider confirmation signature is invalid") from exc


class SettlementReconciler:
    """Durable, exact-match, one-provider-event-per-instruction reconciliation."""

    REQUIRED = {
        "schema", "provider_id", "provider_key_id", "event_id", "instruction_id",
        "idempotency_key", "status", "amount_minor", "currency",
        "provider_reference", "settled_at",
    }

    def __init__(self, database: str, trusted_keys: ProviderKeyRegistry):
        self.db = sqlite3.connect(database)
        self.db.row_factory = sqlite3.Row
        self.trusted_keys = trusted_keys
        self.db.execute("""
            CREATE TABLE IF NOT EXISTS external_settlements (
                provider_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                instruction_id TEXT NOT NULL,
                payload_sha256 TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                verified_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(provider_id, event_id),
                UNIQUE(provider_id, instruction_id)
            )
        """)
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def reconcile(self, expected: Mapping[str, Any], envelope: Mapping[str, Any]) -> dict[str, Any]:
        if set(envelope) != {"payload", "signature"} or not isinstance(envelope["payload"], dict):
            raise ReconciliationError("confirmation envelope must contain payload and signature")
        payload = envelope["payload"]
        if set(payload) != self.REQUIRED:
            raise ReconciliationError("provider confirmation has missing or unexpected fields")
        if payload["schema"] != "u1-provider-settlement/1":
            raise ReconciliationError("unsupported provider confirmation schema")
        provider_id = payload["provider_id"]
        if not isinstance(provider_id, str) or not provider_id:
            raise ReconciliationError("provider_id is required")
        self.trusted_keys.verify(provider_id, payload["provider_key_id"], payload, envelope["signature"])

        if payload["status"] not in ALLOWED_STATUSES:
            raise ReconciliationError("unsupported provider settlement status")
        if payload["status"] != "POSTED":
            raise ReconciliationError("provider event is not POSTED; external receipt is not verified")
        if not isinstance(payload["amount_minor"], int) or isinstance(payload["amount_minor"], bool) or payload["amount_minor"] <= 0:
            raise ReconciliationError("amount_minor must be a positive integer")
        if not isinstance(payload["currency"], str) or len(payload["currency"]) != 3 or not payload["currency"].isalpha():
            raise ReconciliationError("currency must be a three-letter code")
        if not all(isinstance(payload[k], str) and payload[k] for k in (
            "event_id", "instruction_id", "idempotency_key", "provider_reference"
        )):
            raise ReconciliationError("provider event, instruction, idempotency and reference fields are required")
        _utc_timestamp(payload["settled_at"], "settled_at")

        for field in ("instruction_id", "idempotency_key", "amount_minor", "currency"):
            if payload[field] != expected.get(field):
                raise ReconciliationError(f"provider confirmation {field} does not match instruction")

        raw = canonical_bytes(payload)
        digest = hashlib.sha256(raw).hexdigest()
        encoded = raw.decode("utf-8")
        existing = self.db.execute(
            "SELECT * FROM external_settlements WHERE provider_id=? AND event_id=?",
            (provider_id, payload["event_id"]),
        ).fetchone()
        if existing:
            if existing["payload_sha256"] != digest:
                raise ReconciliationError("provider event ID was replayed with different contents")
            return {"status": "EXTERNAL_RECEIPT_VERIFIED", "idempotent_replay": True,
                    "provider_id": provider_id, "event_id": payload["event_id"],
                    "instruction_id": payload["instruction_id"], "payload_sha256": digest}

        try:
            with self.db:
                self.db.execute(
                    """INSERT INTO external_settlements
                    (provider_id,event_id,instruction_id,payload_sha256,payload_json)
                    VALUES(?,?,?,?,?)""",
                    (provider_id, payload["event_id"], payload["instruction_id"], digest, encoded),
                )
        except sqlite3.IntegrityError as exc:
            raise ReconciliationError("instruction already has a verified settlement from this provider") from exc
        return {"status": "EXTERNAL_RECEIPT_VERIFIED", "idempotent_replay": False,
                "provider_id": provider_id, "event_id": payload["event_id"],
                "instruction_id": payload["instruction_id"], "payload_sha256": digest}


def new_provider_test_keypair() -> tuple[Ed25519PrivateKey, bytes]:
    """Generate an ephemeral key for tests or local sandbox fixtures only."""
    private = Ed25519PrivateKey.generate()
    public = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return private, public
