# U1 RailBank Core

**Version:** 0.2.0 · **Status:** engineering foundation, not authorized for live customer funds.

U1 RailBank is being built as a real-value financial system. This first code slice establishes signed payment instructions, owner/role-bound keys, denomination isolation, replay protection, an append-only hash-chained double-entry journal, and explicit separation between internal posting and external settlement.

## What this release does
- Ed25519-signed instructions using canonical JSON and version-specific domain separation. New instruction issuance can explicitly select `u1r/2`; historical `u1r/1` remains supported without rewriting signatures.
- Distinguishes contractual obligor, payer, debit account, payee, and credit account.
- Enforces account ownership and exact denomination matching. No implicit FX or conversion.
- Requires a separate payee acceptance signature before internal posting.
- Enforces idempotency keys, per-payer nonces, expiry, and key revocation.
- Posts balanced debit/credit journal entries atomically in SQLite.
- Adds a dual-control funding-evidence workflow: an operator proposes a funding record, a different auditor key approves it, and only then are internal asset/customer ledger entries posted. Asset accounts use debit-normal balances; customer accounts use credit-normal balances.
- Preserves journal history when migrating the earlier SQLite journal schema to allow both instruction and funding source IDs.
- Verifies a SHA-256 hash chain and transaction balance.
- Explicitly reports `external_settlement_status=NOT_INITIATED` and `external_receipt_verified=false`.

## What it does not do
No bank connectivity, custody, ACH, RTP, FedNow, card processing, deposits, withdrawals, lending, money transmission, regulatory approval, or external money movement. Internal balances are not proof of cash, reserve assets, enforceable claims, or third-party receipt. Funding evidence hashes and external references are recorded as submitted; the software does not fetch bank statements, authenticate provider APIs, validate signatures issued by a bank, or independently prove that cash exists. `VERIFIED_POSTED` is the legacy v0.1 status label: it means a distinct configured AUDITOR key approved the submitted evidence and internal ledger entries were posted. It is not independent bank verification. The v0.2 hardening state is named `INTERNAL_REVIEW_APPROVED_POSTED` to make that boundary explicit. Do not connect this to live funds until the legal entity, regulated operating model, sponsor bank/payment partners, safeguarding, compliance, security, reconciliation, and independent audit controls are established.

## Run on Windows
1. Install Python 3.11 or newer.
2. Open PowerShell in this folder.
3. Run:
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
py -m pip install -r requirements.txt
py -m pytest -q
```

## Critical integration rule
Existing U1-REC-001 / Standing Mark records must be imported as evidence-bearing records only after their source documents, key ownership, canonical signing bytes, authority, and legal basis are independently checked. This package deliberately does not seed or rewrite the previously stated $25,000 claim or its $5,000 allocation. A migration must preserve original IDs and hashes and mark every unverified field explicitly.

## State model
`PENDING_ACCEPTANCE -> ACCEPTED -> SETTLED_INTERNAL`

Funding workflow: `PENDING_REVIEW -> INTERNAL_REVIEW_APPROVED_POSTED`. Historical v0.1 records may retain `VERIFIED_POSTED`. The operator and auditor must be different identities and use separate role-bound keys. Approval creates a balanced debit to an `ASSET` account and credit to a `CUSTOMER` account. The evidence hash is a fingerprint, not proof of authenticity. The audit routine re-verifies the operator and auditor signatures against their registered public keys.

External settlement is a separate workflow and cannot be inferred from `SETTLED_INTERNAL` or `VERIFIED_POSTED`. A future external adapter must require independent provider/bank confirmation and a verifiable settlement reference before recording external receipt.


## Funding evidence signatures

New funding proposals and approvals use `u1r/funding/2` and the independent domain separator `U1-RAILBANK-FUNDING-v2\\x00`. Funding signatures cannot be replayed as payment-instruction signatures. The persisted `signing_version` field selects the verification path. Existing `u1r/funding-1` records remain verifiable using the legacy instruction-domain signing bytes; they are not rewritten during migration.

## v0.2 instruction defaults

New instructions default to `u1r/2`. Callers may explicitly request `u1r/1` only when preserving a legacy integration. Payment instructions currently accept only `CUSTOMER` accounts on both sides. Asset/customer funding entries are handled by the separate dual-control funding workflow.
