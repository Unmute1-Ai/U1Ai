"""The six U1 tools, each declared exactly once.

Handlers are thin wrappers over the existing primitives (run_shell,
safe_path) so behavior is unchanged from the pre-registry implementation.
Tool definitions in main.py previously lived in two unsynced places —
tool_schemas() and the execute_tool() if-chain; the registry replaces both.
"""

from __future__ import annotations

from pathlib import Path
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


# --- search_docs: gated, read-only grounding over a plain-file corpus ---

# The corpus directory when no tenant profile names one (OD-10 D-C): a
# tenant profile selects its own corpus via cfg["corpus_root"].
CORPUS_ROOT_DEFAULT = "corpus/default"

# list_files' 300-entry pattern: a bounded scan keeps retrieval
# deterministic and cheap no matter how the corpus grows.
MAX_CORPUS_FILES = 300
DEFAULT_RESULT_LIMIT = 5
MAX_RESULT_LIMIT = 50
MAX_RESULT_CHARS = 20_000  # same plain-string cap read_file applies
CORPUS_SUFFIXES = {".md", ".txt"}


def corpus_root(cfg: dict[str, Any]) -> Path:
    """The tenant corpus directory, confined by the workspace safe_path."""
    return safe_path(cfg, str(cfg.get("corpus_root", CORPUS_ROOT_DEFAULT)))


def _corpus_path(cfg: dict[str, Any], raw: str) -> Path:
    """Resolve the optional ``path`` argument inside the corpus, never past it.

    The corpus is a fence inside the workspace fence: absolute paths and
    ``..`` are judged against the corpus root after resolution, so a
    symlink planted in the corpus that points outside is refused too.
    """
    corpus = corpus_root(cfg)
    target = Path(raw).resolve() if Path(raw).is_absolute() else (corpus / raw).resolve()
    try:
        target.relative_to(corpus)
    except ValueError:
        raise ValueError(f"Path escapes corpus: {raw}") from None
    return target


def _is_within(root: Path, path: Path) -> bool:
    """Containment after resolution: symlink escapes fail closed."""
    try:
        path.resolve().relative_to(root)
    except ValueError:
        return False
    return True


def _corpus_documents(root: Path) -> list[Path]:
    """Sorted, capped list of text/markdown files under ``root``.

    Each entry is re-checked against the root after resolution so a
    symlinked file cannot smuggle content in from outside the corpus.
    """
    corpus = root.resolve()
    files = [
        path
        for path in sorted(root.rglob("*"), key=lambda p: p.as_posix())
        if path.is_file() and path.suffix.lower() in CORPUS_SUFFIXES and _is_within(corpus, path)
    ]
    return files[:MAX_CORPUS_FILES]


def corpus_document_count(cfg: dict[str, Any]) -> int:
    """How many corpus documents this tenant's retrieval can see (doctor)."""
    root = corpus_root(cfg)
    if not root.exists() or not root.is_dir():
        return 0
    return len(_corpus_documents(root))


def parse_query(query: str) -> list[str]:
    """Lowercased query terms; a query with no terms matches nothing."""
    return [term for term in (word.lower() for word in query.split()) if term]


def score_document(text: str, terms: list[str]) -> int:
    """Deterministic keyword score: total term frequency, case-insensitive."""
    lowered = text.lower()
    return sum(lowered.count(term) for term in terms)


def _first_match_line(text: str, terms: list[str]) -> str:
    """The first line containing any query term — the result snippet."""
    for line in text.splitlines():
        lowered = line.lower()
        if any(term in lowered for term in terms):
            return line.strip()[:200]
    return ""


def _display_path(cfg: dict[str, Any], path: Path) -> str:
    """Workspace-relative display path for a corpus document."""
    return path.relative_to(workspace_root(cfg)).as_posix()


def _search_docs(args: dict[str, Any], session: Session) -> str:
    cfg = session.cfg
    query = str(args.get("query", ""))
    terms = parse_query(query)
    if not terms:
        return "ERROR: empty query"

    limit = args.get("limit", DEFAULT_RESULT_LIMIT)
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        return "ERROR: limit must be a positive integer"
    limit = min(limit, MAX_RESULT_LIMIT)

    root = corpus_root(cfg)
    if args.get("path") is not None:
        root = _corpus_path(cfg, str(args["path"]))
    if not root.exists() or not root.is_dir():
        return f"ERROR: corpus directory not found: {root}"

    scored: list[tuple[int, str, str]] = []
    for path in _corpus_documents(root):
        text = path.read_text(encoding="utf-8", errors="replace")
        score = score_document(text, terms)
        if score > 0:
            scored.append((score, _display_path(cfg, path), _first_match_line(text, terms)))

    scored.sort(key=lambda row: (-row[0], row[1]))
    shown = min(limit, len(scored))
    lines = [f"search_docs: {len(scored)} document(s) matched {query!r} (showing {shown})"]
    for score, rel_path, snippet in scored[:limit]:
        lines.append(f"[{score}] {rel_path}")
        if snippet:
            lines.append(f"    {snippet}")
    # Same plain-string cap read_file applies; the head is kept so the
    # top-ranked results survive truncation.
    return "\n".join(lines)[:MAX_RESULT_CHARS]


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

SEARCH_DOCS = Tool(
    name="search_docs",
    description=(
        "Keyword search over the tenant corpus (plain text/markdown files). "
        "Returns ranked matches with snippets; cite the source path when "
        "answering from results."
    ),
    parameters={
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "path": {
                "type": "string",
                "description": "Optional corpus-relative directory or file to narrow the search.",
            },
            "limit": {"type": "integer", "description": "Maximum matches to return (default 5)."},
        },
        "required": ["query"],
    },
    execute=_search_docs,
)

DEFAULT_TOOLS = [SHELL_EXEC, READ_FILE, WRITE_FILE, LIST_FILES, GIT_STATUS, SEARCH_DOCS]

# Single source of truth for the runtime: schemas and dispatch both derive
# from these six declarations.
TOOL_REGISTRY = ToolRegistry(DEFAULT_TOOLS)
