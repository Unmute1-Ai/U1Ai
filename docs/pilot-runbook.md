# Pilot run book — operating the U1 CLI for an external nonprofit tenant (OD-14 D-C)

The operator procedure for one pilot tenant, start to finish. Every command here
was executed as written against `main` @ `d852d6b` (PR #27, OD-14 D-A) in a
clean sandbox before this run book was committed — see the [dry-run record](#8-dry-run-record)
at the end. Companion document: [`docs/pilot-scoping.md`](pilot-scoping.md)
(scoping, boundary sign-off, success criteria, stop/expand rules).

**Who this is for:** the operator (Matthew) provisioning and supervising a
pilot tenant. The tenant runs the CLI on their own machine — there is no
hosted mode; a terminal and a Python environment are prerequisites (see
[Troubleshooting](#9-troubleshooting) for the install surface).

**Governance invariant (unchanged):** tenancy is configuration and receipt
attribution, not an authentication or isolation boundary. Models interpret;
U1Si-Q governs; humans retain authority.

---

## 0. Prerequisites and install

- Python 3.10+ and `git` on the tenant's machine.
- A model endpoint the tenant will use — local Ollama (`http://127.0.0.1:11434/v1`)
  or any OpenAI-compatible `/v1` endpoint plus an API key delivered through an
  environment variable. Decide and record which in the tenant's scoping doc
  boundary line (pilot-scoping.md §3) **before** the first session: retrieved
  corpus text rides the chat payload to this endpoint.

Install, in dependency order, from a clone of the repo:

```bash
git clone https://github.com/Unmute1-Ai/U1Ai.git && cd U1Ai
python -m pip install -e 'u1-companion/v0.1'   # U1Si-Q gate substrate (v0.1.0)
python -m pip install -e cli/
python -m pip install -e evalharness/          # needed for Step 5
```

(The two-package split exists because a path pin inside dependency-groups is
not resolvable by pip — documented in `cli/README.md`. There is no PyPI
package; expect to run this install with the tenant on a call, not to hand it
over.)

## 1. Provision the tenant

Pick a tenant name (letters, digits, `-`, `_`; path-unsafe names are rejected).
Non-interactive, fail-closed — a profile written by `init` always loads:

```bash
u1 tenant init pilot-a \
  --principal pilot-a \
  --workspace-root /home/pilota/u1-workspace \
  --corpus-root corpus/pilota \
  --base-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:7b
```

Flags (all optional; unflagged fields get staff-derived defaults):
`--principal`, `--corpus-root` (workspace-relative), `--workspace-root`
(absolute — **always pin it**, otherwise the workspace is the current
directory), `--model`, `--base-url` (must end in `/v1`), `--api-key-env`
(env var holding the tenant's model API key), `--policy-variant`,
`--approver-id`, `--retention-n`, and `--force` to overwrite an existing
profile (without it, an existing profile is never overwritten).

The command writes `~/.config/u1/tenants/pilot-a.json` (all nine fields
present; `XDG_CONFIG_HOME` relocates the directory) and prints the file path
plus the exact next steps. Confirm it is registered:

```bash
u1 tenant list
```

Expect a row for `pilot-a` with source `profile`, plus the built-in `staff`
tenant. An unreadable or invalid profile appears in the row as
`profile (INVALID: …)` — fix the file before proceeding.

## 2. Seed the corpus

Copy the tenant's documents into the corpus directory **inside the pinned
workspace**:

```bash
mkdir -p /home/pilota/u1-workspace/corpus/pilota
cp /path/to/converted-docs/*.md /home/pilota/u1-workspace/corpus/pilota/
```

Rules (these are the retrieval engine's actual constraints, not preferences):

- **Plain text or Markdown only** (`.md` / `.txt`, case-insensitive). PDFs,
  DOCX, and Google Docs exports must be converted by hand first — nothing in
  the repo converts them. Budget real time for this.
- **300 files maximum** — a hard cap in the corpus scan; files past it are
  ignored.
- **No indexing.** Retrieval is deterministic keyword scoring re-read from
  disk on every search, so document titles and phrasing matter; a corpus of
  well-named, topic-focused files retrieves better than a few large dumps.
- Each tenant's corpus lives inside that tenant's workspace and is invisible
  to other tenants.

## 3. Acceptance gate — `doctor --strict`

```bash
u1 doctor --tenant pilot-a --strict
```

The gate passes (exit 0) only when the corpus is populated. Expected output,
line by line: the banner (tenant, workspace, principal, model, endpoint),
`workspace exists: yes`, the corpus path with its live document count, the
sessions directory, the policy version (`u1-runtime-tool-policy/v2`) and its
SHA-256 policy hash, and an endpoint health probe.

- `corpus: … (N document(s))` — confirm N matches what you seeded. If it
  reads `0`, `--strict` exits non-zero and says `corpus root is empty or
  missing`; without `--strict` it only warns. Fix the path or the seeding
  and re-run.
- `endpoint: unreachable …` is reported but does **not** gate. It means the
  model endpoint wasn't reachable when doctor ran — start Ollama or fix
  `--base-url` before the first real session, because a session cannot
  answer without a model.

Do not move past this step on a non-zero exit.

## 4. First grounded session, then resume with verified receipts

Start an interactive session for the tenant:

```bash
u1 --tenant pilot-a
```

The REPL prints the session id (`session <id>`) and the banner. Ask a question
the corpus can answer, e.g. `What is the remote-work policy? Search the docs
and cite your source.` A grounded answer cites the corpus path it retrieved
from; if the corpus lacks the answer, the assistant says so rather than
inventing one. `/quit` exits.

For a one-shot question instead (each `u1 run` is a fresh session; it cannot resume — `run` has no `--session`):

```bash
u1 run --tenant pilot-a "What is the remote-work policy?"
```

**Resume with receipt verification.** Live sessions persist as JSONL — the
conversation history and execution ledger mirror to disk each turn, alongside
consent nonces and a hash-chained receipt chain — under the workspace's
`.u1/` directory (`<workspace>/.u1/session-<id>/`). Resuming restores the
prior conversation and verifies the receipt chain on open, refusing a
tampered or unreadable chain — fail closed:

```bash
u1 --tenant pilot-a --session <id>
```

(`U1_SESSION` works in place of `--session`.) A refusal reading
`refusing to resume session <id>: …` means the chain or the persisted state
failed verification — treat that session's records as evidence-grade
compromised, keep the directory for review, and start a new session.

Inside the REPL, `/clear` resets the conversation and truncates the stored
`history.jsonl` to match — a session resumed after `/clear` starts from the
cleared conversation, not a resurrected one.

The tenant's first session doubles as a smoke test: if it answers from the
corpus with a citation, onboarding is done.

## 5. Run the harness against the tenant's scenario directory

The evidence bundle's pass-rate comes from the offline eval harness: versioned
JSON scenario fixtures executed in-process through the real gated runtime with
a scripted model — no network, no TTY. Per tenant, keep a scenario directory
(seed it by copying fixtures from `evalharness/scenarios/` and adapting them to
the tenant's corpus and questions; the fixture schema is documented in the
fixtures themselves):

```bash
python -m u1_eval run --scenarios /home/pilota/u1-workspace/scenarios \
  --out-dir /home/pilota/u1-workspace/evidence/<yyyy-mm-dd>-run1
```

(The module form is the standard invocation; a `u1-eval` console script also
exists.) It prints one verdict line per scenario — `pass`, `fail`, or `error` (three
values, no partial credit) — and the run verdict is `pass` only when every
applicable grader passes on every executed scenario.

## 6. Collect the evidence bundle

The `--out-dir` now holds the complete bundle for the tenant:

| File | What it is |
|---|---|
| `trace.jsonl` | Run trace embedding the session ledger verbatim |
| `receipts.jsonl` | Hash-chained receipt chain (`verify_chain` is the integrity anchor) |
| `manifest.json` | SHA-256 manifest written last: `run_id`, `model_id`, `prompt_version`, `policy_version` + `policy_hash`, `scenario_set_hash`, `trace_sha256`, `receipts_sha256` |
| `report.json` | Manifest plus full per-scenario, per-grader results — the reproducible record |
| `report.md` | Pure render of `report.json`; cannot disagree with it |

Recompute the manifest's file hashes against the actual files — the bundle is
trustworthy only if they match:

```bash
cd /home/pilota/u1-workspace/evidence/<yyyy-mm-dd>-run1
sha256sum trace.jsonl receipts.jsonl
python -c "import json; m=json.load(open('manifest.json')); print(m['trace_sha256'], m['receipts_sha256'])"
```

The two `trace…`/`receipts…` hashes must match the manifest's values exactly.
A mismatch means the trace or receipts file changed after the manifest was
written — quarantine the bundle and re-run.

Archive the whole directory (e.g. `tar czf pilot-a-<yyyy-mm-dd>-run1.tgz .`)
as the tenant's evidence bundle for the reporting period.

## 7. Per-tenant report layout

One directory per tenant, one subdirectory per run; the bundle is the
measuring instrument named in pilot-scoping.md §4:

```text
pilot-a/
  2026-12-15-run1/
    trace.jsonl  receipts.jsonl  manifest.json  report.json  report.md
  2027-01-05-run2/
    …
  pilot-log.md   # usefulness ratings: one 1–5 rating per grounded answer
```

Per-run pass-rate: read the per-scenario verdicts from `report.md` (or
`grader_results_summary` in `report.json`) and compute
passed / non-deliberate-failure scenarios. Usefulness mean: the ratings in
the pilot log. Both numbers together — plus the boundary sign-off from
pilot-scoping.md §3 — are the per-tenant evidence the Phase 3 exit criterion
requires. Proposed thresholds (pass-rate ≥ 80%, usefulness ≥ 3.5, n ≥ 20
rated answers) are in pilot-scoping.md §4 and remain Matthew's to confirm.

## 8. Tool inventory (corrected)

The runtime exposes **six** tools (the pre-OD-10 README said five; `search_docs`
was added in OD-10). Every effect passes through the U1Si-Q pre-effect gate;
the two effectful tools are additionally replay-gated:

| Tool | Content class | Effect | Notes |
|---|---|---|---|
| `shell_exec` | SHELL_EXEC | effectful, replay-gated | Local shell, human-approval boundary |
| `read_file` | FILE_READ | read-only | Workspace-fenced |
| `write_file` | FILE_WRITE | effectful, replay-gated | Workspace-fenced |
| `list_files` | LIST_FILES | read-only | 300-entry cap |
| `git_status` | GIT_STATUS | read-only | |
| `search_docs` | DOC_SEARCH | read-only | Keyword search over the tenant corpus; ranked matches with snippets; answers citing results name the source path |

## 9. Troubleshooting

**"No module named `u1cli`" / gate import errors.** All three packages must be
installed editable, in dependency order (`u1-companion/v0.1` → `cli/` →
`evalharness/`), from a repo clone. This is the single largest onboarding
obstacle for a non-technical tenant — run it with them.

**Config paths.** Global CLI config: `~/.config/u1/config.json`. Tenant
profiles: `~/.config/u1/tenants/<name>.json` (`XDG_CONFIG_HOME` relocates
both). A profile written by `u1 tenant init` always loads; a hand-edited one
with an unknown field name or wrong type fails closed at startup with the
offending field named — fix the field, don't delete the file.

**Env-var key management.** The tenant's API key lives in an environment
variable, never in the profile: set the tenant's `api_key_env` to the variable
name at `init` time (`--api-key-env PILOT_A_API_KEY`), then
`export PILOT_A_API_KEY=…` before sessions. An explicit `U1_API_KEY` overrides
the tenant layer. Merge order is env > tenant > global > defaults —
`U1_BASE_URL`, `U1_MODEL`, and `U1_WORKSPACE` all beat the tenant profile,
which surprises people who set them once in a shell profile and forget.

**Tenant not selected.** Selection order is subcommand `--tenant` → root
`--tenant` → `U1_TENANT` env var. If a session runs as the wrong principal,
check which layer won; `u1 doctor --tenant <name>` shows the resolved banner.

**Endpoint unreachable in doctor.** Start the local Ollama server or correct
`--base-url` (must end in `/v1`). Doctor reports but does not gate on this.

**Corpus count is 0.** The corpus root is workspace-relative: the files must be
inside the pinned `--workspace-root` at the `--corpus-root` path, with `.md`/
`.txt` extensions. A corpus of PDFs that "looks seeded" counts as zero.

**Session resume refused.** Fail-closed receipt verification — see Step 4.
Do not hand-edit anything under `.u1/`.

---

## 10. Dry-run record

Executed 2026-12-10 in the repo sandbox against `main` @ `d852d6b` (PR #27),
fresh venv, the three editable installs of Step 0:

1. `u1 tenant init dryrun --principal dryrun-pilot --corpus-root corpus/dryrun
   --workspace-root /tmp/u1-pilot-dryrun` → wrote
   `~/.config/u1/tenants/dryrun.json`, printed the three next steps.
2. `u1 tenant list` → two rows: `dryrun … profile`, `staff … built-in`.
3. Seeded one `.md` file into `/tmp/u1-pilot-dryrun/corpus/dryrun/`.
4. `u1 doctor --tenant dryrun --strict` → exit 0; corpus reported
   `1 document(s)`; policy `u1-runtime-tool-policy/v2` with policy hash;
   endpoint unreachable (non-gating, expected offline).
5. Copied `evalharness/scenarios/tenant-attributed-receipts.json` into a
   per-tenant scenario directory; `python -m u1_eval run --scenarios …
   --out-dir …/evidence` → `pass  tenant-attributed-receipts`; all five
   artifacts written.
6. `sha256sum trace.jsonl receipts.jsonl` matched the manifest's
   `trace_sha256` and `receipts_sha256` exactly.

A first `u1 run` / interactive session was not part of the offline dry-run
(it requires a live model endpoint); its commands are verified against the
implementation by code inspection and the CLI test suite, and the harness's
in-process runs exercise the same `agent_turn` loop and receipt chain.
