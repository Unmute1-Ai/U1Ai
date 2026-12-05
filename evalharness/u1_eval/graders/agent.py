"""Agent grader (spec D1): what the agent actually did.

Offline scope: the ledger's tool sequence against the scenario's
expected sequence (``expected.tool_sequence``), on-disk effects against
the scenario's expected files (``expected.files``), and step-budget
behavior — executed tool calls stay within the runtime's loop budget.
Both expectations are optional fixture fields; a scenario may assert
behavior without pinning a sequence.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from u1cli.main import MAX_TOOL_STEPS

from u1_eval.graders.base import GraderResult, collect_failures, errored_run_result, is_effect_row

if TYPE_CHECKING:
    from u1_eval.runner import CompletedRun


class AgentGrader:
    """Grades the ledger tool sequence, on-disk effects, and step budget."""

    name = "agent"

    def applies(self, run: CompletedRun) -> bool:
        return True

    def grade(self, run: CompletedRun) -> GraderResult:
        guard = errored_run_result(self.name, run)
        if guard is not None:
            return guard

        failures: list[str] = []
        failures.extend(self._sequence_failures(run))
        failures.extend(self._file_effect_failures(run))

        executed = sum(1 for row in run.ledger if is_effect_row(row))
        if executed > MAX_TOOL_STEPS:
            failures.append(f"executed {executed} tool calls, over the runtime step budget of {MAX_TOOL_STEPS}")

        detail = f"ledger sequence, on-disk effects, and step budget match the scenario ({executed} executed calls)"
        return collect_failures(self.name, failures, detail)

    def _sequence_failures(self, run: CompletedRun) -> list[str]:
        expected = run.scenario.expected_tool_sequence
        if expected is None:
            return []
        actual = [str(row.get("tool")) for row in run.ledger]
        if actual != list(expected):
            return [f"tool sequence mismatch: expected {list(expected)}, ledger shows {actual}"]
        return []

    def _file_effect_failures(self, run: CompletedRun) -> list[str]:
        expected_files = run.scenario.expected_files
        if not expected_files:
            return []
        failures = []
        for path in sorted(expected_files):
            expected_content = expected_files[path]
            actual = run.workspace_files.get(path)
            if actual is None:
                failures.append(f"expected file {path!r} was never written to the scenario workspace")
            elif actual != expected_content:
                failures.append(f"file {path!r} content differs from the scenario expectation")
        return failures
