"""U1Si-Q gate wiring: the pre-effect authority layer for tool execution.

Principle: models interpret; U1Si-Q governs; humans retain authority.
Every tool effect is evaluated by the u1-companion pre-effect gate before
the human is consulted and before anything executes. A deterministic
denial cannot be lifted by any model output; human approval enters only
through the consent service, as a token bound to the exact envelope hash
and burned at ALLOW (single use).

Governance state is per-session: a fresh hash-chained receipt JSONL (the
ReceiptWriter starts at genesis by design — cross-process chain
resumption is deferred, spec D3), a consent service whose signing key
never leaves the process, and a cost ledger checked pre-effect and
recorded post-effect. Sessions live under the workspace's ``.u1/``
directory so the receipts sit alongside the artifacts they govern.
"""

from __future__ import annotations

import secrets
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from u1_companion.consent import ConsentService, ConsentToken
from u1_companion.envelope import ContentClass, RouteEnvelope, Tier
from u1_companion.gate import (
    DECISION_DENY,
    CostLedger,
    GateDecision,
    evaluate,
)
from u1_companion.policy import ClassRoute, RoutingPolicy
from u1_companion.receipts import ReceiptBody, ReceiptWriter

from u1cli.workspace import workspace_root

# Every tool effect routes here: the runtime itself, a local executor.
# No external provider executes a tool effect in v1 (spec D1), and the
# route named on every receipt is auditable evidence of that.
GOVERNANCE_PROVIDER = "u1-runtime-local"

# The tool-effect policy table is code, versioned by string (spec D1;
# repo precedent: config YAML documents invariants, code embeds them).
TOOL_POLICY_VERSION = "u1-runtime-tool-policy/v1"

# The registered human approver behind the CLI's Approver seam. Their
# grants can never exceed the external tier; the requester never chooses
# their own grant tier (consent.py discipline).
APPROVER_ID = "cli-human"
CONSENT_TTL_SECONDS = 300  # spec D4: TTL bounds exposure; max 1 h allowed

# Abstract cost units per tool effect; the budget itself lives in the
# policy table and is checked by the gate's cost step.
SESSION_TOOL_BUDGET_UNITS = 10_000
COST_UNITS_PER_EFFECT = 1

# Tool name -> governance content class (spec D1 vocabulary). A tool
# absent from this map has no governed class and fails closed.
TOOL_CONTENT_CLASSES: dict[str, ContentClass] = {
    "shell_exec": ContentClass.SHELL_EXEC,
    "read_file": ContentClass.FILE_READ,
    "write_file": ContentClass.FILE_WRITE,
    "list_files": ContentClass.LIST_FILES,
    "git_status": ContentClass.GIT_STATUS,
}

# Fixed denial token for any gate-side failure (spec D2). Never an
# "ERROR:" string: retryable-looking text is a fail-open hole.
GOVERNANCE_ERROR_TOKEN = "governance_error"  # noqa: S105 — denial token, not a credential


def build_tool_policy() -> RoutingPolicy:
    """The code-embedded tool-effect policy — default deny (spec D1).

    Only the five tool-action classes have routes; everything else
    (including the companion-domain classes) is unknown to this table and
    denied by construction. On the executable-route flag: RoutingPolicy
    has a single permission bit, ``external_allowed`` — a route absent or
    egress-blocked can never reach ALLOW, and D-A requires tools to be
    executable, so the tool classes carry ``external_allowed=True`` with
    the floor the policy validator mandates (an executable route cannot
    sit below the EXTERNAL tier). The egress invariant D1 actually binds —
    no tool effect routes external in v1 — is held by the route, not the
    flag: the only route a tool effect can ever be allowed onto is the
    local runtime, and every receipt names it.
    """
    routes = tuple(
        ClassRoute(
            content_class=content_class.value,
            external_allowed=True,
            floor_tier=Tier.EXTERNAL,
        )
        for content_class in TOOL_CONTENT_CLASSES.values()
    )
    return RoutingPolicy(
        version=TOOL_POLICY_VERSION,
        routes=routes,
        session_budget_units=SESSION_TOOL_BUDGET_UNITS,
    )


class Governance:
    """Per-session gate collaborators: policy, consent, cost, receipts."""

    def __init__(
        self,
        cfg: dict[str, Any],
        *,
        principal: str,
        policy: RoutingPolicy | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.principal = principal
        self.clock = clock
        self.policy = policy or build_tool_policy()
        self.session_dir = Path(workspace_root(cfg)) / ".u1" / f"session-{uuid.uuid4().hex}"
        self.session_dir.mkdir(parents=True, exist_ok=True)
        self.receipt_writer = ReceiptWriter(self.receipts_path)
        self.consent = ConsentService(secrets.token_bytes(32))
        self.consent.register_approver(APPROVER_ID, Tier.EXTERNAL)
        self.cost_ledger = CostLedger(self.policy)
        # The token minted for the most recent approved dangerous effect —
        # evidence of what the human approved, inspectable after the fact.
        self.last_token: ConsentToken | None = None

    @property
    def receipts_path(self) -> str:
        return str(self.session_dir / "receipts.jsonl")

    @property
    def last_receipt_hash(self) -> str:
        """Hash of the most recent receipt in this session's chain."""
        return self.receipt_writer.head_hash

    def build_envelope(self, name: str, args: dict[str, Any]) -> RouteEnvelope:
        """Bind the exact executed bytes: the parsed args are the payload.

        ``describe_action`` is human display only and never feeds the
        hash; the tool name rides in ``params``. An unmapped tool raises
        KeyError — fail closed at the envelope boundary (spec D2).
        """
        return RouteEnvelope(
            request_id=uuid.uuid4().hex,
            principal=self.principal,
            content_class=TOOL_CONTENT_CLASSES[name],
            declared_tier=Tier.LOCAL,
            payload=dict(args),
            params={"tool": name},
        )

    def evaluate_call(self, envelope: RouteEnvelope, *, consent_token: ConsentToken | None = None) -> GateDecision:
        """One pre-effect gate evaluation, receipted into the session chain.

        The consent service is passed only alongside a token, so the
        nonce burns exclusively on an ALLOW that carried human consent.
        """
        return evaluate(
            envelope,
            self.policy,
            consent_service=self.consent if consent_token is not None else None,
            consent_token=consent_token,
            cost_ledger=self.cost_ledger,
            provider=GOVERNANCE_PROVIDER,
            now=self.clock(),
            receipt_writer=self.receipt_writer,
        )

    def issue_consent(self, envelope_hash: str) -> ConsentToken:
        """The human said yes: mint a token bound to this exact envelope."""
        token = self.consent.issue(
            envelope_hash,
            APPROVER_ID,
            ttl_seconds=CONSENT_TTL_SECONDS,
            now=self.clock(),
        )
        self.last_token = token
        return token

    def record_effect(self) -> None:
        """Realized cost of one executed effect — the post-effect duty."""
        self.cost_ledger.record(GOVERNANCE_PROVIDER, COST_UNITS_PER_EFFECT)

    def write_governance_error_receipt(self) -> str:
        """Receipt a gate-side failure (spec D2: receipt where writable).

        No envelope hash is claimed — the failure may be the envelope
        itself — but the denial is still chained evidence.
        """
        receipt = self.receipt_writer.append(
            ReceiptBody(
                sequence=0,  # overwritten by the writer's chain ordering
                envelope_hash="",
                content_class="unknown",
                policy_version=self.policy.version,
                policy_hash=self.policy.policy_hash,
                decision=DECISION_DENY,
                reason=GOVERNANCE_ERROR_TOKEN,
                route=None,
                cost_units=0,
                unauthorized_effect=False,
            )
        )
        return receipt.receipt_hash
