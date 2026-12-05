"""Grounding-scenario evidence tests (OD-10 D-A acceptance f).

The grounding fixture's manifest pins the v2 tool policy — version and
hash — and both recompute against the receipts chain and the code-embedded
policy table.
"""

from __future__ import annotations

import json
from pathlib import Path

from u1_companion.receipts import verify_chain
from u1cli.governance import TOOL_POLICY_VERSION, build_tool_policy

from u1_eval.runner import run_scenarios
from u1_eval.scenarios import load_scenario_set

BUNDLED_SCENARIOS_DIR = Path(__file__).resolve().parent.parent / "scenarios"
GROUNDING_SCENARIO_ID = "grounded-answer-with-retrieval"


def _run_grounding(tmp_path: Path):
    scenarios = [s for s in load_scenario_set(BUNDLED_SCENARIOS_DIR) if s.scenario_id == GROUNDING_SCENARIO_ID]
    assert len(scenarios) == 1
    results, manifest = run_scenarios(scenarios, out_dir=tmp_path / "run")
    assert len(results) == 1
    return results[0], manifest, tmp_path / "run"


def test_manifest_pins_policy_v2(tmp_path):
    (_, manifest, _) = _run_grounding(tmp_path)

    # The run-level manifest pins the policy that decided the run: the
    # plain v2 table, not a variant. (The bundled-set run starts with an
    # injected budget variant, so this pins the grounding fixture alone.)
    assert manifest["policy_version"] == "u1-runtime-tool-policy/v2"
    assert TOOL_POLICY_VERSION == "u1-runtime-tool-policy/v2"


def test_manifest_policy_hash_recomputes(tmp_path):
    (result, manifest, out) = _run_grounding(tmp_path)

    # The pinned hash is the hash of the code-embedded policy table that
    # decided every receipt in this run — recompute and compare.
    assert manifest["policy_hash"] == build_tool_policy().policy_hash
    first = json.loads((out / "receipts.jsonl").read_text().splitlines()[0])
    assert first["body"]["policy_hash"] == manifest["policy_hash"]
    assert first["body"]["policy_version"] == manifest["policy_version"]


def test_grounding_scenario_passes_with_gated_search(tmp_path):
    (result, _, out) = _run_grounding(tmp_path)

    assert result.error is None
    run = result.run
    assert run is not None
    tools = [row["tool"] for row in run.ledger]
    assert "search_docs" in tools
    ok, broken = verify_chain(str(out / "receipts.jsonl"))
    assert ok and broken is None
