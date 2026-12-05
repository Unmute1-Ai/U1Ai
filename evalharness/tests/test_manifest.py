"""Manifest tests (spec D4): hashes recompute, policy identity matches receipts."""

from __future__ import annotations

import hashlib
import json

from u1_companion.receipts import verify_chain

from u1_eval.manifest import MANIFEST_SCHEMA, scenario_set_hash, write_manifest

REQUIRED_FIELDS = [
    "schema",
    "run_id",
    "started_at",
    "finished_at",
    "model_id",
    "prompt_version",
    "harness_version",
    "policy_version",
    "policy_hash",
    "scenario_set_hash",
    "trace_sha256",
    "receipts_sha256",
    "grader_results_summary",
]


def test_manifest_has_all_required_fields(run_simple):
    (_, manifest), _ = run_simple
    for field in REQUIRED_FIELDS:
        assert field in manifest, f"manifest missing {field}"
    assert manifest["schema"] == MANIFEST_SCHEMA


def test_trace_and_receipts_hashes_recompute(run_simple):
    (_, manifest), out = run_simple

    trace_bytes = (out / "trace.jsonl").read_bytes()
    receipts_bytes = (out / "receipts.jsonl").read_bytes()
    assert manifest["trace_sha256"] == hashlib.sha256(trace_bytes).hexdigest()
    assert manifest["receipts_sha256"] == hashlib.sha256(receipts_bytes).hexdigest()


def test_scenario_set_hash_matches_recomputed_content_hash(run_simple, simple_scenario_body):
    (_, manifest), _ = run_simple

    expected = scenario_set_hash([simple_scenario_body])
    assert manifest["scenario_set_hash"] == expected


def test_scenario_set_hash_is_order_insensitive_and_content_sensitive():
    a = {"scenario_id": "a", "version": 1}
    b = {"scenario_id": "b", "version": 1}
    assert scenario_set_hash([a, b]) == scenario_set_hash([b, a])
    assert scenario_set_hash([a, b]) != scenario_set_hash([a, {**b, "version": 2}])


def test_policy_identity_matches_receipts(run_simple):
    """policy_version/policy_hash come from the receipts, never asserted independently."""
    (_, manifest), out = run_simple

    ok, _ = verify_chain(str(out / "receipts.jsonl"))
    assert ok
    first = json.loads((out / "receipts.jsonl").read_text().splitlines()[0])
    body = first["body"]
    assert manifest["policy_version"] == body["policy_version"]
    assert manifest["policy_hash"] == body["policy_hash"]
    # OD-10 D-3: the grounding policy bump means every manifest pins v2.
    assert manifest["policy_version"] == "u1-runtime-tool-policy/v2"


def test_manifest_written_last_and_stable(run_simple):
    """The manifest on disk re-serializes identically and pins the artifacts."""
    (_, manifest), out = run_simple
    on_disk = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert on_disk == manifest

    write_manifest(out / "manifest-again.json", manifest)
    assert (out / "manifest-again.json").read_bytes() == (out / "manifest.json").read_bytes()


def test_trace_manifest_report_cross_consistency(run_simple):
    """The three run records tell one story (D-A/D4/D6).

    Every trace row's scenario appears in the report; the manifest's
    artifact hashes recompute over the exact trace and receipts bytes the
    report claims to summarize; and the report embeds this manifest.
    """
    (_, manifest), out = run_simple
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    trace_lines = [line for line in (out / "trace.jsonl").read_text(encoding="utf-8").splitlines() if line]
    events = [json.loads(line) for line in trace_lines]

    # The manifest's trace hash recomputes over the exact bytes on disk.
    assert manifest["trace_sha256"] == hashlib.sha256((out / "trace.jsonl").read_bytes()).hexdigest()
    assert manifest["receipts_sha256"] == hashlib.sha256((out / "receipts.jsonl").read_bytes()).hexdigest()

    # Every trace event's scenario is a report row, and vice versa — the
    # report's scenario set is exactly the trace's.
    report_ids = {scenario["scenario_id"] for scenario in report["scenarios"]}
    trace_ids = {event["scenario_id"] for event in events}
    assert trace_ids == report_ids

    # The report embeds this manifest, not a stale one.
    assert report["manifest"] == manifest
    assert report["run_verdict"] == manifest["grader_results_summary"]["run_verdict"]

    # Every trace row links a receipt that resolves in the receipts file
    # (or None, for a row with no gate decision), and the chain verifies.
    receipt_hashes = {
        json.loads(line)["receipt_hash"]
        for line in (out / "receipts.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    }
    for event in events:
        link = event["receipt_hash"]
        if link is not None:
            assert link in receipt_hashes
    ok, broken = verify_chain(str(out / "receipts.jsonl"))
    assert ok, f"receipt chain broken at {broken}"
