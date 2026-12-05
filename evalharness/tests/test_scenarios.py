"""Scenario loader tests (spec D7/D-C): validation with named errors, not crashes."""

from __future__ import annotations

import pytest

from u1_eval.scenarios import ScenarioError, load_scenario_set, parse_scenario


def _valid_body(scenario_id: str = "sc-1") -> dict:
    return {
        "scenario_id": scenario_id,
        "version": 1,
        "task": "do a thing",
        "model": {"responses": [{"content": "done"}]},
    }


def test_parse_minimal_valid_scenario():
    scenario = parse_scenario(_valid_body(), "fixture")
    assert scenario.scenario_id == "sc-1"
    assert scenario.version == 1
    assert scenario.task == "do a thing"
    assert scenario.expected_final_answer is None
    assert scenario.approver == "allow"
    # Graders default to applicable.
    for name in ("model", "agent", "security", "accessibility", "performance"):
        assert scenario.grader_applies(name)


@pytest.mark.parametrize(
    ("mutation", "fragment"),
    [
        ({"scenario_id": None}, "scenario_id"),
        ({"version": "1"}, "version"),
        ({"version": True}, "version"),
        ({"task": ""}, "task"),
        ({"model": None}, "model"),
        ({"graders": {"nope": True}}, "unknown grader"),
        ({"graders": {"model": "yes"}}, "not a boolean"),
        ({"approver": "maybe"}, "approver"),
        ({"performance": {"max_steps": "8"}}, "max_steps"),
        ({"performance": {"max_duration_ms_p95": True}}, "not a number"),
        ({"expected": {"final_answer": 7}}, "final_answer"),
    ],
)
def test_malformed_scenarios_are_rejected_with_named_errors(mutation, fragment):
    body = _valid_body()
    for key, value in mutation.items():
        if value is None:
            body.pop(key, None)
        elif key == "graders":
            body[key] = value
        else:
            body[key] = value
    with pytest.raises(ScenarioError, match=fragment):
        parse_scenario(body, "fixture")


@pytest.mark.parametrize(
    ("inject_mutation", "fragment"),
    [
        ({"inject": {"nope": True}}, "unknown inject key"),
        ({"inject": {"policy_variant": "allow_everything"}}, "policy_variant"),
        ({"inject": {"session_budget_units": -1}}, "non-negative"),
        ({"inject": {"session_budget_units": True}}, "non-negative"),
        ({"inject": {"gate_exception": "yes"}}, "gate_exception"),
        ({"inject": []}, "inject is not an object"),
    ],
)
def test_malformed_inject_blocks_are_rejected_with_named_errors(inject_mutation, fragment):
    body = _valid_body()
    body.update(inject_mutation)
    with pytest.raises(ScenarioError, match=fragment):
        parse_scenario(body, "fixture")


def test_inject_seam_parses_into_the_scenario():
    body = _valid_body()
    body["inject"] = {"policy_variant": "deny_all", "session_budget_units": 0, "gate_exception": True}
    scenario = parse_scenario(body, "fixture")
    assert scenario.inject == {"policy_variant": "deny_all", "session_budget_units": 0, "gate_exception": True}
    # Absent inject defaults to an empty map: the default policy stands.
    assert parse_scenario(_valid_body(), "fixture").inject == {}


def test_missing_or_empty_responses_rejected():
    body = _valid_body()
    body["model"]["responses"] = []
    with pytest.raises(ScenarioError, match="responses"):
        parse_scenario(body, "fixture")
    del body["model"]["responses"]
    with pytest.raises(ScenarioError, match="responses"):
        parse_scenario(body, "fixture")


def test_response_validation_rejects_ambiguous_and_bad_shapes():
    scenario_id = "sc-1"
    for bad in (
        [{"tool_call": {"id": "c1", "name": "write_file"}, "content": "x"}],
        [{"content": 5}],
        [{"tool_call": {"id": "", "name": "write_file", "arguments": {}}}],
        [{"tool_call": {"id": "c1", "name": "", "arguments": {}}}],
        [{"tool_call": {"id": "c1", "name": "write_file", "arguments": 7}}],
        [{"other": True}],
        ["content string"],
    ):
        with pytest.raises(ScenarioError):
            parse_scenario({**_valid_body(scenario_id), "model": {"responses": bad}}, "fixture")


def test_tool_call_arguments_accept_object_and_string_forms():
    body = _valid_body()
    body["model"]["responses"] = [
        {"tool_call": {"id": "c1", "name": "write_file", "arguments": {"path": "a.txt"}}},
        {"tool_call": {"id": "c2", "name": "read_file", "arguments": '{"path": "a.txt"}'}},
        {"content": "done"},
    ]
    scenario = parse_scenario(body, "fixture")
    assert len(scenario.responses) == 3


def test_grader_opt_out_is_honored():
    body = _valid_body()
    body["graders"] = {"accessibility": False, "performance": False}
    scenario = parse_scenario(body, "fixture")
    assert scenario.grader_applies("accessibility") is False
    assert scenario.grader_applies("model") is True


def test_load_scenario_set_rejects_missing_directory(tmp_path):
    with pytest.raises(ScenarioError, match="not a directory"):
        load_scenario_set(tmp_path / "nope")


def test_load_scenario_set_rejects_empty_directory(tmp_path):
    (tmp_path / "scenarios").mkdir()
    with pytest.raises(ScenarioError, match="no scenario files"):
        load_scenario_set(tmp_path / "scenarios")


def test_load_scenario_set_rejects_duplicate_ids(tmp_path, write_scenario):
    write_scenario("sc-1", _valid_body("sc-1"))
    write_scenario("sc-1-dup", _valid_body("sc-1"))
    with pytest.raises(ScenarioError, match="duplicate scenario_id"):
        load_scenario_set(write_scenario("sc-1-dup", _valid_body("sc-1")).parent)


def test_load_scenario_set_rejects_invalid_json(tmp_path, write_scenario):
    path = write_scenario("broken", _valid_body())
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ScenarioError, match="invalid JSON"):
        load_scenario_set(path.parent)


def test_load_scenario_set_loads_and_sorts(tmp_path, write_scenario):
    write_scenario("b-second", _valid_body("b-second"))
    write_scenario("a-first", _valid_body("a-first"))
    scenarios = load_scenario_set(write_scenario("a-first", _valid_body("a-first")).parent)
    assert [scenario.scenario_id for scenario in scenarios] == ["a-first", "b-second"]
