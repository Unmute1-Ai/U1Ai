"""Run-trace JSONL (spec D3): one line per run event, ledger embedded verbatim.

Each trace line is a run event::

    {run_id, scenario_id, model_id, prompt_version, session_ledger_record,
     receipt_hash, final_answer, timestamps}

The five-field session ledger record is embedded verbatim (its schema is
frozen and load-bearing for the runtime's tests; gate fields are additive).
``receipt_hash`` links the event to the hash-chained receipts file, whose
``verify_chain`` result is the run's integrity anchor. The trace itself is
not chained in v1 — the manifest's SHA-256 over the file covers it.
"""

from __future__ import annotations

import json
from typing import Any

TRACE_SCHEMA = "u1/eval/run-trace/v1"


def build_trace_event(
    *,
    run_id: str,
    scenario_id: str,
    model_id: str,
    prompt_version: str,
    ledger_record: dict[str, Any],
    receipt_hash: str | None,
    final_answer: str,
    started_at: str,
    finished_at: str,
) -> dict[str, Any]:
    """One run event. The ledger record is embedded verbatim, never copied field by field."""
    return {
        "schema": TRACE_SCHEMA,
        "run_id": run_id,
        "scenario_id": scenario_id,
        "model_id": model_id,
        "prompt_version": prompt_version,
        "session_ledger_record": dict(ledger_record),
        "receipt_hash": receipt_hash,
        "final_answer": final_answer,
        "timestamps": {"started_at": started_at, "finished_at": finished_at},
    }


def write_trace(path: str, events: list[dict[str, Any]]) -> None:
    """Write the run trace as JSONL, one event per line."""
    with open(path, "w", encoding="utf-8") as handle:
        for event in events:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
