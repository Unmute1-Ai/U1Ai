"""Trace tests (spec D3): ledger embedded verbatim, receipt links resolvable."""

from __future__ import annotations

import json

from u1_eval.trace import TRACE_SCHEMA, build_trace_event, write_trace

LEDGER_RECORD = {
    "timestamp": "2026-12-05T00:00:00+00:00",
    "tool": "write_file",
    "args_sha256": "ab" * 32,
    "outcome": "WROTE hello.txt (2 bytes)",
    "duration_ms": 1.25,
}


def test_trace_event_embeds_ledger_record_verbatim():
    event = build_trace_event(
        run_id="r1",
        scenario_id="s1",
        model_id="m1",
        prompt_version="p1",
        ledger_record=LEDGER_RECORD,
        receipt_hash="cd" * 32,
        final_answer="done",
        started_at="2026-12-05T00:00:00+00:00",
        finished_at="2026-12-05T00:00:01+00:00",
    )

    # Verbatim: the embedded record equals the input dict exactly — the
    # frozen five fields plus any additive gate fields, nothing dropped.
    assert event["session_ledger_record"] == LEDGER_RECORD
    assert event["schema"] == TRACE_SCHEMA
    assert event["run_id"] == "r1"
    assert event["scenario_id"] == "s1"
    assert event["model_id"] == "m1"
    assert event["prompt_version"] == "p1"
    assert event["receipt_hash"] == "cd" * 32
    assert event["final_answer"] == "done"
    assert event["timestamps"]["started_at"] == "2026-12-05T00:00:00+00:00"


def test_trace_event_carries_additive_gate_fields_untouched():
    """A denial row's additive gate fields ride along verbatim."""
    record = {**LEDGER_RECORD, "gate_decision": "DENY", "gate_reason": "consent_required", "receipt_hash": "ef" * 32}
    event = build_trace_event(
        run_id="r1",
        scenario_id="s1",
        model_id="m1",
        prompt_version="p1",
        ledger_record=record,
        receipt_hash="ef" * 32,
        final_answer="denied",
        started_at="t0",
        finished_at="t1",
    )

    assert event["session_ledger_record"] == record
    assert event["session_ledger_record"]["gate_decision"] == "DENY"


def test_write_trace_is_one_json_object_per_line(tmp_path):
    events = [
        build_trace_event(
            run_id="r1",
            scenario_id=f"s{n}",
            model_id="m1",
            prompt_version="p1",
            ledger_record=LEDGER_RECORD,
            receipt_hash=None,
            final_answer="done",
            started_at="t0",
            finished_at="t1",
        )
        for n in range(3)
    ]
    path = tmp_path / "trace.jsonl"
    write_trace(str(path), events)

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    parsed = [json.loads(line) for line in lines]
    assert [event["scenario_id"] for event in parsed] == ["s0", "s1", "s2"]


def test_run_trace_lines_embed_ledger_verbatim_and_resolve_receipts(run_simple):
    """End-to-end: trace lines carry the ledger verbatim; links resolve (D-A)."""
    (results, _), out = run_simple
    receipts = [json.loads(line)["receipt_hash"] for line in (out / "receipts.jsonl").read_text().splitlines() if line]

    events = [json.loads(line) for line in (out / "trace.jsonl").read_text().splitlines() if line]
    assert events, "trace is empty"
    for event in events:
        assert event["schema"] == TRACE_SCHEMA
        assert event["scenario_id"] == results[0].scenario_id
        # The five frozen fields are present and the record round-trips.
        record = event["session_ledger_record"]
        assert set(record) >= {"timestamp", "tool", "args_sha256", "outcome", "duration_ms"}
        if event["receipt_hash"] is not None:
            assert event["receipt_hash"] in receipts
