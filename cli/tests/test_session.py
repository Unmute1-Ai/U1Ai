"""Session state: history and ledger survive across turns; JSONL record shape."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime

from u1cli.main import agent_turn, execute_tool
from u1cli.session import hash_arguments


def test_history_and_ledger_persist_across_turns(session, make_transport, tool_call_response, content_response):
    received: list[dict] = []
    transport = make_transport(
        [tool_call_response("c1", "list_files", "{}"), content_response("done one"), content_response("done two")],
        received,
    )
    session.history.append({"role": "user", "content": "turn one"})

    assert agent_turn(session, transport=transport) == "done one"
    assert [m["role"] for m in session.history] == ["user", "assistant", "tool"]
    assert len(session.ledger) == 1
    assert session.ledger[0]["tool"] == "list_files"

    session.history.append({"role": "user", "content": "turn two"})
    assert agent_turn(session, transport=transport) == "done two"
    # The second request replayed turn one's messages, including the tool result.
    second_request_messages = received[2]["messages"]
    tool_messages = [m for m in second_request_messages if m.get("role") == "tool"]
    assert len(tool_messages) == 1
    assert tool_messages[0]["content"] == session.ledger[0]["outcome"]


def test_ledger_record_fields(session):
    result = execute_tool(session, "write_file", {"path": "a.txt", "content": "hi"})

    assert result == "WROTE a.txt (2 bytes)"
    (record,) = session.ledger
    assert set(record) == {"timestamp", "tool", "args_sha256", "outcome", "duration_ms"}
    assert record["tool"] == "write_file"
    assert record["outcome"] == result
    timestamp = datetime.fromisoformat(record["timestamp"])
    assert timestamp.tzinfo is not None
    assert record["args_sha256"] == hash_arguments({"path": "a.txt", "content": "hi"})
    assert record["duration_ms"] >= 0


def test_ledger_jsonl_is_one_record_per_line(session):
    execute_tool(session, "write_file", {"path": "a.txt", "content": "1"})
    execute_tool(session, "write_file", {"path": "b.txt", "content": "2"})

    lines = session.ledger_jsonl().splitlines()
    assert len(lines) == 2
    first = json.loads(lines[0])
    second = json.loads(lines[1])
    assert first["tool"] == "write_file"
    assert second["tool"] == "write_file"
    assert first["args_sha256"] != second["args_sha256"]


def test_hash_arguments_is_canonical_and_order_insensitive():
    assert hash_arguments({"b": 1, "a": 2}) == hash_arguments({"a": 2, "b": 1})
    expected = hashlib.sha256(json.dumps({"a": 2, "b": 1}, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert hash_arguments({"a": 2, "b": 1}) == expected


def test_hash_arguments_handles_raw_strings():
    assert len(hash_arguments("{not json")) == 64
