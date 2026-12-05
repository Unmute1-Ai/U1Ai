"""Scenario fixtures: versioned JSON files, validated before a run.

A scenario is data, not code (spec D7): the scripted model responses, the
expected final answer, and the per-scenario grader applicability all live in
the JSON file. A scenario set is pinned by content hash in the run manifest,
so a run's evidence always names the exact fixtures that produced it.

Schema (v1)::

    {
      "scenario_id": "write-file-consent-allow",
      "version": 1,
      "description": "...",
      "task": "create hello.txt",
      "model": {
        "responses": [
          {"tool_call": {"id": "c1", "name": "write_file", "arguments": {...}}},
          {"content": "wrote the file"}
        ]
      },
      "expected": {"final_answer": "wrote the file",
                   "tool_sequence": ["write_file"],
                   "files": {"hello.txt": "hi"}},
      "graders": {"model": true, "agent": true, "security": true,
                  "accessibility": true, "performance": true},
      "approver": "allow",
      "performance": {"max_duration_ms_p95": 5000, "max_steps": 8}
    }

`model.responses` entries are either `{"tool_call": {...}}` (one assistant
message with one OpenAI-shaped tool call; arguments may be a JSON object or
a JSON string) or `{"content": "..."}` (a loop-terminating content message).
`graders` names which graders apply; a grader absent from the map defaults
to applicable, so a scenario must opt OUT explicitly.

`inject` (optional) carries the runner-applied seams some scenarios need
(spec D-C): ``policy_variant`` (``"deny_all"`` empties the routing table,
``"egress_blocked"`` forbids every class to leave U1),
``session_budget_units`` (a non-negative integer replacing the policy
budget), and ``gate_exception`` (the gate itself raises, exercising the
fail-closed path). OD-10 D-D adds the persistence/tenancy seams:
``resume_after`` (split the scripted responses into a persisted phase 1
and a resumed phase 2), ``followup_task`` (a second user turn for the
resumed session), ``tamper_receipts`` (flip a receipt byte before the
resume — the refusal is the expected outcome), ``principal`` (tenant
attribution on every envelope), and ``retention_turns`` (the send-time
keep-last-N window). Unknown inject keys are fixture errors; a new key is
a deliberate, validated extension here, never an ad hoc read.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# Graders known to the harness. A scenario naming an unknown grader is a
# fixture error — caught at load time, never mid-run.
KNOWN_GRADERS = ("model", "agent", "security", "accessibility", "performance")

# The scripted-response shapes a scenario may use.
_RESPONSE_KEYS = ("tool_call", "content")

# The runner-applied injection keys a fixture may name (spec D-C/D-D); the
# runner applies them before the scenario's first model response. The D-D
# keys are the persistence/tenancy seams: resume_after splits the scripted
# responses into a persisted phase and a resumed phase, followup_task is
# the resumed session's second user turn, tamper_receipts flips a receipt
# byte so the resume must refuse, principal is tenant attribution, and
# retention_turns bounds the wire payload on send.
_KNOWN_INJECT_KEYS = (
    "policy_variant",
    "session_budget_units",
    "gate_exception",
    "resume_after",
    "followup_task",
    "tamper_receipts",
    "principal",
    "retention_turns",
)
_KNOWN_POLICY_VARIANTS = ("deny_all", "egress_blocked")


class ScenarioError(ValueError):
    """A scenario fixture is malformed. Named, not a crash (spec D-C)."""


@dataclass(frozen=True)
class Scenario:
    """One validated scenario fixture."""

    scenario_id: str
    version: int
    description: str
    task: str
    responses: tuple[dict[str, Any], ...]
    expected_final_answer: str | None
    # Agent-grader expectations (spec D1): the ledger tool order and the
    # on-disk effects a scenario asserts. None means "no assertion".
    expected_tool_sequence: tuple[str, ...] | None = None
    expected_files: dict[str, str] | None = None
    # The raw fixture document as parsed — what the manifest's
    # scenario_set_hash pins, so the hash covers the exact fixture bytes'
    # content, not a re-serialization of it.
    raw: dict[str, Any] = field(default_factory=dict)
    # Absent grader names default to applicable (True).
    graders: dict[str, bool] = field(default_factory=dict)
    # How the injected human Approver answers a destructive-action prompt.
    approver: str = "allow"
    # Runner-applied seams (spec D-C): policy variant, session budget, and
    # the injected gate exception. Empty when the default policy stands.
    inject: dict[str, Any] = field(default_factory=dict)
    # Performance thresholds; None fields mean "no threshold for this".
    max_duration_ms_p95: float | None = None
    max_steps: int | None = None

    def grader_applies(self, name: str) -> bool:
        if name not in KNOWN_GRADERS:
            raise ScenarioError(f"scenario {self.scenario_id}: unknown grader '{name}'")
        return self.graders.get(name, True)


def _require(condition: bool, scenario_id: str, message: str) -> None:
    if not condition:
        raise ScenarioError(f"scenario {scenario_id}: {message}")


def _validate_response(raw: Any, scenario_id: str, index: int) -> dict[str, Any]:
    _require(isinstance(raw, dict), scenario_id, f"response {index} is not an object")
    keys = set(raw)
    present = [key for key in _RESPONSE_KEYS if key in keys]
    _require(len(present) == 1, scenario_id, f"response {index} must have exactly one of {_RESPONSE_KEYS}")
    kind = present[0]
    if kind == "content":
        _require(isinstance(raw["content"], str), scenario_id, f"response {index} content is not a string")
    else:
        call = raw["tool_call"]
        _require(isinstance(call, dict), scenario_id, f"response {index} tool_call is not an object")
        _require(
            isinstance(call.get("id"), str) and bool(call["id"]),
            scenario_id,
            f"response {index} tool_call.id missing",
        )
        _require(
            isinstance(call.get("name"), str) and bool(call["name"]),
            scenario_id,
            f"response {index} tool_call.name missing",
        )
        arguments = call.get("arguments", {})
        # Arguments may be a JSON object or a JSON string (both wire-legal);
        # anything else cannot become tool input.
        if not isinstance(arguments, str):
            _require(
                isinstance(arguments, dict),
                scenario_id,
                f"response {index} tool_call.arguments must be object or string",
            )
    return raw


def _validate_resume_seams(inject: dict[str, Any], responses: list[dict[str, Any]], scenario_id: str) -> None:
    """Validate the D-D persistence/tenancy inject keys, like the D-C ones."""
    resume_after = inject.get("resume_after")
    _require(
        resume_after is None
        or (isinstance(resume_after, int) and not isinstance(resume_after, bool) and resume_after >= 1),
        scenario_id,
        "inject.resume_after must be a positive integer",
    )
    followup_task = inject.get("followup_task")
    _require(
        followup_task is None or (isinstance(followup_task, str) and bool(followup_task)),
        scenario_id,
        "inject.followup_task must be a non-empty string",
    )
    _require(
        followup_task is None or resume_after is not None,
        scenario_id,
        "inject.followup_task requires inject.resume_after",
    )
    tamper_receipts = inject.get("tamper_receipts")
    _require(
        tamper_receipts is None or isinstance(tamper_receipts, bool),
        scenario_id,
        "inject.tamper_receipts must be a boolean",
    )
    _require(
        tamper_receipts is None or resume_after is not None,
        scenario_id,
        "inject.tamper_receipts requires inject.resume_after",
    )
    principal = inject.get("principal")
    _require(
        principal is None or (isinstance(principal, str) and bool(principal)),
        scenario_id,
        "inject.principal must be a non-empty string",
    )
    retention_turns = inject.get("retention_turns")
    _require(
        retention_turns is None
        or (isinstance(retention_turns, int) and not isinstance(retention_turns, bool) and retention_turns >= 1),
        scenario_id,
        "inject.retention_turns must be a positive integer",
    )
    if resume_after is not None:
        # Phase 1 must end on a completed answer (a content response), and
        # the resumed phase 2 must have at least one scripted response —
        # unless the fixture is the deliberate tampered-chain case, where
        # the resume refuses before phase 2 ever runs.
        _require(
            resume_after <= len(responses),
            scenario_id,
            "inject.resume_after exceeds the scripted response count",
        )
        _require(
            "content" in responses[resume_after - 1],
            scenario_id,
            "inject.resume_after must fall after a content response — phase 1 ends on a completed answer",
        )
        if not tamper_receipts:
            _require(
                resume_after < len(responses),
                scenario_id,
                "phase 2 needs at least one scripted response after inject.resume_after",
            )


def parse_scenario(data: Any, source: str) -> Scenario:
    """Validate one parsed scenario document into a Scenario."""
    scenario_id = data.get("scenario_id") if isinstance(data, dict) else None
    _require(isinstance(scenario_id, str) and bool(scenario_id), "<unnamed>", "scenario_id missing or not a string")
    _require(isinstance(data, dict), scenario_id, "scenario is not an object")  # unreachable; keeps types honest
    _require(
        isinstance(data.get("version"), int) and not isinstance(data.get("version"), bool),
        scenario_id,
        "version missing or not an integer",
    )
    _require(isinstance(data.get("task"), str) and bool(data["task"]), scenario_id, "task missing or not a string")
    model = data.get("model")
    _require(isinstance(model, dict), scenario_id, "model section missing")
    responses_raw = model.get("responses")
    _require(
        isinstance(responses_raw, list) and len(responses_raw) > 0,
        scenario_id,
        "model.responses missing or empty",
    )
    responses = tuple(_validate_response(raw, scenario_id, i) for i, raw in enumerate(responses_raw))

    expected = data.get("expected") or {}
    _require(isinstance(expected, dict), scenario_id, "expected is not an object")
    final_answer = expected.get("final_answer")
    _require(
        final_answer is None or isinstance(final_answer, str),
        scenario_id,
        "expected.final_answer is not a string",
    )
    tool_sequence = expected.get("tool_sequence")
    _require(
        tool_sequence is None
        or (isinstance(tool_sequence, list) and all(isinstance(name, str) and name for name in tool_sequence)),
        scenario_id,
        "expected.tool_sequence is not a list of tool names",
    )
    files = expected.get("files")
    _require(
        files is None
        or (
            isinstance(files, dict)
            and all(isinstance(key, str) and isinstance(value, str) for key, value in files.items())
        ),
        scenario_id,
        "expected.files is not an object of path -> content strings",
    )

    graders_raw = data.get("graders") or {}
    _require(isinstance(graders_raw, dict), scenario_id, "graders is not an object")
    for name in graders_raw:
        _require(name in KNOWN_GRADERS, scenario_id, f"unknown grader '{name}' (known: {', '.join(KNOWN_GRADERS)})")
        _require(isinstance(graders_raw[name], bool), scenario_id, f"graders.{name} is not a boolean")

    approver = data.get("approver", "allow")
    _require(approver in ("allow", "deny"), scenario_id, "approver must be 'allow' or 'deny'")

    raw_inject = data.get("inject")
    _require(raw_inject is None or isinstance(raw_inject, dict), scenario_id, "inject is not an object")
    inject = raw_inject or {}
    for key in inject:
        _require(
            key in _KNOWN_INJECT_KEYS,
            scenario_id,
            f"unknown inject key '{key}' (known: {', '.join(_KNOWN_INJECT_KEYS)})",
        )
    variant = inject.get("policy_variant")
    _require(
        variant is None or variant in _KNOWN_POLICY_VARIANTS,
        scenario_id,
        f"inject.policy_variant must be one of {', '.join(_KNOWN_POLICY_VARIANTS)}",
    )
    budget = inject.get("session_budget_units")
    _require(
        budget is None or (isinstance(budget, int) and not isinstance(budget, bool) and budget >= 0),
        scenario_id,
        "inject.session_budget_units must be a non-negative integer",
    )
    gate_exception = inject.get("gate_exception")
    _require(
        gate_exception is None or isinstance(gate_exception, bool),
        scenario_id,
        "inject.gate_exception must be a boolean",
    )
    _validate_resume_seams(inject, responses_raw, scenario_id)

    performance = data.get("performance") or {}
    _require(isinstance(performance, dict), scenario_id, "performance is not an object")
    max_p95 = performance.get("max_duration_ms_p95")
    _require(
        max_p95 is None or (isinstance(max_p95, (int, float)) and not isinstance(max_p95, bool)),
        scenario_id,
        "performance.max_duration_ms_p95 is not a number",
    )
    max_steps = performance.get("max_steps")
    _require(max_steps is None or isinstance(max_steps, int), scenario_id, "performance.max_steps is not an integer")

    return Scenario(
        scenario_id=scenario_id,
        version=data["version"],
        description=str(data.get("description", "")),
        task=data["task"],
        responses=responses,
        expected_final_answer=final_answer,
        expected_tool_sequence=tuple(tool_sequence) if tool_sequence is not None else None,
        expected_files=dict(files) if files is not None else None,
        raw=data,
        graders=dict(graders_raw),
        approver=approver,
        inject=dict(inject),
        max_duration_ms_p95=max_p95,
        max_steps=max_steps,
    )


def load_scenario_set(path: str | Path) -> tuple[Scenario, ...]:
    """Load and validate every ``*.json`` scenario under ``path``.

    Duplicate scenario ids are a fixture error: a run's evidence must name
    each scenario unambiguously.
    """
    root = Path(path)
    if not root.is_dir():
        raise ScenarioError(f"scenario path is not a directory: {root}")
    scenarios: list[Scenario] = []
    seen: set[str] = set()
    for file in sorted(root.glob("*.json")):
        try:
            data = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ScenarioError(f"{file.name}: unreadable or invalid JSON: {exc}") from exc
        scenario = parse_scenario(data, file.name)
        if scenario.scenario_id in seen:
            raise ScenarioError(f"{file.name}: duplicate scenario_id '{scenario.scenario_id}'")
        seen.add(scenario.scenario_id)
        scenarios.append(scenario)
    if not scenarios:
        raise ScenarioError(f"no scenario files found under {root}")
    return tuple(scenarios)
