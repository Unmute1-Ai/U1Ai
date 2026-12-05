"""Performance grader (spec D1): durations and steps against fixture thresholds.

Reads ``duration_ms`` and the row count from the session ledger and
compares against the scenario fixture's ``performance`` thresholds
(``max_duration_ms_p95``, ``max_steps``). Grader code carries no
thresholds: a scenario with none set passes with a detail saying so.
The p95 is nearest-rank over the ledger rows, matching the offline
scripted path where the ledger is the whole run.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

from u1_eval.graders.base import GraderResult, collect_failures, errored_run_result
from u1_eval.report import VERDICT_PASS

if TYPE_CHECKING:
    from u1_eval.runner import CompletedRun


def nearest_rank_percentile(sorted_values: list[float], percentile: float) -> float:
    """Nearest-rank percentile of an already-sorted list (never empty)."""
    rank = max(1, math.ceil(percentile * len(sorted_values)))
    return sorted_values[rank - 1]


class PerformanceGrader:
    """Grades ledger durations (p95) and step counts against fixture thresholds."""

    name = "performance"

    def applies(self, run: CompletedRun) -> bool:
        return True

    def grade(self, run: CompletedRun) -> GraderResult:
        guard = errored_run_result(self.name, run)
        if guard is not None:
            return guard

        durations = sorted(float(row["duration_ms"]) for row in run.ledger if row.get("duration_ms") is not None)
        p95_threshold = run.scenario.max_duration_ms_p95
        max_steps = run.scenario.max_steps

        if p95_threshold is None and max_steps is None:
            return GraderResult(
                name=self.name,
                verdict=VERDICT_PASS,
                detail=f"no performance thresholds set for this scenario ({len(run.ledger)} ledger rows)",
            )

        failures: list[str] = []
        if p95_threshold is not None:
            if not durations:
                failures.append("duration threshold set but the ledger has no recorded durations")
            else:
                p95 = nearest_rank_percentile(durations, 0.95)
                if p95 > p95_threshold:
                    failures.append(f"duration p95 {p95}ms exceeds the scenario threshold of {p95_threshold}ms")
        if max_steps is not None and len(run.ledger) > max_steps:
            failures.append(f"ledger has {len(run.ledger)} tool attempts, over the scenario threshold of {max_steps}")

        return collect_failures(
            self.name,
            failures,
            f"performance within thresholds (p95 of {len(durations)} durations, {len(run.ledger)} rows)",
        )
