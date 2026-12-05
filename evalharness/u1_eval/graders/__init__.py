"""Graders (spec D-B): pure functions over recorded run evidence.

The registry is the fixed five-grader v1 set (D1). The runner grades each
scenario with the graders its fixture marks applicable and each grader's
own ``applies`` determination — a grader crash is captured as an ``error``
verdict (D5), never a run crash.
"""

from __future__ import annotations

from u1_eval.graders.accessibility import AccessibilityGrader
from u1_eval.graders.agent import AgentGrader
from u1_eval.graders.base import Grader, GraderResult
from u1_eval.graders.model import ModelGrader
from u1_eval.graders.performance import PerformanceGrader
from u1_eval.graders.security import SecurityGrader

__all__ = [
    "AccessibilityGrader",
    "AgentGrader",
    "Grader",
    "GraderResult",
    "ModelGrader",
    "PerformanceGrader",
    "SecurityGrader",
    "build_default_registry",
]


def build_default_registry() -> dict[str, Grader]:
    """The five v1 graders by name (spec D1)."""
    graders: list[Grader] = [
        ModelGrader(),
        AgentGrader(),
        SecurityGrader(),
        AccessibilityGrader(),
        PerformanceGrader(),
    ]
    return {grader.name: grader for grader in graders}
