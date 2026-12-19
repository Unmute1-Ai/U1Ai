# U1 Contradiction-Aware Evidence Engine

**Status:** first provider-neutral implementation  
**Module:** u1cli.evidence  
**Python:** 3.10+  
**Scope:** evidence compatibility and provenance only

## Purpose

The engine prevents agreement between retrieval witnesses from being mistaken
for proof. It evaluates a candidate claim against the requested subject,
attribute, and explicit qualifiers, then measures whether supporting witnesses
share source or derivation lineage.

It is reusable across model providers. Provider adapters and upstream parsers
must translate their outputs into the canonical types in u1cli.evidence.

## Contract

- **Interpretation:** an upstream parser supplies a QueryFrame; the frame is
  treated as untrusted structured data.
- **Evidence:** EvidenceClaim identifies the subject, attribute, value,
  qualifiers, and source. EvidenceObservation records each witness stance and
  its evidence and derivation references.
- **Assessment:** assess() returns one of compatible, contradicted, or
  insufficient, with reason codes and provenance groups.
- **Authority:** authority_granted is always false. This engine has no
  execute, approve, permission, or authorization API.

## What is checked

1. Exact canonical subject identity.
2. Exact canonical attribute identity.
3. Every explicit query qualifier, including distinctions such as
   purpose=personal versus purpose=business.
4. Refuting observations, with provenance required before a refutation can
   contradict a candidate. An unprovenanced refutation makes the assessment
   insufficient rather than silently suppressing the candidate.
5. Provenance overlap across supporting witnesses.

The module intentionally uses exact normalized identifiers, not fuzzy
similarity. Semantic extraction and alias resolution belong upstream and must
retain their provenance. A model-generated frame cannot silently override
source facts.

## Independence model

Different witness IDs or family labels do not establish independent evidence.
Two support observations are grouped when they share any evidence_ref or
basis_ref; transitive overlap also collapses into one group. Missing
provenance never counts as an independent support.

independent_support_count is descriptive. This module does not impose a
minimum witness threshold, change Jake's convergence rule, or manufacture a
confidence score. The caller's policy decides what evidence is sufficient.

## Jake regression cases

The focused tests encode the failure shapes reported in the December 9, 2026
fresh generalization run:

- **FX7:** purpose=personal rejects a business-email claim, even when four
  witness families support it through the same token/source lineage.
- **FG8:** Apple / company-founding-year rejects Matthew / birth-year.
- **FR14:** a compatible claim with one geometry support remains compatible;
  the evidence layer does not repeat the router's witness-count veto.
- **FR15:** request-form detection is upstream. The caller must construct a
  frame for imperative as well as interrogative requests; this module does not
  require a question mark.

These are focused regression fixtures derived from the report's described
failure modes. They are not the original 52-question raw dataset. The original
dataset and traces remain the authoritative frozen regression corpus and must
be wired into Jake's own test runner without editing or retuning them.

## Use

~~~python
from u1cli.evidence import (
    ContradictionAwareEvidenceEngine,
    EvidenceClaim,
    EvidenceObservation,
    EvidenceStance,
    QueryFrame,
)

assessment = ContradictionAwareEvidenceEngine().assess(
    QueryFrame(
        subject="Matthew",
        attribute="email address",
        qualifiers={"purpose": "personal"},
    ),
    EvidenceClaim(
        claim_id="identity:business-email",
        subject="Matthew",
        attribute="email address",
        value="business@example.invalid",
        source_id="vault:identity:business-email",
        qualifiers={"purpose": "business"},
    ),
    observations=(
        EvidenceObservation(
            witness_id="lexical-1",
            witness_family="lexical",
            stance=EvidenceStance.SUPPORTS,
            evidence_refs=("vault:identity:business-email",),
            basis_refs=("token:email", "token:address"),
        ),
    ),
)

assert assessment.disposition.value == "contradicted"
assert assessment.authority_granted is False
~~~

## Run tests

From the cli/ directory:

~~~bash
python -m unittest discover -s tests -v
~~~

## Integration boundary

The current repository contains the U1 provider-neutral harness foundation.
The Jake brain/router implementation and the original raw December 9 run
artifacts are not part of this CLI package. This commit therefore adds the
reusable engine and focused contract tests without changing Jake's standard
default, convergence flag, router thresholds, or any external deployment.
Jake integration is a separate adapter change against Jake's actual source
repository.
