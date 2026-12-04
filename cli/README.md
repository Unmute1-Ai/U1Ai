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
/shell git status
/workspace ~/projects/u1
/model your-model-id
/quit
```

## Tool boundary

The first build exposes five tools to the model:

- `list_files`
- `read_file`
- `write_file`
- `git_status`
- `shell_exec`

File access is confined to the configured workspace. Known destructive shell patterns require explicit approval before execution. This is the first CLI enforcement layer; future U1 Sentinel integration should replace the lightweight local classifier with signed action envelopes, nonce/expiry binding, distinct approval where required, and tamper-evident receipts.
