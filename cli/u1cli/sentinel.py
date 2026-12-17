"""Adapter from the U1 runtime to the existing U1Si-Q SentinelV3 authority API.

The Sentinel instance must be configured by the host: trusted issuers,
cryptographically admitted model manifests, admitted component manifests,
and principal/action policy. This adapter never invents those trust roots.
Every tool invocation is represented as a consequential, argument-bound
proposal and must consume Sentinel's exact single-use credential before the
host handler can execute.
"""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha3_256
import json
import hmac
from typing import Any, Mapping

from .authorization import AuthorizationDecision


def _canonical_digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha3_256(encoded.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SentinelProposal:
    """Shape-compatible proposal for u1_briefops.sentinel.SentinelV3."""

    principal: str
    action: str
    resource: str
    source_domain: str
    target_domain: str
    model_id: str
    model_digest: str
    component_id: str
    consequential: bool = True
    physical: bool = False
    simulated: bool = True
    official_alert: bool = False


class SentinelV37Authorizer:
    """Use the admitted SentinelV3 registry and policy as the runtime PDP.

    `sentinel` is an initialized instance of the existing
    `u1_briefops.sentinel.SentinelV3`. Model and component admission must
    happen before this adapter is constructed. The runtime remains fail
    closed if any registry entry, credential, or receipt field is missing.

    Tool argument values are bound into `resource` using SHA3-256, so a
    credential for one argument set cannot authorize a changed call.
    """

    def __init__(
        self,
        *,
        sentinel: Any,
        component_id: str,
        tool_domains: Mapping[str, tuple[str, str]] | None = None,
        require_signed_receipt: bool = True,
    ) -> None:
        if sentinel is None or not component_id.strip():
            raise ValueError("sentinel_instance_and_component_id_required")
        if not callable(getattr(sentinel, "authorize", None)):
            raise TypeError("sentinel_must_expose_authorize")
        if not callable(getattr(sentinel, "consume", None)):
            raise TypeError("sentinel_must_expose_consume")
        if not isinstance(getattr(sentinel, "models", None), dict):
            raise TypeError("sentinel_model_registry_required")
        if not isinstance(getattr(sentinel, "components", None), dict):
            raise TypeError("sentinel_component_registry_required")
        self.sentinel = sentinel
        self.component_id = component_id
        self.tool_domains = dict(tool_domains or {})
        self.require_signed_receipt = require_signed_receipt

    def authorize(
        self,
        *,
        principal_id: str,
        provider: str,
        model: str,
        tool_name: str,
        arguments: Mapping[str, Any],
    ) -> AuthorizationDecision:
        manifest = self.sentinel.models.get(model)
        if manifest is None or not getattr(manifest, "artifact_digest", None):
            return AuthorizationDecision(False, "sentinel_model_not_admitted", "u1si-q-sentinel-v3")
        if self.component_id not in self.sentinel.components:
            return AuthorizationDecision(False, "sentinel_component_not_admitted", "u1si-q-sentinel-v3")

        source_domain, target_domain = self.tool_domains.get(
            tool_name, ("agent", "workspace")
        )
        proposal = SentinelProposal(
            principal=principal_id,
            action=tool_name,
            resource=_canonical_digest({
                "tool": tool_name,
                "arguments": dict(arguments),
                "provider": provider,
                "model": model,
            }),
            source_domain=source_domain,
            target_domain=target_domain,
            model_id=model,
            model_digest=manifest.artifact_digest,
            component_id=self.component_id,
            consequential=True,
        )
        try:
            receipt = self.sentinel.authorize(proposal)
        except Exception:
            return AuthorizationDecision(False, "sentinel_authorization_error", "u1si-q-sentinel-v3")

        if not isinstance(receipt, dict) or receipt.get("decision") != "ALLOW":
            reason = receipt.get("reason", "sentinel_denied") if isinstance(receipt, dict) else "sentinel_invalid_receipt"
            return AuthorizationDecision(False, str(reason), "u1si-q-sentinel-v3")

        receipt_hash = receipt.get("receipt_hash")
        signature = receipt.get("signature_ed25519")
        receipt_key = getattr(self.sentinel, "receipt_key", None)
        if not isinstance(receipt_hash, str) or not isinstance(signature, str) or receipt_key is None:
            return AuthorizationDecision(False, "sentinel_signed_receipt_missing", "u1si-q-sentinel-v3")
        try:
            signed_body = {
                key: value for key, value in receipt.items()
                if key not in {"receipt_hash", "signature_ed25519", "credential"}
            }
            expected_hash = _canonical_digest(signed_body)
            if not hmac.compare_digest(expected_hash, receipt_hash):
                return AuthorizationDecision(False, "sentinel_receipt_hash_invalid", "u1si-q-sentinel-v3")
            receipt_key.public_key().verify(bytes.fromhex(signature), bytes.fromhex(receipt_hash))
        except Exception:
            return AuthorizationDecision(False, "sentinel_receipt_signature_invalid", "u1si-q-sentinel-v3")

        credential = receipt.get("credential")
        if not isinstance(credential, str) or not credential:
            return AuthorizationDecision(False, "sentinel_single_use_credential_missing", "u1si-q-sentinel-v3")

        # Consume before returning ALLOW. AgentRuntime invokes the host
        # handler only after this returns, preserving consume-before-effect.
        try:
            consumed = self.sentinel.consume(credential, proposal)
        except Exception:
            consumed = False
        if consumed is not True:
            return AuthorizationDecision(False, "sentinel_credential_rejected_or_replayed", "u1si-q-sentinel-v3")

        evidence = {
            key: receipt[key]
            for key in ("receipt_hash", "signature_ed25519", "decision", "reason", "prev")
            if key in receipt
        }
        if self.require_signed_receipt and not (
            isinstance(evidence.get("receipt_hash"), str)
            and isinstance(evidence.get("signature_ed25519"), str)
        ):
            return AuthorizationDecision(False, "sentinel_signed_receipt_missing", "u1si-q-sentinel-v3")

        return AuthorizationDecision(
            True,
            "sentinel_authorized_and_single_use_credential_consumed",
            "u1si-q-sentinel-v3",
            evidence=evidence,
        )
