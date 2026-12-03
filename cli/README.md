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
