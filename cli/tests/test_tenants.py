"""Tenant profiles and CLI integration (OD-10 D-C).

A tenant is a named record selecting existing knobs: profile file under
~/.config/u1/tenants/, merge order env > tenant > global > defaults,
staff as the shipped default tenant, fail-closed on unknown names, fields,
and policy variants. No tenant concept leaks below the CLI: the companion
suite is untouched by construction.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner
from u1_companion.receipts import verify_chain

from u1cli import main as cli_main
from u1cli.governance import build_policy_variant, build_tool_policy
from u1cli.main import app, resolve_config, session_principal
from u1cli.session import Session
from u1cli.tenants import (
    BUILTIN_TENANTS,
    UnknownTenantError,
    apply_tenant,
    load_tenant,
    tenant_config_path,
)
from u1cli.tools import TOOL_REGISTRY, corpus_document_count, corpus_root

runner = CliRunner()

STAFF_DOC = "Remote-work policy: staff may work remotely up to three days per week.\n"
OTHER_DOC = "Pilot onboarding playbook for partner nonprofits.\n"


@pytest.fixture
def config_dir(tmp_path, monkeypatch) -> Path:
    """A private config dir wired into the CLI module's module constants."""
    cfg_dir = tmp_path / "config"
    monkeypatch.setattr(cli_main, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cli_main, "CONFIG_FILE", cfg_dir / "config.json")
    for var in ("U1_BASE_URL", "U1_API_KEY", "U1_MODEL", "U1_WORKSPACE", "U1_TENANT"):
        monkeypatch.delenv(var, raising=False)
    return cfg_dir


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("U1_WORKSPACE", str(ws))
    return ws


def write_profile(config_dir: Path, name: str, data: dict) -> Path:
    path = tenant_config_path(config_dir, name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_doc(workspace: Path, rel: str, text: str) -> Path:
    path = workspace / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# --- the shipped staff tenant ---


def test_staff_tenant_loads_without_profile_file(config_dir):
    assert load_tenant(config_dir, "staff") == BUILTIN_TENANTS["staff"]


def test_staff_tenant_profile_file_overrides_builtin(config_dir):
    write_profile(config_dir, "staff", {"principal": "staff-override"})
    loaded = load_tenant(config_dir, "staff")
    assert loaded["principal"] == "staff-override"
    # The rest of the built-in record is not resurrected: the file is the profile.
    assert "corpus_root" not in loaded


# --- fail-closed selection ---


def test_unknown_tenant_fails_closed(config_dir):
    with pytest.raises(SystemExit) as exc:
        resolve_config("nobody")
    assert exc.value.code == 1


def test_unknown_tenant_cli_exits_with_clear_error(config_dir, workspace):
    result = runner.invoke(app, ["--tenant", "nobody", "run", "hello"])
    assert result.exit_code == 1
    assert "unknown tenant" in result.output


def test_tenant_name_never_reaches_the_filesystem_unsanitized(config_dir):
    for bad in ("../escape", ".hidden", "", "a/b"):
        with pytest.raises(UnknownTenantError):
            load_tenant(config_dir, bad)


def test_unknown_tenant_field_rejected_not_ignored(config_dir):
    write_profile(config_dir, "acme", {"princippal": "typo"})
    with pytest.raises(SystemExit) as exc:
        resolve_config("acme")
    assert exc.value.code == 1


def test_bad_retention_n_rejected(config_dir):
    write_profile(config_dir, "acme", {"retention_n": 0})
    with pytest.raises(SystemExit):
        resolve_config("acme")


def test_unknown_policy_variant_fails_closed(config_dir):
    write_profile(config_dir, "acme", {"policy_variant": "lets-allow-everything"})
    with pytest.raises(SystemExit):
        resolve_config("acme")


def test_unknown_policy_variant_raises_in_governance_table():
    with pytest.raises(ValueError, match="unknown policy variant"):
        build_policy_variant("lets-allow-everything")
    # The default variant is the code-embedded tool policy.
    assert build_policy_variant(None).policy_hash == build_tool_policy().policy_hash
    assert build_policy_variant("default").policy_hash == build_tool_policy().policy_hash


# --- merge order: env > tenant > global > defaults ---


def test_merge_order_env_beats_tenant_beats_global(config_dir, monkeypatch):
    cli_main.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli_main.CONFIG_FILE.write_text(
        json.dumps({"base_url": "http://global", "model": "global-model"}), encoding="utf-8"
    )
    write_profile(
        config_dir,
        "acme",
        {
            "base_url": "http://tenant",
            "model": "tenant-model",
            "principal": "acme",
            "retention_n": 7,
        },
    )
    monkeypatch.setenv("U1_BASE_URL", "http://env")
    cfg = resolve_config("acme")
    assert cfg["base_url"] == "http://env"  # env beats tenant
    assert cfg["model"] == "tenant-model"  # tenant beats global
    assert cfg["retention_turns"] == 7  # tenant over default


def test_merge_order_tenant_beats_global_no_env(config_dir):
    cli_main.CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    cli_main.CONFIG_FILE.write_text(json.dumps({"model": "global-model"}), encoding="utf-8")
    write_profile(config_dir, "acme", {"model": "tenant-model"})
    assert resolve_config("acme")["model"] == "tenant-model"


def test_untouched_config_without_tenant_is_unchanged(config_dir):
    # No --tenant, no U1_TENANT: exactly the pre-D-C config path.
    cfg = resolve_config()
    assert "tenant" not in cfg
    assert "principal" not in cfg


def test_u1_tenant_env_selects_tenant(config_dir, monkeypatch):
    monkeypatch.setenv("U1_TENANT", "staff")
    assert resolve_config()["tenant"] == "staff"


def test_api_key_env_names_the_key_variable(config_dir, monkeypatch):
    write_profile(config_dir, "acme", {"api_key_env": "ACME_KEY", "base_url": "http://tenant"})
    monkeypatch.setenv("ACME_KEY", "sk-acme")
    assert resolve_config("acme")["api_key"] == "sk-acme"
    # U1_API_KEY beats the tenant-named variable (env > tenant).
    monkeypatch.setenv("U1_API_KEY", "sk-explicit")
    assert resolve_config("acme")["api_key"] == "sk-explicit"


# --- identity: principal attribution with no schema change ---


def test_staff_session_attributions(config_dir, workspace):
    cfg = resolve_config("staff")
    session = Session(cfg=cfg, principal=session_principal(cfg))
    assert session.principal == "staff"
    assert session.governance.principal == "staff"
    envelope = session.governance.build_envelope("search_docs", {"query": "x"})
    assert envelope.principal == "staff"


def test_tenant_approver_id_reaches_governance(config_dir):
    write_profile(config_dir, "acme", {"approver_id": "acme-human", "principal": "acme"})
    cfg = resolve_config("acme")
    session = Session(cfg=cfg, principal=session_principal(cfg))
    assert session.governance.approver_id == "acme-human"
    token = session.governance.issue_consent("0" * 64)
    assert token.approver_id == "acme-human"


# --- staff tenant end-to-end: gated retrieval attributed to staff ---


def test_staff_tenant_e2e_receipts_name_staff_principal(
    config_dir, workspace, make_transport, tool_call_response, content_response
):
    write_doc(workspace, "corpus/staff/handbook.md", STAFF_DOC)
    write_doc(workspace, "corpus/pilot/partner.md", OTHER_DOC)
    cfg = resolve_config("staff")
    assert cfg["corpus_root"] == "corpus/staff"
    session = Session(cfg=cfg, principal=session_principal(cfg))
    transport = make_transport(
        [
            tool_call_response("c1", "search_docs", json.dumps({"query": "remote work"})),
            content_response("Per the handbook, three days per week."),
        ]
    )

    answer = cli_main.agent_turn(session, transport=transport)

    assert "handbook" in answer.lower() or answer  # the loop completed
    # The governed effect is attributed to staff and confined to its corpus.
    assert session.governance.last_envelope is not None
    assert session.governance.last_envelope.principal == "staff"
    search_row = next(row for row in session.ledger if row["tool"] == "search_docs")
    assert "corpus/staff" in search_row["outcome"]
    assert "corpus/pilot" not in search_row["outcome"]
    # The ALLOW receipt for that effect binds the staff envelope byte-for-byte:
    # the principal is inside the envelope hash, so the receipt names it.
    assert verify_chain(session.governance.receipts_path)
    with open(session.governance.receipts_path, encoding="utf-8") as handle:
        bodies = [json.loads(line)["body"] for line in handle if line.strip()]
    doc_search_receipts = [b for b in bodies if b["content_class"] == "doc_search"]
    assert len(doc_search_receipts) == 1
    assert doc_search_receipts[0]["envelope_hash"] == session.governance.last_envelope.envelope_hash
    assert doc_search_receipts[0]["decision"] == "ALLOW"
    assert doc_search_receipts[0]["policy_version"] == "u1-runtime-tool-policy/v2"


# --- tenant corpus isolation ---


def _tenant_session(config_dir, workspace, name, corpus):
    write_profile(config_dir, name, {"corpus_root": corpus, "principal": name})
    cfg = resolve_config(name)
    return Session(cfg=cfg, principal=session_principal(cfg))


def test_tenant_corpus_invisible_across_tenants(config_dir, workspace):
    write_doc(workspace, "corpus/alpha/alpha-doc.md", "Alpha secret onboarding steps.\n")
    write_doc(workspace, "corpus/beta/beta-doc.md", "Beta confidential roadmap notes.\n")
    alpha = _tenant_session(config_dir, workspace, "alpha", "corpus/alpha")
    beta = _tenant_session(config_dir, workspace, "beta", "corpus/beta")

    alpha_seen = TOOL_REGISTRY.execute("search_docs", {"query": "onboarding"}, alpha)
    assert "corpus/alpha" in alpha_seen
    beta_seen = TOOL_REGISTRY.execute("search_docs", {"query": "onboarding"}, beta)
    assert "ERROR" in beta_seen or "0 document(s)" in beta_seen

    # Tenant A cannot reach tenant B's corpus even by naming it; the
    # escape attempt raises (fail closed) rather than returning results.
    with pytest.raises(ValueError, match="escapes corpus"):
        TOOL_REGISTRY.execute("search_docs", {"query": "roadmap", "path": "../corpus/beta"}, alpha)


def test_tenant_corpus_roots_are_distinct(config_dir, workspace):
    write_doc(workspace, "corpus/alpha/a.md", STAFF_DOC)
    alpha = _tenant_session(config_dir, workspace, "alpha", "corpus/alpha")
    beta = _tenant_session(config_dir, workspace, "beta", "corpus/beta")
    assert corpus_root(alpha.cfg) != corpus_root(beta.cfg)
    assert corpus_document_count(alpha.cfg) == 1
    assert corpus_document_count(beta.cfg) == 0


# --- doctor reports the live session's config ---


def test_doctor_matches_live_session_config(config_dir, workspace):
    write_doc(workspace, "corpus/staff/handbook.md", STAFF_DOC)
    result = runner.invoke(app, ["--tenant", "staff", "doctor"])
    assert result.exit_code == 0, result.output
    # Rich wraps long lines; normalize so assertions are wrap-tolerant.
    output = " ".join(result.output.split())

    cfg = resolve_config("staff")
    session = Session(cfg=cfg, principal=session_principal(cfg))
    policy = build_policy_variant(cfg.get("policy_variant"))

    assert "tenant: staff" in output
    assert f"corpus: {corpus_root(cfg)} (1 document(s))" in output
    assert f"sessions dir: {workspace / '.u1'}" in output
    assert f"policy: {policy.version}" in output
    assert f"policy hash: sha256:{policy.policy_hash}" in output
    # The reported governance matches what a live session actually carries.
    assert session.governance.policy.policy_hash == policy.policy_hash
    assert session.governance.session_dir.is_relative_to(workspace / ".u1")
    assert session.governance.principal == "staff"


def test_doctor_without_tenant_reports_none(config_dir, workspace):
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 0, result.output
    output = " ".join(result.output.split())
    assert "tenant: (none)" in output
    # No tenant, no policy override: the default tool policy still reports.
    assert "policy: u1-runtime-tool-policy/v2" in output


def test_root_level_tenant_flag_reaches_subcommand(config_dir, workspace):
    # `u1 --tenant staff doctor`: Click hands the flag to the root callback;
    # it must not be silently dropped (fail-open UX), it must reach doctor.
    result = runner.invoke(app, ["--tenant", "staff", "doctor"])
    assert result.exit_code == 0, result.output
    assert "tenant: staff" in " ".join(result.output.split())


# --- apply_tenant is a pure layer (regressions pinned) ---


def test_apply_tenant_does_not_mutate_input():
    base = {"model": "m", "api_key": ""}
    tenant = {"principal": "acme"}
    merged = apply_tenant(base, tenant, "acme")
    assert merged["principal"] == "acme"
    assert base == {"model": "m", "api_key": ""}
