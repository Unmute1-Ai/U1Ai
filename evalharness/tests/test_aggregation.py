"""Aggregation tests (spec D5): the full three-valued verdict table.

No vacuous green: any fail fails, any grader error errors, and zero
executed scenarios is an error, never a pass.
"""

from __future__ import annotations

import json

from u1_eval.report import (
    VERDICT_ERROR,
    VERDICT_FAIL,
    VERDICT_PASS,
    aggregate_run,
    aggregate_scenario,
    grader_results_summary,
)
from u1_eval.runner import run_scenarios
from u1_eval.scenarios import parse_scenario


def grader(verdict: str) -> dict[str, str]:
    return {"verdict": verdict, "detail": ""}


# ------------------------------------------------------- scenario verdict


def test_scenario_with_no_graders_passes():
    assert aggregate_scenario({}) == VERDICT_PASS


def test_scenario_all_graders_pass():
    assert aggregate_scenario({"model": grader(VERDICT_PASS), "security": grader(VERDICT_PASS)}) == VERDICT_PASS


def test_scenario_any_fail_is_fail():
    graders = {"model": grader(VERDICT_PASS), "agent": grader(VERDICT_FAIL), "security": grader(VERDICT_PASS)}
    assert aggregate_scenario(graders) == VERDICT_FAIL


def test_scenario_any_grader_error_is_error():
    graders = {"model": grader(VERDICT_PASS), "security": grader(VERDICT_ERROR)}
    assert aggregate_scenario(graders) == VERDICT_ERROR


def test_scenario_error_dominates_fail():
    graders = {"model": grader(VERDICT_FAIL), "security": grader(VERDICT_ERROR)}
    assert aggregate_scenario(graders) == VERDICT_ERROR


# ------------------------------------------------------------ run verdict


def test_run_zero_scenarios_is_error_never_pass():
    assert aggregate_run([]) == VERDICT_ERROR


def test_run_all_scenarios_pass():
    scenarios = [{"scenario_id": "a", "verdict": VERDICT_PASS, "graders": {}, "error": None}]
    assert aggregate_run(scenarios) == VERDICT_PASS


def test_run_any_scenario_fail_is_fail():
    scenarios = [
        {"scenario_id": "a", "verdict": VERDICT_PASS, "graders": {}, "error": None},
        {"scenario_id": "b", "verdict": VERDICT_FAIL, "graders": {}, "error": None},
    ]
    assert aggregate_run(scenarios) == VERDICT_FAIL


def test_run_any_scenario_error_is_error():
    scenarios = [
        {"scenario_id": "a", "verdict": VERDICT_PASS, "graders": {}, "error": None},
        {"scenario_id": "b", "verdict": VERDICT_ERROR, "graders": {}, "error": "boom"},
    ]
    assert aggregate_run(scenarios) == VERDICT_ERROR


def test_run_error_dominates_fail():
    scenarios = [
        {"scenario_id": "a", "verdict": VERDICT_FAIL, "graders": {}, "error": None},
        {"scenario_id": "b", "verdict": VERDICT_ERROR, "graders": {}, "error": "boom"},
    ]
    assert aggregate_run(scenarios) == VERDICT_ERROR


# --------------------------------------------------------- summary counts


def test_summary_counts_by_grader_and_run_verdict():
    scenarios = [
        {
            "scenario_id": "a",
            "verdict": VERDICT_PASS,
            "graders": {"model": grader(VERDICT_PASS), "security": grader(VERDICT_PASS)},
            "error": None,
        },
        {
            "scenario_id": "b",
            "verdict": VERDICT_FAIL,
            "graders": {"model": grader(VERDICT_FAIL), "security": grader(VERDICT_PASS)},
            "error": None,
        },
    ]
    summary = grader_results_summary(scenarios)
    assert summary["counts_by_grader"]["model"] == {VERDICT_PASS: 1, VERDICT_FAIL: 1, VERDICT_ERROR: 0}
    assert summary["counts_by_grader"]["security"] == {VERDICT_PASS: 2, VERDICT_FAIL: 0, VERDICT_ERROR: 0}
    assert summary["run_verdict"] == VERDICT_FAIL


# ------------------------------------------------- end-to-end through the runner


def test_run_verdict_fails_when_a_grader_fails(tmp_path, simple_scenario_body):
    """A seeded model-grader failure (wrong expected answer) surfaces as a
    fail scenario and a fail run in the manifest and report."""
    body = dict(simple_scenario_body, expected={"final_answer": "something the run did not say"})
    results, manifest = run_scenarios((parse_scenario(body, "fixture"),), out_dir=tmp_path / "run")

    (result,) = results
    assert result.verdict == VERDICT_FAIL
    report = json.loads((tmp_path / "run" / "report.json").read_text(encoding="utf-8"))
    assert report["run_verdict"] == VERDICT_FAIL
    assert manifest["grader_results_summary"]["run_verdict"] == VERDICT_FAIL
