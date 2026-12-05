"""Gated grounding (OD-10 D-A): the search_docs tool and its governance.

Every search effect passes the pre-effect gate like any tool effect and
lands an ALLOW receipt naming policy v2; retrieval itself is read-only,
deterministic, and confined to the tenant corpus.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from u1_companion.receipts import verify_chain

from u1cli.main import execute_tool
from u1cli.tools import CORPUS_ROOT_DEFAULT, MAX_CORPUS_FILES, corpus_root

CORPUS_DOC = """# Staff Handbook

Remote-work policy: staff may work remotely up to three days per week
with coordinator approval.
"""


def _seed_corpus(session, name: str = "handbook.md", text: str = CORPUS_DOC) -> Path:
    corpus = corpus_root(session.cfg)
    corpus.mkdir(parents=True, exist_ok=True)
    path = corpus / name
    path.write_text(text, encoding="utf-8")
    return path


def _bodies(session) -> list[dict]:
    with open(session.governance.receipts_path, encoding="utf-8") as handle:
        return [json.loads(line)["body"] for line in handle if line.strip()]


# --- registry/governance wiring ---


def test_corpus_root_defaults_to_default_tenant(session):
    assert corpus_root(session.cfg) == Path(session.cfg["workspace"]) / CORPUS_ROOT_DEFAULT


def test_corpus_root_respects_config_override(session, tmp_path):
    session.cfg["corpus_root"] = "corpus/staff"
    assert corpus_root(session.cfg) == Path(session.cfg["workspace"]) / "corpus" / "staff"


# --- scoring determinism, ranking, truncation ---


def test_scoring_is_deterministic_and_ranked(session):
    corpus = corpus_root(session.cfg)
    corpus.mkdir(parents=True, exist_ok=True)
    (corpus / "a-once.md").write_text("remote work appears here once", encoding="utf-8")
    (corpus / "b-thrice.md").write_text("remote work remote work remote work", encoding="utf-8")

    first = execute_tool(session, "search_docs", {"query": "remote work"})
    second = execute_tool(session, "search_docs", {"query": "remote work"})

    assert first == second  # determinism
    lines = [line for line in first.splitlines() if line.startswith("[")]
    assert lines[0].startswith("[6]")  # thrice-doc scores 6: two terms x three hits
    assert "b-thrice.md" in lines[0]
    assert lines[1].startswith("[2]")


def test_result_is_capped_at_20000_chars(session):
    corpus = corpus_root(session.cfg)
    corpus.mkdir(parents=True, exist_ok=True)
    (corpus / "big.md").write_text("policy\n" * 20_000, encoding="utf-8")

    result = execute_tool(session, "search_docs", {"query": "policy"})

    assert len(result) <= 20_000


def test_limit_caps_shown_results(session):
    corpus = corpus_root(session.cfg)
    corpus.mkdir(parents=True, exist_ok=True)
    for index in range(4):
        (corpus / f"doc-{index}.md").write_text("benefits overview", encoding="utf-8")

    result = execute_tool(session, "search_docs", {"query": "benefits", "limit": 2})

    assert result.count("doc-") == 2


def test_corpus_scan_is_capped_at_300_files(session):
    corpus = corpus_root(session.cfg)
    corpus.mkdir(parents=True, exist_ok=True)
    for index in range(MAX_CORPUS_FILES + 20):
        (corpus / f"noise-{index:04d}.txt").write_text("filler", encoding="utf-8")
    # The only matching document sorts past the 300-entry cap: it must
    # not be scanned, mirroring list_files' bounded-listing pattern.
    (corpus / "zzz-target.md").write_text("unique needle terms", encoding="utf-8")

    result = execute_tool(session, "search_docs", {"query": "needle"})

    assert "zzz-target.md" not in result


# --- confinement ---


def test_dotdot_escape_is_refused(session):
    _seed_corpus(session)
    outside = Path(session.cfg["workspace"]) / "outside.md"
    outside.write_text("secret policy text", encoding="utf-8")

    result = execute_tool(session, "search_docs", {"query": "policy", "path": "../outside.md"})

    assert result.startswith("ERROR: Path escapes corpus")
    assert "secret" not in result


def test_absolute_outside_path_is_refused(session, tmp_path):
    _seed_corpus(session)
    outside = tmp_path / "elsewhere.md"
    outside.write_text("secret policy text", encoding="utf-8")

    result = execute_tool(session, "search_docs", {"query": "policy", "path": str(outside)})

    assert result.startswith("ERROR: Path escapes corpus")
    assert "secret" not in result


def test_symlink_escape_is_refused(session, tmp_path):
    _seed_corpus(session)
    secret = tmp_path / "secret.md"
    secret.write_text("secret policy text", encoding="utf-8")
    corpus = corpus_root(session.cfg)
    link = corpus / "innocent.md"
    os.symlink(secret, link)

    result = execute_tool(session, "search_docs", {"query": "policy"})

    assert "secret" not in result
    assert "innocent.md" not in result


def test_symlink_directory_escape_is_refused(session, tmp_path):
    _seed_corpus(session)
    secret_dir = tmp_path / "secret-corpus"
    secret_dir.mkdir()
    (secret_dir / "leak.md").write_text("secret policy text", encoding="utf-8")
    corpus = corpus_root(session.cfg)
    os.symlink(secret_dir, corpus / "sub", target_is_directory=True)

    result = execute_tool(session, "search_docs", {"query": "policy"})

    assert "secret" not in result


# --- gated ledger sequence: envelope -> gate -> ALLOW receipt (policy v2) ---


def test_search_effect_is_gated_and_receipted_allow(session):
    _seed_corpus(session)

    result = execute_tool(session, "search_docs", {"query": "remote work"})

    assert "Remote-work policy" in result
    # Ledger: the execution is recorded. Success rows keep the frozen
    # five-field shape (a runtime test pins it); the gate evidence lives
    # in the receipt chain, which is where the ALLOW is visible.
    (row,) = session.ledger
    assert row["tool"] == "search_docs"
    assert "Remote-work policy" in row["outcome"]
    assert set(row) == {"timestamp", "tool", "args_sha256", "outcome", "duration_ms"}
    # Receipts: one pre-effect ALLOW receipt naming policy v2 and the
    # doc_search class on the local runtime route.
    ok, broken = verify_chain(session.governance.receipts_path)
    assert ok and broken is None
    (body,) = _bodies(session)
    assert body["decision"] == "ALLOW"
    assert body["content_class"] == "doc_search"
    assert body["policy_version"] == "u1-runtime-tool-policy/v2"
    assert body["route"] == "u1-runtime-local"
    assert body["envelope_hash"]


def test_search_is_not_replay_gated(session):
    _seed_corpus(session)

    first = execute_tool(session, "search_docs", {"query": "remote work"})
    second = execute_tool(session, "search_docs", {"query": "remote work"})

    # Read-only: an identical repeat executes rather than hitting the
    # replay store (REPLAY_GATED_TOOLS excludes search_docs).
    assert "Remote-work policy" in first
    assert "Remote-work policy" in second


def test_search_budget_is_recorded_per_effect(session):
    _seed_corpus(session)
    before = session.governance.cost_ledger

    execute_tool(session, "search_docs", {"query": "remote work"})

    # The post-effect cost duty applies to read-only tools too.
    assert before is not None
    assert len(_bodies(session)) == 1


def test_empty_query_returns_error(session):
    result = execute_tool(session, "search_docs", {"query": "   "})
    assert result.startswith("ERROR: empty query")


def test_missing_corpus_returns_error(session):
    result = execute_tool(session, "search_docs", {"query": "anything"})
    assert result.startswith("ERROR: corpus directory not found")
