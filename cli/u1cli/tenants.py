"""Tenant profiles: named records selecting existing config knobs (OD-10 D-7).

A tenant profile NAMES existing seams — workspace root, corpus root, model
endpoint, principal, approver, policy variant, retention — and never defines
them. Policy stays code-embedded: a tenant config may *name* a policy
variant, it can never *be* the policy (a policy that is data can be edited
without a hash trail). Unknown fields in a profile are rejected, not
ignored, so a typo cannot silently disable a tenant's intended governance.

Merge order is env > tenant > global > defaults: ``load_config`` produces
defaults → global → env, and ``apply_tenant`` layers the tenant between env
and global. This module is pure — no console I/O, no process exits — so the
harness and CLI tests can grade it as data.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

# The only fields a tenant profile may carry. Anything else is an error.
TENANT_FIELDS = frozenset(
    {
        "workspace_root",
        "corpus_root",
        "base_url",
        "model",
        "api_key_env",
        "principal",
        "approver_id",
        "policy_variant",
        "retention_n",
    }
)

_STRING_FIELDS = frozenset(
    {
        "workspace_root",
        "corpus_root",
        "base_url",
        "model",
        "api_key_env",
        "principal",
        "approver_id",
        "policy_variant",
    }
)

# Tenant field -> config key it selects (config keys, not policy).
_TENANT_KEY_MAP = {
    "workspace_root": "workspace",
    "corpus_root": "corpus_root",
    "base_url": "base_url",
    "model": "model",
    "principal": "principal",
    "approver_id": "approver_id",
    "policy_variant": "policy_variant",
}

# U1_* env vars that beat the tenant layer (env > tenant). Keys absent from
# this map have no environment override, so the tenant wins over global.
_ENV_BEATS_TENANT = {
    "workspace": "U1_WORKSPACE",
    "base_url": "U1_BASE_URL",
    "model": "U1_MODEL",
}


class UnknownTenantError(Exception):
    """No profile exists for the named tenant (fail closed)."""


class TenantConfigError(Exception):
    """A tenant profile is unreadable or invalid (fail closed)."""


def tenant_config_path(config_dir: Path, name: str) -> Path:
    return config_dir / "tenants" / f"{name}.json"


# The staff tenant ships as the default named tenant (spec D-C): out of the
# box, ``u1 --tenant staff`` grounds on ``corpus/staff`` and attributes every
# envelope and receipt to the staff principal — no profile file required. A
# profile file of the same name overrides these built-ins.
BUILTIN_TENANTS: dict[str, dict[str, Any]] = {
    "staff": {
        "corpus_root": "corpus/staff",
        "principal": "staff",
        "policy_variant": "default",
    },
}


def load_tenant(config_dir: Path, name: str) -> dict[str, Any]:
    """The tenant record for ``name``; unknown names fail closed.

    The name is sanitized before it reaches a path — a tenant name is
    selected from a CLI flag or environment variable, never trusted input,
    but the profile directory is still a fence like any other.
    """
    if not name or "/" in name or "\\" in name or ".." in name or name.startswith("."):
        raise UnknownTenantError(f"invalid tenant name: {name!r}")
    path = tenant_config_path(config_dir, name)
    if not path.exists():
        if name in BUILTIN_TENANTS:
            return dict(BUILTIN_TENANTS[name])
        raise UnknownTenantError(f"unknown tenant: {name!r} (no profile at {path})")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise TenantConfigError(f"cannot read tenant profile {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise TenantConfigError(f"tenant profile {path} must be a JSON object")
    unknown = sorted(set(data) - TENANT_FIELDS)
    if unknown:
        raise TenantConfigError(f"unknown tenant fields in {path} (rejected, not ignored): {', '.join(unknown)}")
    for field in _STRING_FIELDS:
        if field in data and not isinstance(data[field], str):
            raise TenantConfigError(f"tenant field {field!r} must be a string")
    if "retention_n" in data and (
        not isinstance(data["retention_n"], int) or isinstance(data["retention_n"], bool) or data["retention_n"] < 1
    ):
        raise TenantConfigError("tenant field 'retention_n' must be a positive integer")
    return data


def apply_tenant(cfg: dict[str, Any], tenant: dict[str, Any], name: str) -> dict[str, Any]:
    """Layer a tenant record onto config: env > tenant > global > defaults.

    ``load_config`` has already applied the environment over global config,
    so a knob the U1_* environment named wins here too. ``api_key_env`` names
    the environment variable holding the tenant's model API key; it never
    overrides an explicitly set ``U1_API_KEY``. The selected tenant name is
    recorded under ``tenant`` so the banner and doctor report what is live.
    """
    merged = dict(cfg)
    for field, key in _TENANT_KEY_MAP.items():
        if field in tenant and os.environ.get(_ENV_BEATS_TENANT.get(key, "")) is None:
            merged[key] = tenant[field]
    if "api_key_env" in tenant and not os.environ.get("U1_API_KEY"):
        merged["api_key"] = os.environ.get(str(tenant["api_key_env"]), merged.get("api_key", ""))
    if "retention_n" in tenant:
        merged["retention_turns"] = tenant["retention_n"]
    merged["tenant"] = name
    return merged
