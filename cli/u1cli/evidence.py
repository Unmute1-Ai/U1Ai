"""Provider-neutral evidence integrity checks for the U1 Agent Harness.

This layer evaluates whether a candidate claim matches the requested subject,
attribute, and explicit qualifiers, and whether supporting witnesses rely on
distinct evidence lineages. It does not select a model answer, assign a
confidence score, authorize an action, or replace the caller's policy.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Sequence


def _normalise(value: str) -> str:
    """Canonicalise identifiers without semantic guessing or fuzzy matching."""
    value = unicodedata.normalize("NFKC", value).casefold().strip()
    return re.sub(r"\s+", " ", value)


def _normalise_mapping(values: Mapping[str, str]) -> Mapping[str, str]:
    if not isinstance(values, Mapping):
        raise TypeError("qualifiers must be a mapping of strings to strings")
    normalised: dict[str, str] = {}
    for key, value in values.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError("qualifier keys and values must be strings")
        key_n, value_n = _normalise(key), _normalise(value)
        if not key_n or not value_n:
            raise ValueError("qualifier keys and values cannot be empty")
        normalised[key_n] = value_n
    return MappingProxyType(normalised)


class EvidenceDisposition(str, Enum):
    COMPATIBLE = "compatible"
    CONTRADICTED = "contradicted"
    INSUFFICIENT = "insufficient"


class EvidenceStance(str, Enum):
    SUPPORTS = "supports"
    REFUTES = "refutes"
    NEUTRAL = "neutral"


@dataclass(frozen=True)
class QueryFrame:
    """Structured intent extracted by an upstream parser.

    The parser may be model-based, but its output is data, not authority.
    Exact canonical identifiers are intentional: this module does not infer
    that similarly worded subjects or attributes are interchangeable.
    """

    subject: str | None
    attribute: str | None
    qualifiers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("subject", "attribute"):
            value = getattr(self, name)
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError(f"{name} must be a string or None")
                value = _normalise(value)
                object.__setattr__(self, name, value or None)
        object.__setattr__(self, "qualifiers", _normalise_mapping(self.qualifiers))


@dataclass(frozen=True)
class EvidenceClaim:
    """A candidate fact with an explicit subject, attribute, and source."""

    claim_id: str
    subject: str | None
    attribute: str | None
    value: str
    source_id: str
    qualifiers: Mapping[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.claim_id.strip() or not self.source_id.strip():
            raise ValueError("claim_id and source_id are required")
        if not isinstance(self.value, str):
            raise TypeError("claim value must be text")
        for name in ("subject", "attribute"):
            value = getattr(self, name)
            if value is not None:
                if not isinstance(value, str):
                    raise TypeError(f"{name} must be a string or None")
                value = _normalise(value)
                object.__setattr__(self, name, value or None)
        object.__setattr__(self, "qualifiers", _normalise_mapping(self.qualifiers))


@dataclass(frozen=True)
class EvidenceObservation:
    """One witness's stance and the provenance behind that stance.

    witness_id and witness_family identify the computation. They do not prove
    independence. Independence is calculated from evidence_refs and basis_refs.
    A basis_ref identifies an input feature or derivation basis (for example,
    a source span, token set, or embedding feature lineage).
    """

    witness_id: str
    witness_family: str
    stance: EvidenceStance
    evidence_refs: tuple[str, ...] = ()
    basis_refs: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.witness_id.strip() or not self.witness_family.strip():
            raise ValueError("witness_id and witness_family are required")
        if not isinstance(self.stance, EvidenceStance):
            object.__setattr__(self, "stance", EvidenceStance(self.stance))
        for field_name in ("evidence_refs", "basis_refs"):
            refs = tuple(getattr(self, field_name))
            if any(not isinstance(ref, str) or not ref.strip() for ref in refs):
                raise ValueError(f"{field_name} must contain non-empty strings")
            object.__setattr__(
                self, field_name, tuple(sorted({_normalise(ref) for ref in refs}))
            )

    @property
    def has_provenance(self) -> bool:
        return bool(self.evidence_refs or self.basis_refs)


@dataclass(frozen=True)
class EvidenceAssessment:
    claim_id: str
    disposition: EvidenceDisposition
    reason_codes: tuple[str, ...]
    supporting_witnesses: tuple[str, ...]
    refuting_witnesses: tuple[str, ...]
    unverified_refuting_witnesses: tuple[str, ...]
    independent_support_groups: tuple[tuple[str, ...], ...]
    support_observations_without_provenance: tuple[str, ...]
    authority_granted: bool = False

    @property
    def independent_support_count(self) -> int:
        return len(self.independent_support_groups)

    @property
    def correlated_support_count(self) -> int:
        return max(
            0,
            len(self.supporting_witnesses)
            - len(self.support_observations_without_provenance)
            - self.independent_support_count,
        )


def _lineage_groups(
    observations: Sequence[EvidenceObservation],
) -> tuple[tuple[str, ...], ...]:
    """Return connected components of support observations sharing lineage.

    Two witnesses are correlated when they share any source reference OR any
    derivation-basis reference. Transitive overlap is also collapsed. Witness
    family labels and witness IDs never create independence by themselves.
    """
    supports = [
        item for item in observations
        if item.stance is EvidenceStance.SUPPORTS and item.has_provenance
    ]
    parents = list(range(len(supports)))

    def find(index: int) -> int:
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    def union(left: int, right: int) -> None:
        root_left, root_right = find(left), find(right)
        if root_left != root_right:
            parents[root_right] = root_left

    for left in range(len(supports)):
        left_evidence = set(supports[left].evidence_refs)
        left_basis = set(supports[left].basis_refs)
        for right in range(left + 1, len(supports)):
            same_source = bool(left_evidence.intersection(supports[right].evidence_refs))
            same_basis = bool(left_basis.intersection(supports[right].basis_refs))
            if same_source or same_basis:
                union(left, right)

    groups: dict[int, list[str]] = {}
    for index, observation in enumerate(supports):
        groups.setdefault(find(index), []).append(observation.witness_id)
    return tuple(
        sorted(tuple(sorted(witnesses)) for witnesses in groups.values())
    )


class ContradictionAwareEvidenceEngine:
    """Deterministic evidence compatibility and provenance assessment.

    The result is an evidence assessment only. A compatible claim is not
    automatically a correct answer, a release decision, or permission to act.
    """

    def assess(
        self,
        query: QueryFrame,
        claim: EvidenceClaim,
        observations: Sequence[EvidenceObservation] = (),
    ) -> EvidenceAssessment:
        reasons: list[str] = []

        if query.subject is None:
            reasons.append("QUERY_SUBJECT_MISSING")
        elif claim.subject is None:
            reasons.append("CLAIM_SUBJECT_MISSING")
        elif query.subject != claim.subject:
            reasons.append("SUBJECT_MISMATCH")

        if query.attribute is None:
            reasons.append("QUERY_ATTRIBUTE_MISSING")
        elif claim.attribute is None:
            reasons.append("CLAIM_ATTRIBUTE_MISSING")
        elif query.attribute != claim.attribute:
            reasons.append("ATTRIBUTE_MISMATCH")

        for key, requested_value in query.qualifiers.items():
            candidate_value = claim.qualifiers.get(key)
            if candidate_value is None:
                reasons.append(f"CLAIM_QUALIFIER_MISSING:{key}")
            elif candidate_value != requested_value:
                reasons.append(f"QUALIFIER_MISMATCH:{key}")

        support = [
            item for item in observations if item.stance is EvidenceStance.SUPPORTS
        ]
        refute = [
            item for item in observations if item.stance is EvidenceStance.REFUTES
        ]
        verified_refute = [item for item in refute if item.has_provenance]
        unverified_refute = tuple(
            sorted(item.witness_id for item in refute if not item.has_provenance)
        )
        missing_provenance = tuple(
            sorted(item.witness_id for item in support if not item.has_provenance)
        )
        groups = _lineage_groups(observations)

        if verified_refute:
            reasons.append("REFUTING_EVIDENCE_PRESENT")
        if unverified_refute:
            reasons.append("REFUTATION_PROVENANCE_MISSING")
        if missing_provenance:
            reasons.append("SUPPORT_PROVENANCE_MISSING")
        if len(support) > 1 and len(groups) < len(support) - len(missing_provenance):
            reasons.append("CORRELATED_SUPPORT")

        hard_mismatch = any(
            code.startswith(("SUBJECT_MISMATCH", "ATTRIBUTE_MISMATCH", "QUALIFIER_MISMATCH"))
            for code in reasons
        )
        missing_context = any(
            code in {
                "QUERY_SUBJECT_MISSING",
                "QUERY_ATTRIBUTE_MISSING",
                "CLAIM_SUBJECT_MISSING",
                "CLAIM_ATTRIBUTE_MISSING",
            }
            or code.startswith("CLAIM_QUALIFIER_MISSING:")
            for code in reasons
        )
        if hard_mismatch or verified_refute:
            disposition = EvidenceDisposition.CONTRADICTED
        elif missing_context or unverified_refute:
            disposition = EvidenceDisposition.INSUFFICIENT
        else:
            disposition = EvidenceDisposition.COMPATIBLE

        return EvidenceAssessment(
            claim_id=claim.claim_id,
            disposition=disposition,
            reason_codes=tuple(dict.fromkeys(reasons)),
            supporting_witnesses=tuple(sorted(item.witness_id for item in support)),
            refuting_witnesses=tuple(sorted(item.witness_id for item in verified_refute)),
            unverified_refuting_witnesses=unverified_refute,
            independent_support_groups=groups,
            support_observations_without_provenance=missing_provenance,
            authority_granted=False,
        )


__all__ = [
    "ContradictionAwareEvidenceEngine",
    "EvidenceAssessment",
    "EvidenceClaim",
    "EvidenceDisposition",
    "EvidenceObservation",
    "EvidenceStance",
    "QueryFrame",
]
