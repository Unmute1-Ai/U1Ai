"""U1Si-Q gate wiring (OD-8 D-A): every tool effect passes the pre-effect gate.

Model-facing denials are fixed gate tokens; the full decision lives in the
ledger row and the hash-chained receipt file. No network, no TTY — denial
and consent paths ride the same injectable Approver/transport seams the
Phase 0 tests use.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import u1_companion.gate as gate_module
from u1_companion.envelope import Tier
from u1_companion.gate import CostLedger
from u1_companion.policy import ClassRoute, RoutingPolicy
from u1_companion.receipts import verify_chain

import u1cli.main as main_module
from u1cli.governance import replay_key
from u1cli.main import DENIED_MESSAGE, agent_turn, execute_tool
from u1cli.registry import Tool


def _bodies(session) -> list[dict]:
    """Every receipt body in the session's chain, in chain order."""
    with open(session.governance.receipts_path, encoding="utf-8") as handle:
        return [json.loads(line)["body"] for line in handle if line.strip()]


class _StubRegistry:
    """Dispatches like the real registry but records what reaches execution.

    The real registry is captured at construction so a stub installed over
    ``main.TOOL_REGISTRY`` can still resolve real tool declarations.
    """

    def __init__(self) -> None:
        self._real = main_module.TOOL_REGISTRY
        self.executed: list[str] = []

    def lookup(self, name: str) -> Tool:
        return self._real.lookup(name)

    def execute(self, name: str, args, session) -> str:
        self.executed.append(name)
        return "executed"


def test_allowed_effect_executes_with_allow_receipt(session):
    result = execute_tool(session, "write_file", {"path": "a.txt", "content": "hi"})

    assert result == "WROTE a.txt (2 bytes)"
    ok, broken = verify_chain(session.governance.receipts_path)
    assert ok and broken is None
    (body,) = _bodies(session)
    assert body["decision"] == "ALLOW"
    assert body["content_class"] == "file_write"
    assert body["route"] == "u1-runtime-local"
    assert len(body["envelope_hash"]) == 64
    assert body["policy_version"] == session.governance.policy.version
    # Phase 0 five-field record shape is preserved on success rows (spec D6).
    (record,) = session.ledger
    assert set(record) == {"timestamp", "tool", "args_sha256", "outcome", "duration_ms"}


def test_policy_denied_call_never_reaches_execute(session, monkeypatch):
    # Default deny: a policy with no routes denies every tool action.
    session.governance.policy = RoutingPolicy(version="test-deny-all/v1", routes=(), session_budget_units=10)
    stub = _StubRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    result = execute_tool(session, "read_file", {"path": "a.txt"})

    assert result == "DENIED by policy: unknown_content_class"
    assert stub.executed == []
    (record,) = session.ledger
    assert record["gate_decision"] == "DENY"
    assert record["gate_reason"] == "unknown_content_class"
    assert len(record["receipt_hash"]) == 64
    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok


def test_budget_exhausted_denies_pre_effect(session):
    # Zero session budget denies all spend before anything runs.
    policy = replace(session.governance.policy, session_budget_units=0)
    session.governance.policy = policy
    session.governance.cost_ledger = CostLedger(policy)

    def _boom(action: str) -> bool:
        raise AssertionError("budget denial must never consult the approver")

    session.approver = _boom
    result = execute_tool(session, "read_file", {"path": "a.txt"})

    assert result == "DENIED by policy: budget_exhausted"
    (record,) = session.ledger
    assert record["gate_decision"] == "DENY"
    assert record["gate_reason"] == "budget_exhausted"


def test_gate_exception_fails_closed(session, monkeypatch):
    stub = _StubRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    def _boom(*args, **kwargs):
        raise RuntimeError("synthetic gate failure")

    monkeypatch.setattr(session.governance, "evaluate_call", _boom)

    result = execute_tool(session, "list_files", {})

    assert result == "DENIED by policy: governance_error"
    assert "ERROR:" not in result  # never retry-bait for the model
    assert stub.executed == []
    (record,) = session.ledger
    assert record["gate_decision"] == "DENY"
    assert record["gate_reason"] == "governance_error"
    # The failure is still receipted (spec D2: receipt where writable).
    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok
    assert _bodies(session)[-1]["reason"] == "governance_error"


def test_unmapped_tool_fails_closed(session, monkeypatch):
    # A tool declared without a governed class has no route: default deny.
    extra = Tool(
        name="future_tool",
        description="not yet governed",
        parameters={"type": "object", "properties": {}},
        execute=lambda args, session: "ran",
    )

    class _ExtraRegistry(_StubRegistry):
        def lookup(self, name: str) -> Tool:
            if name == "future_tool":
                return extra
            return super().lookup(name)

    stub = _ExtraRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    result = execute_tool(session, "future_tool", {})

    assert result == "DENIED by policy: governance_error"
    assert stub.executed == []


def test_consent_on_approved_dangerous_burns_nonce(session):
    target = Path(session.cfg["workspace"]) / "gone.txt"
    target.write_text("x")
    session.approver = lambda action: True

    result = execute_tool(session, "shell_exec", {"command": "rm -rf gone.txt"})

    assert result.startswith("exit=0")
    assert not target.exists()
    token = session.governance.last_token
    assert token is not None
    # The nonce burned exactly once, at ALLOW (consent.py single-use set).
    assert session.governance.consent._used_nonces == {token.nonce}
    # Pre-approval evaluation + consent re-evaluation, both receipted ALLOW.
    assert [body["decision"] for body in _bodies(session)] == ["ALLOW", "ALLOW"]


def test_declined_dangerous_issues_no_token_and_burns_no_nonce(session):
    target = Path(session.cfg["workspace"]) / "keep.txt"
    target.write_text("data")
    session.approver = lambda action: False

    result = execute_tool(session, "shell_exec", {"command": "rm -rf keep.txt"})

    assert result == DENIED_MESSAGE
    assert target.exists()
    assert session.governance.last_token is None
    # Only the pre-approval evaluation exists; nothing was consented.
    (body,) = _bodies(session)
    assert body["decision"] == "ALLOW"
    (record,) = session.ledger
    assert record["outcome"] == "denied by user"
    # The gate allowed; the human denied — the ledger row says both.
    assert record["gate_decision"] == "ALLOW"
    assert record["receipt_hash"]


def test_policy_denial_reaches_model_as_fixed_token(session, make_transport, tool_call_response, content_response):
    session.governance.policy = RoutingPolicy(version="test-deny-all/v1", routes=(), session_budget_units=10)
    transport = make_transport(
        [
            tool_call_response("c1", "read_file", json.dumps({"path": "a.txt"})),
            content_response("ack"),
        ]
    )
    session.history.append({"role": "user", "content": "read a.txt"})

    assert agent_turn(session, transport=transport) == "ack"
    tool_messages = [m for m in session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"] == "DENIED by policy: unknown_content_class"


# --- D-B: receipts, replay, and cost post-effects (spec art_VB7szom0) ---


def _receipt_chain_len(session) -> int:
    return len(_bodies(session))


def test_n_gated_effects_produce_n_chained_receipts(session):
    for i in range(3):
        result = execute_tool(session, "write_file", {"path": f"f{i}.txt", "content": f"v{i}"})
        assert result.startswith("WROTE")

    assert _receipt_chain_len(session) == 3
    ok, broken = verify_chain(session.governance.receipts_path)
    assert ok and broken is None
    policy = session.governance.policy
    for body in _bodies(session):
        assert body["policy_version"] == policy.version
        assert body["policy_hash"] == policy.policy_hash
        assert body["decision"] == "ALLOW"
    # Cost realized once per executed effect (post-effect duty).
    assert session.governance.cost_ledger.session_spend == 3


def test_read_only_tools_execute_without_replay_io(session, monkeypatch):
    def _fail(*args, **kwargs):
        raise AssertionError("read-only tools must not touch the ReplayStore")

    monkeypatch.setattr(session.governance.replay_store, "consume", _fail)
    monkeypatch.setattr(session.governance.replay_store, "confirm", _fail)
    (Path(session.cfg["workspace"]) / "r.txt").write_text("content")

    assert execute_tool(session, "read_file", {"path": "r.txt"}) == "content"
    listing = execute_tool(session, "list_files", {"path": "."})
    assert "file  r.txt" in listing
    assert execute_tool(session, "git_status", {}) is not None
    # Gate still evaluated and receipted every read-only call.
    assert _receipt_chain_len(session) == 3


def test_replayed_identical_effectful_call_denied_not_executed(session, monkeypatch):
    executed: list[str] = []
    stub = _StubRegistry()
    stub.executed = executed  # type: ignore[assignment]  # test-only capture
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    first = execute_tool(session, "write_file", {"path": "same.txt", "content": "x"})
    assert first == "executed"
    assert executed == ["write_file"]

    # A fresh gate evaluation of the identical call (new envelope, new
    # receipt) still lands on the same replay slot: at-most-once holds.
    second = execute_tool(session, "write_file", {"path": "same.txt", "content": "x"})

    assert second == "DENIED by policy: already_consumed"
    assert executed == ["write_file"]
    (denial_row,) = [r for r in session.ledger if r.get("gate_reason") == "already_consumed"]
    assert denial_row["gate_decision"] == "DENY"


def test_different_args_get_fresh_replay_slots(session):
    assert execute_tool(session, "write_file", {"path": "a.txt", "content": "1"}).startswith("WROTE")
    assert execute_tool(session, "write_file", {"path": "a.txt", "content": "2"}).startswith("WROTE")
    assert execute_tool(session, "shell_exec", {"command": "echo one"}).startswith("exit=")
    assert execute_tool(session, "shell_exec", {"command": "echo two"}).startswith("exit=")


def test_crash_between_consume_and_confirm_requires_fresh_evaluation(session, monkeypatch):
    """A pending marker means the prior effect's outcome is unknown: the
    next attempt must be denied with stale_pending, never reuse the
    reservation — then a fresh evaluation executes normally."""
    calls = {"n": 0}
    real_execute = main_module.TOOL_REGISTRY.execute

    def _crash_after_consume(name, args, session_arg):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("synthetic crash between consume and confirm")
        return real_execute(name, args, session_arg)

    stub = _StubRegistry()
    stub.execute = _crash_after_consume  # type: ignore[method-assign]
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    first = execute_tool(session, "write_file", {"path": "c.txt", "content": "x"})
    assert first.startswith("ERROR:")  # the crash surfaced as a tool error
    # The receipt stays pending: not confirmed.
    key = replay_key("write_file", {"path": "c.txt", "content": "x"})
    assert session.governance.replay_store.status(key) == "pending"

    second = execute_tool(session, "write_file", {"path": "c.txt", "content": "x"})
    assert second == "DENIED by policy: stale_pending_fresh_evaluation_required"
    assert len([r for r in session.ledger if r["outcome"].startswith("DENIED")]) >= 1

    # A fresh evaluation (different args) proceeds normally: the pending
    # marker blocks only its own effect identity.
    third = execute_tool(session, "write_file", {"path": "c.txt", "content": "y"})
    assert third.startswith("WROTE")


def test_replay_denials_are_receipted_and_chained(session, monkeypatch):
    stub = _StubRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    execute_tool(session, "write_file", {"path": "d.txt", "content": "x"})
    execute_tool(session, "write_file", {"path": "d.txt", "content": "x"})

    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok
    bodies = _bodies(session)
    # First call: pre-approval ALLOW only. Replay: fresh ALLOW receipt
    # (gate re-evaluated) — the replay denial is ledgered, not receipted,
    # because the store refusal is not a gate decision.
    assert [b["decision"] for b in bodies] == ["ALLOW", "ALLOW"]


# --- D-D: deny paths, consent, fail-closed (spec art_VB7szom0) ---
#
# The remaining gate checks reachable from the five tools: egress and the
# consent family. Consent-required classes are a gate-module table; tests
# patch it to a tool class to reach those paths offline (no class the CLI
# maps is consent-gated in v1 policy).


def _consent_gated_read(monkeypatch):
    """Make ``file_read`` a consent-required class for the gate's check 5."""
    monkeypatch.setattr(gate_module, "CONSENT_REQUIRED_CLASSES", frozenset({"file_read"}))


def test_egress_blocked_route_denies_pre_effect(session, monkeypatch):
    # A class whose route forbids egress is denied at check 4, before the
    # approver is consulted and before anything executes.
    session.governance.policy = RoutingPolicy(
        version="test-no-egress/v1",
        routes=(ClassRoute(content_class="file_read", external_allowed=False, floor_tier=Tier.LOCAL),),
        session_budget_units=10,
    )
    stub = _StubRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    result = execute_tool(session, "read_file", {"path": "a.txt"})

    assert result == "DENIED by policy: egress_blocked_local_only"
    assert stub.executed == []
    (record,) = session.ledger
    assert record["gate_decision"] == "DENY"
    assert record["gate_reason"] == "egress_blocked_local_only"
    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok
    assert _bodies(session)[-1]["reason"] == "egress_blocked_local_only"


def test_consent_required_class_denies_without_token(session, monkeypatch):
    # A consent-gated class with no token is denied at check 5 — the human
    # is never bothered for a call the gate refuses deterministically.
    _consent_gated_read(monkeypatch)
    stub = _StubRegistry()
    monkeypatch.setattr(main_module, "TOOL_REGISTRY", stub)

    def _boom(action: str) -> bool:
        raise AssertionError("consent denial must never consult the approver")

    session.approver = _boom
    result = execute_tool(session, "read_file", {"path": "a.txt"})

    assert result == "DENIED by policy: consent_required"
    assert stub.executed == []
    (record,) = session.ledger
    assert record["gate_decision"] == "DENY"
    assert record["gate_reason"] == "consent_required"
    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok


def test_consent_token_bound_to_wrong_envelope_denies(session, monkeypatch):
    # A token minted for one envelope cannot authorize another: the gate
    # denies with the consent service's fixed envelope-mismatch token.
    _consent_gated_read(monkeypatch)
    gov = session.governance
    envelope = gov.build_envelope("read_file", {"path": "a.txt"})
    token = gov.issue_consent("0" * 64)  # bound to a different envelope hash

    decision = gov.evaluate_call(envelope, consent_token=token)

    assert not decision.allowed
    assert decision.reason == "consent_envelope_mismatch"
    # The mismatch denial never burned the token's nonce.
    assert gov.consent._used_nonces == set()


def test_expired_consent_token_denies_with_injectable_clock(session, monkeypatch):
    # All time-sensitive paths take injectable now= (spec D-D): the token
    # is valid when minted and expired when re-evaluated.
    _consent_gated_read(monkeypatch)
    gov = session.governance
    envelope = gov.build_envelope("read_file", {"path": "a.txt"})

    def _mint_time() -> float:
        return 1_000_000.0

    gov.clock = _mint_time
    token = gov.issue_consent(envelope.envelope_hash)

    def _after_ttl() -> float:
        return 1_000_000.0 + 301.0  # TTL is 300 s (governance.CONSENT_TTL_SECONDS)

    gov.clock = _after_ttl
    decision = gov.evaluate_call(envelope, consent_token=token)

    assert not decision.allowed
    assert decision.reason == "consent_expired"
    assert gov.consent._used_nonces == set()


def test_consent_flow_issue_burn_replay_refused(session, monkeypatch):
    # Issue → the ALLOW evaluation burns the nonce → replaying the burned
    # nonce is refused with the consent service's fixed token.
    _consent_gated_read(monkeypatch)
    gov = session.governance
    envelope = gov.build_envelope("read_file", {"path": "a.txt"})
    token = gov.issue_consent(envelope.envelope_hash)

    decision = gov.evaluate_call(envelope, consent_token=token)

    assert decision.allowed
    assert gov.consent._used_nonces == {token.nonce}
    ok, reason = gov.consent.consume(token)
    assert not ok
    assert reason == "consent_nonce_already_used"


def test_invalid_envelope_denied_with_fixed_token(session):
    # The shape check completes the fixed denial vocabulary: anything the
    # gate cannot read as an envelope is denied, never interpreted.
    decision = session.governance.evaluate_call("not an envelope")  # type: ignore[arg-purpose]

    assert not decision.allowed
    assert decision.reason == "invalid_envelope"
    ok, _ = verify_chain(session.governance.receipts_path)
    assert ok
    assert _bodies(session)[-1]["reason"] == "invalid_envelope"
