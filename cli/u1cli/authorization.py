"""Fail-closed authorization contracts for provider-independent tool execution."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol


@dataclass(frozen=True)
class AuthorizationDecision:
    allowed: bool
    reason: str
    policy_id: str = "unspecified"
    evidence: Mapping[str, Any] = field(default_factory=dict)


class ToolAuthorizer(Protocol):
    """Host-owned policy decision point. Model output is never an authorization."""

    def authorize(
        self,
        *,
        principal_id: str,
        provider: str,
        model: str,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> AuthorizationDecision: ...


class DenyByDefaultAuthorizer:
    """Safe default for deployments that have not wired U1Si-Q/Sentinel."""

    def authorize(
        self,
        *,
        principal_id: str,
        provider: str,
        model: str,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> AuthorizationDecision:
        return AuthorizationDecision(
            allowed=False,
            reason="No host authorization policy is configured.",
            policy_id="deny-by-default",
        )
