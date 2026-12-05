"""Run report (spec D6): machine-first ``report.json``, pure-rendered ``report.md``.

``report.json`` is the manifest plus full per-scenario, per-grader results —
the reproducible record. ``report.md`` is rendered from it by a pure
function, so the human view can never disagree with the record: rendering
twice is byte-identical, and every verdict in the markdown appears in the
JSON.

Verdict semantics (spec D5) — three-valued, no vacuous green:

- a grader result is ``pass``, ``fail``, or ``error`` (the grader itself
  could not run — distinct from a scenario failure);
- a scenario verdict is ``error`` if any grader errored, else ``fail`` if
  any grader failed, else ``pass``;
- the run verdict is ``error`` when zero scenarios executed, else ``error``
  if any scenario errored, else ``fail`` if any scenario failed, else
  ``pass``. No partial credit in v1; ``detail`` strings carry diagnostics.
"""

from __future__ import annotations

import json
from typing import Any

REPORT_SCHEMA = "u1/eval/report/v1"

VERDICT_PASS = "pass"
VERDICT_FAIL = "fail"
VERDICT_ERROR = "error"


def aggregate_scenario(grader_results: dict[str, dict[str, Any]]) -> str:
    """Scenario verdict from its per-grader results (D5)."""
    verdicts = [result["verdict"] for result in grader_results.values()]
    if VERDICT_ERROR in verdicts:
        return VERDICT_ERROR
    if VERDICT_FAIL in verdicts:
        return VERDICT_FAIL
    return VERDICT_PASS


def aggregate_run(scenario_results: list[dict[str, Any]]) -> str:
    """Run verdict from the scenario results (D5). Zero executed is error, never pass."""
    if not scenario_results:
        return VERDICT_ERROR
    verdicts = [result["verdict"] for result in scenario_results]
    if VERDICT_ERROR in verdicts:
        return VERDICT_ERROR
    if VERDICT_FAIL in verdicts:
        return VERDICT_FAIL
    return VERDICT_PASS


def grader_results_summary(scenario_results: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-grader verdict counts across the run — the manifest's summary block."""
    counts: dict[str, dict[str, int]] = {}
    for result in scenario_results:
        for name, grader in result["graders"].items():
            tally = counts.setdefault(name, {VERDICT_PASS: 0, VERDICT_FAIL: 0, VERDICT_ERROR: 0})
            tally[grader["verdict"]] += 1
    return {"counts_by_grader": counts, "run_verdict": aggregate_run(scenario_results)}


def build_report(
    *,
    manifest: dict[str, Any],
    scenario_results: list[dict[str, Any]],
) -> dict[str, Any]:
    """Assemble ``report.json``: the manifest plus the full graded results."""
    return {
        "schema": REPORT_SCHEMA,
        "manifest": manifest,
        "run_verdict": aggregate_run(scenario_results),
        "scenarios": scenario_results,
    }


def write_report_json(path: str, report: dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, sort_keys=True, ensure_ascii=False, indent=2)
        handle.write("\n")


def render_report_md(report: dict[str, Any]) -> str:
    """Pure render of ``report.json`` to markdown. No I/O, deterministic order."""
    manifest = report["manifest"]
    lines: list[str] = []
    lines.append("# U1 eval run report")
    lines.append("")
    lines.append(f"**Run verdict: {report['run_verdict'].upper()}**")
    lines.append("")
    lines.append(f"- run_id: `{manifest['run_id']}`")
    lines.append(f"- model: `{manifest['model_id']}` · prompt: `{manifest['prompt_version']}`")
    lines.append(f"- policy: `{manifest['policy_version']}` · policy_hash: `{manifest['policy_hash'][:16]}…`")
    lines.append(f"- scenario_set_hash: `{manifest['scenario_set_hash'][:16]}…`")
    lines.append(f"- trace_sha256: `{manifest['trace_sha256']}`")
    lines.append(f"- receipts_sha256: `{manifest['receipts_sha256']}`")
    lines.append("")

    lines.append("## Scenario verdicts")
    lines.append("")
    lines.append("| scenario | verdict | graders |")
    lines.append("|---|---|---|")
    for result in report["scenarios"]:
        graders = result["graders"]
        if graders:
            cell = ", ".join(f"{name}: {grader['verdict']}" for name, grader in sorted(graders.items()))
        else:
            cell = "—" if result["verdict"] != VERDICT_ERROR else "scenario error"
        lines.append(f"| `{result['scenario_id']}` | {result['verdict']} | {cell} |")
    lines.append("")

    failures = [result for result in report["scenarios"] if result["verdict"] != VERDICT_PASS]
    if failures:
        lines.append("## Failures and errors")
        lines.append("")
        for result in failures:
            lines.append(f"### `{result['scenario_id']}` — {result['verdict']}")
            lines.append("")
            if result.get("error"):
                lines.append(f"- scenario error: {result['error']}")
            for name, grader in sorted(result["graders"].items()):
                if grader["verdict"] == VERDICT_PASS:
                    continue
                lines.append(f"- **{name}** ({grader['verdict']}): {grader['detail']}")
            lines.append("")
    else:
        lines.append("## Failures and errors")
        lines.append("")
        lines.append("None.")
        lines.append("")
    return "\n".join(lines)


def write_report_md(path: str, report: dict[str, Any]) -> None:
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(render_report_md(report))
