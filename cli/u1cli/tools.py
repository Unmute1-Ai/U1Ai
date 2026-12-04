"""The five U1 tools, each declared exactly once.

Handlers are thin wrappers over the existing primitives (run_shell,
safe_path) so behavior is unchanged from the pre-registry implementation.
Tool definitions in main.py previously lived in two unsynced places —
tool_schemas() and the execute_tool() if-chain; the registry replaces both.
"""

from __future__ import annotations

from typing import Any

from u1cli.registry import Tool, ToolRegistry
from u1cli.session import Session
from u1cli.workspace import is_dangerous, run_shell, safe_path, workspace_root


def _shell_args_danger(args: dict[str, Any]) -> bool:
    return is_dangerous(str(args.get("command", "")))


def _shell_exec(args: dict[str, Any], session: Session) -> str:
    return run_shell(session.cfg, str(args["command"]))


def _read_file(args: dict[str, Any], session: Session) -> str:
    cfg = session.cfg
    p = safe_path(cfg, str(args["path"]))
    if not p.exists():
        return f"ERROR: file not found: {args['path']}"
    return p.read_text(encoding="utf-8", errors="replace")[-20000:]


def _write_file(args: dict[str, Any], session: Session) -> str:
    cfg = session.cfg
    p = safe_path(cfg, str(args["path"]))
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(str(args["content"]), encoding="utf-8")
    return f"WROTE {p.relative_to(workspace_root(cfg))} ({p.stat().st_size} bytes)"


def _list_files(args: dict[str, Any], session: Session) -> str:
    cfg = session.cfg
    p = safe_path(cfg, str(args.get("path", ".")))
    if not p.exists() or not p.is_dir():
        return f"ERROR: not a directory: {args.get('path', '.')}"
    rows = []
    for child in sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))[:300]:
        kind = "dir" if child.is_dir() else "file"
        rows.append(f"{kind:4}  {child.name}")
    return "\n".join(rows)


def _git_status(args: dict[str, Any], session: Session) -> str:
    return run_shell(session.cfg, "git status --short --branch")


SHELL_EXEC = Tool(
    name="shell_exec",
    description="Run a shell command inside the configured workspace.",
    parameters={
        "type": "object",
        "properties": {"command": {"type": "string"}},
        "required": ["command"],
    },
    execute=_shell_exec,
    is_dangerous=_shell_args_danger,
)

READ_FILE = Tool(
    name="read_file",
    description="Read a UTF-8 text file inside the workspace.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
    execute=_read_file,
)

WRITE_FILE = Tool(
    name="write_file",
    description="Create or replace a UTF-8 text file inside the workspace.",
    parameters={
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"},
        },
        "required": ["path", "content"],
    },
    execute=_write_file,
)

LIST_FILES = Tool(
    name="list_files",
    description="List files in a workspace-relative directory.",
    parameters={
        "type": "object",
        "properties": {"path": {"type": "string", "default": "."}},
    },
    execute=_list_files,
)

GIT_STATUS = Tool(
    name="git_status",
    description="Show concise git status for the workspace.",
    parameters={"type": "object", "properties": {}},
    execute=_git_status,
)

DEFAULT_TOOLS = [SHELL_EXEC, READ_FILE, WRITE_FILE, LIST_FILES, GIT_STATUS]

# Single source of truth for the runtime: schemas and dispatch both derive
# from these five declarations.
TOOL_REGISTRY = ToolRegistry(DEFAULT_TOOLS)
