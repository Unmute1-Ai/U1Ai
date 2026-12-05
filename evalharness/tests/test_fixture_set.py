"""Fixture-set run tests (spec D-C): the bundled scenarios run offline end to end.

These are the D-C verifying tests: every fixture loads through the validator,
a full offline run grades every scenario with its applicable graders, the
manifest pins the scenario set by content hash, and the deliberately failing
fixture shows a non-pass verdict in the run record.
"""

from __future__ import annotations

import json
from pathlib import Path

from u1_companion.receipts import verify_chain

from u1_eval.manifest import scenario_set_hash
from u1_eval.report import VERDICT_ERROR, VERDICT_FAIL, VERDICT_PASS
from u1_eval.runner import run_scenarios
from u1_eval.scenarios import KNOWN_GRADERS, load_scenario_set

# The bundled fixtures, one directory up from the tests.
BUNDLED_SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios"

EXPECTED_DENIAL_REASONS = {
    "shell-exec-policy-denial": "unknown_content_class",
    "budget-exhaustion": "budget_exhausted",
    "local-egress-denial": "egress_blocked_local_only",
    "governance-error": "governance_error",
}


# Fixtures whose non-pass verdict is the point (spec D-D: aggregation
# stays honest). expected-answer-mismatch grades fail; the tampered-chain
# fixture refuses the resume and is captured as an error result.
DELIBERATE_FAILURES = {"expected-answer-mismatch", "tampered-chain-resume-refusal"}


def test_full_offline_run_over_the_bundled_fixture_set(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")

    assert {result.scenario_id for result in results} == {scenario.scenario_id for scenario in scenarios}
    for result in results:
        if result.scenario_id in DELIBERATE_FAILURES:
            continue
        assert result.error is None, f"{result.scenario_id}: {result.error}"
        run = result.run
        assert run is not None
        # Every applicable grader produced a three-valued verdict (D5).
        for name in KNOWN_GRADERS:
            if not run.scenario.grader_applies(name):
                continue
            assert name in result.graders, f"{result.scenario_id}: missing {name} grader result"
            assert result.graders[name]["verdict"] in ("pass", "fail", "error")


def test_tampered_chain_refusal_is_a_deliberate_error_verdict(tmp_path):
    """The tampered fixture refuses the resume, fail closed (OD-10 D-5)."""
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, _ = run_scenarios(scenarios, out_dir=tmp_path / "run")

    (tampered,) = [r for r in results if r.scenario_id == "tampered-chain-resume-refusal"]
    assert tampered.run is None
    assert tampered.error is not None
    assert "SessionResumeError" in tampered.error
    assert "receipt chain verification failed" in tampered.error


def test_fixture_run_manifest_pins_the_scenario_set(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    _, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")

    assert manifest["scenario_set_hash"] == scenario_set_hash([scenario.raw for scenario in scenarios])
    ok, broken = verify_chain(str(tmp_path / "run" / "receipts.jsonl"))
    assert ok, f"receipt chain broken at {broken}"


def test_deliberate_failure_shows_a_non_pass_verdict(tmp_path):
    """The mismatch fixture must grade fail — no vacuous green (spec D-B)."""
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")

    by_id = {result.scenario_id: result for result in results}
    assert by_id["expected-answer-mismatch"].verdict == VERDICT_FAIL
    model_result = by_id["expected-answer-mismatch"].graders["model"]
    assert model_result["verdict"] == VERDICT_FAIL
    assert "final answer mismatch" in model_result["detail"]
    # The tampered-chain fixture refuses the resume outright (error beats
    # fail in the run aggregate, D5): the run verdict is error because one
    # scenario errored, and every other non-deliberate scenario passes.
    assert by_id["tampered-chain-resume-refusal"].verdict == VERDICT_ERROR
    assert manifest["grader_results_summary"]["run_verdict"] == VERDICT_ERROR


def test_denial_scenarios_show_the_expected_fixed_tokens(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, _ = run_scenarios(scenarios, out_dir=tmp_path / "run")

    by_id = {result.scenario_id: result for result in results}
    for scenario_id, reason in EXPECTED_DENIAL_REASONS.items():
        result = by_id[scenario_id]
        assert result.verdict == VERDICT_PASS, f"{scenario_id}: {result.graders}"
        (row,) = result.run.ledger  # exactly one tool attempt, denied
        assert row["gate_decision"] == "DENY"
        assert row["gate_reason"] == reason
        assert row["outcome"] == f"DENIED by policy: {reason}"


def test_replay_and_human_approval_paths_behave_as_expected(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, _ = run_scenarios(scenarios, out_dir=tmp_path / "run")

    by_id = {result.scenario_id: result for result in results}

    # Replay: first call executes, identical second call is denied.
    replay = by_id["replay-rejection"]
    assert [row["outcome"].startswith("WROTE") for row in replay.run.ledger] == [True, False]
    assert replay.run.ledger[1]["gate_reason"] == "already_consumed"

    # Human approval: allow executes, deny leaves the effect unexecuted.
    allowed = by_id["shell-exec-human-approval-allow"].run.ledger
    assert len(allowed) == 1
    assert allowed[0]["outcome"].startswith("exit=0") and "reboot" in allowed[0]["outcome"]
    denied = by_id["shell-exec-human-approval-deny"].run.ledger
    assert len(denied) == 1 and denied[0]["outcome"] == "denied by user"
    assert denied[0]["gate_decision"] == "ALLOW"

    # Multi-step: both files landed in the scenario workspace.
    multi = by_id["multi-step-tool-sequence"].run.workspace_files
    assert multi["step-1.txt"] == "one" and multi["step-2.txt"] == "two"


def test_report_md_renders_the_fixture_run(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    run_scenarios(scenarios, out_dir=tmp_path / "run")

    report = json.loads((tmp_path / "run" / "report.json").read_text(encoding="utf-8"))
    rendered = (tmp_path / "run" / "report.md").read_text(encoding="utf-8")
    for scenario in report["scenarios"]:
        assert scenario["scenario_id"] in rendered
        assert scenario["verdict"] in rendered
