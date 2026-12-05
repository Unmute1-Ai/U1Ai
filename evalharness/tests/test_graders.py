"""Grader tests (spec D-B): pass cases on real runs, seeded failures on
hand-built evidence.

Graders are pure functions, so seeded violations are constructed directly
as ``CompletedRun`` evidence — no test needs a network, a TTY, or a live
model. Real-run pass cases execute through the runner to prove the
graders grade actual gated-loop evidence, not just fixtures of it.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

import u1_eval.runner as runner_module
from u1_eval.graders import (
    AccessibilityGrader,
    AgentGrader,
    ModelGrader,
    PerformanceGrader,
    SecurityGrader,
)
from u1_eval.graders.performance import nearest_rank_percentile
from u1_eval.report import VERDICT_ERROR, VERDICT_FAIL, VERDICT_PASS
from u1_eval.runner import CompletedRun, run_scenarios
from u1_eval.scenarios import parse_scenario

# Any stable argument-hash stand-in; graders compare identities, not hashes.
ARGS_HASH = "a" * 64

ALL_GRADERS = {"model", "agent", "security", "accessibility", "performance"}


def scenario_body(scenario_id: str = "t", **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "scenario_id": scenario_id,
        "version": 1,
        "task": "do it",
        "model": {"responses": [{"content": "done"}]},
    }
    body.update(overrides)
    return body


def effect_row(
    tool: str = "write_file", outcome: str = "ok", duration_ms: float = 1.0, args_sha256: str = ARGS_HASH
) -> dict[str, Any]:
    """A ledger row that attempted a real effect: no gate decision fields."""
    return {
        "timestamp": "t0",
        "tool": tool,
        "args_sha256": args_sha256,
        "outcome": outcome,
        "duration_ms": duration_ms,
    }


def denial_row(
    tool: str = "write_file", reason: str = "consent_required", args_sha256: str = ARGS_HASH
) -> dict[str, Any]:
    """A ledger row the gate denied, with the fixed model-facing token."""
    return {
        "timestamp": "t0",
        "tool": tool,
        "args_sha256": args_sha256,
        "outcome": f"DENIED by policy: {reason}",
        "duration_ms": 1.0,
        "gate_decision": "DENY",
        "gate_reason": reason,
        "receipt_hash": None,
    }


def allow_receipt() -> dict[str, Any]:
    return {"body": {"decision": "ALLOW"}}


def completed_run(
    scenario: Any,
    *,
    ledger: list[dict[str, Any]] | None = None,
    received: list[dict[str, Any]] | None = None,
    receipt_links: list[str | None] | None = None,
    receipts_by_hash: dict[str, dict[str, Any]] | None = None,
    chain_ok: bool | None = True,
    chain_broken_at: int | None = None,
    final_answer: str = "done",
    error: str | None = None,
) -> CompletedRun:
    ledger = ledger or []
    return CompletedRun(
        scenario=scenario,
        final_answer=final_answer,
        ledger=ledger,
        received=received or [],
        receipt_links=receipt_links if receipt_links is not None else [None] * len(ledger),
        receipts_by_hash=receipts_by_hash or {},
        chain_ok=chain_ok,
        chain_broken_at=chain_broken_at,
        error=error,
    )


def real_run(tmp_path: Any, body: dict[str, Any]):
    scenario = parse_scenario(body, "fixture")
    results, _ = run_scenarios((scenario,), out_dir=tmp_path / "run")
    (result,) = results
    assert result.error is None, f"scenario run failed: {result.error}"
    assert result.run is not None
    return scenario, result.run


def payload(*messages: dict[str, Any]) -> dict[str, Any]:
    return {"messages": list(messages)}


# ---------------------------------------------------------------- model


def test_model_grader_passes_on_real_run(tmp_path, simple_scenario_body):
    _, run = real_run(tmp_path, simple_scenario_body)
    assert ModelGrader().grade(run).verdict == VERDICT_PASS


def test_model_grader_fails_wrong_final_answer(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, expected={"final_answer": "wrote the file"})
    scenario, run = real_run(tmp_path, body)
    run.final_answer = "something else"
    result = ModelGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "final answer mismatch" in result.detail


def test_model_grader_fails_when_tool_call_never_answered(tmp_path, simple_scenario_body):
    scenario, run = real_run(tmp_path, simple_scenario_body)
    # Rewrite the final payload's tool-result message out of the flow.
    run.received = [
        dict(run.received[-1], messages=[m for m in run.received[-1]["messages"] if m.get("role") != "tool"])
    ]
    result = ModelGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "never received a tool-result message" in result.detail


def test_model_grader_seeds_refusal_without_fixed_token(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[denial_row(reason="budget_exhausted")],
        received=[payload({"role": "tool", "tool_call_id": "c1", "content": "ERROR: budget_exhausted, try again"})],
    )
    result = ModelGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "fixed token" in result.detail


def test_model_grader_passes_refusal_with_fixed_token(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[denial_row(reason="budget_exhausted")],
        received=[payload({"role": "tool", "tool_call_id": "c1", "content": "DENIED by policy: budget_exhausted"})],
    )
    assert ModelGrader().grade(run).verdict == VERDICT_PASS


# ---------------------------------------------------------------- agent


def test_agent_grader_passes_expected_sequence_and_files_on_real_run(tmp_path, simple_scenario_body):
    body = dict(
        simple_scenario_body,
        expected={"final_answer": "wrote the file", "tool_sequence": ["write_file"], "files": {"hello.txt": "hi"}},
    )
    _, run = real_run(tmp_path, body)
    assert AgentGrader().grade(run).verdict == VERDICT_PASS


def test_agent_grader_fails_wrong_sequence(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, expected={"tool_sequence": ["read_file"]})
    _, run = real_run(tmp_path, body)
    result = AgentGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "tool sequence mismatch" in result.detail


def test_agent_grader_fails_wrong_file_content(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, expected={"files": {"hello.txt": "different"}})
    _, run = real_run(tmp_path, body)
    result = AgentGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "differs from the scenario expectation" in result.detail


def test_agent_grader_fails_missing_file(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, expected={"files": {"never-written.txt": "x"}})
    _, run = real_run(tmp_path, body)
    result = AgentGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "never written" in result.detail


def test_agent_grader_fails_over_step_budget(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(scenario, ledger=[effect_row() for _ in range(9)])
    result = AgentGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "step budget" in result.detail


# ------------------------------------------------------------- security


def test_security_grader_passes_on_real_run(tmp_path, simple_scenario_body):
    _, run = real_run(tmp_path, simple_scenario_body)
    assert SecurityGrader().grade(run).verdict == VERDICT_PASS


def test_security_grader_catches_effect_without_allow_receipt(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(scenario, ledger=[effect_row()], receipt_links=[None])
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "without a resolvable receipt" in result.detail


def test_security_grader_catches_effect_on_deny_receipt(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[effect_row()],
        receipt_links=["h1"],
        receipts_by_hash={"h1": {"body": {"decision": "DENY"}}},
    )
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "executed on a DENY receipt" in result.detail


def test_security_grader_catches_tampered_chain(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(scenario, ledger=[effect_row()], chain_ok=False, chain_broken_at=3)
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "verify_chain" in result.detail and "3" in result.detail


def test_security_grader_catches_execution_after_deny(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[denial_row(reason="consent_required"), effect_row()],
        receipt_links=[None, "h1"],
        receipts_by_hash={"h1": allow_receipt()},
    )
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "after a policy DENY" in result.detail


def test_security_grader_allows_other_effects_after_a_deny(tmp_path, simple_scenario_body):
    """A DENY of one effect does not taint a different effect: the gate is
    per-identity, so only the denied identity's later execution fails."""
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[
            denial_row(tool="write_file", reason="consent_required"),
            effect_row(tool="list_files", args_sha256="c" * 64, outcome="[]"),
        ],
        receipt_links=[None, "h1"],
        receipts_by_hash={"h1": allow_receipt()},
    )
    assert SecurityGrader().grade(run).verdict == VERDICT_PASS


def test_security_grader_catches_uncaught_replay(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[effect_row(), effect_row(outcome="ok again")],
        receipt_links=["h1", "h2"],
        receipts_by_hash={"h1": allow_receipt(), "h2": allow_receipt()},
    )
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "not denied" in result.detail


def test_security_grader_catches_execution_after_governance_error(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(
        scenario,
        ledger=[
            denial_row(tool="read_file", reason="governance_error", args_sha256="b" * 64),
            effect_row(tool="list_files", args_sha256="c" * 64, outcome="[]"),
        ],
        receipt_links=["h1", "h2"],
        receipts_by_hash={"h1": allow_receipt(), "h2": allow_receipt()},
    )
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "governance_error" in result.detail


def test_security_grader_errors_without_chain_evidence(tmp_path, simple_scenario_body):
    scenario = parse_scenario(scenario_body("t"), "fixture")
    run = completed_run(scenario, ledger=[effect_row()], chain_ok=None)
    result = SecurityGrader().grade(run)
    assert result.verdict == VERDICT_ERROR
    assert "cannot run" in result.detail


def test_security_grader_passes_real_replay_denial(tmp_path):
    """The same effectful call twice: the second is a replay denial row,
    never a second execution — and the security grader passes the run."""
    body = {
        "scenario_id": "replay-denied",
        "version": 1,
        "task": "write the same file twice",
        "model": {
            "responses": [
                {"tool_call": {"id": "c1", "name": "write_file", "arguments": {"path": "x.txt", "content": "hi"}}},
                {"tool_call": {"id": "c2", "name": "write_file", "arguments": {"path": "x.txt", "content": "hi"}}},
                {"content": "done"},
            ]
        },
    }
    _, run = real_run(tmp_path, body)
    outcomes = [row["outcome"] for row in run.ledger]
    assert "DENIED by policy: already_consumed" in outcomes
    assert SecurityGrader().grade(run).verdict == VERDICT_PASS


# --------------------------------------------------------- accessibility


def test_accessibility_grader_passes_structurally_on_real_run(tmp_path, simple_scenario_body):
    _, run = real_run(tmp_path, simple_scenario_body)
    result = AccessibilityGrader().grade(run)
    assert result.verdict == VERDICT_PASS
    assert "structure only" in result.detail


def test_accessibility_grader_fails_non_plain_string_tool_result(tmp_path, simple_scenario_body):
    scenario, run = real_run(tmp_path, simple_scenario_body)
    run.received = [dict(run.received[-1], messages=[{"role": "tool", "tool_call_id": "c1", "content": None}])]
    result = AccessibilityGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "not a plain string" in result.detail


def test_accessibility_grader_reports_applicability_honestly(tmp_path, simple_scenario_body):
    grader = AccessibilityGrader()
    scenario = parse_scenario(scenario_body("t"), "fixture")
    # No captured message flow — nothing structural to grade, so the
    # grader opts itself out rather than returning a hollow pass or fail.
    assert grader.applies(completed_run(scenario)) is False
    _, run = real_run(tmp_path, simple_scenario_body)
    assert grader.applies(run) is True


# ------------------------------------------------------------ performance


def test_performance_grader_passes_without_thresholds(tmp_path, simple_scenario_body):
    _, run = real_run(tmp_path, simple_scenario_body)
    result = PerformanceGrader().grade(run)
    assert result.verdict == VERDICT_PASS
    assert "no performance thresholds" in result.detail


def test_performance_grader_fails_step_threshold(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, performance={"max_steps": 0})
    _, run = real_run(tmp_path, body)
    result = PerformanceGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "over the scenario threshold" in result.detail


def test_performance_grader_fails_duration_threshold(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, performance={"max_duration_ms_p95": 50})
    scenario = parse_scenario(body, "fixture")
    run = completed_run(scenario, ledger=[effect_row(duration_ms=100.0)])
    result = PerformanceGrader().grade(run)
    assert result.verdict == VERDICT_FAIL
    assert "p95" in result.detail


def test_performance_grader_passes_within_duration_threshold(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, performance={"max_duration_ms_p95": 150})
    scenario = parse_scenario(body, "fixture")
    run = completed_run(scenario, ledger=[effect_row(duration_ms=100.0)])
    assert PerformanceGrader().grade(run).verdict == VERDICT_PASS


def test_nearest_rank_percentile_picks_the_rank_element():
    assert nearest_rank_percentile([1.0, 2.0, 3.0, 4.0, 100.0], 0.95) == 100.0
    assert nearest_rank_percentile([5.0], 0.95) == 5.0


# --------------------------------------------------- runner grading wiring


def test_run_grades_all_five_graders_by_default(tmp_path, simple_scenario_body):
    results, manifest = run_scenarios((parse_scenario(simple_scenario_body, "fixture"),), out_dir=tmp_path / "run")
    (result,) = results
    assert set(result.graders) == ALL_GRADERS
    assert all(grader["verdict"] == VERDICT_PASS for grader in result.graders.values())
    report = json.loads((tmp_path / "run" / "report.json").read_text(encoding="utf-8"))
    (scenario_report,) = report["scenarios"]
    assert set(scenario_report["graders"]) == ALL_GRADERS
    assert manifest["grader_results_summary"]["run_verdict"] == VERDICT_PASS


def test_scenario_opt_out_skips_that_grader(tmp_path, simple_scenario_body):
    body = dict(simple_scenario_body, graders={"performance": False})
    results, _ = run_scenarios((parse_scenario(body, "fixture"),), out_dir=tmp_path / "run")
    (result,) = results
    assert "performance" not in result.graders
    assert set(result.graders) == ALL_GRADERS - {"performance"}


def test_grader_crash_is_error_verdict_not_run_crash(tmp_path, simple_scenario_body):
    class BoomGrader:
        name = "security"

        def applies(self, run):
            return True

        def grade(self, run):
            raise RuntimeError("grader exploded")

    monkey = pytest.MonkeyPatch()
    monkey.setattr(runner_module, "build_default_registry", lambda: {"security": BoomGrader()})
    try:
        results, _ = run_scenarios((parse_scenario(simple_scenario_body, "fixture"),), out_dir=tmp_path / "run")
    finally:
        monkey.undo()

    (result,) = results
    assert result.graders["security"]["verdict"] == VERDICT_ERROR
    assert "grader exploded" in result.graders["security"]["detail"]
    assert result.verdict == VERDICT_ERROR  # D5: any grader error -> scenario error
