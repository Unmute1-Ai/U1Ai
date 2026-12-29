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

The v2 primitives are isolated in `signing_v2.py`. They are not yet wired into the existing payment-instruction API. That integration requires an explicit versioned issuance and verification path, plus migration tests, before u1r/2 can be used for live workflows.
