from datetime import datetime, timedelta, timezone
import sqlite3

import pytest

from railbank import (
    AuthorizationError, InsufficientFunds, IntegrityError, RailBank,
    StateError, new_keypair, sign_payload,
)


@pytest.fixture
def ledger(tmp_path):
    rb = RailBank(tmp_path / "test.sqlite3")
    payer_private, payer_public = new_keypair()
    accept_private, accept_public = new_keypair()
    rb.create_account("payer", "alice", "USD_AGREED_VALUE")
    rb.create_account("payee", "bob", "USD_AGREED_VALUE")
    rb.register_key("payer-key", "alice", "PAYER", payer_public)
    rb.register_key("accept-key", "bob", "PAYEE_ACCEPTOR", accept_public)
    yield rb, payer_private, accept_private
    rb.close()


def make_signed(rb, payer_private, **overrides):
    args = dict(
        idempotency_key="idem-1", obligor_id="org", payer_id="alice",
        debit_account="payer", payee_id="bob", credit_account="payee",
        amount_minor=2500, denomination="USD_AGREED_VALUE", nonce=1,
        expires_at=(datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
        payer_key_id="payer-key", payer_private_key_b64=payer_private,
    )
    args.update(overrides)
    return rb.make_instruction(**args)


def test_signature_verifies_and_tampering_is_rejected(ledger):
    rb, payer_private, _ = ledger
    signed = make_signed(rb, payer_private)
    signed["payload"]["amount_minor"] = 999999
    with pytest.raises(IntegrityError):
        rb.submit_instruction(signed)


def test_owner_role_mismatch_is_rejected(ledger):
    rb, payer_private, _ = ledger
    rb.register_key("wrong-role", "alice", "OPERATOR", new_keypair()[1])
    with pytest.raises(AuthorizationError):
        make_signed(rb, payer_private, payer_key_id="wrong-role")


def test_revoked_key_is_rejected(ledger):
    rb, payer_private, _ = ledger
    rb.revoke_key("payer-key")
    with pytest.raises(AuthorizationError):
        make_signed(rb, payer_private)


def test_exact_idempotent_retry_returns_same_instruction(ledger):
    rb, payer_private, _ = ledger
    signed = make_signed(rb, payer_private)
    first = rb.submit_instruction(signed)
    assert rb.submit_instruction(signed) == first


def test_reused_idempotency_key_with_different_payload_is_rejected(ledger):
    rb, payer_private, _ = ledger
    rb.submit_instruction(make_signed(rb, payer_private))
    altered = make_signed(
        rb, payer_private, idempotency_key="idem-1", nonce=2, amount_minor=2501
    )
    with pytest.raises(IntegrityError):
        rb.submit_instruction(altered)


def test_replayed_nonce_is_rejected(ledger):
    rb, payer_private, _ = ledger
    rb.submit_instruction(make_signed(rb, payer_private))
    second = make_signed(
        rb, payer_private, idempotency_key="idem-2", nonce=1
    )
    with pytest.raises(Exception):
        rb.submit_instruction(second)


def test_expired_instruction_is_rejected(ledger):
    rb, payer_private, _ = ledger
    signed = make_signed(rb, payer_private)
    signed["payload"]["issued_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    signed["payload"]["expires_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    signed["payer_signature"] = sign_payload(payer_private, signed["payload"])
    with pytest.raises(StateError):
        rb.submit_instruction(signed)


def test_denomination_mismatch_is_rejected_before_signing(ledger):
    rb, payer_private, _ = ledger
    with pytest.raises(ValueError, match="denomination mismatch"):
        make_signed(rb, payer_private, denomination="USD")


def test_internal_settlement_fails_closed_without_funded_balance(ledger):
    rb, payer_private, accept_private = ledger
    instruction_id = rb.submit_instruction(make_signed(rb, payer_private))
    with pytest.raises(InsufficientFunds):
        rb.accept_and_settle_internal(instruction_id, "accept-key", accept_private)
    assert rb.receipt(instruction_id)["status"] == "PENDING_ACCEPTANCE"
    assert rb.verify_journal()["entries"] == 0


def test_external_settlement_is_never_implied(ledger):
    rb, payer_private, _ = ledger
    instruction_id = rb.submit_instruction(make_signed(rb, payer_private))
    receipt = rb.receipt(instruction_id)
    assert receipt["external_settlement_status"] == "NOT_INITIATED"
    assert receipt["external_receipt_verified"] is False


def test_empty_journal_verifies(ledger):
    rb, _, _ = ledger
    assert rb.verify_journal() == {"valid": True, "entries": 0, "head": "0" * 64}


def funding_setup(rb):
    operator_private, operator_public = new_keypair()
    auditor_private, auditor_public = new_keypair()
    rb.create_account("reserve-asset", "treasury", "USD", account_kind="ASSET")
    rb.create_account("funded-customer", "alice", "USD")
    rb.register_key("operator-key", "ops", "OPERATOR", operator_public)
    rb.register_key("auditor-key", "audit", "AUDITOR", auditor_public)
    return operator_private, auditor_private


def propose_sample_funding(rb, operator_private):
    return rb.propose_funding(
        idempotency_key="funding-idem-1", proposer_id="ops",
        asset_account="reserve-asset", customer_account="funded-customer",
        amount_minor=10000, denomination="USD", evidence_type="BANK_STATEMENT",
        external_reference="provider-reference-123",
        evidence_sha256="a" * 64, operator_key_id="operator-key",
        operator_private_key_b64=operator_private,
    )


def test_funding_proposal_does_not_post_before_auditor_approval(ledger):
    rb, _, _ = ledger
    operator_private, _ = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    assert rb.funding_receipt(funding_id)["status"] == "PENDING_REVIEW"
    assert rb.balance("funded-customer", "USD") == 0
    assert rb.verify_journal()["entries"] == 0


def test_dual_control_funding_posts_balanced_internal_entries(ledger):
    rb, _, _ = ledger
    operator_private, auditor_private = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    receipt = rb.approve_funding(funding_id, "audit", "auditor-key", auditor_private)
    assert receipt["status"] == "INTERNAL_REVIEW_APPROVED_POSTED"
    assert rb.db.execute("SELECT signing_version FROM funding_evidence WHERE funding_id=?", (funding_id,)).fetchone()["signing_version"] == "u1r/funding/2"
    assert receipt["internal_posted"] is True
    assert receipt["external_cash_verified"] is False
    assert rb.balance("reserve-asset", "USD") == 10000
    assert rb.balance("funded-customer", "USD") == 10000
    assert rb.verify_journal()["entries"] == 2
    assert rb.verify_funding_evidence() == {"proposals_verified": 1, "approvals_verified": 1}


def test_funding_signature_tampering_is_detected_by_audit(ledger):
    rb, _, _ = ledger
    operator_private, auditor_private = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    rb.approve_funding(funding_id, "audit", "auditor-key", auditor_private)
    rb.db.execute("DROP TRIGGER funding_approval_once")
    rb.db.execute(
        "UPDATE funding_evidence SET auditor_signature=? WHERE funding_id=?",
        ("AAAA", funding_id),
    )
    with pytest.raises(IntegrityError, match="signature invalid"):
        rb.verify_journal()


def test_funding_proposer_cannot_approve_own_evidence(ledger):
    rb, _, _ = ledger
    operator_private, _ = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    rb.register_key("self-auditor-key", "ops", "AUDITOR", new_keypair()[1])
    with pytest.raises(AuthorizationError, match="cannot approve"):
        rb.approve_funding(funding_id, "ops", "self-auditor-key", new_keypair()[0])
    assert rb.funding_receipt(funding_id)["status"] == "PENDING_REVIEW"


def test_funding_proposal_idempotency_and_conflict(ledger):
    rb, _, _ = ledger
    operator_private, _ = funding_setup(rb)
    first = propose_sample_funding(rb, operator_private)
    assert propose_sample_funding(rb, operator_private) == first
    with pytest.raises(IntegrityError):
        rb.propose_funding(
            idempotency_key="funding-idem-1", proposer_id="ops",
            asset_account="reserve-asset", customer_account="funded-customer",
            amount_minor=10001, denomination="USD", evidence_type="BANK_STATEMENT",
            external_reference="provider-reference-123", evidence_sha256="a" * 64,
            operator_key_id="operator-key", operator_private_key_b64=operator_private,
        )



def test_accounts_and_keys_persist_across_reopen(tmp_path):
    path = tmp_path / "persist.sqlite3"
    rb = RailBank(path)
    _, public_key = new_keypair()
    rb.create_account("persisted-account", "alice", "USD")
    rb.register_key("persisted-key", "alice", "PAYER", public_key)
    rb.close()
    reopened = RailBank(path)
    try:
        assert reopened.db.execute("SELECT owner_id FROM accounts WHERE account_id='persisted-account'").fetchone()["owner_id"] == "alice"
        assert reopened.db.execute("SELECT owner_id FROM keys WHERE key_id='persisted-key'").fetchone()["owner_id"] == "alice"
    finally:
        reopened.close()


def test_unsupported_account_kind_is_rejected(ledger):
    rb, _, _ = ledger
    with pytest.raises(ValueError, match="supports only"):
        rb.create_account("income", "org", "USD", account_kind="REVENUE")


def test_funding_evidence_cannot_be_deleted_or_rewritten(ledger):
    rb, _, _ = ledger
    operator_private, auditor_private = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    rb.approve_funding(funding_id, "audit", "auditor-key", auditor_private)
    with pytest.raises(Exception, match="append-only"):
        rb.db.execute("DELETE FROM funding_evidence WHERE funding_id=?", (funding_id,))
    with pytest.raises(Exception, match="immutable"):
        rb.db.execute("UPDATE funding_evidence SET evidence_sha256=? WHERE funding_id=?", ("b" * 64, funding_id))



def test_journal_rejects_orphaned_source_entries(ledger):
    rb, _, _ = ledger
    rb._append_funding_entry("missing-funding-record", "payer", "DEBIT", 1, "USD_AGREED_VALUE")
    with pytest.raises(IntegrityError, match="orphan source"):
        rb.verify_journal()


def test_funding_source_amount_cannot_be_rewritten(ledger):
    rb, _, _ = ledger
    operator_private, auditor_private = funding_setup(rb)
    funding_id = propose_sample_funding(rb, operator_private)
    rb.approve_funding(funding_id, "audit", "auditor-key", auditor_private)
    with pytest.raises(Exception, match="proposal evidence is immutable"):
        rb.db.execute(
            "UPDATE funding_evidence SET amount_minor=10001 WHERE funding_id=?",
            (funding_id,),
        )
    assert rb.verify_journal()["valid"] is True



def test_legacy_journal_schema_migrates_without_losing_entries(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    operator_private, operator_public = new_keypair()
    legacy_payload = {
        "version": "u1r/funding-1",
        "funding_id": "legacy-funding",
        "idempotency_key": "legacy-funding-idem",
        "proposer_id": "ops",
        "asset_account": "legacy-asset",
        "customer_account": "legacy-customer",
        "amount_minor": 100,
        "denomination": "USD",
        "evidence_type": "BANK_STATEMENT",
        "external_reference": "legacy-reference",
        "evidence_sha256": "b" * 64,
        "proposed_at": "2026-01-01T00:00:00Z",
        "operator_key_id": "legacy-operator-key",
    }
    legacy_signature = sign_payload(operator_private, legacy_payload)
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE accounts(
            account_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
            denomination TEXT NOT NULL, account_kind TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL
        );
        CREATE TABLE keys(
            key_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, role TEXT NOT NULL,
            public_key TEXT NOT NULL UNIQUE, status TEXT NOT NULL DEFAULT 'ACTIVE',
            created_at TEXT NOT NULL
        );
        CREATE TABLE instructions(instruction_id TEXT PRIMARY KEY);
        CREATE TABLE journal(
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            entry_id TEXT NOT NULL UNIQUE,
            instruction_id TEXT NOT NULL,
            account_id TEXT NOT NULL,
            direction TEXT NOT NULL,
            amount_minor INTEGER NOT NULL,
            denomination TEXT NOT NULL,
            previous_hash TEXT NOT NULL,
            entry_hash TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL,
            FOREIGN KEY(instruction_id) REFERENCES instructions(instruction_id),
            FOREIGN KEY(account_id) REFERENCES accounts(account_id)
        );
        CREATE TABLE funding_evidence(
            funding_id TEXT PRIMARY KEY, idempotency_key TEXT NOT NULL UNIQUE,
            proposer_id TEXT NOT NULL, approver_id TEXT, asset_account TEXT NOT NULL,
            customer_account TEXT NOT NULL, amount_minor INTEGER NOT NULL,
            denomination TEXT NOT NULL, evidence_type TEXT NOT NULL,
            external_reference TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
            proposed_at TEXT NOT NULL, status TEXT NOT NULL,
            operator_key_id TEXT NOT NULL, operator_signature TEXT NOT NULL,
            approved_at TEXT, auditor_key_id TEXT, auditor_signature TEXT,
            FOREIGN KEY(asset_account) REFERENCES accounts(account_id),
            FOREIGN KEY(customer_account) REFERENCES accounts(account_id),
            FOREIGN KEY(operator_key_id) REFERENCES keys(key_id),
            FOREIGN KEY(auditor_key_id) REFERENCES keys(key_id)
        );
        INSERT INTO accounts VALUES('legacy-account','legacy-owner','USD','CUSTOMER','OPEN','2026-01-01T00:00:00Z');
        INSERT INTO accounts VALUES('legacy-asset','treasury','USD','ASSET','OPEN','2026-01-01T00:00:00Z');
        INSERT INTO accounts VALUES('legacy-customer','alice','USD','CUSTOMER','OPEN','2026-01-01T00:00:00Z');
        INSERT INTO instructions VALUES('legacy-instruction');
    """)
    conn.execute(
        "INSERT INTO keys VALUES(?,?,?,?,?,?)",
        ("legacy-operator-key", "ops", "OPERATOR", operator_public, "ACTIVE", "2026-01-01T00:00:00Z"),
    )
    conn.execute(
        "INSERT INTO journal VALUES(1,?,?,?,?,?,?,?,?,?)",
        ("legacy-entry","legacy-instruction","legacy-account","DEBIT",100,"USD","0" * 64,"a" * 64,"2026-01-01T00:00:00Z"),
    )
    conn.execute(
        """INSERT INTO funding_evidence(
            funding_id,idempotency_key,proposer_id,approver_id,asset_account,
            customer_account,amount_minor,denomination,evidence_type,external_reference,
            evidence_sha256,proposed_at,status,operator_key_id,operator_signature,
            approved_at,auditor_key_id,auditor_signature
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        ("legacy-funding","legacy-funding-idem","ops",None,"legacy-asset",
         "legacy-customer",100,"USD","BANK_STATEMENT","legacy-reference","b"*64,
         "2026-01-01T00:00:00Z","PENDING_REVIEW","legacy-operator-key",
         legacy_signature,None,None,None),
    )
    conn.commit()
    conn.close()

    rb = RailBank(path)
    try:
        row = rb.db.execute("SELECT * FROM journal WHERE entry_id='legacy-entry'").fetchone()
        assert row is not None
        assert row["instruction_id"] == "legacy-instruction"
        foreign_keys = rb.db.execute("PRAGMA foreign_key_list(journal)").fetchall()
        assert not any(item["from"] == "instruction_id" for item in foreign_keys)
        columns = {item["name"] for item in rb.db.execute("PRAGMA table_info(funding_evidence)").fetchall()}
        assert "signing_version" in columns
        migrated = rb.db.execute("SELECT signing_version FROM funding_evidence WHERE funding_id='legacy-funding'").fetchone()
        assert migrated["signing_version"] == "u1r/funding-1"
        assert rb.verify_funding_evidence() == {"proposals_verified": 1, "approvals_verified": 0}
    finally:
        rb.close()
