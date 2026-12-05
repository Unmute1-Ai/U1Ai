"""Wire-format adapters: one agent loop, two chat backends.

The loop's canonical message shape is OpenAI chat-completions. Each wire
format knows how to (a) build the outgoing request payload and (b) parse a
response into that canonical shape, so `agent_turn` never sees a backend
difference. The OpenAI path is byte-for-byte the pre-abstraction behavior.
"""

from __future__ import annotations

import json
from typing import Any

from u1cli.persistence import retained_history
from u1cli.tools import TOOL_REGISTRY


def wire_for(cfg: dict[str, Any]) -> str:
    """Select the wire format from config; 'openai' stays the default."""
    return "ollama" if cfg.get("api") == "ollama" else "openai"


def build_payload(
    cfg: dict[str, Any],
    history: list[dict[str, Any]],
    wire: str,
    system_prompt: str,
    *,
    keep_turns: int | None = None,
) -> dict[str, Any]:
    """Assemble the chat request body for the selected wire format.

    ``keep_turns`` (OD-10 D-B retention) bounds the wire payload to the
    last N user turns plus the system prompt; the stored history is never
    truncated by a send. Default keeps everything — unchanged behavior.
    """
    sent = retained_history(history, keep_turns) if keep_turns is not None else history
    messages = [{"role": "system", "content": system_prompt}] + outgoing_messages(sent, wire)
    if wire == "ollama":
        return {
            "model": cfg["model"],
            "messages": messages,
            "tools": TOOL_REGISTRY.schemas(),
            "stream": False,
            "options": {"temperature": 0.2},
        }
    return {
        "model": cfg["model"],
        "messages": messages,
        "tools": TOOL_REGISTRY.schemas(),
        "tool_choice": "auto",
        "temperature": 0.2,
    }


def parse_response(data: dict[str, Any], wire: str) -> tuple[str | None, list[dict[str, Any]]]:
    """Return (content, tool_calls) in the canonical OpenAI tool-call shape.

    Ollama omits tool-call ids and sends `arguments` as an object; both are
    normalized here (synthetic ids, JSON-string arguments) so the loop and
    the history stay wire-agnostic.
    """
    if wire == "ollama":
        msg = data["message"]
        calls = []
        for i, call in enumerate(msg.get("tool_calls") or []):
            fn = call.get("function", {})
            raw = fn.get("arguments", {})
            args = raw if isinstance(raw, str) else json.dumps(raw or {})
            calls.append(
                {
                    "id": call.get("id") or f"call_{i}",
                    "type": "function",
                    "function": {"name": fn.get("name", ""), "arguments": args},
                }
            )
        return msg.get("content"), calls
    msg = data["choices"][0]["message"]
    return msg.get("content"), msg.get("tool_calls") or []


def outgoing_messages(history: list[dict[str, Any]], wire: str) -> list[dict[str, Any]]:
    """Convert canonical history into the backend's expected message shape.

    OpenAI-compatible backends receive the history unchanged. Ollama expects
    `arguments` as an object and does not use tool-call ids, so those are
    stripped/converted on the way out.
    """
    if wire != "ollama":
        return list(history)
    out: list[dict[str, Any]] = []
    for msg in history:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            calls = [
                {
                    "function": {
                        "name": call.get("function", {}).get("name", ""),
                        "arguments": _args_as_object(call.get("function", {}).get("arguments", "{}")),
                    }
                }
                for call in msg["tool_calls"]
            ]
            out.append({"role": "assistant", "content": msg.get("content"), "tool_calls": calls})
        elif msg.get("role") == "tool":
            out.append({"role": "tool", "content": msg.get("content")})
        else:
            out.append(msg)
    return out


def tool_result_message(call_id: str, content: str, wire: str) -> dict[str, Any]:
    if wire == "ollama":
        return {"role": "tool", "content": content}
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _args_as_object(raw: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {"raw": raw}
    return parsed if isinstance(parsed, dict) else {"raw": parsed}
