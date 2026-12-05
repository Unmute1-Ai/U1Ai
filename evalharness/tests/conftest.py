"""Shared fixtures for the eval-harness tests: scenario factories and runners.

No test here needs a network or a TTY — the runner's transports are scripted
and the clock is injectable (spec D-D).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from u1_eval.runner import run_scenarios
from u1_eval.scenarios import Scenario, parse_scenario

WriteScenario = Callable[[str, dict[str, Any]], Path]


@pytest.fixture
def write_scenario(tmp_path: Path) -> WriteScenario:
    """Write one scenario JSON fixture into a fresh scenario directory."""
    directory = tmp_path / "scenarios"
    directory.mkdir(exist_ok=True)

    def _write(scenario_id: str, body: dict[str, Any]) -> Path:
        path = directory / f"{scenario_id}.json"
        path.write_text(json.dumps(body, indent=2), encoding="utf-8")
        return path

    return _write


@pytest.fixture
def simple_scenario_body() -> dict[str, Any]:
    """A minimal valid scenario: one tool call, then a content answer."""
    return {
        "scenario_id": "simple-write",
        "version": 1,
        "description": "write one file",
        "task": "create hello.txt",
        "model": {
            "responses": [
                {"tool_call": {"id": "c1", "name": "write_file", "arguments": {"path": "hello.txt", "content": "hi"}}},
                {"content": "wrote the file"},
            ]
        },
        "expected": {"final_answer": "wrote the file"},
    }


@pytest.fixture
def simple_scenario(simple_scenario_body: dict[str, Any]) -> Scenario:
    return parse_scenario(simple_scenario_body, "fixture")


@pytest.fixture
def run_simple(tmp_path: Path, simple_scenario: Scenario) -> tuple[list[Any], dict[str, Any]]:
    """One full offline run of the simple scenario, artifacts on disk."""
    out = tmp_path / "run"
    return run_scenarios((simple_scenario,), out_dir=out), out  # type: ignore[return-value]
