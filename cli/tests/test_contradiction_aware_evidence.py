from __future__ import annotations

import unittest

from u1cli.evidence import (
    ContradictionAwareEvidenceEngine,
    EvidenceClaim,
    EvidenceDisposition,
    EvidenceObservation,
    EvidenceStance,
    QueryFrame,
)


class ContradictionAwareEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = ContradictionAwareEvidenceEngine()

    def test_fx7_personal_email_rejects_business_email(self):
        query = QueryFrame(
            subject="Matthew",
            attribute="email address",
            qualifiers={"purpose": "personal"},
        )
        claim = EvidenceClaim(
            claim_id="identity:business-email",
            subject="Matthew",
            attribute="email address",
            value="matthew@u1ai.app",
            source_id="vault:identity:business-email",
            qualifiers={"purpose": "business"},
        )
        observations = tuple(
            EvidenceObservation(
                witness_id=f"W{i}",
                witness_family=family,
                stance=EvidenceStance.SUPPORTS,
                evidence_refs=("vault:identity:business-email",),
                basis_refs=("token:email", "token:address"),
            )
            for i, family in enumerate(("lexical", "question-index", "geometry", "semantic"), 1)
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.CONTRADICTED)
        self.assertIn("QUALIFIER_MISMATCH:purpose", result.reason_codes)
        self.assertEqual(result.independent_support_count, 1)
        self.assertEqual(result.correlated_support_count, 3)
        self.assertFalse(result.authority_granted)

    def test_fg8_rejects_wrong_subject_and_wrong_attribute(self):
        query = QueryFrame(subject="Apple", attribute="company founding year")
        claim = EvidenceClaim(
            claim_id="identity:birth-year",
            subject="Matthew",
            attribute="birth year",
            value="1992",
            source_id="vault:identity:birth-year",
        )

        result = self.engine.assess(query, claim)

        self.assertEqual(result.disposition, EvidenceDisposition.CONTRADICTED)
        self.assertIn("SUBJECT_MISMATCH", result.reason_codes)
        self.assertIn("ATTRIBUTE_MISMATCH", result.reason_codes)

    def test_fr14_single_geometry_support_is_preserved_as_compatible(self):
        query = QueryFrame(subject="U1", attribute="authorization rule")
        claim = EvidenceClaim(
            claim_id="interpretation-never-authorization",
            subject="U1",
            attribute="authorization rule",
            value="Interpretation never authorizes action.",
            source_id="vault:u1:interpretation-never-authorization",
        )
        observations = (
            EvidenceObservation(
                witness_id="W3",
                witness_family="geometry",
                stance=EvidenceStance.SUPPORTS,
                evidence_refs=("vault:u1:interpretation-never-authorization",),
                basis_refs=("claim:authorization-rule",),
            ),
            EvidenceObservation(
                witness_id="W2",
                witness_family="question-index",
                stance=EvidenceStance.NEUTRAL,
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.COMPATIBLE)
        self.assertEqual(result.independent_support_count, 1)
        self.assertFalse(result.authority_granted)

    def test_distinct_sources_and_basis_are_distinct_lineages(self):
        query = QueryFrame(subject="U1", attribute="privacy guarantee")
        claim = EvidenceClaim(
            claim_id="privacy:local-first",
            subject="U1",
            attribute="privacy guarantee",
            value="Raw biometric data stays on-device.",
            source_id="source:architecture",
        )
        observations = (
            EvidenceObservation(
                "retriever-a", "lexical", EvidenceStance.SUPPORTS,
                evidence_refs=("source:architecture",),
                basis_refs=("span:architecture-4",),
            ),
            EvidenceObservation(
                "retriever-b", "semantic", EvidenceStance.SUPPORTS,
                evidence_refs=("source:independent-audit",),
                basis_refs=("span:audit-2",),
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.COMPATIBLE)
        self.assertEqual(result.independent_support_count, 2)
        self.assertEqual(result.correlated_support_count, 0)

    def test_shared_basis_collapses_different_witness_families(self):
        query = QueryFrame(subject="U1", attribute="privacy guarantee")
        claim = EvidenceClaim(
            claim_id="privacy:local-first",
            subject="U1",
            attribute="privacy guarantee",
            value="Raw biometric data stays on-device.",
            source_id="source:architecture",
        )
        observations = (
            EvidenceObservation(
                "retriever-a", "lexical", EvidenceStance.SUPPORTS,
                evidence_refs=("source:a",), basis_refs=("feature:shared-token-overlap",),
            ),
            EvidenceObservation(
                "retriever-b", "geometry", EvidenceStance.SUPPORTS,
                evidence_refs=("source:b",), basis_refs=("feature:shared-token-overlap",),
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.independent_support_count, 1)
        self.assertEqual(result.correlated_support_count, 1)
        self.assertIn("CORRELATED_SUPPORT", result.reason_codes)

    def test_missing_provenance_never_counts_as_independent_support(self):
        query = QueryFrame(subject="U1", attribute="authorization rule")
        claim = EvidenceClaim(
            claim_id="authority:separation",
            subject="U1",
            attribute="authorization rule",
            value="Interpretation is not authorization.",
            source_id="source:rules",
        )
        observations = (
            EvidenceObservation(
                "witness-no-lineage", "semantic", EvidenceStance.SUPPORTS
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.COMPATIBLE)
        self.assertEqual(result.independent_support_count, 0)
        self.assertIn("SUPPORT_PROVENANCE_MISSING", result.reason_codes)

    def test_missing_query_slots_return_insufficient_not_a_guess(self):
        query = QueryFrame(subject=None, attribute="company founding year")
        claim = EvidenceClaim(
            claim_id="identity:company-year",
            subject="Apple",
            attribute="company founding year",
            value="1976",
            source_id="source:company-history",
        )

        result = self.engine.assess(query, claim)

        self.assertEqual(result.disposition, EvidenceDisposition.INSUFFICIENT)
        self.assertIn("QUERY_SUBJECT_MISSING", result.reason_codes)

    def test_refuting_observation_marks_candidate_contradicted(self):
        query = QueryFrame(subject="Matthew", attribute="email address")
        claim = EvidenceClaim(
            claim_id="identity:email",
            subject="Matthew",
            attribute="email address",
            value="matthew@u1ai.app",
            source_id="source:profile",
        )
        observations = (
            EvidenceObservation(
                "witness-refutes", "record-check", EvidenceStance.REFUTES,
                evidence_refs=("source:verified-counter-record",),
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.CONTRADICTED)
        self.assertIn("REFUTING_EVIDENCE_PRESENT", result.reason_codes)
        self.assertFalse(result.authority_granted)

    def test_unprovenanced_refutation_cannot_suppress_a_candidate(self):
        query = QueryFrame(subject="Matthew", attribute="email address")
        claim = EvidenceClaim(
            claim_id="identity:email",
            subject="Matthew",
            attribute="email address",
            value="matthew@u1ai.app",
            source_id="source:profile",
        )
        observations = (
            EvidenceObservation(
                "unverified-refuter", "semantic", EvidenceStance.REFUTES
            ),
        )

        result = self.engine.assess(query, claim, observations)

        self.assertEqual(result.disposition, EvidenceDisposition.INSUFFICIENT)
        self.assertEqual(result.refuting_witnesses, ())
        self.assertEqual(result.unverified_refuting_witnesses, ("unverified-refuter",))
        self.assertIn("REFUTATION_PROVENANCE_MISSING", result.reason_codes)
        self.assertFalse(result.authority_granted)


if __name__ == "__main__":
    unittest.main()
