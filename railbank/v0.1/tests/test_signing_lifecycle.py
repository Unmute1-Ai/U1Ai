from datetime import datetime, timedelta, timezone

import pytest

from railbank import AuthorizationError, IntegrityError, RailBank, StateError, new_keypair, sign_payload


@pytest.fixture
def ledger(tmp_path):
    rb = RailBank(tmp_path / "versioned.sqlite3")
    payer_private, payer_public = new_keypair()
    accept_private, accept_public = new_keypair()
    rb.create_account("payer", "alice", "USD")
    rb.create_account("payee", "bob", "USD")
    rb.register_key("payer-key", "alice", "PAYER", payer_public)
    rb.register_key("accept-key", "bob", "PAYEE_ACCEPTOR", accept_public)
    yield rb, payer_private, accept_private
    rb.close()


def make_instruction(rb, private_key, **overrides):
    args = dict(
        idempotency_key="versioned-1",
        obligor_id="org",
        payer_id="alice",
        debit_account="payer",
        payee_id="bob",
        credit_account="payee",
        amount_minor=2500,
        denomination="USD",
        nonce=1,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        payer_key_id="payer-key",
        payer_private_key_b64=private_key,
    )
    args.update(overrides)
    return rb.make_instruction(**args)


def test_u1r2_is_issued_and_verified_by_the_instruction_api(ledger):
    rb, payer_private, _ = ledger
    signed = make_instruction(rb, payer_private)
    assert signed["payload"]["version"] == "u1r/2"
    instruction_id = rb.submit_instruction(signed)
    assert rb.receipt(instruction_id)["status"] == "PENDING_ACCEPTANCE"
    assert rb.receipt(instruction_id)["external_settlement_status"] == "NOT_INITIATED"


def test_u1r1_legacy_issuance_remains_supported(ledger):
    rb, payer_private, _ = ledger
    signed = make_instruction(rb, payer_private, version="u1r/1")
    assert signed["payload"]["version"] == "u1r/1"
    assert rb.submit_instruction(signed)


def test_unknown_signing_version_fails_closed(ledger):
    rb, payer_private, _ = ledger
    signed = make_instruction(rb, payer_private)
    signed["payload"]["version"] = "u1r/3"
    with pytest.raises(IntegrityError, match="unsupported signed payload version"):
        rb.submit_instruction(signed)


def test_account_ownership_is_rechecked_at_submission(ledger):
    rb, payer_private, _ = ledger
    signed = make_instruction(rb, payer_private)
    rb.db.execute("UPDATE accounts SET owner_id='mallory' WHERE account_id='payer'")
    with pytest.raises(AuthorizationError, match="account owner"):
        rb.submit_instruction(signed)


def test_naive_expiry_timestamp_is_rejected(ledger):
    rb, payer_private, _ = ledger
    signed = make_instruction(rb, payer_private)
    signed["payload"]["expires_at"] = (datetime.now() + timedelta(hours=1)).isoformat()
    signed["payer_signature"] = sign_payload(payer_private, signed["payload"])
    with pytest.raises(IntegrityError, match="timezone"):
        rb.submit_instruction(signed)


def test_boolean_amount_is_rejected(ledger):
    rb, payer_private, _ = ledger
    with pytest.raises(ValueError, match="positive integer"):
        make_instruction(rb, payer_private, amount_minor=True)
