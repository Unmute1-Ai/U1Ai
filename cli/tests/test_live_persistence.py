"""OD-16 D-A: live-path persistence, secret-safe config saves, offline.

The harness always passed ``persist_dir``; the live CLI paths did not. These
tests drive the real ``u1 run`` command and the real REPL loop (no network,
no TTY: the model side is a monkeypatched fake or a scripted transport, and
rich reads prompts from CliRunner's stdin) and assert the mirror contract on
disk: history, ledger, and receipts land in one governed session directory,
resume restores the conversation, and a tampered chain still refuses.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner
from u1_companion.receipts import verify_chain

from u1cli import main as cli_main
from u1cli.main import app
from u1cli.persistence import SessionResumeError
from u1cli.tenants import RESOLVED_ENV_FIELD, apply_tenant

runner = CliRunner()

SECRET = "sk-live-pilot-key"  # noqa: S105 — the value a real resolution would leak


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


def _fake_agent_turn_with_tool(session: Any, transport: Any = None) -> str:
    """A fake model turn that makes one gated read-only tool call.

    Mirrors the real loop's history writes (agent_turn appends the assistant
    tool-call and tool rows; the caller appends user and final answer) and
    routes the effect through the real gate, so receipts are written.
    """
    result = cli_main.execute_tool(session, "list_files", {})
    session.history.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "list_files", "arguments": "{}"}}],
        }
    )
    session.history.append({"role": "tool", "tool_call_id": "c1", "content": result})
    return "fake answer"


def _session_dir(workspace: Path) -> Path:
    dirs = list((workspace / ".u1").glob("session-*"))
    assert len(dirs) == 1, f"expected exactly one session directory, found {dirs}"
    return dirs[0]


def _content(text: str) -> dict[str, Any]:
    return {"choices": [{"message": {"content": text}}]}


# --- DA-1: live run persists ---


def test_live_run_persists_history_and_ledger_and_resumes(config_dir, workspace, monkeypatch, make_transport):
    real_agent_turn = cli_main.agent_turn
    monkeypatch.setattr(cli_main, "agent_turn", _fake_agent_turn_with_tool)
    result = runner.invoke(app, ["run", "what is here?"])
    assert result.exit_code == 0, result.output

    session_dir = _session_dir(workspace)
    # History and ledger exist beside the receipts the gate already wrote.
    assert (session_dir / "history.jsonl").exists()
    assert (session_dir / "ledger.jsonl").exists()
    ledger = [json.loads(line) for line in (session_dir / "ledger.jsonl").read_text().splitlines()]
    assert ledger and ledger[0]["tool"] == "list_files"
    rows = [json.loads(line) for line in (session_dir / "history.jsonl").read_text().splitlines()]
    assert rows[0] == {"role": "user", "content": "what is here?"}
    # u1 run appends the user turn and the tool exchange (inside agent_turn);
    # the final answer is printed, not appended — pre-existing caller contract.
    assert rows[-1]["role"] == "tool"
    assert rows[-1]["content"] == ledger[0]["outcome"]

    # load_session restores the user turn over a verified receipt chain.
    session_id = session_dir.name.removeprefix("session-")
    resumed = cli_main.load_session(cli_main.load_config(), session_id)
    assert resumed.history[0] == {"role": "user", "content": "what is here?"}
    assert resumed.ledger[0]["tool"] == "list_files"
    ok, broken = verify_chain(str(session_dir / "receipts.jsonl"))
    assert ok and broken is None

    # The resumed session sees prior turns: turn two carries the conversation.
    received: list[dict] = []
    transport = make_transport([_content("answered with context")], received)
    resumed.history.append({"role": "user", "content": "turn two"})
    assert real_agent_turn(resumed, transport=transport) == "answered with context"
    sent = received[0]["messages"]
    assert sent[1] == {"role": "user", "content": "what is here?"}
    assert sent[-1] == {"role": "user", "content": "turn two"}


def test_tampered_receipts_refuse_resume_after_live_run(config_dir, workspace, monkeypatch):
    monkeypatch.setattr(cli_main, "agent_turn", _fake_agent_turn_with_tool)
    result = runner.invoke(app, ["run", "make receipts"])
    assert result.exit_code == 0, result.output

    session_dir = _session_dir(workspace)
    session_id = session_dir.name.removeprefix("session-")
    receipts = session_dir / "receipts.jsonl"
    lines = receipts.read_text().splitlines()
    body = json.loads(lines[0])
    body["body"]["decision"] = "DENY" if body["body"]["decision"] == "ALLOW" else "ALLOW"
    receipts.write_text("\n".join([json.dumps(body)] + lines[1:]) + "\n")

    with pytest.raises(SessionResumeError):
        cli_main.load_session(cli_main.load_config(), session_id)


# --- DA-1: REPL new-session mirror contract ---


def test_repl_new_session_mirrors_conversation(config_dir, workspace, monkeypatch):
    monkeypatch.setattr(cli_main, "agent_turn", lambda session, transport=None: "repl answer")
    result = runner.invoke(app, [], input="hello from the repl\n/quit\n")
    assert result.exit_code == 0, result.output

    session_dir = _session_dir(workspace)
    rows = [json.loads(line) for line in (session_dir / "history.jsonl").read_text().splitlines()]
    assert rows == [
        {"role": "user", "content": "hello from the repl"},
        {"role": "assistant", "content": "repl answer"},
    ]

    # A resume restores exactly what the REPL held.
    resumed = cli_main.load_session(cli_main.load_config(), session_dir.name.removeprefix("session-"))
    assert resumed.history == rows


def test_repl_clear_truncates_the_stored_history(config_dir, workspace, monkeypatch):
    monkeypatch.setattr(cli_main, "agent_turn", lambda session, transport=None: "repl answer")
    result = runner.invoke(app, [], input="before the clear\n/clear\nafter the clear\n/quit\n")
    assert result.exit_code == 0, result.output

    session_dir = _session_dir(workspace)
    rows = [json.loads(line) for line in (session_dir / "history.jsonl").read_text().splitlines()]
    assert rows == [
        {"role": "user", "content": "after the clear"},
        {"role": "assistant", "content": "repl answer"},
    ], "/clear must truncate the sink so a resume never resurrects cleared turns"


# --- DA-2: resolved secrets never reach plaintext config ---


def test_save_config_omits_env_resolved_key_and_preserves_literal(config_dir, monkeypatch):
    monkeypatch.setenv("U1_API_KEY", SECRET)
    cfg = cli_main.load_config()
    assert cfg["api_key"] == SECRET

    cli_main.save_config(cfg)
    text = cli_main.CONFIG_FILE.read_text()
    assert SECRET not in text, "a resolved key must never land in plaintext config"
    assert "api_key" not in json.loads(text)
    assert RESOLVED_ENV_FIELD not in json.loads(text), "the provenance marker itself is never persisted"

    # An operator-typed literal value is preserved.
    literal = dict(cfg)
    literal["api_key"] = "typed-by-operator"
    literal[RESOLVED_ENV_FIELD] = {}
    cli_main.save_config(literal)
    assert json.loads(cli_main.CONFIG_FILE.read_text())["api_key"] == "typed-by-operator"


def test_save_config_omits_tenant_resolved_key(config_dir, monkeypatch):
    cfg = cli_main.load_config()
    monkeypatch.setenv("PILOT_KEY", SECRET)
    merged = apply_tenant(cfg, {"api_key_env": "PILOT_KEY", "principal": "pilot-a"}, "pilot-a")
    assert merged["api_key"] == SECRET

    cli_main.save_config(merged)
    text = cli_main.CONFIG_FILE.read_text()
    assert SECRET not in text
    assert "api_key" not in json.loads(text)


def test_repl_model_command_does_not_leak_resolved_key(config_dir, workspace, monkeypatch):
    """The actual leak scenario: /model on a tenant-merged session config."""
    monkeypatch.setattr(cli_main, "agent_turn", lambda session, transport=None: "ok")
    monkeypatch.setenv("U1_API_KEY", SECRET)
    result = runner.invoke(app, [], input="/model new-model\n/quit\n")
    assert result.exit_code == 0, result.output

    written = json.loads(cli_main.CONFIG_FILE.read_text())
    assert written["model"] == "new-model"
    assert "api_key" not in written
    assert SECRET not in cli_main.CONFIG_FILE.read_text()


def test_configure_explicit_api_key_is_persisted(config_dir, monkeypatch):
    """`u1 configure --api-key` is a literal typed this run: it is kept."""
    monkeypatch.setenv("U1_API_KEY", SECRET)
    result = runner.invoke(app, ["configure", "--api-key", "typed-by-operator"])
    assert result.exit_code == 0, result.output

    written = json.loads(cli_main.CONFIG_FILE.read_text())
    assert written["api_key"] == "typed-by-operator"
    assert SECRET not in cli_main.CONFIG_FILE.read_text()
