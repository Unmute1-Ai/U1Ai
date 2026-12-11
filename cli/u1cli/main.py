from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import typer
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table
from u1_companion.gate import DECISION_ALLOW, DECISION_DENY

from u1cli.governance import (
    GOVERNANCE_ERROR_TOKEN,
    GateDecision,
    Governance,
    build_policy_variant,
)
from u1cli.persistence import DEFAULT_RETENTION_TURNS, SessionResumeError, SessionStore
from u1cli.registry import UnknownToolError
from u1cli.session import Session
from u1cli.tenants import (
    BUILTIN_TENANTS,
    RESOLVED_ENV_FIELD,
    TenantConfigError,
    UnknownTenantError,
    apply_tenant,
    default_tenant_profile,
    load_tenant,
    tenant_config_path,
    tenant_name_problem,
    validate_tenant_profile,
)
from u1cli.tools import TOOL_REGISTRY, corpus_document_count, corpus_root
from u1cli.wire import build_payload, parse_response, tool_result_message, wire_for
from u1cli.workspace import console, workspace_root

app = typer.Typer(add_completion=False, no_args_is_help=False, help="U1AI terminal agent")

CONFIG_DIR = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "u1"
CONFIG_FILE = CONFIG_DIR / "config.json"
MAX_TOOL_STEPS = 8

DEFAULTS = {
    "base_url": os.environ.get("U1_BASE_URL", "http://127.0.0.1:11434/v1"),
    "api_key": os.environ.get("U1_API_KEY", ""),
    "model": os.environ.get("U1_MODEL", "qwen2.5-coder:7b"),
    "workspace": os.environ.get("U1_WORKSPACE", str(Path.cwd())),
    "confirm_destructive": True,
}

SYSTEM_PROMPT = """You are U1, the U1AI terminal agent.
Work like a capable coding teammate, not a chat toy.

Operating rules:
- Inspect before editing.
- Prefer the smallest correct change.
- Work only inside the configured workspace unless the user explicitly changes it.
- Use tools when needed and never claim a tool ran unless it actually did.
- When a question concerns organizational documents, policies, or procedures,
  search the tenant corpus with search_docs before answering, and answer only
  from what the corpus returns; cite the source file path for every claim
  drawn from it. If the corpus holds no answer, say so plainly.
- Explain results plainly and briefly.
- Do not expand authority because the model is more capable.
- Destructive or consequential shell actions require explicit human approval from the CLI.
- For multi-step work: inspect, plan briefly, execute, test, summarize.
"""


def load_config() -> dict[str, Any]:
    cfg = dict(DEFAULTS)
    cfg[RESOLVED_ENV_FIELD] = {}
    if CONFIG_FILE.exists():
        try:
            cfg.update(json.loads(CONFIG_FILE.read_text(encoding="utf-8")))
        except (OSError, json.JSONDecodeError) as exc:
            console.print(f"[red]Cannot read config file {CONFIG_FILE}: {exc}[/red]")
            raise SystemExit(1) from None
    if os.environ.get("U1_BASE_URL"):
        cfg["base_url"] = os.environ["U1_BASE_URL"]
    if os.environ.get("U1_API_KEY"):
        cfg["api_key"] = os.environ["U1_API_KEY"]
        # Provenance (OD-16 D-A): this value was resolved from the
        # environment, so it must never be written back to plaintext config.
        cfg[RESOLVED_ENV_FIELD]["api_key"] = "U1_API_KEY"
    if os.environ.get("U1_MODEL"):
        cfg["model"] = os.environ["U1_MODEL"]
    if os.environ.get("U1_WORKSPACE"):
        cfg["workspace"] = os.environ["U1_WORKSPACE"]
    return cfg


def persistable_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Config as it may be written to disk: resolved secrets omitted (OD-16 D-A).

    A secret value that arrived via resolution (U1_* env or tenant
    ``api_key_env`` injection) is recorded under ``RESOLVED_ENV_FIELD`` and
    is dropped here, so the next load re-resolves it from its source.
    Operator-typed literal values carry no marker and are kept.
    """
    out = {key: value for key, value in cfg.items() if key != RESOLVED_ENV_FIELD}
    for field in cfg.get(RESOLVED_ENV_FIELD, {}):
        out.pop(field, None)
    return out


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(persistable_config(cfg), indent=2), encoding="utf-8")


def resolve_config(tenant_name: str | None = None) -> dict[str, Any]:
    """Config with the tenant layer applied: env > tenant > global > defaults.

    ``load_config`` has produced defaults → global → env; the tenant record
    (named by the flag or U1_TENANT) layers between env and global. Every
    tenant failure is fail-closed at startup (OD-10 D-C): an unknown name,
    an unknown field, or an unknown policy variant exits with a clear error
    before any session exists.
    """
    if tenant_name is None:
        tenant_name = os.environ.get("U1_TENANT")
    cfg = load_config()
    if tenant_name is None:
        return cfg
    try:
        tenant = load_tenant(CONFIG_DIR, tenant_name)
        # Fail closed before any state exists if the tenant names a policy
        # variant the code-embedded table does not have.
        build_policy_variant(tenant.get("policy_variant"))
        return apply_tenant(cfg, tenant, tenant_name)
    except (UnknownTenantError, TenantConfigError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None


def session_principal(cfg: dict[str, Any]) -> str:
    """The principal a session in this config acts for (tenant attribution)."""
    return str(cfg.get("principal", "u1-local"))


def _resolved_tenant(ctx: typer.Context, explicit: str | None) -> str | None:
    """The effective tenant: subcommand flag, root-level flag, or U1_TENANT.

    Click parses ``u1 --tenant staff doctor`` into the root callback, which
    stashes the name in ``ctx.obj`` — without this, a root-level flag would
    be silently dropped and the subcommand would run tenant-less (fail-open
    UX). The subcommand's own flag wins; the environment is the last resort.
    """
    if explicit is not None:
        return explicit
    parent_obj = ctx.parent.obj if ctx.parent is not None else None
    if isinstance(parent_obj, dict) and parent_obj.get("tenant") is not None:
        return str(parent_obj["tenant"])
    return os.environ.get("U1_TENANT")


def tool_schemas() -> list[dict[str, Any]]:
    return TOOL_REGISTRY.schemas()


DENIED_MESSAGE = "DENIED by user. Command was not executed."


def describe_action(name: str, args: dict[str, Any]) -> str:
    """Human-readable description of a pending tool action, for the approver."""
    if name == "shell_exec":
        return str(args.get("command", ""))
    return f"{name} {json.dumps(args, ensure_ascii=False)}"


def _replay_denial(session: Session, name: str, args: dict[str, Any], token: str, start: float) -> str:
    """Fixed-token replay denial to the model; the effect is not re-run."""
    text = f"DENIED by policy: {token}"
    session.record_execution(
        name,
        args,
        outcome=text,
        duration_ms=(time.monotonic() - start) * 1000,
        gate_decision=DECISION_DENY,
        gate_reason=token,
        receipt_hash=session.governance.last_receipt_hash,
    )
    return text


def _run_effect(session: Session, name: str, args: dict[str, Any], gov: Governance, start: float) -> str:
    """Execute one reserved effect, then confirm it and ledger the outcome.

    The consume reservation precedes this call (spec D7); the confirm
    follows the effect, and cost is realized only for effects that ran.
    """
    try:
        result = TOOL_REGISTRY.execute(name, args, session)
    except Exception as exc:  # noqa: BLE001 — tool failures are results, not crashes (pyproject rationale)
        # An exception means the effect's outcome is unknown (it may have
        # half-run): the reservation stays pending, so a retry of the same
        # effect is refused rather than silently re-executed.
        result = f"ERROR: {exc}"
    else:
        gov.record_effect()
        if gov.is_effectful(name):
            gov.confirm_effect(name, args)
    session.record_execution(name, args, outcome=result, duration_ms=(time.monotonic() - start) * 1000)
    return result


def _policy_denial(session: Session, name: str, args: dict[str, Any], decision: GateDecision, start: float) -> str:
    """Fixed-token denial to the model; the full decision lives in the
    ledger row and the receipt chain, never in model-facing text."""
    text = f"DENIED by policy: {decision.reason}"
    session.record_execution(
        name,
        args,
        outcome=text,
        duration_ms=(time.monotonic() - start) * 1000,
        gate_decision=DECISION_DENY,
        gate_reason=decision.reason,
        receipt_hash=session.governance.last_receipt_hash,
    )
    return text


def _governance_error(session: Session, name: str, args: dict[str, Any], start: float, exc: Exception) -> str:
    """Fail closed (spec D2): a gate-side failure is a ledgered
    governance_error denial, never an "ERROR:" string a model could retry
    through. The operator sees the exception; the model sees the token."""
    console.print(f"[red]gate failure on {name}: {exc!r}[/red]")
    try:
        receipt_hash = session.governance.write_governance_error_receipt()
    except OSError as receipt_exc:
        console.print(f"[red]governance receipt could not be written: {receipt_exc!r}[/red]")
        receipt_hash = None
    text = f"DENIED by policy: {GOVERNANCE_ERROR_TOKEN}"
    session.record_execution(
        name,
        args,
        outcome=text,
        duration_ms=(time.monotonic() - start) * 1000,
        gate_decision=DECISION_DENY,
        gate_reason=GOVERNANCE_ERROR_TOKEN,
        receipt_hash=receipt_hash,
    )
    return text


def execute_tool(session: Session, name: str, args: dict[str, Any]) -> str:
    """Single choke point for every tool effect: U1Si-Q gate + approval + ledger.

    Models interpret; U1Si-Q governs. The pre-effect gate evaluates every
    call before the human is consulted and before anything executes; a
    deterministic denial cannot be lifted by any model output, and human
    approval enters only through the consent service as a token bound to
    the exact executed bytes. Approved, denied, failed, or unknown — every
    attempt is recorded in the session ledger.
    """
    try:
        tool = TOOL_REGISTRY.lookup(name)
    except UnknownToolError:
        session.record_execution(name, args, outcome=f"unknown tool: {name}", duration_ms=0.0)
        return f"ERROR: unknown tool: {name}"

    start = time.monotonic()
    gov = session.governance
    # The envelope is built once and reused for the consent re-evaluation,
    # so the token binds the exact bytes that execute. Deterministic gate
    # checks run before the human is bothered (gate ordering doctrine).
    try:
        envelope = gov.build_envelope(name, args)
        decision = gov.evaluate_call(envelope)
    except Exception as exc:
        return _governance_error(session, name, args, start, exc)

    if not decision.allowed:
        return _policy_denial(session, name, args, decision, start)

    # Approval boundary: is_dangerous is a prompt-eligibility heuristic
    # only — the gate and policy above are the authority.
    if tool.is_dangerous(args) and session.cfg.get("confirm_destructive", True):
        if not session.approve(describe_action(name, args)):
            # Human said no: no token issued, no nonce burned. The
            # pre-approval ALLOW receipt stands as evidence the gate ran.
            session.record_execution(
                name,
                args,
                outcome="denied by user",
                duration_ms=(time.monotonic() - start) * 1000,
                gate_decision=DECISION_ALLOW,
                gate_reason=None,
                receipt_hash=gov.last_receipt_hash,
            )
            return DENIED_MESSAGE
        try:
            token = gov.issue_consent(decision.envelope_hash)
            decision = gov.evaluate_call(envelope, consent_token=token)
        except Exception as exc:
            return _governance_error(session, name, args, start, exc)
        if not decision.allowed:
            return _policy_denial(session, name, args, decision, start)

    # At-most-once: the effect's single execution is reserved before it
    # runs and confirmed after (spec D7). Read-only tools skip this I/O.
    if gov.is_effectful(name):
        try:
            denied_token = gov.consume_effect(name, args)
        except Exception as exc:
            return _governance_error(session, name, args, start, exc)
        if denied_token is not None:
            return _replay_denial(session, name, args, denied_token, start)

    return _run_effect(session, name, args, gov, start)


def endpoint(cfg: dict[str, Any]) -> str:
    return cfg["base_url"].rstrip("/") + "/chat/completions"


def headers(cfg: dict[str, Any]) -> dict[str, str]:
    h = {"Content-Type": "application/json"}
    if cfg.get("api_key"):
        h["Authorization"] = f"Bearer {cfg['api_key']}"
    return h


def agent_turn(session: Session, transport: httpx.BaseTransport | None = None) -> str:
    """Drive one agentic turn. transport is injectable so tests run offline."""
    cfg = session.cfg
    history = session.history
    wire = wire_for(cfg)
    url = cfg["base_url"].rstrip("/") + ("/api/chat" if wire == "ollama" else "/chat/completions")
    keep_turns = int(cfg.get("retention_turns", DEFAULT_RETENTION_TURNS))
    for _ in range(MAX_TOOL_STEPS):
        payload = build_payload(cfg, history, wire, SYSTEM_PROMPT, keep_turns=keep_turns)
        try:
            with httpx.Client(timeout=120, transport=transport) as client:
                r = client.post(url, headers=headers(cfg), json=payload)
                r.raise_for_status()
                data = r.json()
        except Exception as exc:
            return f"Connection error: {exc}\nCheck `u1 doctor` and your U1_BASE_URL / U1_MODEL settings."

        content, tool_calls = parse_response(data, wire)
        if not tool_calls:
            return (content or "").strip()

        history.append({"role": "assistant", "content": content, "tool_calls": tool_calls})
        for call in tool_calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
                if not isinstance(args, dict):
                    raise ValueError("expected a JSON object")
            except (json.JSONDecodeError, ValueError) as exc:
                # Structured error to the model instead of silently treating
                # the call as argument-less; the attempt is still ledgered.
                error = f"ERROR: invalid JSON arguments for tool '{name}': {exc}"
                console.print(f"[cyan]tool[/cyan] {name} [dim]invalid arguments[/dim]")
                session.record_execution(name, raw_args, outcome=error, duration_ms=0.0)
                history.append(tool_result_message(call.get("id", ""), error, wire))
                continue
            console.print(f"[cyan]tool[/cyan] {name} [dim]{json.dumps(args, ensure_ascii=False)[:240]}[/dim]")
            result = execute_tool(session, name, args)
            history.append(tool_result_message(call.get("id", ""), result, wire))
    return "Stopped after the maximum tool-step budget. Review the current state before continuing."


def new_session(cfg: dict[str, Any]) -> Session:
    """A new live session that persists into its governed session directory.

    The id is minted here so ``persist_dir`` is the directory Governance
    already creates — workspace ``.u1/session-<id>`` — and history, ledger,
    receipts, nonces, and replay state share it. This is the harness's
    runner pattern (evalharness/u1_eval/runner.py), applied to the live
    paths so the run book's resume promise is true (OD-16 D-A).
    """
    session_id = uuid.uuid4().hex
    persist_dir = workspace_root(cfg) / ".u1" / f"session-{session_id}"
    return Session(cfg=cfg, principal=session_principal(cfg), persist_dir=persist_dir)


def load_session(cfg: dict[str, Any], session_id: str) -> Session:
    """Resume a persisted session by id, fail-closed (OD-10 D-B).

    Rebuilds history and ledger from the session directory and verifies the
    receipt chain on open; a missing, tampered, or unreadable chain refuses
    the resume before any state is used. Resumed ledger rows carry
    ``receipt_hash`` (D-6) so row→receipt linkage resolves across restarts.
    """
    session_dir = Path(workspace_root(cfg)) / ".u1" / f"session-{session_id}"
    if not session_dir.is_dir():
        raise SystemExit(f"session not found: {session_id} (under {session_dir.parent})")
    store = SessionStore(session_dir)
    session = Session(
        cfg=cfg,
        history=store.load_history(),
        ledger=store.load_ledger(),
        persist_dir=session_dir,
        principal=session_principal(cfg),
        governance=Governance(cfg, principal=session_principal(cfg), session_id=session_id, resume=True),
    )
    for row in session.ledger:
        row.setdefault("receipt_hash", session.governance.last_receipt_hash)
    return session


def banner(cfg: dict[str, Any]) -> None:
    table = Table.grid(padding=(0, 2))
    table.add_row("[bold cyan]U1AI TERMINAL[/bold cyan]", "[dim]authority before autonomy[/dim]")
    table.add_row("tenant", str(cfg.get("tenant", "(none)")))
    table.add_row("workspace", str(workspace_root(cfg)))
    table.add_row("principal", session_principal(cfg))
    table.add_row("model", str(cfg["model"]))
    table.add_row("endpoint", str(cfg["base_url"]))
    console.print(Panel(table, border_style="cyan"))


@app.command()
def configure(
    base_url: str = typer.Option(None, help="OpenAI-compatible base URL, ending in /v1"),
    model: str = typer.Option(None, help="Model / agent ID"),
    workspace: str = typer.Option(None, help="Default workspace path"),
    api_key: str = typer.Option(None, help="API key; prefer U1_API_KEY env var for shared machines"),
):
    """Persist U1 CLI settings."""
    cfg = load_config()
    if base_url is not None:
        cfg["base_url"] = base_url
    if model is not None:
        cfg["model"] = model
    if workspace is not None:
        cfg["workspace"] = str(Path(workspace).expanduser().resolve())
    if api_key is not None:
        # An operator-typed literal this run: provenance flips from
        # resolved to literal, so it is persisted like any other setting.
        cfg["api_key"] = api_key
        cfg.setdefault(RESOLVED_ENV_FIELD, {}).pop("api_key", None)
    save_config(cfg)
    console.print(f"[green]Saved[/green] {CONFIG_FILE}")


def _tenant_table_row(config_dir: Path, name: str) -> dict[str, str]:
    """One read-only list row: effective record plus where it came from.

    An unreadable profile is surfaced in the row, not swallowed — the
    operator needs the failure to fix the file.
    """
    builtin = name in BUILTIN_TENANTS
    path = tenant_config_path(config_dir, name)
    if not path.exists():
        record = dict(BUILTIN_TENANTS[name])
        source = "built-in"
    else:
        try:
            record = load_tenant(config_dir, name)
        except TenantConfigError as exc:
            return {
                "tenant": name,
                "principal": "-",
                "corpus_root": "-",
                "policy_variant": "-",
                "source": f"profile (INVALID: {exc})",
            }
        source = "built-in + profile override" if builtin else "profile"
    return {
        "tenant": name,
        "principal": str(record.get("principal", "(global default)")),
        "corpus_root": str(record.get("corpus_root", "(global default)")),
        "policy_variant": str(record.get("policy_variant", "(global default)")),
        "source": source,
    }


tenant_app = typer.Typer(help="Manage tenant profiles (read-only list, fail-closed init)")
app.add_typer(tenant_app, name="tenant")


@tenant_app.command("list")
def tenant_list() -> None:
    """List built-in tenants and profile-configured overrides. Read-only."""
    names = sorted(set(BUILTIN_TENANTS) | {p.stem for p in (CONFIG_DIR / "tenants").glob("*.json")})
    table = Table(box=None)
    for column in ("tenant", "principal", "corpus_root", "policy_variant", "source"):
        table.add_column(column)
    for name in names:
        row = _tenant_table_row(CONFIG_DIR, name)
        style = "cyan" if row["source"].startswith("built-in") else ""
        table.add_row(*row.values(), style=style)
    console.print(table)


@tenant_app.command("init")
def tenant_init(  # noqa: PLR0913,PLR0917 — the nine profile fields ARE the spec'd flag surface
    name: str = typer.Argument(..., help="Tenant name (letters, digits, '-', '_')"),
    principal: str | None = typer.Option(None, "--principal", help="Principal every session attributes to"),
    corpus: str | None = typer.Option(None, "--corpus-root", help="Corpus root, workspace-relative"),
    workspace: str | None = typer.Option(None, "--workspace-root", help="Absolute workspace root (always pin it)"),
    model: str | None = typer.Option(None, "--model", help="Model / agent ID"),
    base_url: str | None = typer.Option(None, "--base-url", help="OpenAI-compatible base URL, ending in /v1"),
    api_key_env: str | None = typer.Option(None, "--api-key-env", help="Env var holding the model API key"),
    policy_variant: str | None = typer.Option(None, "--policy-variant", help="Named policy variant (default)"),
    approver: str | None = typer.Option(None, "--approver-id", help="Approver id recorded on consent grants"),
    retention: int | None = typer.Option(None, "--retention-n", help="Conversation turns retained per request"),
    force: bool = typer.Option(False, "--force", help="Overwrite an existing profile"),
):
    """Scaffold a tenant profile — non-interactive, fail-closed."""
    problem = tenant_name_problem(name)
    if problem is not None:
        console.print(f"[red]{problem}[/red]")
        raise SystemExit(1)
    path = tenant_config_path(CONFIG_DIR, name)
    if path.exists() and not force:
        console.print(f"[red]refusing to overwrite existing tenant profile {path} (use --force)[/red]")
        raise SystemExit(1)
    profile = default_tenant_profile(
        base_url=base_url if base_url is not None else str(DEFAULTS["base_url"]),
        model=model if model is not None else str(DEFAULTS["model"]),
        workspace=workspace if workspace is not None else str(Path.cwd()),
        retention_n=retention if retention is not None else DEFAULT_RETENTION_TURNS,
    )
    for field, value in (
        ("principal", principal),
        ("corpus_root", corpus),
        ("workspace_root", workspace),
        ("base_url", base_url),
        ("model", model),
        ("api_key_env", api_key_env),
        ("approver_id", approver),
        ("policy_variant", policy_variant),
        ("retention_n", retention),
    ):
        if value is not None:
            profile[field] = value
    try:
        # The same field checks loading applies, then the same policy-variant
        # check resolve_config applies: a profile init writes cannot fail to
        # load or to resolve.
        validate_tenant_profile(profile, str(path))
        build_policy_variant(profile["policy_variant"])
    except (TenantConfigError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise SystemExit(1) from None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(profile, indent=2) + "\n", encoding="utf-8")
    console.print(f"[green]Tenant profile written:[/green] {path}")
    corpus_target = profile["workspace_root"].rstrip("/") + "/" + profile["corpus_root"]
    console.print(
        "Next steps:\n"
        f"  1. Seed the corpus: copy .md or .txt files into {corpus_target} (300-file cap)\n"
        f"  2. Acceptance check: u1 doctor --tenant {name} --strict\n"
        f'  3. First session: u1 run --tenant {name} "your question"'
    )


@app.command()
def doctor(
    ctx: typer.Context,
    tenant: str = typer.Option(None, "--tenant", help="Select a tenant profile (or U1_TENANT)"),
    strict: bool = typer.Option(False, "--strict", help="Exit non-zero when the corpus root is empty or missing"),
):
    """Check workspace and model endpoint health."""
    cfg = resolve_config(_resolved_tenant(ctx, tenant))
    banner(cfg)
    root = workspace_root(cfg)
    console.print(f"workspace exists: {'[green]yes[/green]' if root.exists() else '[red]no[/red]'}")
    # Tenant report (OD-10 D-C): what a session in this config would carry —
    # corpus reach, where governed state lands, and the policy version and
    # hash that will name every receipt.
    corpus = corpus_root(cfg)
    count = corpus_document_count(cfg)
    console.print(f"tenant: {cfg.get('tenant', '(none)')}")
    console.print(f"corpus: {corpus} ({count} document(s))")
    if count == 0:
        # OD-14 D-A: an empty corpus means search_docs can never ground an
        # answer — always say so; --strict makes it the onboarding gate.
        message = f"corpus root is empty or missing: {corpus} — search_docs has nothing to retrieve"
        if strict:
            console.print(f"[red]{message}[/red]")
            raise SystemExit(1)
        console.print(f"[yellow]warning: {message}[/yellow]")
    console.print(f"sessions dir: {root / '.u1'}")
    policy = build_policy_variant(cfg.get("policy_variant"))
    console.print(f"policy: {policy.version}")
    console.print(f"policy hash: sha256:{policy.policy_hash}")
    try:
        with httpx.Client(timeout=8) as client:
            r = client.get(cfg["base_url"].rstrip("/") + "/models", headers=headers(cfg))
        console.print(f"endpoint: [green]{r.status_code}[/green]")
    except Exception as exc:
        console.print(f"endpoint: [red]unreachable[/red] {exc}")


@app.command()
def run(
    ctx: typer.Context,
    task: str = typer.Argument(..., help="One-shot natural-language task"),
    tenant: str = typer.Option(None, "--tenant", help="Select a tenant profile (or U1_TENANT)"),
):
    """Run one natural-language agent task."""
    cfg = resolve_config(_resolved_tenant(ctx, tenant))
    root = workspace_root(cfg)
    root.mkdir(parents=True, exist_ok=True)
    session = new_session(cfg)
    session.history.append({"role": "user", "content": task})
    answer = agent_turn(session)
    console.print(Markdown(answer or "(no response)"))


def _repl_session(cfg: dict[str, Any], session_id: str | None) -> Session:
    """The REPL's session: resumed from disk when an id is named, else new."""
    if session_id is not None:
        try:
            session = load_session(cfg, session_id)
        except SessionResumeError as exc:
            console.print(f"[red]refusing to resume session {session_id}: {exc}[/red]")
            raise SystemExit(1) from None
        console.print(f"[green]resumed session[/green] {session_id}")
        return session
    session = new_session(cfg)
    console.print(f"[dim]session[/dim] {session.governance.session_id}")
    return session


@app.callback(invoke_without_command=True)
def main(
    ctx: typer.Context,
    session_id: str = typer.Option(None, "--session", help="Resume a persisted session by id"),
    tenant: str = typer.Option(None, "--tenant", help="Select a tenant profile (or U1_TENANT)"),
):
    """Start the interactive U1 terminal when no subcommand is given."""
    if ctx.invoked_subcommand is not None:
        # Root-level --tenant flows to the subcommand via ctx.obj (see
        # _resolved_tenant); the subcommand resolves and fails closed itself.
        ctx.obj = {"tenant": tenant}
        return
    cfg = resolve_config(_resolved_tenant(ctx, tenant))
    root = workspace_root(cfg)
    root.mkdir(parents=True, exist_ok=True)
    if session_id is None and os.environ.get("U1_SESSION"):
        session_id = os.environ["U1_SESSION"]
    session = _repl_session(cfg, session_id)
    banner(cfg)
    console.print("[dim]Commands: /help /clear /status /shell <cmd> /workspace <path> /model <id> /quit[/dim]\n")
    while True:
        try:
            text = console.input("[bold cyan]u1 › [/bold cyan]").strip()
        except (EOFError, KeyboardInterrupt):
            console.print()
            break
        if not text:
            continue
        if text in {"/quit", "/exit", "exit", "quit"}:
            break
        if text == "/help":
            console.print(
                "/clear  reset conversation\n"
                "/status show config\n"
                "/shell <cmd> run local shell\n"
                "/workspace <path> change workspace\n"
                "/model <id> change model\n"
                "/quit exit"
            )
            continue
        if text == "/clear":
            session.history.clear()
            console.print("[green]conversation cleared[/green]")
            continue
        if text == "/status":
            banner(session.cfg)
            continue
        if text.startswith("/shell "):
            console.print(execute_tool(session, "shell_exec", {"command": text[7:].strip()}))
            continue
        if text.startswith("/workspace "):
            session.cfg["workspace"] = str(Path(text[11:].strip()).expanduser().resolve())
            workspace_root(session.cfg).mkdir(parents=True, exist_ok=True)
            save_config(session.cfg)
            console.print(f"workspace → {session.cfg['workspace']}")
            continue
        if text.startswith("/model "):
            session.cfg["model"] = text[7:].strip()
            save_config(session.cfg)
            console.print(f"model → {session.cfg['model']}")
            continue

        session.history.append({"role": "user", "content": text})
        answer = agent_turn(session)
        session.history.append({"role": "assistant", "content": answer})
        console.print(Markdown(answer or "(no response)"))
        console.print()


if __name__ == "__main__":
    app()
