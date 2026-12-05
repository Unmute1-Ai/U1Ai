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

from u1_companion.gate import CostLedger
from u1_companion.policy import RoutingPolicy
from u1_companion.receipts import verify_chain

import u1cli.main as main_module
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
