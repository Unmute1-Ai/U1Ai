"""OD-10 D-B: JSONL persistence, verify-on-open chains, nonces, retention.

Every test is offline: model responses are scripted and persistence is
opt-in via ``persist_dir`` so a session without it writes nothing it does
not assert on.
"""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from u1_companion.envelope import Tier
from u1_companion.receipts import verify_chain

from u1cli.main import SYSTEM_PROMPT, agent_turn, execute_tool, load_session
from u1cli.persistence import (
    DEFAULT_RETENTION_TURNS,
    PersistedConsentService,
    ResumingReceiptWriter,
    SessionResumeError,
    SessionStore,
    retained_history,
)
from u1cli.session import Session


def _cfg(tmp_path: Path) -> dict:
    return {
        "workspace": str(tmp_path),
        "model": "test-model",
        "base_url": "http://test/v1",
        "api_key": "",
        "confirm_destructive": True,
    }


def _content(text: str) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_persistence_off_by_default_writes_nothing(session):
    transport = httpx.MockTransport(lambda request: _content("ok"))
    agent_turn(session, transport=transport)
    u1_dir = Path(session.cfg["workspace"]) / ".u1"
    for d in (p for p in u1_dir.iterdir() if p.is_dir()):
        assert not (d / "history.jsonl").exists()
        assert not (d / "ledger.jsonl").exists()


def test_history_and_ledger_mirror_to_jsonl(tmp_path):
    persist_dir = tmp_path / "persist"
    persist_dir.mkdir()
    session = Session(cfg=_cfg(tmp_path), persist_dir=persist_dir)

    execute_tool(session, "write_file", {"path": "a.txt", "content": "hi"})
    session.history.append({"role": "user", "content": "hello"})

    history_rows = [json.loads(line) for line in (persist_dir / "history.jsonl").read_text().splitlines()]
    ledger_rows = [json.loads(line) for line in (persist_dir / "ledger.jsonl").read_text().splitlines()]
    assert history_rows == [{"role": "user", "content": "hello"}]
    assert len(ledger_rows) == 1
    assert ledger_rows[0]["tool"] == "write_file"
    # The five-field Phase 0 shape is frozen; persistence is a sink.
    assert set(ledger_rows[0]) == {"timestamp", "tool", "args_sha256", "outcome", "duration_ms"}


def test_resume_restores_conversation_and_ledger(tmp_path, make_transport, tool_call_response, content_response):
    cfg = _cfg(tmp_path)
    session_dir = tmp_path / ".u1" / "session-testsession"
    session_dir.mkdir(parents=True)

    first = Session(cfg=cfg, persist_dir=session_dir)
    transport = make_transport(
        [tool_call_response("c1", "list_files", "{}"), content_response("done one")],
    )
    first.history.append({"role": "user", "content": "turn one"})
    assert agent_turn(first, transport=transport) == "done one"
    session_id = first.governance.session_id

    # A brand-new process: resume by id and answer with full prior context.
    received: list[dict] = []
    second_transport = make_transport([content_response("answered with context")], received)
    resumed = load_session(cfg, session_id)
    assert [m["role"] for m in resumed.history] == ["user", "assistant", "tool"]
    assert len(resumed.ledger) == 1
    assert resumed.ledger[0]["tool"] == "list_files"
    resumed.history.append({"role": "user", "content": "turn two"})
    assert agent_turn(resumed, transport=second_transport) == "answered with context"
    # The resumed request carried the full prior conversation.
    sent = received[0]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool", "user"]
    assert sent[3]["content"] == resumed.ledger[0]["outcome"]


def test_tampered_receipt_chain_refuses_resume(tmp_path):
    cfg = _cfg(tmp_path)
    session_dir = tmp_path / ".u1" / "session-tampered"
    session_dir.mkdir(parents=True)
    first = Session(cfg=cfg, persist_dir=session_dir)
    execute_tool(first, "write_file", {"path": "a.txt", "content": "hi"})
    receipts = session_dir / "receipts.jsonl"
    assert receipts.exists() and receipts.read_text().strip()

    # Flip the decision byte in the first receipt: any body mutation breaks
    # the chain, and resume must refuse before loading any state.
    lines = receipts.read_text().splitlines()
    body = json.loads(lines[0])
    body["body"]["decision"] = "DENY" if body["body"]["decision"] == "ALLOW" else "ALLOW"
    lines[0] = json.dumps(body)
    receipts.write_text("\n".join(lines) + "\n")

    with pytest.raises(SessionResumeError):
        load_session(cfg, "tampered")


def test_resumed_ledger_rows_carry_receipt_hash(tmp_path):
    cfg = _cfg(tmp_path)
    session_dir = tmp_path / ".u1" / "session-linked"
    session_dir.mkdir(parents=True)
    first = Session(cfg=cfg, persist_dir=session_dir)
    execute_tool(first, "write_file", {"path": "a.txt", "content": "hi"})

    resumed = load_session(cfg, first.governance.session_id)
    assert resumed.ledger, "resume must rebuild the ledger"
    for row in resumed.ledger:
        assert row.get("receipt_hash"), "resumed rows must carry receipt_hash (D-6)"
        assert len(row["receipt_hash"]) == 64


def test_resumed_receipt_chain_continues_not_restarts(tmp_path):
    cfg = _cfg(tmp_path)
    session_dir = tmp_path / ".u1" / "session-chain"
    session_dir.mkdir(parents=True)
    first = Session(cfg=cfg, persist_dir=session_dir)
    execute_tool(first, "write_file", {"path": "a.txt", "content": "1"})
    tip_before = first.governance.receipt_writer.head_hash

    resumed = load_session(cfg, first.governance.session_id)
    execute_tool(resumed, "write_file", {"path": "b.txt", "content": "2"})
    tip_after = resumed.governance.receipt_writer.head_hash

    assert tip_after != tip_before
    ok, broken = verify_chain(str(session_dir / "receipts.jsonl"))
    assert ok and broken is None, "the resumed chain must verify end to end"


def test_resuming_writer_rejects_broken_chain(tmp_path):
    receipts = tmp_path / "receipts.jsonl"
    receipts.write_text('{"body": {}, "prev_hash": "x", "receipt_hash": "y"}\n')
    with pytest.raises(SessionResumeError):
        ResumingReceiptWriter(str(receipts))


def test_consumed_nonce_cannot_replay_after_resume(tmp_path):
    nonce_path = tmp_path / "nonces.jsonl"
    key = b"k" * 32
    service = PersistedConsentService(key, nonce_path)
    service.register_approver("approver", Tier.EXTERNAL)
    token = service.issue("e" * 64, "approver", ttl_seconds=300, now=1000.0)
    ok, reason = service.consume(token)
    assert ok and reason is None
    assert nonce_path.exists()

    # A fresh process (new in-memory nonce set) resumes from disk.
    resumed = PersistedConsentService(key, nonce_path)
    ok, reason = resumed.consume(token)
    assert not ok
    assert reason == "consent_nonce_already_used"


def test_expired_token_rejected_before_nonce_consult(tmp_path):
    nonce_path = tmp_path / "nonces.jsonl"
    key = b"k" * 32
    service = PersistedConsentService(key, nonce_path)
    service.register_approver("approver", Tier.EXTERNAL)
    token = service.issue("e" * 64, "approver", ttl_seconds=10, now=1000.0)
    ok, reason = service.validate(token, "e" * 64, Tier.EXTERNAL, now=2000.0)
    assert not ok
    assert reason == "consent_expired"
    # The nonce was never burned: the file holds nothing.
    assert not nonce_path.exists()


def test_retention_keeps_last_n_turns_on_send_not_on_history():
    history: list[dict] = [{"role": "user", "content": f"turn {i}"} for i in range(30)]
    kept = retained_history(history, 20)
    assert len(kept) == 20
    assert kept[0]["content"] == "turn 10"
    assert history[0]["content"] == "turn 0", "stored history is never truncated by a send"


def test_retention_never_splits_a_tool_exchange():
    history: list[dict] = []
    for i in range(3):
        history.append({"role": "user", "content": f"turn {i}"})
        history.append({"role": "assistant", "content": None, "tool_calls": [{"id": f"c{i}"}]})
        history.append({"role": "tool", "tool_call_id": f"c{i}", "content": "result"})
    kept = retained_history(history, 1)
    assert [m["role"] for m in kept] == ["user", "assistant", "tool"]


def test_thirty_turn_session_sends_at_most_n_turns(tmp_path, make_transport, content_response):
    cfg = _cfg(tmp_path)
    cfg["retention_turns"] = 5
    session = Session(cfg=cfg, persist_dir=tmp_path / "persist30")
    received: list[dict] = []
    transport = make_transport([content_response("ok")] * 31, received)

    for i in range(30):
        session.history.append({"role": "user", "content": f"turn {i}"})
        agent_turn(session, transport=transport)
        session.history.append({"role": "assistant", "content": "ok"})

    last = received[-1]
    # 5 user turns + their assistant replies + the system prompt.
    assert len(last["messages"]) <= 5 * 2 + 1
    assert last["messages"][0]["role"] == "system"
    assert last["messages"][0]["content"] == SYSTEM_PROMPT


def test_retention_default_is_twenty_turns():
    assert DEFAULT_RETENTION_TURNS == 20


def test_history_rendering_deterministic(tmp_path):
    store = SessionStore(tmp_path)
    store.append_history({"role": "user", "content": "hello"})
    store.append_history({"role": "user", "content": "hello"})
    first = (tmp_path / "history.jsonl").read_text()
    store.clear_history()
    store.append_history({"role": "user", "content": "hello"})
    store.append_history({"role": "user", "content": "hello"})
    second = (tmp_path / "history.jsonl").read_text()
    assert first == second


def test_resume_does_not_duplicate_the_ledger_file(tmp_path, make_transport, tool_call_response, content_response):
    """Persistence is a sink, never a transform: a resume adds no rows."""
    cfg = _cfg(tmp_path)
    session_dir = tmp_path / ".u1" / "session-dupcheck"
    first = Session(cfg=cfg, persist_dir=session_dir)
    transport = make_transport([tool_call_response("c1", "list_files", "{}"), content_response("done")])
    first.history.append({"role": "user", "content": "turn one"})
    assert agent_turn(first, transport=transport) == "done"
    assert len((session_dir / "ledger.jsonl").read_text().splitlines()) == 1

    load_session(cfg, first.governance.session_id)
    assert len((session_dir / "ledger.jsonl").read_text().splitlines()) == 1
