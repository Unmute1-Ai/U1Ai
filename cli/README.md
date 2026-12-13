# U1 CLI

U1AI's terminal agent: natural-language coding and shell work with bounded local tools.

## Install locally

```bash
cd cli
python -m pip install -e .
```

## Configure OpenAI

```bash
export OPENAI_API_KEY=...
u1 configure --provider openai --model gpt-4.1-mini --workspace ~/projects
u1
```

The OpenAI provider uses the native Responses API. The model ID is configurable; choose a model enabled for your API project.

## Configure an OpenAI-compatible endpoint

```bash
u1 configure --provider compatible \
  --base-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:7b \
  --workspace ~/projects
```

Environment variables are supported:

```bash
export U1_PROVIDER=openai
export OPENAI_API_KEY=...
export U1_MODEL=gpt-4.1-mini
export U1_WORKSPACE=$PWD
```

Use U1_BASE_URL to override the API base URL. U1_API_KEY remains supported for compatible providers. Prefer environment variables over storing credentials in config.

## Commands

```bash
u1                         # interactive agent shell
u1 run "inspect this repo" # one-shot task
u1 doctor                  # endpoint/workspace health check
u1 configure ...           # persist settings
```

Inside the interactive terminal:

```text
/help
/status
/clear
/shell <cmd>
/workspace ~/projects/u1
/model your-model-id
/quit
```

## Tool boundary

The harness exposes five tools to the model:

- `list_files`
- `read_file`
- `write_file`
- `git_status`
- `shell_exec`

File access is confined to the configured workspace. Shell execution requires approval by default; only a narrow set of read-only inspection and test commands can run without approval. Config directories and config files are restricted to owner-only permissions where the operating system supports it.

The OpenAI provider uses the native Responses API, function tools, and local conversation state with API response storage disabled. The compatible provider retains the existing Chat Completions protocol.

This CLI does not yet integrate the signed U1 Sentinel authorization-envelope and receipt-ledger implementation. Its local approval prompt is a defensive CLI boundary, not a claim of complete U1Si-Q enforcement.

Run the CLI tests from this directory:

```bash
python -m unittest discover -s tests -v
```


## Universal harness foundation (U1-AHC 1.0)

The universal harness is being built as a provider-independent control plane.
Provider adapters translate between vendor APIs and the canonical types in
`u1cli.contract`; provider-specific message formats must not own user identity,
profile, memory, permissions, or authority.

Current foundation:

- `u1cli.contract`: canonical messages, tool specifications, tool calls,
  turn requests/results, adapter protocol, and explicit provider registry.
- `u1cli.state_store`: local SQLite profile and memory storage shared across
  providers, plus a hash-chained local event history.
- `u1cli.evidence`: contradiction-aware claim assessment, exact subject and
  attribute matching, qualifier checks, refutation handling, and provenance
  lineage grouping.
- `tests/test_universal_contract.py`: contract validation, profile persistence,
  principal scoping, and event-chain tamper detection.
- `tests/test_contradiction_aware_evidence.py`: FX7, FG8, FR14, provenance
  correlation, missing-lineage, and refutation regression fixtures.

Important boundaries:

- This state-store foundation is not yet wired into the interactive CLI or
  provider adapters.
- The evidence engine is a deterministic assessment component. It does not
  assign confidence, decide final answer policy, or grant authority.
- The current executable CLI still supports OpenAI Responses and an
  OpenAI-compatible Chat Completions endpoint; native Claude and Gemini
  adapters are not implemented yet.
- The local event chain is tamper-evident, not signed, and is not an
  authorization credential or a Glass Box receipt.
- SQLite data is local and file permissions are restricted where supported;
  database encryption at rest and cross-device synchronization are not
  implemented.
- No model can grant itself permissions. The U1Si-Q/Sentinel authority gate
  remains a required separate integration before consequential tools can be
  treated as governed execution.

See `CONTRADICTION_AWARE_EVIDENCE.md` for the evidence contract and integration
boundary. The December 9, 2026 Jake fresh-generalization dataset remains a
frozen external regression corpus; the focused CLI fixtures are not a
replacement for its original raw questions and traces.
