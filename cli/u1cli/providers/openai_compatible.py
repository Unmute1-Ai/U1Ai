"""OpenAI Chat Completions-compatible adapter (OpenAI-compatible APIs and Ollama)."""
from __future__ import annotations

import json
from typing import Any, Callable

import httpx

from ..contract import AgentMessage, AgentTurnRequest, AgentTurnResult


class OpenAICompatibleAdapter:
    def __init__(
        self,
        *,
        base_url: str,
        provider_id: str = "openai-compatible",
        api_key: str = "",
        timeout: float = 90.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not provider_id.strip():
            raise ValueError("provider_id is required.")
        self.provider_id = provider_id.strip().lower()
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self.transport = transport

    def run_turn(
        self,
        request: AgentTurnRequest,
        execute_tool: Callable[[str, dict[str, Any]], str],
    ) -> AgentTurnResult:
        if not request.messages:
            raise ValueError("At least one canonical message is required.")
        endpoint = self.base_url
        if not endpoint.endswith("/chat/completions"):
            endpoint += "/chat/completions"

        messages: list[dict[str, Any]] = []
        if request.system_prompt:
            messages.append({"role": "system", "content": request.system_prompt})
        for message in request.messages:
            item: dict[str, Any] = {"role": message.role, "content": message.content}
            if message.name:
                item["name"] = message.name
            if message.tool_call_id:
                item["tool_call_id"] = message.tool_call_id
            if message.tool_calls:
                item["tool_calls"] = [
                    {
                        "id": call.call_id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in message.tool_calls
                ]
            messages.append(item)

        tools = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters,
                },
            }
            for tool in request.tools
        ]
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        total_usage: dict[str, int] = {}
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            for step in range(request.max_tool_steps + 1):
                payload: dict[str, Any] = {
                    "model": request.model,
                    "messages": messages,
                    "tool_choice": "auto",
                }
                if tools:
                    payload["tools"] = tools
                response = client.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                usage = data.get("usage") or {}
                for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                    if isinstance(usage.get(key), int):
                        total_usage[key] = total_usage.get(key, 0) + usage[key]

                choices = data.get("choices") or []
                if not choices:
                    raise ValueError("Provider response did not contain a choice.")
                message = choices[0].get("message") or {}
                messages.append(message)
                calls = message.get("tool_calls") or []
                if not calls:
                    content = message.get("content") or ""
                    if isinstance(content, list):
                        content = "".join(
                            part.get("text", "") for part in content
                            if isinstance(part, dict) and part.get("type") == "text"
                        )
                    return AgentTurnResult(
                        text=str(content),
                        stop_reason=str(choices[0].get("finish_reason") or "completed"),
                        usage=total_usage,
                    )
                if step >= request.max_tool_steps:
                    return AgentTurnResult(
                        text="Stopped: maximum tool-step budget reached.",
                        stop_reason="max_tool_steps",
                        usage=total_usage,
                    )

                for call in calls:
                    fn = call.get("function") or {}
                    name = fn.get("name") or ""
                    call_id = call.get("id") or ""
                    try:
                        arguments = json.loads(fn.get("arguments") or "{}")
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                        output = execute_tool(name, arguments)
                    except (json.JSONDecodeError, ValueError) as exc:
                        output = f"ERROR: invalid tool arguments ({exc})."
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": str(output),
                    })

        return AgentTurnResult(text="Stopped.", stop_reason="max_tool_steps", usage=total_usage)
