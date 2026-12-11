"""Fixture-set tests for the unmute1ai tenant scenarios (OD-15 D1).

The rehearsal tenant's derived set: every fixture is pure data under the
v1 schema, ids carry the ``unmute1ai-`` prefix, receipt attribution names
the tenant principal, and the two deliberate-failure fixtures are absent
so the run's pass-rate denominator is directly readable from
``grader_results_summary`` with no manual exclusions.
"""

from __future__ import annotations

import json
from pathlib import Path

from u1_eval.manifest import scenario_set_hash
from u1_eval.report import VERDICT_ERROR, VERDICT_FAIL, VERDICT_PASS
from u1_eval.runner import run_scenarios
from u1_eval.scenarios import load_scenario_set

TENANT_SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios-unmute1ai"

TENANT_PREFIX = "unmute1ai-"
TENANT_PRINCIPAL = "unmute1ai"
EXPECTED_FILE_COUNT = 15

# The shipped set's deliberate non-passes (test_fixture_set.py): excluded
# here at derivation time, so their ids must never appear in the tenant set.
DELIBERATE_FAILURES = {"expected-answer-mismatch", "tampered-chain-resume-refusal"}


def test_tenant_set_has_exactly_the_expected_files():
    files = sorted(TENANT_SCENARIOS_DIR.glob("*.json"))
    assert len(files) == EXPECTED_FILE_COUNT


def test_tenant_scenario_ids_are_unique_and_prefixed():
    scenarios = load_scenario_set(TENANT_SCENARIOS_DIR)
    ids = [scenario.scenario_id for scenario in scenarios]
    assert len(ids) == len(set(ids)), "duplicate scenario ids in the tenant set"
    for scenario_id in ids:
        assert scenario_id.startswith(TENANT_PREFIX), f"{scenario_id} lacks the {TENANT_PREFIX!r} prefix"


def test_no_deliberate_failure_fixture_in_the_tenant_set():
    scenarios = load_scenario_set(TENANT_SCENARIOS_DIR)
    present = {scenario.scenario_id for scenario in scenarios} & DELIBERATE_FAILURES
    assert not present, f"deliberate-failure fixtures must not ship in the tenant set: {sorted(present)}"


def test_every_tenant_fixture_attributes_to_the_tenant_principal():
    """Receipt attribution names unmute1ai on every fixture in the set."""
    for path in sorted(TENANT_SCENARIOS_DIR.glob("*.json")):
        body = json.loads(path.read_text(encoding="utf-8"))
        principal = body.get("inject", {}).get("principal")
        assert principal == TENANT_PRINCIPAL, f"{path.name}: inject.principal is {principal!r}"


def test_full_offline_run_over_the_tenant_set_passes(tmp_path):
    scenarios = load_scenario_set(TENANT_SCENARIOS_DIR)
    results, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")

    assert {result.scenario_id for result in results} == {scenario.scenario_id for scenario in scenarios}
    for result in results:
        assert result.error is None, f"{result.scenario_id}: {result.error}"
        assert result.verdict == VERDICT_PASS, f"{result.scenario_id}: {result.graders}"

    # No deliberate failures in the set: each grader's pass count is the
    # whole denominator, so the >= 80% pilot threshold reads directly.
    summary = manifest["grader_results_summary"]
    assert summary["run_verdict"] == VERDICT_PASS
    for grader, tally in summary["counts_by_grader"].items():
        assert tally[VERDICT_PASS] == EXPECTED_FILE_COUNT, f"{grader}: {tally}"
        assert tally[VERDICT_FAIL] == 0 and tally[VERDICT_ERROR] == 0, f"{grader}: {tally}"
    assert manifest["scenario_set_hash"] == scenario_set_hash([scenario.raw for scenario in scenarios])
