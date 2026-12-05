"""CLI entry: ``python -m u1_eval run --scenarios=... --out-dir=...`` (spec D-A)."""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console

from u1_eval.manifest import MANIFEST_SCHEMA
from u1_eval.report import VERDICT_ERROR, VERDICT_FAIL
from u1_eval.runner import run_scenarios
from u1_eval.scenarios import ScenarioError, load_scenario_set

app = typer.Typer(add_completion=False, no_args_is_help=True, help="U1 eval harness: offline graded runs")
console = Console()


@app.callback()
def _root() -> None:
    """Subcommand mode so `python -m u1_eval run …` addresses the run command."""


@app.command()
def run(
    scenarios: Path = typer.Option(..., help="Directory of scenario JSON fixtures"),
    out_dir: Path = typer.Option(..., help="Directory for trace, receipts, manifest, and reports"),
) -> None:
    """Execute a scenario set offline and write the run artifacts."""
    try:
        scenario_set = load_scenario_set(scenarios)
    except ScenarioError as exc:
        console.print(f"[red]Scenario fixtures invalid:[/red] {exc}")
        raise SystemExit(2) from None
    console.print(f"[cyan]Running[/cyan] {len(scenario_set)} scenario(s) from {scenarios}")
    results, manifest = run_scenarios(scenario_set, out_dir=out_dir)
    console.print(f"[cyan]manifest[/cyan] {MANIFEST_SCHEMA} run_id={manifest['run_id']}")
    for result in results:
        verdict = result.verdict if not result.error else VERDICT_ERROR
        style = "green" if verdict == "pass" else ("yellow" if verdict == VERDICT_FAIL else "red")
        console.print(f"  [{style}]{verdict:>5}[/{style}]  {result.scenario_id}")
    console.print(f"Artifacts in {out_dir}: trace.jsonl receipts.jsonl manifest.json report.json report.md")


if __name__ == "__main__":
    app()
