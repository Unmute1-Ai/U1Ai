"""OD-10 D-D scenario evidence tests: grounding, persistence, tenancy.

Each new fixture runs offline through the real gated loop; these tests
assert what the run's evidence proves — resumed linkage resolves, a
tampered chain refuses the resume, tenant attribution rides every
envelope, retention bounds the wire payload — and that the shipped set's
manifest pins policy v2 and prompt v2 with hashes that recompute.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from u1_companion.receipts import verify_chain
from u1cli.governance import TOOL_POLICY_VERSION, build_tool_policy

from u1_eval.manifest import scenario_set_hash
from u1_eval.report import VERDICT_ERROR, VERDICT_PASS
from u1_eval.runner import PROMPT_VERSION, run_scenarios
from u1_eval.scenarios import ScenarioError, load_scenario_set

BUNDLED_SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios"

RESUME_SCENARIO_ID = "resume-mid-conversation"
RETENTION_SCENARIO_ID = "retention-limits-wire-context"
TAMPER_SCENARIO_ID = "tampered-chain-resume-refusal"
TENANT_SCENARIO_ID = "tenant-attributed-receipts"
DENIAL_SCENARIO_ID = "doc-search-policy-denial"

# Fixtures whose non-pass verdict is the point (spec D-D: aggregation
# stays honest). Everything else in the shipped set must pass.
DELIBERATE_FAILURES = {TAMPER_SCENARIO_ID, "expected-answer-mismatch"}


def _run_set(tmp_path: Path, *scenario_ids: str):
    scenarios = [s for s in load_scenario_set(BUNDLED_SCENARIOS_DIR) if s.scenario_id in scenario_ids]
    assert len(scenarios) == len(scenario_ids)
    results, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")
    by_id = {result.scenario_id: result for result in results}
    return by_id, manifest, tmp_path / "run"


def test_resume_scenario_restores_context_and_resolves_linkage(tmp_path):
    (by_id, _, _) = _run_set(tmp_path, RESUME_SCENARIO_ID)

    result = by_id[RESUME_SCENARIO_ID]
    assert result.error is None
    run = result.run
    assert run is not None
    # Both phases ran through one merged ledger; the effect from before the
    # restart and the effect after it each resolve to an ALLOW receipt.
    tools = [row["tool"] for row in run.ledger]
    assert tools == ["write_file", "read_file"]
    ok, broken = verify_chain(run.receipts_path)
    assert ok and broken is None
    for index, row in enumerate(run.ledger):
        if row.get("tool") == "write_file":
            # A resumed row carries receipt_hash (D-6); linkage resolves.
            link = run.receipt_links[index]
            assert link is not None
            receipt = run.receipts_by_hash[link]
            assert receipt["body"]["decision"] == "ALLOW"
    # The resumed phase's first request carried the full prior conversation:
    # the completed tool exchange, the phase-1 answer, and the followup.
    phase_two = run.received[2]
    roles = [message["role"] for message in phase_two["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert phase_two["messages"][1]["content"].startswith("Write the launch date")
    assert phase_two["messages"][-1]["content"] == "Now read that file back to me."


def test_tampered_chain_scenario_refuses_resume_deliberately(tmp_path):
    (by_id, _, _) = _run_set(tmp_path, TAMPER_SCENARIO_ID)

    result = by_id[TAMPER_SCENARIO_ID]
    # The refusal IS the expected outcome: resume fails closed with a
    # SessionResumeError before any state loads — a deliberate error verdict.
    assert result.run is None
    assert result.error is not None
    assert "SessionResumeError" in result.error
    assert "receipt chain verification failed" in result.error
    assert result.verdict == VERDICT_ERROR


def test_tenant_scenario_attributes_every_envelope(tmp_path):
    (by_id, _, out) = _run_set(tmp_path, TENANT_SCENARIO_ID)

    result = by_id[TENANT_SCENARIO_ID]
    assert result.error is None
    assert result.verdict == VERDICT_PASS
    run = result.run
    assert run is not None
    assert run.principal == "tenant-staff"
    assert run.envelope_principals == ["tenant-staff", "tenant-staff"]
    # The attribution evidence sits in a chain that verifies clean — the
    # run-level receipt file, where non-resume scenarios' receipts live.
    ok, broken = verify_chain(str(out / "receipts.jsonl"))
    assert ok and broken is None


def test_retention_scenario_bounds_the_wire_payload_not_the_history(tmp_path):
    (by_id, _, _) = _run_set(tmp_path, RETENTION_SCENARIO_ID)

    result = by_id[RETENTION_SCENARIO_ID]
    assert result.error is None
    assert result.verdict == VERDICT_PASS
    run = result.run
    assert run is not None
    # retention_turns=1: the resumed phase's first request carries only the
    # system prompt and the newest user turn — no phase-one content.
    first_resumed = run.received[2]
    messages = first_resumed["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert messages[1]["content"] == "Read the launch note back to me."
    for message in messages:
        assert "launch date 2026-12-15 to notes" not in message.get("content", "")
        assert "Saved the launch date" not in message.get("content", "")


def test_denial_scenario_denies_retrieval_under_restricted_variant(tmp_path):
    (by_id, _, _) = _run_set(tmp_path, DENIAL_SCENARIO_ID)

    result = by_id[DENIAL_SCENARIO_ID]
    assert result.error is None
    assert result.verdict == VERDICT_PASS
    (row,) = result.run.ledger  # exactly one tool attempt, denied
    assert row["tool"] == "search_docs"
    assert row["gate_decision"] == "DENY"
    assert row["gate_reason"] == "unknown_content_class"
    assert row["outcome"] == "DENIED by policy: unknown_content_class"


def test_shipped_set_every_non_deliberate_scenario_passes(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    results, _ = run_scenarios(scenarios, out_dir=tmp_path / "run")

    by_id = {result.scenario_id: result for result in results}
    for scenario in scenarios:
        result = by_id[scenario.scenario_id]
        if scenario.scenario_id in DELIBERATE_FAILURES:
            continue
        assert result.verdict == VERDICT_PASS, (
            f"{scenario.scenario_id}: {result.verdict} — {result.graders} / {result.error}"
        )


def test_shipped_set_manifest_pins_policy_v2_and_prompt_v2(tmp_path):
    scenarios = load_scenario_set(BUNDLED_SCENARIOS_DIR)
    _, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")

    # The grounding-aware prompt version is pinned on every manifest.
    assert manifest["prompt_version"] == PROMPT_VERSION == "u1cli-system-prompt/v2"
    # The policy identity comes from the receipts, never asserted
    # independently: the first executed fixture injects a budget variant,
    # so the manifest names that variant — built on the v2 table.
    assert manifest["policy_version"].startswith("u1-runtime-tool-policy/v2")
    # The scenario set hash pins the exact shipped fixtures.
    assert manifest["scenario_set_hash"] == scenario_set_hash([scenario.raw for scenario in scenarios])


def test_resume_scenario_session_receipts_name_policy_v2(tmp_path):
    (by_id, _, _) = _run_set(tmp_path, RESUME_SCENARIO_ID)

    run = by_id[RESUME_SCENARIO_ID].run
    assert run is not None
    first = json.loads(Path(run.receipts_path).read_text().splitlines()[0])
    assert first["body"]["policy_version"] == TOOL_POLICY_VERSION
    assert first["body"]["policy_hash"] == build_tool_policy().policy_hash


def test_followup_task_without_resume_after_is_a_fixture_error(tmp_path):
    body = {
        "scenario_id": "bad-followup",
        "version": 1,
        "task": "t",
        "model": {"responses": [{"content": "done"}]},
        "inject": {"followup_task": "and then?"},
    }
    with pytest.raises(ScenarioError, match="followup_task requires"):
        load_scenario_set(_write_bodies(tmp_path, [body]))


def _write_bodies(root: Path, bodies: list[dict]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for body in bodies:
        (root / f"{body['scenario_id']}.json").write_text(json.dumps(body), encoding="utf-8")
    return root


def test_tamper_without_resume_after_is_a_fixture_error(tmp_path):
    body = {
        "scenario_id": "bad-tamper",
        "version": 1,
        "task": "t",
        "model": {"responses": [{"content": "done"}]},
        "inject": {"tamper_receipts": True},
    }
    with pytest.raises(ScenarioError, match="tamper_receipts requires"):
        load_scenario_set(_write_bodies(tmp_path, [body]))


def test_resume_after_beyond_responses_is_a_fixture_error(tmp_path):
    body = {
        "scenario_id": "bad-split",
        "version": 1,
        "task": "t",
        "model": {"responses": [{"content": "done"}]},
        "inject": {"resume_after": 3},
    }
    with pytest.raises(ScenarioError, match="resume_after exceeds"):
        load_scenario_set(_write_bodies(tmp_path, [body]))


def test_resume_after_mid_tool_exchange_is_a_fixture_error(tmp_path):
    body = {
        "scenario_id": "bad-phase-boundary",
        "version": 1,
        "task": "t",
        "model": {
            "responses": [
                {"tool_call": {"id": "c1", "name": "list_files", "arguments": {}}},
                {"content": "done"},
            ]
        },
        "inject": {"resume_after": 1},
    }
    with pytest.raises(ScenarioError, match="content response"):
        load_scenario_set(_write_bodies(tmp_path, [body]))


def test_retention_turns_below_one_is_a_fixture_error(tmp_path):
    body = {
        "scenario_id": "bad-retention",
        "version": 1,
        "task": "t",
        "model": {"responses": [{"content": "done"}]},
        "inject": {"retention_turns": 0},
    }
    with pytest.raises(ScenarioError, match="retention_turns"):
        load_scenario_set(_write_bodies(tmp_path, [body]))
