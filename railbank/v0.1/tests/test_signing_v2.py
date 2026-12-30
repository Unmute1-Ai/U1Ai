import base64

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives import serialization

from signing_v2 import (
    DOMAIN_V1_LEGACY,
    DOMAIN_V2,
    SigningV2Error,
    canonical_bytes_v2,
    sign_payload_v2,
    verify_payload_v2,
    DOMAIN_FUNDING_V2,
    sign_funding_payload_v2,
    verify_funding_payload_v2,
)


def keypair():
    private = Ed25519PrivateKey.generate()
    private_raw = private.private_bytes(
        serialization.Encoding.Raw,
        serialization.PrivateFormat.Raw,
        serialization.NoEncryption(),
    )
    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(private_raw).decode(), base64.b64encode(public_raw).decode()


def test_v2_domain_is_a_single_nul_byte_separator():
    assert DOMAIN_V2.endswith(b"\x00")
    assert DOMAIN_V2 != DOMAIN_V1_LEGACY


def test_canonicalization_is_order_independent():
    assert canonical_bytes_v2({"b": 2, "a": 1}) == canonical_bytes_v2({"a": 1, "b": 2})


def test_v2_signature_round_trip():
    private, public = keypair()
    payload = {"version": "u1r/2", "amount_minor": 250000, "denomination": "USD"}
    signature = sign_payload_v2(private, payload)
    verify_payload_v2(public, payload, signature)


def test_v2_signature_rejects_payload_tampering():
    private, public = keypair()
    payload = {"version": "u1r/2", "amount_minor": 250000}
    signature = sign_payload_v2(private, payload)
    payload["amount_minor"] = 1
    with pytest.raises(SigningV2Error, match="signature invalid"):
        verify_payload_v2(public, payload, signature)


def test_v2_signer_rejects_legacy_version_payloads():
    private, _ = keypair()
    with pytest.raises(SigningV2Error, match="only version u1r/2"):
        sign_payload_v2(private, {"version": "u1r/1"})


def test_non_finite_json_numbers_are_rejected():
    with pytest.raises(SigningV2Error, match="canonical-JSON"):
        canonical_bytes_v2({"version": "u1r/2", "amount": float("nan")})



def test_funding_v2_uses_its_own_domain_and_round_trips():
    private, public = keypair()
    payload = {"version": "u1r/funding/2", "amount_minor": 10000, "evidence_sha256": "a" * 64}
    signature = sign_funding_payload_v2(private, payload)
    verify_funding_payload_v2(public, payload, signature)
    assert DOMAIN_FUNDING_V2.endswith(b"\\x00")
    assert DOMAIN_FUNDING_V2 != DOMAIN_V2


def test_instruction_signature_cannot_be_reused_as_funding_signature():
    private, public = keypair()
    instruction_payload = {"version": "u1r/2", "amount_minor": 10000}
    instruction_signature = sign_payload_v2(private, instruction_payload)
    funding_payload = {"version": "u1r/funding/2", "amount_minor": 10000}
    with pytest.raises(SigningV2Error, match="signature invalid"):
        verify_funding_payload_v2(public, funding_payload, instruction_signature)
