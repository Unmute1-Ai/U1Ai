"""Error paths: bad config exits clearly; malformed tool args surface to the model."""

from __future__ import annotations

import pytest

import u1cli.main
from u1cli.main import agent_turn, execute_tool


def test_malformed_config_exits_with_clear_error(tmp_path, monkeypatch, capsys):
    bad_config = tmp_path / "config.json"
    bad_config.write_text("{not valid json", encoding="utf-8")
    monkeypatch.setattr(u1cli.main, "CONFIG_FILE", bad_config)

    with pytest.raises(SystemExit) as excinfo:
        u1cli.main.load_config()

    assert excinfo.value.code == 1
    output = capsys.readouterr().out.lower()
    assert "config" in output
    assert str(bad_config) in output


def test_malformed_tool_args_return_structured_error_and_record(
    session, make_transport, tool_call_response, content_response
):
    transport = make_transport([tool_call_response("c1", "list_files", "{broken json"), content_response("handled")])

    assert agent_turn(session, transport=transport) == "handled"
    tool_messages = [m for m in session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"].startswith("ERROR: invalid JSON arguments for tool 'list_files'")
    (record,) = session.ledger
    assert record["tool"] == "list_files"
    assert record["outcome"] == tool_messages[0]["content"]
    assert len(record["args_sha256"]) == 64  # raw malformed args still hashed


def test_unknown_tool_is_reported_and_ledgered(session):
    result = execute_tool(session, "no_such_tool", {})

    assert result == "ERROR: unknown tool: no_such_tool"
    (record,) = session.ledger
    assert record["outcome"] == "unknown tool: no_such_tool"


def test_tool_failure_is_ledgered(session, tmp_path):
    result = execute_tool(session, "read_file", {"path": "missing.txt"})

    assert result == "ERROR: file not found: missing.txt"
    (record,) = session.ledger
    assert record["outcome"] == result
