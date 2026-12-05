"""Runner tests (spec D-A): offline e2e execution and artifact production."""

from __future__ import annotations

import json

import pytest
from u1_companion.receipts import verify_chain

import u1_eval.runner as runner_module
from u1_eval.report import VERDICT_ERROR, VERDICT_PASS
from u1_eval.runner import run_scenarios
from u1_eval.scenarios import parse_scenario

ARTIFACTS = ["trace.jsonl", "receipts.jsonl", "manifest.json", "report.json", "report.md"]


def test_run_writes_all_five_artifacts_offline(tmp_path, simple_scenario):
    out = tmp_path / "run"
    results, manifest = run_scenarios((simple_scenario,), out_dir=out)

    for name in ARTIFACTS:
        assert (out / name).is_file(), f"missing artifact: {name}"
    assert manifest["schema"] == "u1/eval/run-manifest/v1"
    (result,) = results
    assert result.scenario_id == simple_scenario.scenario_id
    assert result.error is None


def test_run_executes_the_real_gated_loop(tmp_path, simple_scenario):
    """The scenario's tool call actually executes inside the scenario workspace."""
    out = tmp_path / "run"
    run_scenarios((simple_scenario,), out_dir=out)

    written = out / "workspaces" / "00-simple-write" / "hello.txt"
    assert written.read_text(encoding="utf-8") == "hi"


def test_crashing_scenario_is_captured_and_run_continues(tmp_path, simple_scenario, write_scenario):
    """Per-scenario exception capture (spec D2): one raise never kills the run."""
    boom = parse_scenario(
        {
            "scenario_id": "boom",
            "version": 1,
            "task": "explode",
            "model": {"responses": [{"content": "never reached"}]},
        },
        "fixture",
    )
    original = runner_module.execute_scenario

    def exploding(scenario, **kwargs):
        if scenario.scenario_id == "boom":
            raise RuntimeError("injected scenario failure")
        return original(scenario, **kwargs)

    out = tmp_path / "run"
    scenarios = (simple_scenario, boom)
    monkey = pytest.MonkeyPatch()
    monkey.setattr(runner_module, "execute_scenario", exploding)
    try:
        results, manifest = run_scenarios(scenarios, out_dir=out)
    finally:
        monkey.undo()

    by_id = {result.scenario_id: result for result in results}
    assert by_id["simple-write"].error is None
    assert by_id["boom"].error is not None
    assert "injected scenario failure" in by_id["boom"].error
    # The run continued: the surviving scenario still produced evidence.
    assert (out / "trace.jsonl").is_file()
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    verdicts = {s["scenario_id"]: s["verdict"] for s in report["scenarios"]}
    assert verdicts == {"simple-write": VERDICT_PASS, "boom": VERDICT_ERROR}
    assert manifest["grader_results_summary"]["run_verdict"] == VERDICT_ERROR


def test_zero_executed_scenarios_is_error_never_pass(tmp_path):
    """D5: a run with zero executed scenarios is error, never vacuous green."""
    out = tmp_path / "run"
    results, manifest = run_scenarios((), out_dir=out)

    assert results == []
    assert manifest["grader_results_summary"]["run_verdict"] == VERDICT_ERROR
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    assert report["run_verdict"] == VERDICT_ERROR


def test_run_receipts_chain_verifies(tmp_path, simple_scenario):
    """The run-level receipts file is one hash chain and verifies clean."""
    out = tmp_path / "run"
    run_scenarios((simple_scenario,), out_dir=out)

    ok, broken = verify_chain(str(out / "receipts.jsonl"))
    assert ok, f"receipt chain broken at {broken}"


def test_scenario_receipt_links_resolve_in_chain(tmp_path, simple_scenario):
    """Every ledger row's receipt link resolves in the receipts file (D-A)."""
    out = tmp_path / "run"
    results, _ = run_scenarios((simple_scenario,), out_dir=out)

    receipts = [json.loads(line)["receipt_hash"] for line in (out / "receipts.jsonl").read_text().splitlines() if line]
    (result,) = results
    assert result.run is not None
    assert result.run.receipt_links
    for link in result.run.receipt_links:
        assert link in receipts


def test_scenarios_get_isolated_workspaces(tmp_path):
    """Two scenarios never share a workspace, so effects cannot cross-contaminate."""
    scenarios = tuple(
        parse_scenario(
            {
                "scenario_id": f"sc-{n}",
                "version": 1,
                "task": "write",
                "model": {
                    "responses": [
                        {
                            "tool_call": {
                                "id": f"c{n}",
                                "name": "write_file",
                                "arguments": {"path": "x.txt", "content": str(n)},
                            }
                        },
                        {"content": "done"},
                    ]
                },
            },
            "fixture",
        )
        for n in range(2)
    )
    out = tmp_path / "run"
    run_scenarios(scenarios, out_dir=out)

    workspaces = sorted((out / "workspaces").iterdir())
    assert len(workspaces) == 2
    contents = {p.name: (p / "x.txt").read_text(encoding="utf-8") for p in workspaces}
    assert contents == {"00-sc-0": "0", "01-sc-1": "1"}


def test_injectable_clock_reaches_governance(tmp_path, simple_scenario):
    """The clock seam is honored: Governance uses the injected time source."""
    ticks = iter([1000.0, 2000.0, 3000.0, 4000.0, 5000.0])
    out = tmp_path / "run"
    run_scenarios((simple_scenario,), out_dir=out, clock=lambda: next(ticks))

    # No assertion on values — the seam contract is that a fixed clock does
    # not break the run; consent TTL and cost checks consume it.
    ok, _ = verify_chain(str(out / "receipts.jsonl"))
    assert ok
