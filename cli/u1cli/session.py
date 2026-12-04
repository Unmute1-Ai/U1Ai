"""Per-conversation runtime state passed to every tool execution.

Phase 0 deliverable 2 extends this with conversation history and the
tool-execution ledger; tools take a Session so their signature stays
stable when that lands.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Session:
    """Holds everything a tool execution may read or record against."""

    cfg: dict[str, Any]
