# Provider settlement boundary v0.3

## Purpose
This layer accepts a provider-signed confirmation and reconciles it against an already-issued RailBank payment instruction. It does not initiate a payment, custody funds, or connect to a live institution.

## Trust model
- Provider public keys are provisioned out-of-band by deployment configuration.
- A confirmation is verified with Ed25519 using the domain separator `U1-RAILBANK-EXTERNAL-SETTLEMENT-v1\0`.
- The signed payload binds provider, key ID, event ID, instruction ID, idempotency key, exact minor-unit amount, ISO currency, provider reference, status, and timezone-aware settlement timestamp.
- Only `POSTED` is eligible for external receipt verification. `PENDING`, `RETURNED`, and `REJECTED` never establish receipt.
- Exact duplicate provider events are idempotent. Reuse of an event ID with changed content fails. A second event cannot settle the same instruction twice for the same provider.
- Provider event signatures prove that a configured provider key signed the payload. Operational onboarding must independently verify that the key actually belongs to the contracted provider.

## Adapter contract
A live adapter must implement provider-specific authentication, payment initiation, status retrieval, webhook verification, key rotation, rate limits, and retry policy. It must return the exact signed confirmation envelope consumed by `SettlementReconciler`. Never accept client-submitted claims of settlement.

## Current implementation
`settlement.py` implements the trust registry and durable reconciler. Tests use an ephemeral Ed25519 sandbox key only. No provider API, credentials, live payment initiation, or actual funds are involved.

## Before live use
Select a sponsor bank/payment provider and rail; complete legal and compliance review; execute provider agreements; obtain official signing-key and webhook specifications; provision secrets through a managed secret store; implement provider-specific idempotency and status polling; independently reconcile provider statements; and complete security, operational, dispute, refund, and audit controls.
