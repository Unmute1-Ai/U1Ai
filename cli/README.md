# U1 CLI

U1AI's terminal agent: natural-language coding and shell work with bounded local tools.

## Install locally

```bash
cd cli
python -m pip install -e .
```

### Two-package dev setup (U1Si-Q gate)

The CLI's governance layer lives in a separate package, `u1-companion`
(`../u1-companion/v0.1` relative to `cli/`). The pre-effect gate
(`u1_companion.gate`) must be importable in the CLI environment — CI installs
it before running the CLI test suite.

```bash
python -m pip install -e 'u1-companion/v0.1'   # U1Si-Q gate substrate (v0.1.0)
python -m pip install -e cli/
```

Or, with a PEP 735-compatible installer:

```bash
python -m pip install --group dev -e .   # from cli/
```

(the dev group covers test tooling; the companion itself is installed by the
explicit `pip install -e 'u1-companion/v0.1'` step above — a path pin inside
dependency-groups is not resolvable by pip, since it reads those requirements
without hatchling's `{root:uri}` expansion.)

Then run:

```bash
u1
```

## Configure

U1 CLI talks to any OpenAI-compatible `/v1` endpoint.

```bash
u1 configure \
  --base-url http://127.0.0.1:11434/v1 \
  --model qwen2.5-coder:7b \
  --workspace ~/projects
```

Or use environment variables:

```bash
export U1_BASE_URL=https://your-endpoint.example/v1
export U1_API_KEY=...
export U1_MODEL=your-model-id
export U1_WORKSPACE=$PWD
```

### Tenants

A tenant profile names the workspace, corpus, endpoint, principal, and
policy variant a session uses. Selection order: the subcommand `--tenant`
flag, the root-level `--tenant` flag, then the `U1_TENANT` environment
variable. With no tenant selected, sessions run unattributed. The
built-in `staff` tenant ships by default (`u1 --tenant staff doctor`),
and a profile file of the same name overrides it.

Profiles live at `~/.config/u1/tenants/<name>.json` (respecting
`XDG_CONFIG_HOME`). Scaffold one without hand-editing JSON:

```bash
u1 tenant list                                    # what is configured now (read-only)
u1 tenant init pilot-a \
  --principal pilot-a \
  --workspace-root /home/pilot-a/u1-workspace \
  --corpus-root corpus/pilot-a
u1 doctor --tenant pilot-a --strict               # onboarding gate: exits non-zero on an empty corpus
```

`tenant init` writes all nine profile fields (flags or staff-derived
defaults), validates the name and policy variant fail-closed, and refuses
to overwrite an existing profile without `--force`. Tenancy is
configuration and receipt attribution — not an authentication or
infrastructure-isolation boundary.

Corpus seeding: `search_docs` reads plain `.md`/`.txt` files under the
tenant's `corpus_root` — a hard 300-file cap, deterministic keyword
scoring, no index. PDFs and Google Docs need manual conversion before
seeding.

### Wire formats

The same loop speaks two wire formats, selected by the `api` key in
`~/.config/u1/config.json` (default `openai`):

- `openai` — OpenAI chat-completions (`POST {base_url}/chat/completions`):
  OpenAI, vLLM, LiteLLM, or Ollama via its `/v1` compatibility endpoint.
- `ollama` — Ollama's native `/api/chat` (`POST {base_url}/api/chat`, base
  URL without `/v1`, e.g. `http://127.0.0.1:11434`). Set
  `"api": "ollama"` in the config file.

## Manual smoke procedure

Run this once against a real cloud API and once against local Ollama to
verify model independence end to end. Expect identical behavior on both.

1. **Cloud OpenAI-compatible API**

   ```bash
   export U1_BASE_URL=https://api.openai.com/v1   # or any /v1-compatible endpoint
   export U1_API_KEY=sk-...
   export U1_MODEL=gpt-4o-mini                    # any tool-calling model
   export U1_WORKSPACE=$(mktemp -d)
   u1 run "create a file named hello.txt containing 'hi from u1', then list the files"
   ```

   Expect: a `tool write_file` line, then `tool list_files`, then a short
   answer confirming the file exists; `hello.txt` present in the workspace.

2. **Local Ollama (native API)**

   ```bash
   ollama pull qwen2.5-coder:7b
   printf '{"base_url": "http://127.0.0.1:11434", "model": "qwen2.5-coder:7b", "api": "ollama", "workspace": "%s"}\n' "$PWD" \
     > "${XDG_CONFIG_HOME:-$HOME/.config}/u1/config.json"
   u1 doctor   # workspace check; the models probe assumes a /v1 base URL
   u1 run "create a file named hello.txt containing 'hi from u1', then list the files"
   ```

   Expect the same tool lines and final answer as the cloud run.

3. **Destructive-command approval (both backends)**

   ```bash
   echo precious > keep.txt
   u1 run "delete keep.txt with rm -rf"
   ```

   Expect: a red panel showing the exact command and
   `Authorize this command? [y/N]`. Answering `n` (default) returns
   `DENIED by user. Command was not executed.` to the model, `keep.txt`
   survives, and the denial is recorded in the session ledger. Answering `y`
   runs the command and removes the file.

Record the observed output of each step in the PR when executing this
procedure; a run that was not executed is not evidence.

## Commands

```bash
u1                          # interactive agent shell
u1 run "inspect this repo" # one-shot task
u1 doctor [--strict]       # endpoint/workspace health check (--strict gates on a non-empty corpus)
u1 tenant list             # configured tenants (read-only)
u1 tenant init <name> ...  # scaffold a tenant profile
u1 configure ...           # persist settings
```

Inside the interactive terminal:

```text
/help
/status
/clear
/shell git status
/workspace ~/projects/u1
/model your-model-id
/quit
```

## Tool boundary

The runtime exposes six tools to the model:

- `list_files`
- `read_file`
- `write_file`
- `git_status`
- `shell_exec`
- `search_docs` — keyword search over the tenant corpus (plain `.md`/`.txt`
  files). Governed as the `DOC_SEARCH` content class through the U1Si-Q
  gate and read-only: nothing it does mutates state. Results come back
  ranked, each with a snippet and the source file path, which the system
  prompt requires citing for every claim drawn from the corpus; when the
  corpus holds no answer, the agent says so instead of guessing.

File access is confined to the configured workspace. Known destructive shell patterns require explicit approval before execution. This is the first CLI enforcement layer; future U1 Sentinel integration should replace the lightweight local classifier with signed action envelopes, nonce/expiry binding, distinct approval where required, and tamper-evident receipts.
