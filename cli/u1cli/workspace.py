"""Workspace confinement, the shell tool primitive, and the danger classifier.

Moved out of main.py so the registry/tools modules and the CLI surface can
share one implementation without an import cycle. Behavior is unchanged from
main @ 22015bc.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm

console = Console()

DANGEROUS_PATTERNS = (
    "rm -rf",
    "mkfs",
    "dd if=",
    "shutdown",
    "reboot",
    "poweroff",
    "git reset --hard",
    "git clean -fd",
    "git push --force",
    "drop database",
    "> /dev/",
    "chmod -r 777 /",
    "chown -r",
)


def workspace_root(cfg: dict[str, Any]) -> Path:
    return Path(cfg["workspace"]).expanduser().resolve()


def safe_path(cfg: dict[str, Any], raw: str) -> Path:
    root = workspace_root(cfg)
    target = (root / raw).resolve() if not Path(raw).is_absolute() else Path(raw).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes workspace: {raw}") from exc
    return target


def is_dangerous(command: str) -> bool:
    low = command.lower().strip()
    return any(p in low for p in DANGEROUS_PATTERNS)


def run_shell(cfg: dict[str, Any], command: str) -> str:
    if is_dangerous(command) and cfg.get("confirm_destructive", True):
        console.print(Panel(command, title="[red]Destructive command requires approval[/red]"))
        if not Confirm.ask("Authorize this command?", default=False):
            return "DENIED by user. Command was not executed."
    try:
        cp = subprocess.run(
            command,
            cwd=workspace_root(cfg),
            shell=True,
            text=True,
            capture_output=True,
            timeout=120,
        )
        out = (cp.stdout + cp.stderr).strip()
        return f"exit={cp.returncode}\n{out[-12000:]}"
    except subprocess.TimeoutExpired:
        return "ERROR: command timed out after 120 seconds"
