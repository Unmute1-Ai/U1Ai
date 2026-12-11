# Pilot scoping — first external nonprofit tenant (OD-14 D-B)

**Status:** draft for OD-14 sign-off · **Basis:** work order `art_GjCP04Zx`, spec `art_rUaYLLyB`, research `art_JiJBpmkF` (verified against `main` @ `0ebdbb5`) · **Date:** 2026-12-10

This document scopes the first external pilot: one nonprofit tenant ("Pilot Tenant" until Matthew names the organization) running the U1 CLI on its own machine, answering questions grounded in its own document corpus. It defines the onboarding checklist, the per-tenant product boundary, the success criteria mapped to the Phase 3 exit, and the stop/expand rules. The operator-facing procedure built from this checklist lives in `docs/pilot-runbook.md` (OD-14 D-C).

Two boundaries hold throughout. Tenancy is configuration plus receipt attribution — never an authentication or isolation boundary. And no capability claim comes out of this pilot without harness evidence; a demo is not evidence.

## 1. Tenant profile

| Field | Value |
|---|---|
| Organization | Pilot Tenant (placeholder — Matthew names the org at or before sign-off) |
| Deployment | Tenant-run CLI on the tenant's own machine; no hosted mode in this work order |
| Surface | Terminal only (locked at OD-10 D-1/Q2); this pilot does not promise a GUI |
| Corpus | Tenant's own documents, seeded as `.md`/`.txt`, capped at 300 files |
| Model endpoint | Named per tenant in the boundary sign-off (Section 3) — local Ollama or a cloud OpenAI-compatible `/v1` endpoint |
| Operator | Matthew provisions, gates, and collects the evidence bundle |

## 2. Onboarding checklist

Every step names the exact command. Prerequisites come first; nothing later runs without them.

**Step 0 — Prerequisites.** The tenant machine needs Python 3.10 or newer (`python3 --version`), a terminal, git, and a model endpoint with its API key. The endpoint is either a local Ollama install or a cloud OpenAI-compatible `/v1` endpoint; which one is decided in the boundary sign-off (Section 3). Install the CLI and its governance substrate:

```bash
python3 -m pip install -e 'u1-companion/v0.1'   # U1Si-Q gate substrate
python3 -m pip install -e cli/
python3 -m pip install -e evalharness/          # needed for the Section 2 harness run
```

(The evalharness install is included here so the first harness run needs no second setup session. The two-package split exists because a path pin inside dependency-groups is not resolvable by pip — documented in `cli/pyproject.toml`.)

**Step 1 — Provision the tenant.** One command writes the profile; no hand-edited JSON:

```bash
u1 tenant init pilot-tenant \
  --principal "pilot-tenant" \
  --workspace-root /home/pilot-tenant/u1-workspace \
  --corpus-root corpus/pilot-tenant \
  --base-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:7b
```

Flags left off fall back to staff-derived defaults. The command validates the name with the same fail-closed rules as loading, refuses to overwrite an existing profile (`--force` required to replace one), and prints the profile path (`~/.config/u1/tenants/pilot-tenant.json`) plus next steps. Always pin `--workspace-root`: without it the workspace defaults to the current directory.

**Step 2 — Seed the corpus.** Copy the tenant's documents into the corpus root inside the workspace (for the paths above: `/home/pilot-tenant/u1-workspace/corpus/pilot-tenant/`). Three rules, all enforced by the retrieval code as it exists on `main`:

- Only `.md` and `.txt` files are read. PDFs, DOCX, and Google Docs exports must be converted and saved as Markdown or plain text before copying — nothing in the repo does the conversion, so budget operator time for it.
- 300 files is a hard cap (`MAX_CORPUS_FILES`); the scan ignores anything beyond it.
- There is no index and no preprocessing. Every query re-reads files and scores them by deterministic keyword frequency, so corpus curation (clear headings, plain language) directly affects answer quality.

Verify the count matches expectations:

```bash
find /home/pilot-tenant/u1-workspace/corpus/pilot-tenant -type f \( -name '*.md' -o -name '*.txt' \) | wc -l
```

**Step 3 — Acceptance check.** Doctor must pass strict mode before the tenant's first session. Strict mode (new in this PR) exits non-zero when the corpus root is empty or missing; it exits zero once at least one document is seeded.

```bash
u1 --tenant pilot-tenant doctor --strict
```

Expect: banner showing tenant `pilot-tenant` and its principal, `workspace exists: yes`, the corpus path with the seeded document count, the policy version and hash, and a reachable endpoint status. This command is the onboarding gate — do not proceed on a warning alone.

**Step 4 — First grounded session.** Ask a question the corpus can answer:

```bash
u1 --tenant pilot-tenant run "What does our document X say about Y?"
```

`u1 run` is one-shot: each invocation starts a fresh session, answers the single task, and exits — it cannot resume (`run` has no `--session`). For a continuing conversation use the interactive REPL (plain `u1 --tenant pilot-tenant`). Expect: a `tool search_docs` line, then a grounded answer citing the retrieved documents — or an explicit statement that the corpus does not contain an answer. Both are correct behavior; a confident answer with no citation is not.

**Step 5 — Session resume with receipts.** Live sessions persist their conversation history, ledger, and receipts under the workspace's `.u1/session-<id>/` directory. To continue a session, resume it from the root-level REPL — `run` has no `--session`:

```bash
u1 --tenant pilot-tenant --session <session-id>
```

The REPL restores the prior conversation and verifies the receipt chain on open. If resume is refused, treat it as a governance signal, not a bug to work around — it means the persisted receipt chain did not verify.

**Step 6 — First harness run.** Run the eval harness against the tenant's scenario directory (versioned JSON fixtures built for this tenant, derived from the 17 shipped fixtures in `evalharness/scenarios/`; exclude the 2 deliberate non-pass fixtures from the tenant pass-rate denominator — see Section 4):

```bash
python -m u1_eval run --scenarios <tenant-scenario-dir> --out-dir /tmp/u1-eval-pilot-tenant
```

This writes `trace.jsonl`, `receipts.jsonl`, `manifest.json`, `report.json`, and `report.md`. The manifest pins the model id, prompt version, policy version and hash, scenario-set hash, and SHA-256 of the trace and receipts — that bundle is the tenant's scorecard (Section 4).

## 3. Product boundary — signed off per tenant

This is the explicit record of which content may reach which model endpoint, signed off per tenant before onboarding. It is documentation, deliberately: research found that `TENANT_FIELDS` carries no cloud-eligibility marker, and adding a schema field without gate enforcement would be decoration, while adding enforcement is a policy-semantics change outside this work order. A future work order can add the field with gate enforcement; until then the signed-off line below is the boundary of record, restated in the run book.

> **Boundary sign-off — Pilot Tenant.** Pilot Tenant's corpus documents are retrieved locally and only the retrieved excerpts ride inside the chat payload to the model endpoint named below: **`<endpoint base URL>` serving model `<model id>`**. No corpus file leaves the tenant's machine except as retrieved text within model requests to that endpoint. Session ledgers, receipts, and traces stay on the tenant's machine. Approved by: Matthew Sacks, Unmute1AI — date: `____-__-__`. Tenant representative: `____________` — date: `____-__-__`.

Consequence worth stating plainly: if the endpoint is a cloud provider, retrieved corpus text reaches that provider. Tenants whose documents must never leave the premises use a local Ollama endpoint, and the sign-off says so.

## 4. Success criteria — mapped to the Phase 3 exit

The Phase 3 exit criterion is external users with measurable outcomes from a deployable product. The pilot maps to it with three instruments, and every threshold below is a **recommended default pending owner confirmation** (spec open question 3; the pilot itself can recalibrate).

| Phase 3 term | Pilot evidence | Instrument | Threshold (recommended default) |
|---|---|---|---|
| External user | One named nonprofit tenant running the CLI on its own machine | Signed boundary line (Section 3) + onboarding checklist completed through Step 3 | Tenant named and onboarded |
| Measurable outcomes | Per-tenant harness pass-rate | `report.json` / `report.md` from the Step 6 run; verdict is three-valued (pass/fail/error), no partial credit | Pass-rate ≥ 80% of the tenant's non-deliberate-failure scenarios |
| Measurable outcomes | Usefulness ratings | Pilot log: one 1–5 rating per grounded answer, recorded by the operator or tenant at answer time | Mean ≥ 3.5 over n ≥ 20 rated answers |
| Deployable | Tenant-run CLI end to end | Run book dry-run (D-C) plus the tenant's own completed Steps 0–6 | Tenant completes a grounded session unaided |

**Collection method.** Harness pass-rate comes from the Step 6 `report.json` — the manifest's hashes make it reproducible, so re-running the same scenario set must reproduce the verdicts. Usefulness ratings are captured in the pilot log at the moment of each grounded answer (Step 4 onward): date, session id, question, rating 1–5, optional note. Twenty rated answers is the minimum n for the usefulness threshold; below that, the rating evidence is incomplete regardless of the mean.

## 5. Stop / expand rules

Decided in advance so the pilot's result, not its momentum, makes the call.

**Expand to a cohort when:** the named tenant passes all three thresholds in Section 4 (pass-rate ≥ 80%, usefulness ≥ 3.5 at n ≥ 20, deployable end to end), the boundary sign-off caused no disputes that the documentation could not resolve, and no governance defect surfaced. Expansion then means onboarding additional tenants against the same run book — a cohort work order, not an ad-hoc extension of this one.

**Stop and rework when any of these holds:**

- **Governance defect.** A gate bypass, a receipt chain that fails to verify, a retrieval that crosses tenant corpora, or any behavior where U1Si-Q did not govern what actually executed. The pilot stops immediately; fixes come before any tenant-facing conclusion, and the incident is written up regardless of fix scope.
- **Pass-rate below threshold for capability reasons.** If the harness failures trace to model or retrieval quality (wrong answers, missed documents, hallucinated citations), rework the corpus curation, the tenant scenario set, or the model choice — then re-run. The pilot has not failed; it has produced its first measurement.
- **Usefulness below threshold or n unreachable.** If ratings average below 3.5, or 20 rated answers cannot be collected because the tenant stops using the tool, the problem is product fit, not measurement. Rework before recruiting a cohort.
- **Onboarding friction blocks the tenant.** If the tenant cannot complete Steps 0–3 without sustained operator hand-holding (the research flagged the install surface as the single largest obstacle), the deployable criterion is not met. Rework is packaging or run-book clarity, measured by whether the next tenant needs less help.

**Either way, the pilot produces its evidence bundle:** harness `report.json` + manifest + receipts with hashes recomputed, the pilot log of rated answers, and a short operator summary. A stopped pilot that produced clean evidence is a valid Phase 3 input; an expanded pilot without one is not.
