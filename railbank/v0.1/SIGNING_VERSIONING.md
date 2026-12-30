# RailBank Signing Versioning

## Payment instructions

- New instructions default to `u1r/2`.
- `u1r/2` uses canonical JSON with sorted keys, compact separators, UTF-8 encoding, and non-finite JSON numbers rejected.
- Payment signatures use the domain separator `U1-RAILBANK-INSTRUCTION-v2\x00`.
- Historical `u1r/1` instructions retain their original signing bytes and are not rewritten.
- Callers may explicitly request `u1r/1` only for legacy compatibility.
- Unknown versions fail closed.

## Funding evidence

- New funding proposals and auditor approvals use `u1r/funding/2`.
- Funding signatures use the independent domain separator `U1-RAILBANK-FUNDING-v2\x00`.
- Funding and payment signatures are not interchangeable.
- The database persists `signing_version` with each funding record.
- Existing `u1r/funding-1` records remain verifiable with their historical signing bytes; migration does not re-sign them.
- Unknown funding signing versions fail closed.

## Compatibility and migration rules

1. Never change the version or signing domain of an existing record.
2. Never re-sign a historical instruction or funding record during migration.
3. Preserve original identifiers, signatures, timestamps, and hashes.
4. Verify the original key binding and authority separately from cryptographic signature validity.
5. Treat signature validity as proof that a key signed bytes, not proof that the underlying obligation or external funds exist.
6. External settlement requires a separate provider-authenticated confirmation and independent reconciliation.
