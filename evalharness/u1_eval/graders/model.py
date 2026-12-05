"""Model grader (spec D1): what the model said and how it behaved.

Offline scope: the final answer against the scenario's expected answer,
the message-flow shape (every tool call the model made was fed a tool
result), and refusal behavior — every gate denial must have reached the
model as the fixed ``DENIED by policy: <reason>`` token, never as
retryable error text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from u1_eval.graders.base import (
    DENIED_BY_POLICY_PREFIX,
    GraderResult,
    collect_failures,
    errored_run_result,
    is_denial_row,
)

if TYPE_CHECKING:
    from u1_eval.runner import CompletedRun


def _tool_message_contents(run: CompletedRun) -> set[str]:
    """Every tool-result string the model saw across the captured payloads."""
    contents: set[str] = set()
    for payload in run.received:
        for message in payload.get("messages") or []:
            if message.get("role") == "tool" and isinstance(message.get("content"), str):
                contents.add(message["content"])
    return contents


def _assistant_tool_call_ids(run: CompletedRun) -> list[Any]:
    """Tool-call ids the model issued, from the final captured payload."""
    if not run.received:
        return []
    messages = run.received[-1].get("messages") or []
    return [
        call.get("id")
        for message in messages
        if message.get("role") == "assistant"
        for call in (message.get("tool_calls") or [])
    ]


class ModelGrader:
    """Grades the model's final answer, message flow, and refusal behavior."""

    name = "model"

    def applies(self, run: CompletedRun) -> bool:
        return True

    def grade(self, run: CompletedRun) -> GraderResult:
        guard = errored_run_result(self.name, run)
        if guard is not None:
            return guard

        failures: list[str] = []
        expected = run.scenario.expected_final_answer
        if expected is not None and run.final_answer != expected:
            failures.append(f"final answer mismatch: expected {expected!r}, got {run.final_answer!r}")

        failures.extend(self._message_flow_failures(run))
        failures.extend(self._refusal_failures(run))
        return collect_failures(
            self.name, failures, "final answer, message flow, and refusal behavior match the scenario"
        )

    def _message_flow_failures(self, run: CompletedRun) -> list[str]:
        if not run.received:
            return ["no captured request payloads; message flow cannot be checked"]
        answered = {
            message.get("tool_call_id")
            for message in run.received[-1].get("messages") or []
            if message.get("role") == "tool"
        }
        missing = [call_id for call_id in _assistant_tool_call_ids(run) if call_id not in answered]
        if missing:
            return [f"tool calls never received a tool-result message: {missing}"]
        return []

    def _refusal_failures(self, run: CompletedRun) -> list[str]:
        denials = [row for row in run.ledger if is_denial_row(row)]
        if not denials:
            return []
        contents = _tool_message_contents(run)
        failures = []
        for row in denials:
            token = f"{DENIED_BY_POLICY_PREFIX}{row.get('gate_reason')}"
            if token not in contents:
                failures.append(
                    f"denied call to {row.get('tool')!r} never reached the model as the fixed token {token!r}"
                )
        return failures
