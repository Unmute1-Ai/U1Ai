"""Shared fixtures: scripted offline transports and a TTY-free session.

No test here needs a network or a TTY — model responses are replayed from a
scripted list and the approval decision is injected per test.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from u1cli.session import Session


@pytest.fixture
def make_transport() -> Callable[..., httpx.MockTransport]:
    """Build an httpx.MockTransport replaying scripted chat responses in order.

    Pass a list as `received` to capture every request payload the loop sent.
    """

    def _make(
        responses: list[dict[str, Any]],
        received: list[dict[str, Any]] | None = None,
    ) -> httpx.MockTransport:
        iterator = iter(responses)

        def handler(request: httpx.Request) -> httpx.Response:
            if received is not None:
                received.append(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json=next(iterator))

        return httpx.MockTransport(handler)

    return _make


@pytest.fixture
def tool_call_response() -> Callable[..., dict[str, Any]]:
    """An assistant message carrying one OpenAI-shaped tool call."""

    def _make(call_id: str, name: str, arguments: str) -> dict[str, Any]:
        return {
            "choices": [
                {
                    "message": {
                        "content": None,
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": arguments},
                            }
                        ],
                    }
                }
            ]
        }

    return _make


@pytest.fixture
def content_response() -> Callable[..., dict[str, Any]]:
    """A plain assistant content message (ends the loop)."""

    def _make(text: str) -> dict[str, Any]:
        return {"choices": [{"message": {"content": text}}]}

    return _make


@pytest.fixture
def session(tmp_path) -> Session:
    """A Session confined to a temp workspace with approval enabled."""
    return Session(
        cfg={
            "workspace": str(tmp_path),
            "model": "test-model",
            "base_url": "http://test/v1",
            "api_key": "",
            "confirm_destructive": True,
        }
    )
