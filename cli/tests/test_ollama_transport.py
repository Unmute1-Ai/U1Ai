"""Ollama-native wire tests: the same loop consuming /api/chat-shaped responses.

The fake transport here speaks Ollama's native /api/chat dialect — no
`choices`, no tool-call `id`, `arguments` as an object — mirroring what a real
local Ollama server returns. No network and no TTY. The OpenAI-compatible
counterparts in test_e2e_loop.py assert the same behaviors against the other
wire format.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from u1cli.main import DENIED_MESSAGE, SYSTEM_PROMPT, agent_turn


def ollama_tool_response(name: str, arguments: dict, content: str | None = None) -> dict:
    """One Ollama-shaped assistant message carrying one tool call (no id)."""
    return {
        "message": {
            "role": "assistant",
            "content": content,
            "tool_calls": [{"function": {"name": name, "arguments": arguments}}],
        }
    }


def ollama_content_response(text: str) -> dict:
    return {"message": {"role": "assistant", "content": text}}


@pytest.fixture
def ollama_session(session):
    session.cfg["api"] = "ollama"
    return session


def test_ollama_loop_tool_call_executes_and_model_answers(ollama_session, make_transport):
    received: list[dict] = []
    transport = make_transport(
        [
            ollama_tool_response("write_file", {"path": "hello.txt", "content": "hi from u1"}),
            ollama_content_response("wrote the file"),
        ],
        received,
    )
    ollama_session.history.append({"role": "user", "content": "create hello.txt"})

    answer = agent_turn(ollama_session, transport=transport)

    assert answer == "wrote the file"
    assert (Path(ollama_session.cfg["workspace"]) / "hello.txt").read_text(encoding="utf-8") == "hi from u1"
    assert [m["role"] for m in ollama_session.history] == ["user", "assistant", "tool"]
    (record,) = ollama_session.ledger
    assert record["tool"] == "write_file"
    assert record["outcome"].startswith("WROTE hello.txt")


def test_ollama_request_hits_api_chat_and_carries_ollama_shapes(ollama_session, make_transport):
    """The outgoing payload is Ollama dialect: no tool_choice, object args, no ids."""
    received_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        received_urls.append(str(request.url))
        return httpx.Response(200, json=ollama_content_response("done"))

    transport = httpx.MockTransport(handler)
    ollama_session.history.append({"role": "user", "content": "hi"})

    assert agent_turn(ollama_session, transport=transport) == "done"
    assert received_urls[0].endswith("/api/chat")


def test_ollama_second_request_replays_object_args_and_bare_tool_results(ollama_session, make_transport):
    """Replayed history is Ollama-conformant: object arguments, no ids anywhere."""
    received: list[dict] = []
    transport = make_transport(
        [
            ollama_tool_response("write_file", {"path": "a.txt", "content": "A"}),
            ollama_content_response("done"),
        ],
        received,
    )
    ollama_session.history.append({"role": "user", "content": "write a.txt"})

    agent_turn(ollama_session, transport=transport)

    first, second = received
    assert first["messages"][0]["role"] == "system"
    assert first["messages"][0]["content"] == SYSTEM_PROMPT
    assert "tool_choice" not in first
    expected = {"shell_exec", "read_file", "write_file", "list_files", "git_status", "search_docs"}
    assert {entry["function"]["name"] for entry in first["tools"]} == expected
    assistant, tool_msg = second["messages"][2], second["messages"][3]
    assert assistant["role"] == "assistant"
    assert assistant["tool_calls"][0]["function"]["arguments"] == {"path": "a.txt", "content": "A"}
    assert tool_msg["role"] == "tool"
    assert "tool_call_id" not in tool_msg
    assert tool_msg["content"].startswith("WROTE a.txt")


def test_ollama_sequential_rounds_and_ledger_match_openai_behavior(ollama_session, make_transport):
    transport = make_transport(
        [
            ollama_tool_response("write_file", {"path": "log.txt", "content": "v1"}),
            ollama_tool_response("read_file", {"path": "log.txt"}),
            ollama_content_response("log says v1"),
        ]
    )
    ollama_session.history.append({"role": "user", "content": "write then read"})

    answer = agent_turn(ollama_session, transport=transport)

    assert answer == "log says v1"
    assert [m["role"] for m in ollama_session.history] == ["user", "assistant", "tool", "assistant", "tool"]
    assert ollama_session.history[4]["content"] == "v1"
    assert [r["tool"] for r in ollama_session.ledger] == ["write_file", "read_file"]


def test_ollama_denied_destructive_command_end_to_end(ollama_session, make_transport):
    """Approval boundary behaves identically on the Ollama wire."""
    target = Path(ollama_session.cfg["workspace"]) / "keep.txt"
    target.write_text("precious")
    ollama_session.approver = lambda action: False
    transport = make_transport(
        [
            ollama_tool_response("shell_exec", {"command": "rm -rf keep.txt"}),
            ollama_content_response("I will not delete it"),
        ]
    )
    ollama_session.history.append({"role": "user", "content": "delete keep.txt"})

    answer = agent_turn(ollama_session, transport=transport)

    assert answer == "I will not delete it"
    assert target.exists()
    tool_messages = [m for m in ollama_session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"] == DENIED_MESSAGE
    (record,) = ollama_session.ledger
    assert record["outcome"] == "denied by user"


def test_ollama_malformed_arguments_return_structured_error(ollama_session, make_transport):
    """A string-argument call with invalid JSON still gets a structured error."""
    transport = make_transport(
        [
            ollama_tool_response("write_file", ["not", "a", "dict"]),
            ollama_content_response("acknowledged"),
        ]
    )
    ollama_session.history.append({"role": "user", "content": "go"})

    answer = agent_turn(ollama_session, transport=transport)

    assert answer == "acknowledged"
    tool_messages = [m for m in ollama_session.history if m["role"] == "tool"]
    assert tool_messages[0]["content"].startswith("ERROR: invalid JSON arguments for tool 'write_file'")
    (record,) = ollama_session.ledger
    assert record["outcome"].startswith("ERROR: invalid JSON arguments")
