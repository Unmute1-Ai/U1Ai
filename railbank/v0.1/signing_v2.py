"""Versioned signing primitives for RailBank u1r/2.

u1r/1 is intentionally left untouched for historical signature compatibility.
New u1r/2 payloads use a real NUL-byte domain separator.
"""
from __future__ import annotations

import base64
import json
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

DOMAIN_V1_LEGACY = b"U1-RAILBANK-INSTRUCTION-v1\\x00"
DOMAIN_V2 = b"U1-RAILBANK-INSTRUCTION-v2\x00"


class SigningV2Error(ValueError):
    """Raised when a v2 payload or signature is invalid."""


def canonical_bytes_v2(payload: dict[str, Any]) -> bytes:
    if not isinstance(payload, dict):
        raise SigningV2Error("payload must be an object")
    try:
        return json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise SigningV2Error("payload is not canonical-JSON compatible") from exc


def _require_v2(payload: dict[str, Any]) -> None:
    if payload.get("version") != "u1r/2":
        raise SigningV2Error("v2 signer accepts only version u1r/2 payloads")


def sign_payload_v2(private_key_b64: str, payload: dict[str, Any]) -> str:
    _require_v2(payload)
    try:
        private_key = Ed25519PrivateKey.from_private_bytes(
            base64.b64decode(private_key_b64, validate=True)
        )
    except (ValueError, TypeError) as exc:
        raise SigningV2Error("invalid Ed25519 private key encoding") from exc
    signature = private_key.sign(DOMAIN_V2 + canonical_bytes_v2(payload))
    return base64.b64encode(signature).decode("ascii")


def verify_payload_v2(
    public_key_b64: str, payload: dict[str, Any], signature_b64: str
) -> None:
    _require_v2(payload)
    try:
        public_key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key_b64, validate=True)
        )
        signature = base64.b64decode(signature_b64, validate=True)
        public_key.verify(signature, DOMAIN_V2 + canonical_bytes_v2(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise SigningV2Error("u1r/2 signature invalid") from exc



DOMAIN_FUNDING_V2 = b"U1-RAILBANK-FUNDING-v2\x00"


def sign_funding_payload_v2(private_key_b64: str, payload: dict[str, Any]) -> str:
    if not isinstance(payload, dict) or payload.get("version") != "u1r/funding/2":
        raise SigningV2Error("funding v2 signer accepts only version u1r/funding/2 payloads")
    try:
        private_key = Ed25519PrivateKey.from_private_bytes(
            base64.b64decode(private_key_b64, validate=True)
        )
    except (ValueError, TypeError) as exc:
        raise SigningV2Error("invalid Ed25519 private key encoding") from exc
    return base64.b64encode(
        private_key.sign(DOMAIN_FUNDING_V2 + canonical_bytes_v2(payload))
    ).decode("ascii")


def verify_funding_payload_v2(
    public_key_b64: str, payload: dict[str, Any], signature_b64: str
) -> None:
    if not isinstance(payload, dict) or payload.get("version") != "u1r/funding/2":
        raise SigningV2Error("funding v2 verifier accepts only version u1r/funding/2 payloads")
    try:
        public_key = Ed25519PublicKey.from_public_bytes(
            base64.b64decode(public_key_b64, validate=True)
        )
        signature = base64.b64decode(signature_b64, validate=True)
        public_key.verify(signature, DOMAIN_FUNDING_V2 + canonical_bytes_v2(payload))
    except (InvalidSignature, ValueError, TypeError) as exc:
        raise SigningV2Error("funding v2 signature invalid") from exc
