"""Registry tests: parity of schemas and dispatch, tool presence, unknown tool.

The registry is the single source of truth for both the schema payload sent
to the model and the dispatch that runs a tool call. The parity test proves
the two derive from the same declarations and can never drift apart.
"""

from __future__ import annotations

import pytest

from u1cli.registry import ToolRegistry, UnknownToolError
from u1cli.session import Session
from u1cli.tools import (
    DEFAULT_TOOLS,
    GIT_STATUS,
    LIST_FILES,
    READ_FILE,
    SEARCH_DOCS,
    SHELL_EXEC,
    TOOL_REGISTRY,
    WRITE_FILE,
)

EXPECTED_TOOL_NAMES = {"shell_exec", "read_file", "write_file", "list_files", "git_status", "search_docs"}


def test_all_six_tools_present() -> None:
    assert {tool.name for tool in TOOL_REGISTRY.tools()} == EXPECTED_TOOL_NAMES
    assert DEFAULT_TOOLS == [SHELL_EXEC, READ_FILE, WRITE_FILE, LIST_FILES, GIT_STATUS, SEARCH_DOCS]


def test_registry_parity_schemas_and_dispatch_share_declarations() -> None:
    """Schema names and dispatch names must come from the same tool set."""
    schema_names = [entry["function"]["name"] for entry in TOOL_REGISTRY.schemas()]
    dispatch_names = {tool.name for tool in TOOL_REGISTRY.tools()}
    assert len(schema_names) == len(set(schema_names)), "duplicate schema names"
    assert set(schema_names) == dispatch_names

    # Every schema must be a well-formed OpenAI function-tool entry carrying
    # the same declaration the dispatch side uses.
    for entry in TOOL_REGISTRY.schemas():
        fn = entry["function"]
        tool = TOOL_REGISTRY.lookup(fn["name"])
        assert entry["type"] == "function"
        assert fn["description"] == tool.description
        assert fn["parameters"] == tool.parameters


def test_unknown_tool_raises_cleanly() -> None:
    with pytest.raises(UnknownToolError):
        TOOL_REGISTRY.lookup("no_such_tool")


def test_unknown_tool_message_is_informative() -> None:
    assert "no_such_tool" in str(UnknownToolError("no_such_tool"))


def test_duplicate_tool_name_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate tool name"):
        ToolRegistry([SHELL_EXEC, SHELL_EXEC])


def test_shell_exec_danger_hook_classifies_command() -> None:
    assert TOOL_REGISTRY.is_dangerous("shell_exec", {"command": "rm -rf /tmp/x"})
    assert not TOOL_REGISTRY.is_dangerous("shell_exec", {"command": "ls -la"})
    assert not TOOL_REGISTRY.is_dangerous("read_file", {"path": "x.txt"})
    # Hook takes args, not the raw command, so it must not raise on odd args.
    assert not TOOL_REGISTRY.is_dangerous("shell_exec", {})


def test_execute_routes_through_registry() -> None:
    session = Session(cfg={"workspace": ".", "confirm_destructive": False})
    result = TOOL_REGISTRY.execute("list_files", {"path": "."}, session)
    assert not result.startswith("ERROR: unknown tool")


def test_git_status_derives_from_shell_exec_path() -> None:
    """git_status runs the canned command through run_shell like before."""
    session = Session(cfg={"workspace": ".", "confirm_destructive": False})
    result = TOOL_REGISTRY.execute("git_status", {}, session)
    assert result.startswith(("exit=", "ERROR:"))
