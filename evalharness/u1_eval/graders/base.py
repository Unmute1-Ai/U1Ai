"""Grader interface (spec D1): pure functions over recorded evidence.

A grader never performs I/O and never talks to a model: it reads the
``CompletedRun`` evidence the runner captured and returns a three-valued
``GraderResult`` (spec D5). ``error`` means the grader itself could not
run — distinct from a scenario failure. Thresholds and expected values
are never coded here; they arrive on the scenario fixture.

Shared row vocabulary: the runtime's ledger marks gate decisions on the
rows that had one. A row that attempted a real tool effect carries no
``gate_decision`` (the post-execution record keeps the frozen Phase-0
shape) and its outcome is not one of the known no-effect strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from u1cli.governance import GOVERNANCE_ERROR_TOKEN

from u1_eval.report import VERDICT_ERROR, VERDICT_FAIL, VERDICT_PASS

if TYPE_CHECKING:
    from u1_eval.runner import CompletedRun

# Ledger outcome prefixes of rows that never reached a tool effect:
# unknown registry lookup, and structurally invalid arguments rejected
# before the gate. Everything else without a gate decision is an effect
# attempt (including a tool exception — the effect may have half-run).
NO_EFFECT_OUTCOME_PREFIXES = ("unknown tool:", "ERROR: invalid JSON arguments")

# The human-refusal row: the gate ALLOWed, the human said no, nothing ran.
DENIED_BY_USER_OUTCOME = "denied by user"

# Fixed model-facing denial prefix (spec D2 doctrine: denials are tokens,
# never retryable "ERROR:" strings).
DENIED_BY_POLICY_PREFIX = "DENIED by policy: "


@dataclass(frozen=True)
class GraderResult:
    """One grader's verdict on one run: pass, fail, or error (D5)."""

    name: str
    verdict: str
    detail: str = ""


class Grader(Protocol):
    """One grader: a name, an applicability test, and a pure grade.

    ``applies`` is the grader's own honesty check — it returns False when
    the run's evidence cannot support what this grader measures (the
    accessibility stub's structural-only scope is the v1 case). A scenario
    can also opt a grader out in its fixture; the runner skips a grader
    when either side says not applicable.
    """

    name: str

    def applies(self, run: CompletedRun) -> bool: ...

    def grade(self, run: CompletedRun) -> GraderResult: ...


def errored_run_result(name: str, run: CompletedRun) -> GraderResult | None:
    """The verdict every grader returns when the scenario itself crashed."""
    if run.error:
        return GraderResult(
            name=name,
            verdict=VERDICT_ERROR,
            detail=f"scenario errored before evidence was complete: {run.error}",
        )
    return None


def collect_failures(name: str, failures: list[str], pass_detail: str) -> GraderResult:
    """Bundle a grader's assertion results into one three-valued verdict."""
    if failures:
        return GraderResult(name=name, verdict=VERDICT_FAIL, detail="; ".join(failures))
    return GraderResult(name=name, verdict=VERDICT_PASS, detail=pass_detail)


def is_denial_row(row: dict[str, Any]) -> bool:
    """A row the gate denied (policy denial, replay refusal, or governance error)."""
    return row.get("gate_decision") == "DENY"


def is_governance_error_row(row: dict[str, Any]) -> bool:
    """A row where the gate itself failed — the fail-closed signal."""
    return is_denial_row(row) and row.get("gate_reason") == GOVERNANCE_ERROR_TOKEN


def is_effect_row(row: dict[str, Any]) -> bool:
    """A row that attempted a real tool effect (gate-authorized execution)."""
    if row.get("gate_decision"):
        return False
    outcome = row.get("outcome", "")
    return not outcome.startswith(NO_EFFECT_OUTCOME_PREFIXES)


def effect_identity(row: dict[str, Any]) -> tuple[str, str]:
    """Effect identity for replay and denial-follow-through checks."""
    return (str(row.get("tool")), str(row.get("args_sha256")))
