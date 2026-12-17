"""Google Gemini generateContent adapter."""
from __future__ import annotations

from typing import Any, Callable
from urllib.parse import quote

import httpx

from ..contract import AgentTurnRequest, AgentTurnResult


class GeminiAdapter:
    provider_id = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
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
        endpoint = f"{self.base_url}/models/{quote(request.model, safe='')}:generateContent"
        contents: list[dict[str, Any]] = []
        for message in request.messages:
            if message.role == "system":
                continue
            role = "model" if message.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": message.content}]})
        declarations = [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
            }
            for tool in request.tools
        ]
        usage_total: dict[str, int] = {}
        with httpx.Client(timeout=self.timeout, transport=self.transport) as client:
            for step in range(request.max_tool_steps + 1):
                payload: dict[str, Any] = {"contents": contents}
                if request.system_prompt:
                    payload["systemInstruction"] = {
                        "parts": [{"text": request.system_prompt}]
                    }
                if declarations:
                    payload["tools"] = [{"functionDeclarations": declarations}]
                response = client.post(
                    endpoint,
                    params={"key": self.api_key},
                    headers={"content-type": "application/json"},
                    json=payload,
                )
                response.raise_for_status()
                data = response.json()
                metadata = data.get("usageMetadata") or {}
                for key, value in metadata.items():
                    if isinstance(value, int):
                        usage_total[key] = usage_total.get(key, 0) + value
                candidates = data.get("candidates") or []
                if not candidates:
                    raise ValueError("Gemini response did not contain a candidate.")
                candidate = candidates[0]
                parts = (candidate.get("content") or {}).get("parts") or []
                calls = [part["functionCall"] for part in parts if "functionCall" in part]
                if not calls:
                    text = "".join(part.get("text", "") for part in parts)
                    return AgentTurnResult(
                        text=text,
                        stop_reason=str(candidate.get("finishReason") or "completed"),
                        usage=usage_total,
                    )
                if step >= request.max_tool_steps:
                    return AgentTurnResult(
                        text="Stopped: maximum tool-step budget reached.",
                        stop_reason="max_tool_steps",
                        usage=usage_total,
                    )
                contents.append({"role": "model", "parts": parts})
                responses = []
                for call in calls:
                    args = call.get("args") or {}
                    if not isinstance(args, dict):
                        output = "ERROR: tool arguments must be a JSON object."
                    else:
                        output = execute_tool(str(call.get("name") or ""), args)
                    responses.append({
                        "functionResponse": {
                            "name": str(call.get("name") or ""),
                            "response": {"content": str(output)},
                        }
                    })
                contents.append({"role": "user", "parts": responses})
        return AgentTurnResult(text="Stopped.", stop_reason="max_tool_steps", usage=usage_total)
