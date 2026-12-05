"""End-to-end loop tests: a scripted fake model client drives the whole turn.

No network and no TTY — the model side is an httpx.MockTransport replaying
OpenAI-shaped chat responses, and the approval decision is injected. Each
test drives tool call -> execution -> result -> model response and asserts
the final output, the message flow, and the ledger.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from u1cli.main import DENIED_MESSAGE, MAX_TOOL_STEPS, SYSTEM_PROMPT, agent_turn


def test_full_loop_tool_call_executes_and_model_answers(session, make_transport, tool_call_response, content_response):
    received: list[dict] = []
    transport = make_transport(
        [
            tool_call_response("c1", "write_file", json.dumps({"path": "hello.txt", "content": "hi from u1"})),
            content_response("wrote the file"),
        ],
        received,
    )
    session.history.append({"role": "user", "content": "create hello.txt"})

    answer = agent_turn(session, transport=transport)

    assert answer == "wrote the file"
    # File actually written inside the workspace.
    assert (Path(session.cfg["workspace"]) / "hello.txt").read_text(encoding="utf-8") == "hi from u1"
    # Message flow: user -> assistant(tool_calls) -> tool. agent_turn returns
    # the final answer without appending it; callers (REPL, u1 run) append.
    assert [m["role"] for m in session.history] == ["user", "assistant", "tool"]
    assert session.history[1]["tool_calls"][0]["function"]["name"] == "write_file"
    assert session.history[2]["tool_call_id"] == "c1"
    assert session.history[2]["content"].startswith("WROTE hello.txt")
    # One ledger record with the execution outcome.
    (record,) = session.ledger
    assert record["tool"] == "write_file"
    assert record["outcome"] == session.history[2]["content"]
    assert record["duration_ms"] >= 0


def test_request_payloads_carry_system_prompt_tools_and_growing_history(
    session, make_transport, tool_call_response, content_response
):
    received: list[dict] = []
    transport = make_transport(
        [tool_call_response("c1", "list_files", "{}"), content_response("done")],
        received,
    )
    session.history.append({"role": "user", "content": "what is here?"})

    agent_turn(session, transport=transport)

    first, second = received
    assert first["model"] == "test-model"
    assert first["tool_choice"] == "auto"
    assert first["messages"][0]["role"] == "system"
    assert first["messages"][0]["content"] == SYSTEM_PROMPT
    assert first["messages"][1] == {"role": "user", "content": "what is here?"}
    schema_names = {entry["function"]["name"] for entry in first["tools"]}
    assert schema_names == {"shell_exec", "read_file", "write_file", "list_files", "git_status", "search_docs"}
    # The second request replays the assistant tool call and the tool result.
    assert second["messages"][2]["role"] == "assistant"
    assert second["messages"][2]["tool_calls"][0]["id"] == "c1"
    assert second["messages"][3]["role"] == "tool"
    assert second["messages"][3]["tool_call_id"] == "c1"


def _write_call(call_id: str, path: str, content: str) -> dict[str, str | dict[str, str]]:
    """One OpenAI-shaped write_file tool call."""
    args = json.dumps({"path": path, "content": content})
    return {"id": call_id, "type": "function", "function": {"name": "write_file", "arguments": args}}


def test_multiple_tool_calls_in_one_round_execute_in_order(session, make_transport, content_response):
    """Two calls in one assistant message: both run, results stay paired by id."""
    two_calls = {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [_write_call("c1", "a.txt", "A"), _write_call("c2", "b.txt", "B")],
                }
            }
        ]
    }
    transport = make_transport([two_calls, content_response("both written")])
    session.history.append({"role": "user", "content": "write both"})

    assert agent_turn(session, transport=transport) == "both written"
    tool_messages = [m for m in session.history if m["role"] == "tool"]
    assert [m["tool_call_id"] for m in tool_messages] == ["c1", "c2"]
    root = Path(session.cfg["workspace"])
    assert (root / "a.txt").read_text() == "A"
    assert (root / "b.txt").read_text() == "B"
    assert len(session.ledger) == 2


def test_sequential_rounds_feed_results_back_to_the_model(
    session, make_transport, tool_call_response, content_response
):
    transport = make_transport(
        [
            tool_call_response("c1", "write_file", json.dumps({"path": "log.txt", "content": "v1"})),
            tool_call_response("c2", "read_file", json.dumps({"path": "log.txt"})),
            content_response("log says v1"),
        ]
    )
    session.history.append({"role": "user", "content": "write then read"})

    answer = agent_turn(session, transport=transport)

    assert answer == "log says v1"
    # Two rounds of tool exchange; the final answer is returned, not appended.
    assert [m["role"] for m in session.history] == ["user", "assistant", "tool", "assistant", "tool"]
    # read_file must see the file the earlier round wrote.
    assert session.history[4]["content"] == "v1"
    assert [r["tool"] for r in session.ledger] == ["write_file", "read_file"]


def test_denied_destructive_command_end_to_end(session, make_transport, tool_call_response, content_response):
    """Denial through the full loop: no execution, model sees the denial, ledger records it."""
    received: list[dict] = []
    target = Path(session.cfg["workspace"]) / "keep.txt"
    target.write_text("precious")
    session.approver = lambda action: False
    transport = make_transport(
        [
            tool_call_response("c1", "shell_exec", json.dumps({"command": "rm -rf keep.txt"})),
            content_response("I will not delete it"),
        ],
        received,
    )
    session.history.append({"role": "user", "content": "delete keep.txt"})

    answer = agent_turn(session, transport=transport)

    assert answer == "I will not delete it"
    assert target.exists()  # the command never ran
    tool_messages = [m for m in session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"] == DENIED_MESSAGE
    # The next request carried the denial back to the model.
    second = received[1]
    assert second["messages"][3]["content"] == DENIED_MESSAGE
    (record,) = session.ledger
    assert record["outcome"] == "denied by user"


def test_approved_destructive_command_end_to_end(session, make_transport, tool_call_response, content_response):
    target = Path(session.cfg["workspace"]) / "gone.txt"
    target.write_text("x")
    session.approver = lambda action: action == "rm -rf gone.txt"
    transport = make_transport(
        [
            tool_call_response("c1", "shell_exec", json.dumps({"command": "rm -rf gone.txt"})),
            content_response("deleted"),
        ]
    )
    session.history.append({"role": "user", "content": "delete gone.txt"})

    assert agent_turn(session, transport=transport) == "deleted"
    assert not target.exists()
    (record,) = session.ledger
    assert record["outcome"].startswith("exit=0")


def test_tool_step_budget_exhaustion_returns_budget_message(session, make_transport, tool_call_response):
    transport = make_transport([tool_call_response(f"c{i}", "list_files", "{}") for i in range(MAX_TOOL_STEPS)])
    session.history.append({"role": "user", "content": "loop forever"})

    answer = agent_turn(session, transport=transport)

    assert answer.startswith("Stopped after the maximum tool-step budget")
    assert len(session.ledger) == MAX_TOOL_STEPS
    assert sum(1 for m in session.history if m["role"] == "tool") == MAX_TOOL_STEPS


def test_transport_failure_returns_error_answer_without_touching_history(session):
    def dead_endpoint(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    session.history.append({"role": "user", "content": "hello"})

    answer = agent_turn(session, transport=httpx.MockTransport(dead_endpoint))

    assert answer.startswith("Connection error:")
    assert "u1 doctor" in answer
    # Nothing was appended to history; the turn can be retried.
    assert [m["role"] for m in session.history] == ["user"]


def test_e2e_across_turns_keeps_history_and_ledger_in_one_session(
    session, make_transport, tool_call_response, content_response
):
    """The OD-7 criterion end to end: turn two's request replays turn one fully."""
    received: list[dict] = []
    transport = make_transport(
        [
            tool_call_response("c1", "write_file", json.dumps({"path": "notes.txt", "content": "n1"})),
            content_response("turn one done"),
            tool_call_response("c2", "read_file", json.dumps({"path": "notes.txt"})),
            content_response("turn two done"),
        ],
        received,
    )
    session.history.append({"role": "user", "content": "turn one"})

    assert agent_turn(session, transport=transport) == "turn one done"
    session.history.append({"role": "user", "content": "read it back"})
    assert agent_turn(session, transport=transport) == "turn two done"

    # Turn two's request contains turn one's full exchange plus turn two's own
    # tool exchange (read_file), whose result the model then answers from.
    fourth = received[3]
    roles = [m["role"] for m in fourth["messages"][1:]]  # after system
    assert roles == ["user", "assistant", "tool", "user", "assistant", "tool"]
    assert fourth["messages"][3]["tool_call_id"] == "c1"
    assert fourth["messages"][3]["content"].startswith("WROTE notes.txt")
    assert [r["tool"] for r in session.ledger] == ["write_file", "read_file"]
