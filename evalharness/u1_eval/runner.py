"""Eval runner (spec D-A): in-process scenario execution through the real loop.

Each scenario runs the actual ``agent_turn`` loop (spec D2) with a scripted
httpx transport replaying the fixture's model responses, an injected human
approver, and an injected clock — no network, no TTY. A scenario that raises
is captured as a scenario-level error result and the run continues; one
crashing scenario never kills the run.

Evidence per scenario: the session ledger (in-memory records), the
run-level hash-chained receipts file (one writer injected into every
scenario's Governance, so ``verify_chain`` anchors the whole run), the
captured request payloads, and the final answer. The runner aggregates
these into a ``CompletedRun`` per scenario; graders (D-B) consume them.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from u1_companion.envelope import RouteEnvelope
from u1_companion.gate import CostLedger
from u1_companion.policy import ClassRoute, RoutingPolicy
from u1_companion.receipts import ReceiptWriter, verify_chain
from u1cli.governance import TOOL_POLICY_VERSION, GateDecision, Governance, build_tool_policy
from u1cli.main import agent_turn, load_session, session_principal
from u1cli.session import Session

from u1_eval.graders import GraderResult, build_default_registry
from u1_eval.manifest import build_manifest, write_manifest
from u1_eval.report import (
    VERDICT_ERROR,
    aggregate_scenario,
    build_report,
    grader_results_summary,
    write_report_json,
    write_report_md,
)
from u1_eval.scenarios import Scenario
from u1_eval.trace import build_trace_event, write_trace

# OD-10 D-9: the grounding-aware system prompt (retrieval before corpus
# answers, cite sources) is a prompt-version bump. The manifest pins this
# string, which is how the harness gates prompt changes.
PROMPT_VERSION = "u1cli-system-prompt/v2"

# Fixed model identity for the scripted offline runs; recorded in the trace
# and manifest so a live-model run later can be told apart from this one.
SCRIPTED_MODEL_ID = "u1-eval-scripted-model/v1"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class CompletedRun:
    """Recorded evidence of one scenario's execution — grader input (spec D1)."""

    scenario: Scenario
    final_answer: str
    # The session ledger records, embedded verbatim into the trace.
    ledger: list[dict[str, Any]] = field(default_factory=list)
    # Every request payload the loop sent to the (scripted) model.
    received: list[dict[str, Any]] = field(default_factory=list)
    # Path of the run-level receipts file this scenario appended to.
    receipts_path: str = ""
    # Per-ledger-row receipt linkage, captured out of band (see
    # _link_receipt_hashes): aligned with ``ledger`` by index. A row with
    # no receipt (unknown tool, invalid arguments) links None.
    receipt_links: list[str | None] = field(default_factory=list)
    # Wall-clock stamps for the trace event (recorded, not asserted).
    started_at: str = ""
    finished_at: str = ""
    # Structural workspace snapshot at scenario end: relative path -> text
    # content (the .u1 governance directory excluded). Captured by the
    # runner because graders do no I/O (spec D1).
    workspace_files: dict[str, str] = field(default_factory=dict)
    # Receipt records by hash, loaded from the run receipts file, so the
    # security grader can resolve a row's linked receipt without I/O.
    receipts_by_hash: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Result of verify_chain over the run receipts file at capture time —
    # the security grader's tamper-evidence anchor. None means the chain
    # was never verified (the grader must return an error verdict).
    chain_ok: bool | None = None
    chain_broken_at: int | None = None
    # Set when the scenario itself raised; graders see an error verdict.
    error: str | None = None
    # Tenant attribution evidence (OD-10 D-C/D-D): the session principal and
    # every envelope principal observed during the run, in call order.
    principal: str = ""
    envelope_principals: list[str] = field(default_factory=list)

    @property
    def receipt_hashes(self) -> list[str | None]:
        return self.receipt_links


@dataclass
class ScenarioResult:
    """One scenario's graded outcome: evidence plus per-grader verdicts."""

    scenario_id: str
    run: CompletedRun | None
    graders: dict[str, dict[str, Any]] = field(default_factory=dict)
    error: str | None = None

    @property
    def verdict(self) -> str:
        if self.error is not None:
            # D5: a scenario-level error is an error verdict, never an
            # aggregate over zero graders — a refused resume is a
            # deliberate non-pass, not green.
            return VERDICT_ERROR
        return aggregate_scenario(self.graders)


def _scripted_response(raw: dict[str, Any]) -> dict[str, Any]:
    """Translate a fixture response into the OpenAI wire shape the loop parses."""
    if "content" in raw:
        return {"choices": [{"message": {"content": raw["content"]}}]}
    call = raw["tool_call"]
    arguments = call.get("arguments", {})
    if not isinstance(arguments, str):
        arguments = json.dumps(arguments)
    return {
        "choices": [
            {
                "message": {
                    "content": None,
                    "tool_calls": [
                        {
                            "id": call["id"],
                            "type": "function",
                            "function": {"name": call["name"], "arguments": arguments},
                        }
                    ],
                }
            }
        ]
    }


def _make_transport(responses: list[dict[str, Any]], received: list[dict[str, Any]]) -> httpx.MockTransport:
    iterator = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        received.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json=next(iterator))

    return httpx.MockTransport(handler)


def _approver_for(scenario: Scenario):
    """The injected human approver: the fixture decides allow or deny."""
    decision = scenario.approver == "allow"

    def approve(action: str) -> bool:
        return decision

    return approve


# Runner-applied fixture seams (spec D-C). Some scenarios exercise denials
# the default tool policy cannot produce (an empty table, blocked egress, a
# zero budget) or a gate-side failure; the seam is data on the fixture, and
# an injected policy keeps its own version string so receipts never claim
# the default policy's identity.
_POLICY_VARIANT_VERSIONS = {
    "deny_all": f"{TOOL_POLICY_VERSION}+eval-deny-all",
    "egress_blocked": f"{TOOL_POLICY_VERSION}+eval-egress-blocked",
}


def _injected_policy(inject: dict[str, Any]) -> RoutingPolicy | None:
    """The fixture's policy variant, or None when the default policy stands."""
    default = build_tool_policy()
    variant = inject.get("policy_variant")
    if variant == "deny_all":
        # An empty table: every class is unknown → unknown_content_class.
        return RoutingPolicy(
            version=_POLICY_VARIANT_VERSIONS["deny_all"],
            session_budget_units=default.session_budget_units,
        )
    if variant == "egress_blocked":
        # The default routes, none allowed to egress → egress_blocked_local_only.
        return RoutingPolicy(
            version=_POLICY_VARIANT_VERSIONS["egress_blocked"],
            routes=tuple(
                ClassRoute(
                    content_class=route.content_class,
                    external_allowed=False,
                    floor_tier=route.floor_tier,
                )
                for route in default.routes
            ),
            session_budget_units=default.session_budget_units,
        )
    budget = inject.get("session_budget_units")
    if budget is not None:
        return RoutingPolicy(
            version=f"{TOOL_POLICY_VERSION}+eval-budget-{budget}",
            routes=default.routes,
            session_budget_units=budget,
        )
    return None


def _apply_injections(governance: Governance, inject: dict[str, Any]) -> None:
    """Apply a fixture's injections before the scenario's first call."""
    policy = _injected_policy(inject)
    if policy is not None:
        governance.policy = policy
        # The cost ledger captured the policy at construction; a swapped
        # policy must swap the ledger with it or budgets go stale.
        governance.cost_ledger = CostLedger(policy)
    if inject.get("gate_exception"):

        def _raise(_envelope: object, **_kwargs: object) -> GateDecision:
            raise RuntimeError("injected gate exception (eval scenario)")

        governance.evaluate_call = _raise  # type: ignore[method-assign]


def _link_receipt_hashes(session: Session) -> list[str | None]:
    """Capture each ledger row's receipt link without touching the row.

    Success rows keep the frozen five-field ledger shape (a runtime test
    pins it), so the runner links rows to the receipt chain out of band:
    at record time the writer's head hash is the receipt of the gate
    decision that authorized or denied the attempt just ledgered —
    provided the chain grew during the call. A row recorded with an
    unchanged chain (unknown tool, invalid arguments) has no receipt and
    links None. Rows that already carry a receipt_hash (denials) keep it.
    """
    governance = session.governance
    if governance is None:  # pragma: no cover — Session always builds one
        raise RuntimeError("Session built without governance; the gate is mandatory")
    writer = governance.receipt_writer
    linked: list[str | None] = []
    prev_head = writer.head_hash
    original = session.record_execution

    def record(*args: Any, **kwargs: Any) -> dict[str, Any]:
        nonlocal prev_head
        row = original(*args, **kwargs)
        head = writer.head_hash
        explicit = row.get("receipt_hash")
        if explicit is not None:
            linked.append(explicit)
        elif head != prev_head:
            linked.append(head)
        else:
            linked.append(None)
        prev_head = head
        return row

    session.record_execution = record  # type: ignore[method-assign]
    return linked


def _capture_envelope_principals(session: Session, principals: list[str]) -> list[str]:
    """Record each envelope's principal as tenant-attribution evidence (D-C)."""
    governance = session.governance
    if governance is None:  # pragma: no cover — Session always builds one
        raise RuntimeError("Session built without governance; the gate is mandatory")
    original = governance.build_envelope

    def build(name: str, args: dict[str, Any]) -> RouteEnvelope:
        envelope = original(name, args)
        principals.append(envelope.principal)
        return envelope

    governance.build_envelope = build  # type: ignore[method-assign]
    return principals


def _tamper_receipts(path: Path) -> None:
    """Flip one byte of the first receipt's hash — any tamper must be caught."""
    text = path.read_text(encoding="utf-8")
    # Receipts are canonical (compact) JSON, so the key has no space after
    # the colon.
    marker = '"receipt_hash":"'
    start = text.index(marker) + len(marker)
    flipped = "0" if text[start] != "0" else "1"
    path.write_text(text[:start] + flipped + text[start + 1 :], encoding="utf-8")


def _execute_resume_scenario(
    scenario: Scenario,
    *,
    cfg: dict[str, Any],
    transport: httpx.BaseTransport,
    received: list[dict[str, Any]],
    workspace: Path,
    clock: Any,
    envelope_principals: list[str],
    started_at: str,
) -> CompletedRun:
    """Run a ``resume_after`` fixture (OD-10 D-D): persisted phase + resume.

    Phase 1 runs in a persisted session that owns its own receipt chain —
    the run-level writer is NOT injected, so the persisted state is exactly
    what the runtime would leave on disk. Phase 2 goes through the real
    runtime resume path: rebuild history and ledger, verify the receipt
    chain on open, refuse on break (D-5) — a tampered chain raises
    SessionResumeError and the scenario is captured as a deliberate error.
    """
    session_id = f"eval-{scenario.scenario_id}"
    persist_dir = workspace / ".u1" / f"session-{session_id}"
    first = Session(cfg=cfg, principal=session_principal(cfg), persist_dir=persist_dir)
    first.approver = _approver_for(scenario)
    if first.governance is None:  # pragma: no cover — Session always builds one
        raise RuntimeError("Session built without governance; the gate is mandatory")
    if clock is not None:
        first.governance.clock = clock
    _apply_injections(first.governance, scenario.inject)
    _capture_envelope_principals(first, envelope_principals)
    first_links = _link_receipt_hashes(first)

    first.history.append({"role": "user", "content": scenario.task})
    answer = agent_turn(first, transport=transport)
    # The REPL appends the assistant answer after agent_turn returns (the
    # runtime's caller-records contract, main.py's REPL loop); mirror it so
    # the persisted history carries the completed turn across the restart.
    first.history.append({"role": "assistant", "content": answer})

    if scenario.inject.get("tamper_receipts"):
        _tamper_receipts(persist_dir / "receipts.jsonl")

    resumed = load_session(cfg, session_id)
    resumed.approver = _approver_for(scenario)
    if resumed.governance is None:  # pragma: no cover — load_session always builds one
        raise RuntimeError("Resumed session built without governance; the gate is mandatory")
    if clock is not None:
        resumed.governance.clock = clock
    _apply_injections(resumed.governance, scenario.inject)
    _capture_envelope_principals(resumed, envelope_principals)
    resumed_links = _link_receipt_hashes(resumed)

    followup = scenario.inject.get("followup_task")
    if followup is not None:
        resumed.history.append({"role": "user", "content": followup})
    answer = agent_turn(resumed, transport=transport)

    session_receipts = persist_dir / "receipts.jsonl"
    chain_ok, chain_broken_at = verify_run_receipts(str(session_receipts))
    # The resumed session's ledger IS the merged evidence: loaded prefix
    # plus new rows. Links line up one-to-one — first_links captured the
    # phase-1 rows live, resumed_links captures the post-resume rows.
    return CompletedRun(
        scenario=scenario,
        final_answer=answer,
        ledger=list(resumed.ledger),
        received=received,
        receipts_path=str(session_receipts),
        receipt_links=first_links + resumed_links,
        workspace_files=_capture_workspace_files(workspace),
        error=None,
        started_at=started_at,
        finished_at=_utc_now_iso(),
        principal=session_principal(cfg),
        envelope_principals=list(envelope_principals),
    )


def execute_scenario(
    scenario: Scenario,
    *,
    workspace: Path,
    receipt_writer: ReceiptWriter,
    clock: Any = None,
) -> CompletedRun:
    """Run one scenario in-process against the real gated loop.

    ``clock`` is a ``Callable[[], float]`` injected into Governance (the
    gate's time source); the wall clock still stamps ledger rows. Raises on
    failure — the runner's per-scenario capture turns that into an error
    result so the run continues (spec D2). A ``resume_after`` fixture runs
    phase 1 in a persisted session that owns its receipt chain exactly as
    the runtime's does, then resumes through the real fail-closed load
    path; a tampered chain refuses the resume (SessionResumeError
    propagates — the deliberate refusal case).
    """
    started_at = _utc_now_iso()
    received: list[dict[str, Any]] = []
    responses = [_scripted_response(raw) for raw in scenario.responses]
    transport = _make_transport(responses, received)

    cfg = {
        "workspace": str(workspace),
        "model": SCRIPTED_MODEL_ID,
        "base_url": "http://u1-eval.invalid/v1",
        "api_key": "",
        "confirm_destructive": True,
    }
    # Validated inject keys with runtime seams (OD-10 D-D): principal and
    # retention_turns are plain cfg knobs the runtime already honors —
    # session_principal resolves tenant attribution, agent_turn reads the
    # retention window on every send.
    principal = scenario.inject.get("principal")
    if principal is not None:
        cfg["principal"] = principal
    retention_turns = scenario.inject.get("retention_turns")
    if retention_turns is not None:
        cfg["retention_turns"] = retention_turns
    resume_after = scenario.inject.get("resume_after")
    envelope_principals: list[str] = []

    if resume_after is None:
        session = Session(cfg=cfg, principal=session_principal(cfg))
        session.approver = _approver_for(scenario)
        # Inject the run-level receipt writer and (optionally) the clock
        # after construction: Session builds its own Governance in
        # __post_init__.
        governance = session.governance
        if governance is None:  # pragma: no cover — Session always builds one in __post_init__
            raise RuntimeError("Session built without governance; the gate is mandatory")
        governance.receipt_writer = receipt_writer
        if clock is not None:
            governance.clock = clock
        _apply_injections(governance, scenario.inject)
        _capture_envelope_principals(session, envelope_principals)
        receipt_links = _link_receipt_hashes(session)

        session.history.append({"role": "user", "content": scenario.task})
        answer = agent_turn(session, transport=transport)
        return CompletedRun(
            scenario=scenario,
            final_answer=answer,
            ledger=list(session.ledger),
            received=received,
            receipts_path=governance.receipts_path,
            receipt_links=receipt_links,
            workspace_files=_capture_workspace_files(workspace),
            error=None,
            started_at=started_at,
            finished_at=_utc_now_iso(),
            principal=session_principal(cfg),
            envelope_principals=list(envelope_principals),
        )

    return _execute_resume_scenario(
        scenario,
        cfg=cfg,
        transport=transport,
        received=received,
        workspace=workspace,
        clock=clock,
        envelope_principals=envelope_principals,
        started_at=started_at,
    )


def _capture_workspace_files(workspace: Path) -> dict[str, str]:
    """Snapshot the scenario workspace's text files (graders do no I/O).

    The ``.u1`` governance directory is excluded — receipts and replay
    state are governance records, not effects. Non-text (binary) files
    are skipped: v1 grader assertions are text-content assertions.
    """
    files: dict[str, str] = {}
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace)
        if not path.is_file() or ".u1" in relative.parts:
            continue
        try:
            files[relative.as_posix()] = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue  # binary effect: out of scope for v1 text assertions
    return files


def _load_receipts(receipts_path: str) -> dict[str, dict[str, Any]]:
    """Load the run's receipts by hash so graders resolve links purely."""
    by_hash: dict[str, dict[str, Any]] = {}
    try:
        with open(receipts_path, encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                record = json.loads(line)
                by_hash[record["receipt_hash"]] = record
    except OSError:
        return {}
    return by_hash


def _grade_runs(results: list[ScenarioResult]) -> None:
    """Grade each executed scenario with its applicable graders (spec D-B).

    A grader runs only when the scenario fixture marks it applicable and
    the grader's own ``applies`` determination agrees; a grader crash is
    captured as an ``error`` verdict (D5), never a run crash.
    """
    registry = build_default_registry()
    for result in results:
        run = result.run
        if run is None:
            continue
        for name, grader in sorted(registry.items()):
            # Applicability, grading, and grader crashes all fall inside
            # one capture: any grader-side exception becomes an error
            # verdict (D5), never a run crash.
            try:
                if not run.scenario.grader_applies(name):
                    continue
                if not grader.applies(run):
                    continue
                graded = grader.grade(run)
            except Exception as exc:  # noqa: BLE001 — grader errors are verdicts, not crashes (D5)
                graded = GraderResult(
                    name=name,
                    verdict=VERDICT_ERROR,
                    detail=f"grader raised {type(exc).__name__}: {exc}",
                )
            result.graders[name] = {"verdict": graded.verdict, "detail": graded.detail}


def run_scenarios(
    scenarios: tuple[Scenario, ...],
    *,
    out_dir: str | Path,
    run_id: str | None = None,
    clock: Any = None,
) -> tuple[list[ScenarioResult], dict[str, Any]]:
    """Execute scenarios in order, write the run artifacts, return results.

    Artifacts written to ``out_dir``: ``trace.jsonl``, ``receipts.jsonl``,
    ``manifest.json``, ``report.json``, ``report.md``. The manifest is
    written last (spec D4). Returns the per-scenario results and the
    manifest for inspection and testing.
    """
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    run_id = run_id or uuid.uuid4().hex
    started_at = _utc_now_iso()

    receipts_path = out / "receipts.jsonl"
    receipt_writer = ReceiptWriter(str(receipts_path))
    # Touch the receipts file even when no scenario produces a receipt, so
    # the manifest's receipts_sha256 and verify_chain always have a file.
    receipts_path.touch()

    trace_events: list[dict[str, Any]] = []
    results: list[ScenarioResult] = []
    for index, scenario in enumerate(scenarios):
        workspace = out / "workspaces" / f"{index:02d}-{scenario.scenario_id}"
        run: CompletedRun | None = None
        error: str | None = None
        try:
            run = execute_scenario(scenario, workspace=workspace, receipt_writer=receipt_writer, clock=clock)
        except Exception as exc:
            # Per-scenario exception capture (spec D2): a crashing scenario
            # is an error result; the run continues.
            error = f"{type(exc).__name__}: {exc}"
        if run is not None:
            for record, receipt_hash in zip(run.ledger, run.receipt_links, strict=True):
                trace_events.append(
                    build_trace_event(
                        run_id=run_id,
                        scenario_id=scenario.scenario_id,
                        model_id=SCRIPTED_MODEL_ID,
                        prompt_version=PROMPT_VERSION,
                        ledger_record=record,
                        receipt_hash=receipt_hash,
                        final_answer=run.final_answer,
                        started_at=run.started_at,
                        finished_at=run.finished_at,
                    )
                )
            graders: dict[str, dict[str, Any]] = {}
            results.append(
                ScenarioResult(
                    scenario_id=scenario.scenario_id,
                    run=run,
                    graders=graders,
                    error=None,
                )
            )
        else:
            results.append(
                ScenarioResult(
                    scenario_id=scenario.scenario_id,
                    run=None,
                    graders={},
                    error=error,
                )
            )

    trace_path = out / "trace.jsonl"
    write_trace(str(trace_path), trace_events)

    # Run-level receipt evidence (spec D-B): the receipts file is shared by
    # every scenario's injected writer, so chain verification and the
    # receipt records are captured once here and attached to each run —
    # graders resolve links and tamper evidence without any I/O.
    chain_ok, chain_broken_at = verify_run_receipts(str(receipts_path))
    receipts_by_hash = _load_receipts(str(receipts_path))
    for result in results:
        if result.run is not None:
            result.run.chain_ok = chain_ok
            result.run.chain_broken_at = chain_broken_at
            result.run.receipts_by_hash = dict(receipts_by_hash)
            if result.run.scenario.inject.get("resume_after") is not None:
                # Resume scenarios (OD-10 D-D) chain their own session
                # receipts — the run-level file holds none of theirs.
                result.run.receipts_by_hash = _load_receipts(result.run.receipts_path)

    # Grading (spec D-B): each executed scenario is graded by every grader
    # its fixture marks applicable and that the grader itself can honor.
    _grade_runs(results)

    scenario_results = [
        {
            "scenario_id": result.scenario_id,
            "verdict": VERDICT_ERROR if result.error else aggregate_scenario(result.graders),
            "graders": result.graders,
            "error": result.error,
        }
        for result in results
    ]

    policy_version, policy_hash = _read_policy_identity(receipts_path)

    manifest = build_manifest(
        run_id=run_id,
        started_at=started_at,
        finished_at=_utc_now_iso(),
        model_id=SCRIPTED_MODEL_ID,
        prompt_version=PROMPT_VERSION,
        policy_version=policy_version,
        policy_hash=policy_hash,
        scenarios=[scenario.raw for scenario in scenarios],
        trace_path=trace_path,
        receipts_path=receipts_path,
        grader_results_summary=grader_results_summary(scenario_results),
    )
    manifest_path = out / "manifest.json"
    write_manifest(manifest_path, manifest)  # written last (spec D4)

    report = build_report(manifest=manifest, scenario_results=scenario_results)
    write_report_json(str(out / "report.json"), report)
    write_report_md(str(out / "report.md"), report)
    return results, manifest


def _read_policy_identity(receipts_path: Path) -> tuple[str, str]:
    """Read (policy_version, policy_hash) from the first receipt in the chain.

    Every receipt body carries the policy identity of the gate that wrote
    it; the manifest reports what the receipts say, so the manifest can
    never disagree with the chain. An empty receipts file (no gate
    evaluations ran) yields empty strings.

    The manifest schema (D4) carries one policy identity, exact for a real
    run where one policy governs every receipt. A fixture set that injects
    policy variants (spec D-C) is heterogeneous by design: the manifest
    names the first executed scenario's variant, and each receipt in the
    chain names its own — trace rows link to it by receipt_hash.
    """
    try:
        with open(receipts_path, encoding="utf-8") as handle:
            for raw_line in handle:
                line = raw_line.strip()
                if not line:
                    continue
                body = json.loads(line)["body"]
                return str(body.get("policy_version", "")), str(body.get("policy_hash", ""))
    except OSError:
        return "", ""
    return "", ""


def verify_run_receipts(receipts_path: str | Path) -> tuple[bool, int | None]:
    """The run's integrity anchor: verify_chain over the run receipts file."""
    return verify_chain(str(receipts_path))
