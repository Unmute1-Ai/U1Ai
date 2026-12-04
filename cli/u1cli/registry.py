"""Tool registry: single source of truth for tool schemas and dispatch.

Each tool declares its name, description, OpenAI JSON-schema parameters,
danger-classification hook, and execute method exactly once (see tools.py).
Both the schema payload sent to the model and the dispatch that runs a tool
call derive from the same declarations, so the two can never drift apart.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from u1cli.session import Session

# Decides whether executing this tool with these args is potentially
# destructive. Declared per tool; the pre-effect approval boundary in
# main.execute_tool consults this hook. The U1Si-Q gate (next work order)
# replaces that boundary without touching tool declarations.
DangerHook = Callable[[dict[str, Any]], bool]


def _not_dangerous(args: dict[str, Any]) -> bool:
    return False


class UnknownToolError(KeyError):
    """Raised when a tool name is not in the registry."""

    def __str__(self) -> str:
        return f"unknown tool: {self.args[0]}"


@dataclass(frozen=True)
class Tool:
    """One tool, declared once: schema, danger hook, and execution."""

    name: str
    description: str
    parameters: dict[str, Any]
    execute: Callable[[dict[str, Any], Session], str]
    is_dangerous: DangerHook = _not_dangerous

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class ToolRegistry:
    """Immutable-by-construction set of tools; derives schemas and dispatch."""

    def __init__(self, tools: Iterable[Tool]) -> None:
        self._tools: dict[str, Tool] = {}
        for tool in tools:
            if tool.name in self._tools:
                raise ValueError(f"duplicate tool name: {tool.name}")
            self._tools[tool.name] = tool

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    def lookup(self, name: str) -> Tool:
        try:
            return self._tools[name]
        except KeyError:
            raise UnknownToolError(name) from None

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def is_dangerous(self, name: str, args: dict[str, Any]) -> bool:
        return self.lookup(name).is_dangerous(args)

    def execute(self, name: str, args: dict[str, Any], session: Session) -> str:
        return self.lookup(name).execute(args, session)
