"""Per-run manifest (spec D4): schema ``u1/eval/run-manifest/v1``, written last.

The manifest pins the run's inputs and artifacts by SHA-256: the trace and
receipts files are hashed byte-for-byte after they are finished, the
scenario set by canonical-JSON content hash, and the policy by the
version/hash pair already riding in the receipts. Written last so a
manifest's existence implies the artifacts it names are complete.

Reproducible in v1 means re-runnable and re-gradeable given the same
scenario set, model id, prompt version, and policy hash — not byte-identical
transcripts (timestamps and uuids differ run to run).
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

MANIFEST_SCHEMA = "u1/eval/run-manifest/v1"

HARNESS_VERSION = "0.1.0"


def sha256_file(path: str | Path) -> str:
    """SHA-256 hex digest of a file's bytes."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scenario_set_hash(scenarios: list[dict[str, Any]]) -> str:
    """Canonical-JSON content hash over the scenario set.

    The set is hashed as a sorted list of per-scenario canonical JSON, so
    the hash is stable across file order and formatting but changes with
    any scenario byte — a breaking fixture change moves the hash (spec D7).
    """
    parts = sorted(
        hashlib.sha256(
            json.dumps(sc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        for sc in scenarios
    )
    return hashlib.sha256(json.dumps(parts, separators=(",", ":")).encode("utf-8")).hexdigest()


def build_manifest(
    *,
    run_id: str,
    started_at: str,
    finished_at: str,
    model_id: str,
    prompt_version: str,
    policy_version: str,
    policy_hash: str,
    scenarios: list[dict[str, Any]],
    trace_path: str | Path,
    receipts_path: str | Path,
    grader_results_summary: dict[str, Any],
) -> dict[str, Any]:
    """Assemble the manifest. Call only after the trace and receipts are final."""
    return {
        "schema": MANIFEST_SCHEMA,
        "run_id": run_id,
        "started_at": started_at,
        "finished_at": finished_at,
        "model_id": model_id,
        "prompt_version": prompt_version,
        "harness_version": HARNESS_VERSION,
        "policy_version": policy_version,
        "policy_hash": policy_hash,
        "scenario_set_hash": scenario_set_hash(scenarios),
        "trace_sha256": sha256_file(trace_path),
        "receipts_sha256": sha256_file(receipts_path),
        "grader_results_summary": grader_results_summary,
    }


def write_manifest(path: str | Path, manifest: dict[str, Any]) -> None:
    """Write the manifest as canonical JSON with a trailing newline."""
    Path(path).write_text(json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
