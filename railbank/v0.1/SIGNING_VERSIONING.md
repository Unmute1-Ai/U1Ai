# RailBank signing version transition

## Why this file exists

The existing `u1r/1` signing implementation is retained unchanged so previously issued signatures are not silently invalidated. Its historical domain-separator byte sequence is preserved as a compatibility constant.

New `u1r/2` payloads use `U1-RAILBANK-INSTRUCTION-v2\x00`, where the final byte is an actual NUL byte. The v2 signer refuses payloads that do not declare `version: "u1r/2"`, uses deterministic canonical JSON, rejects non-finite JSON numbers, and verifies Ed25519 signatures over the version-specific domain plus canonical payload bytes.

## Migration rules

1. Never rewrite, re-sign, or relabel a historical u1r/1 instruction as u1r/2.
2. Keep original payload bytes, signatures, key IDs, timestamps, and hashes available for audit.
3. New issuance must explicitly opt into u1r/2 and persist the version with the signed payload.
4. Verification must dispatch by the signed payload's declared version. Unknown versions fail closed.
5. A version change does not establish payer identity, key ownership, legal authority, asset backing, or external settlement.

The versioned instruction lifecycle now dispatches issuance, verification, and payee acceptance by the signed payload version. `u1r/1` retains the historical acceptance payload and domain bytes. `u1r/2` uses the NUL-byte domain separator for both payer instruction and payee acceptance signatures. Unknown versions fail closed. Tests cover the v2 lifecycle and submit-time account authorization. This is still an internal ledger protocol, not external settlement.


The v0.2 branch includes a journal-audit path that rechecks stored funding proposal and auditor signatures against the registered public keys before reporting the journal as valid.
