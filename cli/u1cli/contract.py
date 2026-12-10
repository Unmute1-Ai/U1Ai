"""Provider-neutral U1 Agent Harness Contract (U1-AHC).

This module contains canonical types only. Provider-specific wire formats must
be translated at adapter boundaries and must never define identity, memory,
permissions, or authority.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence

U1_AHC_VERSION = "1.0"
CANONICAL_ROLES = frozenset({"system", "user", "assistant", "tool"})


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]

    def __post_init__(self) -> None:
        if not self.name or not self.name.replace("_", "").isalnum():
            raise ValueError("Tool names must be non-empty identifiers.")
        if not isinstance(self.parameters, dict):
            raise TypeError("Tool parameters must be a JSON-schema object.")


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]

    def __post_init__(self) -> None:
        if not self.call_id or not self.name:
            raise ValueError("Tool calls require an ID and a name.")
        if not isinstance(self.arguments, dict):
            raise TypeError("Tool arguments must be a JSON object.")


@dataclass(frozen=True)
class AgentMessage:
    role: str
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None

    def __post_init__(self) -> None:
        if self.role not in CANONICAL_ROLES:
            raise ValueError(f"Unsupported canonical role: {self.role}")
        if self.role == "tool" and not self.tool_call_id:
            raise ValueError("Tool result messages require tool_call_id.")
        if self.role != "assistant" and self.tool_calls:
            raise ValueError("Only assistant messages may contain tool calls.")


@dataclass(frozen=True)
class AgentTurnRequest:
    provider: str
    model: str
    system_prompt: str
    messages: Sequence[AgentMessage]
    tools: Sequence[ToolSpec] = field(default_factory=tuple)
    max_tool_steps: int = 8

    def __post_init__(self) -> None:
        if not self.provider.strip():
            raise ValueError("Provider identifier is required.")
        if not self.model.strip():
            raise ValueError("Model identifier is required.")
        if self.max_tool_steps < 0:
            raise ValueError("max_tool_steps cannot be negative.")


@dataclass(frozen=True)
class AgentTurnResult:
    text: str
    messages: tuple[AgentMessage, ...] = ()
    stop_reason: str = "completed"
    usage: dict[str, int] = field(default_factory=dict)


class ProviderAdapter(Protocol):
    """Provider adapters translate canonical turns to/from provider APIs."""

    provider_id: str

    def run_turn(
        self,
        request: AgentTurnRequest,
        execute_tool: Any,
    ) -> AgentTurnResult:
        """Execute a turn; authorization remains outside the provider adapter."""
        ...


class ProviderRegistry:
    """Explicit registry. Unknown providers fail closed rather than guessing."""

    def __init__(self) -> None:
        self._adapters: dict[str, ProviderAdapter] = {}

    def register(self, adapter: ProviderAdapter) -> None:
        key = adapter.provider_id.strip().lower()
        if not key:
            raise ValueError("Adapter provider_id is required.")
        if key in self._adapters:
            raise ValueError(f"Provider adapter already registered: {key}")
        self._adapters[key] = adapter

    def get(self, provider_id: str) -> ProviderAdapter:
        key = provider_id.strip().lower()
        try:
            return self._adapters[key]
        except KeyError as exc:
            raise LookupError(f"No provider adapter registered for: {key}") from exc

    def providers(self) -> tuple[str, ...]:
        return tuple(sorted(self._adapters))
