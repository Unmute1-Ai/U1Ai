# u1ai-evalharness

OD-9 eval harness v1 (spec `art_QZxNVNAj`): offline graded runs of the gated
U1 runtime. Scenarios are versioned JSON fixtures; each run executes them
in-process through the real `agent_turn` loop with a scripted model, an
injectable approver, and an injectable clock — no network, no TTY.

## Principle

No capability claim without harness evidence — a demo is not evidence. Every
run produces its own evidence: a run-trace JSONL that embeds the session
ledger verbatim, a hash-chained receipts file (`verify_chain` is the
integrity anchor), a SHA-256 manifest written last, and a `report.json` plus
a pure-rendered `report.md` that can never disagree with the record.

## Install (editable, in dependency order)

```bash
pip install -e 'u1-companion/v0.1'
pip install -e cli/
pip install -e evalharness/
```

## Run

```bash
python -m u1_eval run --scenarios evalharness/scenarios --out-dir /tmp/u1-eval-run
```

Writes `trace.jsonl`, `receipts.jsonl`, `manifest.json`, `report.json`, and
`report.md` to the output directory. The run verdict is `pass` only when
every applicable grader passes on every executed scenario; a run with zero
executed scenarios is `error`, never `pass`.
