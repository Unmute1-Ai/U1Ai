# U1 Desktop Orchestrator

**Branch:** `feat/u1-astra-desktop-orchestrator`  
**Foundation:** U1-AHC 1.0 provider-neutral runtime  
**Design-time build model:** Astra  
**Execution authority:** host-owned U1Si-Q / Sentinel + explicit human approval

## Product contract

One local control plane coordinates AI work across connected computers. It presents:
- **Notifications:** attention queue for approval requests, failures, and completed work.
- **Tasks:** durable task records with queued, running, waiting-approval, completed, failed, and cancelled states.
- **Model per chat:** model selection is stored per conversation, not globally.
- **Skills:** versioned, repeatable workflows with explicit input/output contracts.
- **Live desktop:** opt-in, visible observation of a connected desktop session.
- **Takeover:** human pause/stop and direct control; agent execution must yield immediately.

## Non-negotiable boundaries

1. Provider adapters translate protocols. They do not own identity, memory, permissions, or authority.
2. Model output is an untrusted proposal, never an authorization decision.
3. Consequential actions require host authorization and any required human approval before effects.
4. Notifications and task status are evidence of workflow state, not permission.
5. Desktop observation is opt-in, visibly indicated, and scoped to a connected device/session.
6. Takeover invalidates pending action approvals and pauses new effects.
7. No silent remote control, background capture, credential scraping, or cross-device execution without a device-bound grant.
8. Windows x64 is a first-class target; Apple Silicon is supported through the same provider-neutral control plane.

## Current implementation in this branch

- `u1cli.desktop_control.DesktopControlStore`: SQLite-backed task queue metadata, notifications, and per-conversation model selection.
- `u1-desktop`: loopback-only local dashboard with task creation/listing, notification read state, and Astra/model selection.
- State transitions are validated; approval-waiting, failed, and completed transitions emit notifications.
- Local database directory/file permissions are restricted where supported.
- Tests cover persistence, state validation, notification behavior, and model isolation.
- The dashboard explicitly reports unconnected model inference, skill execution, device pairing, live desktop observation, takeover, and signed Glass Box receipt persistence.

## Integration gates still open

- Bind task execution to `AgentRuntime` and the provider registry.
- Configure Astra as a selectable model only through a verified provider endpoint/model identifier; do not invent an API endpoint or claim the ChatGPT runtime is directly callable.
- Add a local desktop UI and authenticated device pairing.
- Add live desktop observation and takeover adapters for Windows UI Automation and macOS Accessibility APIs.
- Persist signed Glass Box receipts and durable replay protection.
- Run cross-provider contract tests and real device tests on Windows x64 and Apple Silicon.

This document describes the shipped code in this branch and the remaining engineering work. It does not claim that unimplemented integrations are live.
