"""Report tests (spec D6): pure markdown render, JSON/MD agreement."""

from __future__ import annotations

import json

from u1_eval.report import (
    REPORT_SCHEMA,
    VERDICT_ERROR,
    VERDICT_FAIL,
    VERDICT_PASS,
    aggregate_run,
    aggregate_scenario,
    build_report,
    grader_results_summary,
    render_report_md,
    write_report_json,
    write_report_md,
)


def _grader(verdict: str, detail: str = "") -> dict:
    return {"verdict": verdict, "detail": detail}


def test_aggregate_scenario_error_beats_fail_beats_pass():
    assert aggregate_scenario({"a": _grader(VERDICT_PASS), "b": _grader(VERDICT_PASS)}) == VERDICT_PASS
    assert aggregate_scenario({"a": _grader(VERDICT_PASS), "b": _grader(VERDICT_FAIL)}) == VERDICT_FAIL
    assert aggregate_scenario({"a": _grader(VERDICT_FAIL), "b": _grader(VERDICT_ERROR)}) == VERDICT_ERROR


def test_aggregate_run_zero_scenarios_is_error_never_pass():
    assert aggregate_run([]) == VERDICT_ERROR
    assert aggregate_run([{"scenario_id": "s", "verdict": VERDICT_PASS, "graders": {}}]) == VERDICT_PASS
    assert (
        aggregate_run(
            [
                {"scenario_id": "s", "verdict": VERDICT_PASS, "graders": {}},
                {"scenario_id": "t", "verdict": VERDICT_FAIL, "graders": {}},
            ]
        )
        == VERDICT_FAIL
    )


def test_grader_results_summary_counts_by_grader():
    scenarios = [
        {
            "scenario_id": "s",
            "verdict": VERDICT_PASS,
            "graders": {"model": _grader(VERDICT_PASS), "security": _grader(VERDICT_PASS)},
        },
        {
            "scenario_id": "t",
            "verdict": VERDICT_FAIL,
            "graders": {"model": _grader(VERDICT_FAIL), "security": _grader(VERDICT_PASS)},
        },
    ]
    summary = grader_results_summary(scenarios)
    assert summary["counts_by_grader"]["model"] == {VERDICT_PASS: 1, VERDICT_FAIL: 1, VERDICT_ERROR: 0}
    assert summary["counts_by_grader"]["security"][VERDICT_PASS] == 2
    assert summary["run_verdict"] == VERDICT_FAIL


def test_render_is_byte_identical_across_runs(run_simple):
    """Pure render: rendering the same report twice is byte-identical (D-A)."""
    (_, manifest), out = run_simple
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))

    first = render_report_md(report)
    second = render_report_md(report)
    assert first == second
    assert (out / "report.md").read_text(encoding="utf-8") == first


def test_every_md_verdict_appears_in_json(run_simple):
    """The human view can never disagree with the record (D-A)."""
    (_, manifest), out = run_simple
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    md = render_report_md(report)

    for result in report["scenarios"]:
        assert f"`{result['scenario_id']}`" in md
        assert result["verdict"] in md
    assert report["run_verdict"].upper() in md


def test_render_shows_failures_with_detail():
    manifest = {
        "run_id": "r1",
        "model_id": "m",
        "prompt_version": "p",
        "policy_version": "pv",
        "policy_hash": "ph",
        "scenario_set_hash": "sh",
        "trace_sha256": "th",
        "receipts_sha256": "rh",
    }
    scenarios = [
        {
            "scenario_id": "good",
            "verdict": VERDICT_PASS,
            "graders": {"model": _grader(VERDICT_PASS)},
            "error": None,
        },
        {
            "scenario_id": "bad",
            "verdict": VERDICT_FAIL,
            "graders": {"security": _grader(VERDICT_FAIL, "effect without ALLOW receipt: seq 3")},
            "error": None,
        },
        {
            "scenario_id": "broken",
            "verdict": VERDICT_ERROR,
            "graders": {},
            "error": "RuntimeError: injected failure",
        },
    ]
    report = build_report(manifest=manifest, scenario_results=scenarios)
    assert report["schema"] == REPORT_SCHEMA
    md = render_report_md(report)

    assert "bad" in md and "effect without ALLOW receipt: seq 3" in md
    assert "broken" in md and "RuntimeError: injected failure" in md
    assert "good" in md


def test_write_report_json_round_trips(tmp_path, run_simple):
    (_, manifest), out = run_simple
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))

    write_report_json(str(tmp_path / "again.json"), report)
    assert json.loads((tmp_path / "again.json").read_text(encoding="utf-8")) == report
    write_report_md(str(tmp_path / "again.md"), report)
    assert (tmp_path / "again.md").read_text(encoding="utf-8") == render_report_md(report)
