"""Approval boundary: deny blocks execution and is ledgered; approve executes."""

from __future__ import annotations

import json
from pathlib import Path

from u1cli.main import DENIED_MESSAGE, agent_turn, execute_tool
from u1cli.session import Session


def _workspace_file(session: Session, name: str = "keep.txt") -> Path:
    return Path(session.cfg["workspace"]) / name


def test_denied_destructive_command_does_not_execute(session):
    target = _workspace_file(session)
    target.write_text("data")
    session.approver = lambda action: False

    result = execute_tool(session, "shell_exec", {"command": "rm -rf keep.txt"})

    assert result == DENIED_MESSAGE
    assert target.exists()  # nothing executed
    (record,) = session.ledger
    assert record["tool"] == "shell_exec"
    assert record["outcome"] == "denied by user"
    assert len(record["args_sha256"]) == 64


def test_approved_destructive_command_executes_and_records(session):
    target = _workspace_file(session, "gone.txt")
    target.write_text("x")
    session.approver = lambda action: action == "rm -rf gone.txt"

    result = execute_tool(session, "shell_exec", {"command": "rm -rf gone.txt"})

    assert result.startswith("exit=0")
    assert not target.exists()
    (record,) = session.ledger
    assert record["outcome"] == result


def test_safe_command_never_consults_the_approver(session):
    def _boom(action: str) -> bool:
        raise AssertionError("approver must not be consulted for safe commands")

    session.approver = _boom
    assert execute_tool(session, "shell_exec", {"command": "echo hi"}).startswith("exit=0")
    assert len(session.ledger) == 1


def test_confirm_destructive_false_bypasses_the_approver(session):
    def _boom(action: str) -> bool:
        raise AssertionError("approver must not be consulted when confirmation is off")

    session.cfg["confirm_destructive"] = False
    session.approver = _boom
    # Pre-existing behavior: with confirmation off, a dangerous command runs.
    assert execute_tool(session, "shell_exec", {"command": "rm -rf nothere.txt"}).startswith("exit=")


def test_denial_string_reaches_the_model(session, make_transport, tool_call_response, content_response):
    target = _workspace_file(session)
    target.write_text("data")
    session.approver = lambda action: False
    transport = make_transport(
        [
            tool_call_response("c1", "shell_exec", json.dumps({"command": "rm -rf keep.txt"})),
            content_response("understood"),
        ]
    )

    assert agent_turn(session, transport=transport) == "understood"
    tool_messages = [m for m in session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"] == DENIED_MESSAGE
    assert target.exists()
    assert session.ledger[0]["outcome"] == "denied by user"
