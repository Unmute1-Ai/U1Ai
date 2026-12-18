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
- `tests/test_universal_contract.py`: contract validation, profile persistence,
  principal scoping, and event-chain tamper detection.

Important boundaries:

- This state-store foundation is not yet wired into the interactive CLI or
  provider adapters.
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


## U1 universal runtime (U1-AHC 1.0)

The provider-neutral runtime is available as an additive layer under
`u1cli.runtime`. It uses the canonical contract in `u1cli.contract`
and an explicit `ProviderRegistry`. The runtime, not the model or provider,
owns tool execution:

- `u1cli.authorization` defines the host authorization contract and a
  deny-by-default implementation.
- `u1cli.runtime.AgentRuntime` wraps every provider tool callback. A call
  must be declared in the canonical request, have a registered host handler,
  and receive an explicit allow decision from the host authorizer before
  the handler can execute.
- Authorization policy errors, missing policies, unknown tools, and
  malformed decisions fail closed. Provider output cannot grant permission.
- Audit events record turn start/completion and tool authorization,
  denial, failure, and completion. The existing SQLite chain is
  tamper-evident, not signed and not a Glass Box receipt.

Provider adapters currently include:
- `OpenAICompatibleAdapter`: OpenAI Chat Completions-compatible endpoints,
  including local OpenAI-compatible servers. Set `provider_id` to a
  deliberate registry key such as `openai`, `ollama`, or `muse`;
  the endpoint must implement the Chat Completions tool-call protocol.
- `AnthropicMessagesAdapter`: native Anthropic Messages API.
- `GeminiAdapter`: Google Gemini generateContent API.

Example wiring (the host must supply its real authorization policy and
real tool handlers):

```python
from u1cli.authorization import DenyByDefaultAuthorizer
from u1cli.contract import ProviderRegistry
from u1cli.providers import (
    AnthropicMessagesAdapter,
    GeminiAdapter,
    OpenAICompatibleAdapter,
)
from u1cli.runtime import AgentRuntime

registry = ProviderRegistry()
registry.register(OpenAICompatibleAdapter(
    provider_id="openai",
    base_url="https://api.openai.com/v1",
    api_key="...",
))
registry.register(AnthropicMessagesAdapter(api_key="..."))
registry.register(GeminiAdapter(api_key="..."))

runtime = AgentRuntime(
    providers=registry,
    authorizer=DenyByDefaultAuthorizer(),  # safe until Sentinel is wired
)
```

The adapters are transport implementations, not proof of live vendor
connectivity. Tests use mocked HTTP responses and do not require credentials
or make network calls. The runtime currently supplies a host authorization
interface, not a completed U1Si-Q/Sentinel production integration. Signed
Glass Box receipts, replay-safe consequential execution, persistent shared
conversation memory, provider parity evaluation, and live credential-backed
smoke tests remain release gates.


### U1Si-Q / SentinelV3 authority bridge

`u1cli.sentinel.SentinelV3Authorizer` adapts the runtime to the existing
`u1_briefops.sentinel.SentinelV3` API. The host must install/import the
U1 BriefOps Sentinel package, initialize Sentinel with trusted issuers and
principal/action policy, cryptographically admit model manifests, and admit
the runtime component before constructing the adapter.

```python
from u1_briefops.sentinel import SentinelV3
from u1cli.sentinel import SentinelV3Authorizer
from u1cli.runtime import AgentRuntime

sentinel = SentinelV3(
    trusted_issuers={"your-configured-model-issuer"},
    policy={"your-authenticated-principal": {"write_note"}},
)
# Admit signed model and component manifests using Sentinel's admission APIs.
# Do not copy the example issuer or policy into a real deployment.
authorizer = SentinelV3Authorizer(
    sentinel=sentinel,
    component_id="your-admitted-runtime-component",
)
runtime = AgentRuntime(
    providers=registry,
    authorizer=authorizer,
)
```

The bridge binds tool name, arguments, provider, and model into the proposed
resource digest. It requires an admitted model and component, asks Sentinel
for an ALLOW, verifies the receipt's SHA3-256 hash and Ed25519 signature,
then consumes Sentinel's exact single-use credential before returning ALLOW
to the runtime. The host handler therefore cannot run before credential
consumption. The signed receipt hash/signature are copied into the runtime
audit chain; the credential itself is never copied into that audit record.

This is a real code-level adapter, not a configured production authority
deployment. The CLI wheel does not vendor or install the sibling
`briefops/2026-09-10` package. The host must provide that package and its
trusted configuration. The bridge tests use a contract-faithful fake
Sentinel; a credential-backed end-to-end test against the installed
BriefOps Sentinel package remains a release gate.


## U1 Desktop Orchestrator

Install the CLI package, then launch the local control plane:

```bash
python -m pip install -e .
u1-desktop
```

Open `http://127.0.0.1:8765` in your browser. The dashboard stores task and notification metadata locally in `~/.u1/desktop/control.sqlite3`. Set `U1_DESKTOP_DB` to choose another database path and `U1_DESKTOP_PORT` to change the local port.

The first dashboard milestone includes persistent task records, notification read state, and model selection per conversation. It is loopback-only and does not yet execute queued tasks, connect model inference, pair other computers, capture desktop screens, run skills, or implement remote takeover. Astra is shown as the requested model label; inference requires a separately configured, verified provider endpoint and model ID.
