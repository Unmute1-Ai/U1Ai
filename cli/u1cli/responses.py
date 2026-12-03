from __future__ import annotations

import json
from typing import Any, Callable

import httpx


class ResponsesAPIError(RuntimeError):
    """Raised when the OpenAI Responses API returns an unusable response."""


def _responses_tools(chat_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Translate the CLI's existing tool schema into Responses API format."""
    result = []
    for item in chat_tools:
        fn = item.get("function", {})
        if item.get("type") != "function" or not fn.get("name"):
            continue
        result.append({
            "type": "function",
            "name": fn["name"],
            "description": fn.get("description", ""),
            "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            "strict": False,
        })
    return result


def _response_text(response: dict[str, Any]) -> str:
    chunks: list[str] = []
    for item in response.get("output", []):
        if item.get("type") != "message":
            continue
        for part in item.get("content", []):
            if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                chunks.append(part["text"])
    return "\n".join(chunks).strip()


def run_responses_agent(
    *,
    base_url: str,
    api_key: str,
    model: str,
    instructions: str,
    task: str,
    chat_tools: list[dict[str, Any]],
    execute_tool: Callable[[str, dict[str, Any]], str],
    previous_response_id: str | None = None,
    max_tool_steps: int = 8,
    timeout: float = 120.0,
) -> tuple[str, str | None]:
    """
    Run one agent turn using OpenAI's native Responses API.

    Tool calls are executed locally by the caller. Tool output is returned to
    the model as function_call_output items. The response ID is returned so an
    interactive caller can continue the same conversation on the next turn.
    """
    if not model.strip():
        raise ValueError("An OpenAI model ID is required.")
    if not task.strip():
        return "", previous_response_id

    endpoint = base_url.rstrip("/")
    if not endpoint.endswith("/responses"):
        endpoint += "/responses"

    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    tools = _responses_tools(chat_tools)
    request_input: Any = task
    response_id = previous_response_id

    try:
        with httpx.Client(timeout=timeout) as client:
            for _ in range(max_tool_steps + 1):
                payload: dict[str, Any] = {
                    "model": model,
                    "instructions": instructions,
                    "input": request_input,
                    "tools": tools,
                    "tool_choice": "auto",
                    "store": False,
                }
                if response_id:
                    payload["previous_response_id"] = response_id

                result = client.post(endpoint, headers=headers, json=payload)
                result.raise_for_status()
                data = result.json()
                response_id = data.get("id", response_id)
                if data.get("status") == "failed":
                    error = data.get("error") or {}
                    raise ResponsesAPIError(error.get("message", "The model response failed."))

                calls = [item for item in data.get("output", []) if item.get("type") == "function_call"]
                if not calls:
                    answer = _response_text(data)
                    if not answer and data.get("status") == "incomplete":
                        details = data.get("incomplete_details") or {}
                        answer = f"Response incomplete: {details.get('reason', 'unknown reason')}."
                    return answer or "(no response text returned)", response_id

                outputs = []
                for call in calls:
                    name = call.get("name", "")
                    call_id = call.get("call_id")
                    if not name or not call_id:
                        raise ResponsesAPIError("The model returned a malformed function call.")
                    try:
                        arguments = json.loads(call.get("arguments") or "{}")
                        if not isinstance(arguments, dict):
                            raise ValueError("Tool arguments must be a JSON object.")
                    except (json.JSONDecodeError, ValueError) as exc:
                        tool_result = f"ERROR: invalid tool arguments: {exc}"
                    else:
                        tool_result = execute_tool(name, arguments)
                    outputs.append({
                        "type": "function_call_output",
                        "call_id": call_id,
                        "output": str(tool_result),
                    })

                request_input = outputs

        return "Stopped after the maximum tool-step budget. Review the workspace before continuing.", response_id
    except httpx.HTTPStatusError as exc:
        detail = exc.response.text[:4000]
        raise ResponsesAPIError(
            f"OpenAI API returned HTTP {exc.response.status_code}: {detail}"
        ) from exc
    except httpx.RequestError as exc:
        raise ResponsesAPIError(f"Could not reach the OpenAI API: {exc}") from exc
    except (KeyError, TypeError, ValueError) as exc:
        raise ResponsesAPIError(f"Invalid Responses API response: {exc}") from exc
