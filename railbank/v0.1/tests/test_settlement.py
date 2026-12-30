import pytest

from settlement import (
    ProviderKeyRegistry, ProviderTrustError, ReconciliationError,
    SettlementReconciler, new_provider_test_keypair, sign_provider_confirmation,
)


@pytest.fixture
def setup(tmp_path):
    private, public = new_provider_test_keypair()
    registry = ProviderKeyRegistry({("sandbox-bank", "sandbox-key-1"): public})
    reconciler = SettlementReconciler(str(tmp_path / "settlements.sqlite3"), registry)
    expected = {
        "instruction_id": "u1r-instruction-001",
        "idempotency_key": "idem-001",
        "amount_minor": 12500,
        "currency": "USD",
    }
    payload = {
        "schema": "u1-provider-settlement/1",
        "provider_id": "sandbox-bank",
        "provider_key_id": "sandbox-key-1",
        "event_id": "evt-001",
        **expected,
        "status": "POSTED",
        "provider_reference": "sandbox-ref-001",
        "settled_at": "2026-12-30T17:00:00Z",
    }
    envelope = {"payload": payload, "signature": sign_provider_confirmation(private, payload)}
    yield reconciler, private, expected, envelope
    reconciler.close()


def test_signed_provider_confirmation_reconciles(setup):
    reconciler, _, expected, envelope = setup
    result = reconciler.reconcile(expected, envelope)
    assert result["status"] == "EXTERNAL_RECEIPT_VERIFIED"
    assert result["idempotent_replay"] is False


def test_exact_replay_is_idempotent(setup):
    reconciler, _, expected, envelope = setup
    first = reconciler.reconcile(expected, envelope)
    second = reconciler.reconcile(expected, envelope)
    assert first["payload_sha256"] == second["payload_sha256"]
    assert second["idempotent_replay"] is True


def test_tampered_payload_fails_signature(setup):
    reconciler, _, expected, envelope = setup
    envelope["payload"]["amount_minor"] = 999999
    with pytest.raises(ProviderTrustError):
        reconciler.reconcile(expected, envelope)


def test_untrusted_provider_key_fails_closed(setup):
    reconciler, _, expected, envelope = setup
    envelope["payload"]["provider_key_id"] = "attacker-key"
    with pytest.raises(ProviderTrustError):
        reconciler.reconcile(expected, envelope)


def test_wrong_amount_does_not_reconcile(setup):
    reconciler, private, expected, envelope = setup
    envelope["payload"]["amount_minor"] = 12501
    envelope["signature"] = sign_provider_confirmation(private, envelope["payload"])
    with pytest.raises(ReconciliationError, match="amount_minor"):
        reconciler.reconcile(expected, envelope)


def test_pending_provider_event_is_not_external_receipt(setup):
    reconciler, private, expected, envelope = setup
    envelope["payload"]["status"] = "PENDING"
    envelope["signature"] = sign_provider_confirmation(private, envelope["payload"])
    with pytest.raises(ReconciliationError, match="not POSTED"):
        reconciler.reconcile(expected, envelope)


def test_naive_provider_timestamp_is_rejected(setup):
    reconciler, private, expected, envelope = setup
    envelope["payload"]["settled_at"] = "2026-12-30T17:00:00"
    envelope["signature"] = sign_provider_confirmation(private, envelope["payload"])
    with pytest.raises(ReconciliationError, match="timezone"):
        reconciler.reconcile(expected, envelope)


def test_instruction_cannot_be_double_settled_by_same_provider(setup):
    reconciler, private, expected, envelope = setup
    reconciler.reconcile(expected, envelope)
    second = dict(envelope["payload"])
    second["event_id"] = "evt-002"
    second["provider_reference"] = "sandbox-ref-002"
    second_envelope = {"payload": second, "signature": sign_provider_confirmation(private, second)}
    with pytest.raises(ReconciliationError, match="already has"):
        reconciler.reconcile(expected, second_envelope)
