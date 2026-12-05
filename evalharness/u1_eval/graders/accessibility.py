"""Accessibility grader, v1 structural stub (spec D1).

v1 measures structure only: every tool result fed back to the model is a
plain string — the precondition any screen-reader rendering path builds
on — and the scripted path requires no TTY by construction (the approver
is injected, never a terminal prompt). Screen-reader and ASL grading are
the later specialist track with its own data program; this grader never
returns ``fail`` for a capability it does not measure, and its
applicability is honest: with no captured message flow there is nothing
structural to grade.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from u1_eval.graders.base import GraderResult, collect_failures, errored_run_result

if TYPE_CHECKING:
    from u1_eval.runner import CompletedRun

# The pass detail states the scope honestly: structure is all v1 measures.
STRUCTURAL_PASS_DETAIL = (
    "structural checks pass (plain-string tool results; scripted path needs no TTY). "
    "v1 measures structure only — screen-reader and ASL grading are the later specialist track"
)


class AccessibilityGrader:
    """Grades message structure; honest about the v1 scope boundary."""

    name = "accessibility"

    def applies(self, run: CompletedRun) -> bool:
        # No captured request payloads means no message flow to inspect —
        # the grader stays out of the results rather than guessing.
        return bool(run.received)

    def grade(self, run: CompletedRun) -> GraderResult:
        guard = errored_run_result(self.name, run)
        if guard is not None:
            return guard

        failures: list[str] = []
        for payload_index, payload in enumerate(run.received):
            for message in payload.get("messages") or []:
                if message.get("role") == "tool" and not isinstance(message.get("content"), str):
                    failures.append(f"request {payload_index}: a tool result is not a plain string")
        return collect_failures(self.name, failures, STRUCTURAL_PASS_DETAIL)
