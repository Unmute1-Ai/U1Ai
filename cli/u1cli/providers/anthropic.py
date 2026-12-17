"""Native Anthropic Messages API adapter."""
from __future__ import annotations

from typing import Any, Callable

import httpx

from ..contract import AgentTurnRequest, AgentTurnResult


class AnthropicMessagesAdapter:
    provider_id = "anthropic"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://api.anthropic.com/v1",
        timeout: float = 90.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.transport = transport

    def run_turn(
        self,
        request: AgentTurnRequest,
        execute_tool: Callable[[str, dict[str, Any]], str],
    ) -> AgentTurnResult:
        endpoint = self.base_url if self.base_url.endswith("/messages") else self.base_url + "/messages"
        messages: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                continue
            if message.role == "tool":
                messages.append({
                    "role": "user",
                    "content": [{
                        "type": "tool_result",
                        "tool_use_id": message.tool_call_id,
                        "content": message.content,
                    }],
                })
            else:
                messages.append({"role": message.role, "content": message.content})
        tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.parameters,
            }
            for tool in request.tools
        ]
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        usage_total = {"input_tokens": 0, "output_tokens": 0}
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            for step in range(request.max_tool_steps + 1):
                payload: dict[str, Any] = {
                    "model": request.model,
                    "max_tokens": 4096,
                    "system": request.system_prompt,
                    "messages": messages,
                }
                if tools:
                    payload["tools"] = tools
                response = client.post(endpoint, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()
                usage = data.get("usage") or {}
                for key in usage_total:
                    if isinstance(usage.get(key), int):
                        usage_total[key] += usage[key]
                blocks = data.get("content") or []
                text_parts = [
                    block.get("text", "") for block in blocks
                    if block.get("type") == "text"
                ]
                tool_calls = [block for block in blocks if block.get("type") == "tool_use"]
                if not tool_calls:
                    return AgentTurnResult(
                        text="".join(text_parts),
                        stop_reason=str(data.get("stop_reason") or "completed"),
                        usage=usage_total,
                    )
                if step >= request.max_tool_steps:
                    return AgentTurnResult(
                        text="Stopped: maximum tool-step budget reached.",
                        stop_reason="max_tool_steps",
                        usage=usage_total,
                    )
                messages.append({"role": "assistant", "content": blocks})
                results = []
                for call in tool_calls:
                    args = call.get("input") or {}
                    if not isinstance(args, dict):
                        output = "ERROR: tool input must be a JSON object."
                    else:
                        output = execute_tool(str(call.get("name") or ""), args)
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": call.get("id", ""),
                        "content": str(output),
                    })
                messages.append({"role": "user", "content": results})
        return AgentTurnResult(text="Stopped.", stop_reason="max_tool_steps", usage=usage_total)
