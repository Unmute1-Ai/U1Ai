import sqlite3
import pytest

from account_cards import AccountCardControl, AccessDenied, InvalidTransition


@pytest.fixture
def control():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("""CREATE TABLE accounts(
        account_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, denomination TEXT NOT NULL,
        account_kind TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'OPEN', created_at TEXT NOT NULL
    )""")
    db.execute("INSERT INTO accounts VALUES('acct_personal','owner-1','USD','CUSTOMER','OPEN','2026-12-31T00:00:00Z')")
    db.commit()
    instance = AccountCardControl(db)
    yield instance
    db.close()


def test_owner_assigns_cardholder_and_admin(control):
    control.assign_account("acct_personal", "owner-1", "member-1", "CARDHOLDER")
    control.assign_account("acct_personal", "owner-1", "admin-1", "ADMIN")
    assert control._role("acct_personal", "member-1") == "CARDHOLDER"
    assert control._role("acct_personal", "admin-1") == "ADMIN"


def test_non_owner_cannot_assign_access(control):
    with pytest.raises(AccessDenied):
        control.assign_account("acct_personal", "attacker", "member-1", "ADMIN")


def test_card_requires_separate_approval(control):
    control.assign_account("acct_personal", "owner-1", "member-1", "CARDHOLDER")
    request_id = control.request_card("acct_personal", "owner-1", "member-1", "VIRTUAL", 250000, "USD")
    with pytest.raises(AccessDenied):
        control.approve_card(request_id, "owner-1") if False else control.approve_card(request_id, "owner-1")
    control.assign_account("acct_personal", "owner-1", "admin-1", "ADMIN")
    approved = control.approve_card(request_id, "admin-1")
    assert approved["status"] == "READY_FOR_ISSUER"
    assert approved["issuer_reference"] is None


def test_issuer_confirmation_is_required_for_active_status(control):
    control.assign_account("acct_personal", "owner-1", "member-1", "CARDHOLDER")
    control.assign_account("acct_personal", "owner-1", "admin-1", "ADMIN")
    request_id = control.request_card("acct_personal", "owner-1", "member-1", "VIRTUAL", 250000, "USD")
    control.approve_card(request_id, "admin-1")
    active = control.set_issuer_result(request_id, "processor-card-123", "vault-token-456", "issuer-webhook")
    assert active["status"] == "ACTIVE"
    assert active["card_token_ref"] == "vault-token-456"


def test_freeze_and_audit_chain(control):
    control.assign_account("acct_personal", "owner-1", "member-1", "CARDHOLDER")
    control.assign_account("acct_personal", "owner-1", "admin-1", "ADMIN")
    request_id = control.request_card("acct_personal", "owner-1", "member-1", "VIRTUAL", 250000, "USD")
    control.approve_card(request_id, "admin-1")
    control.set_issuer_result(request_id, "processor-card-123", "vault-token-456", "issuer-webhook")
    assert control.freeze_card(request_id, "member-1")["status"] == "FROZEN"
    assert control.verify_event_chain()["valid"] is True


def test_denomination_mismatch_is_rejected(control):
    control.assign_account("acct_personal", "owner-1", "member-1", "CARDHOLDER")
    with pytest.raises(ValueError):
        control.request_card("acct_personal", "owner-1", "member-1", "VIRTUAL", 1000, "EUR")
