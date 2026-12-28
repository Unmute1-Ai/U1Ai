# Security and control boundaries

1. AI may prepare or explain an instruction; it cannot authorize or execute it.
2. Payer and payee acceptance keys are distinct, owner-bound, and role-bound.
3. No key may be treated as authority merely because its public key appears in a payload.
4. All amounts are integer minor units and carry an explicit denomination.
5. Contractual obligor, instruction payer, ledger debit account, and ledger credit account are separate fields.
6. Journal rows are append-only. Corrections require new compensating entries, never mutation/deletion.
7. Internal posting and external settlement are separate states and separate evidence domains.
8. A ledger entry is not proof of cash, reserves, a legally enforceable debt, or external receipt.
9. No live payment connector is included in v0.1.0.
10. Production use requires threat modeling, key custody/HSM design, database hardening, independent audit, disaster recovery, reconciliation, fraud/AML/sanctions controls, privacy review, and legal/regulatory sign-off.

## Known v0.1.0 limitations
- SQLite is a local development store, not a production multi-tenant ledger database.
- Key material is passed by the caller; no HSM/KMS custody or secure signing service exists.
- Opening balances are not minted or proven by this engine; they must be separately evidenced and reconciled.
- External evidence table is reserved but no verification workflow is exposed.
- Reversal, dispute, holds, limits, dual-control operations, and multi-currency settlement are not implemented.
- No claim enforceability or asset valuation is assessed by software.
