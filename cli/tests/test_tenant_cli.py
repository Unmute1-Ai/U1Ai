"""The `u1 tenant` commands and `doctor --strict` (OD-14 D-A).

init is a fail-closed scaffold: it validates the name and the profile
fields with the same machinery loading uses, refuses to overwrite without
--force, and prints next steps. list is read-only. doctor --strict is the
onboarding gate: an empty or missing corpus root exits non-zero.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from u1cli import main as cli_main
from u1cli.main import app
from u1cli.tenants import TENANT_FIELDS, load_tenant, tenant_config_path

runner = CliRunner()


@pytest.fixture
def config_dir(tmp_path, monkeypatch) -> Path:
    """A private config dir wired into the CLI module's module constants."""
    cfg_dir = tmp_path / "config"
    monkeypatch.setattr(cli_main, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(cli_main, "CONFIG_FILE", cfg_dir / "config.json")
    for var in ("U1_BASE_URL", "U1_API_KEY", "U1_MODEL", "U1_WORKSPACE", "U1_TENANT"):
        monkeypatch.delenv(var, raising=False)
    return cfg_dir


@pytest.fixture
def workspace(tmp_path, monkeypatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    monkeypatch.setenv("U1_WORKSPACE", str(ws))
    return ws


# --- tenant init ---


def test_init_writes_valid_profile_round_trips_through_load_tenant(config_dir):
    result = runner.invoke(app, ["tenant", "init", "pilot-a", "--principal", "pilot-a"])
    assert result.exit_code == 0, result.output
    path = tenant_config_path(config_dir, "pilot-a")
    assert path.exists()
    written = json.loads(path.read_text(encoding="utf-8"))
    assert set(written) == set(TENANT_FIELDS)
    assert written["principal"] == "pilot-a"
    # Round-trip: a profile init writes loads identically, and the output
    # names the file and the onboarding next steps.
    assert load_tenant(config_dir, "pilot-a") == written
    # Output text is wrapped by the rich console, so assert on short fragments.
    assert "Tenant profile written" in result.output
    assert "u1 doctor --tenant pilot-a --strict" in result.output


def test_init_flags_override_staff_derived_defaults(config_dir, tmp_path):
    ws_root = str(tmp_path / "pilot-ws")
    result = runner.invoke(
        app,
        [
            "tenant",
            "init",
            "pilot-a",
            "--principal",
            "pilot-a",
            "--workspace-root",
            ws_root,
            "--corpus-root",
            "corpus/pilot-a",
            "--retention-n",
            "5",
        ],
    )
    assert result.exit_code == 0, result.output
    profile = load_tenant(config_dir, "pilot-a")
    assert profile["corpus_root"] == "corpus/pilot-a"
    assert profile["workspace_root"] == ws_root
    assert profile["retention_n"] == 5
    # Unflagged fields keep their staff-derived defaults.
    assert profile["policy_variant"] == "default"
    assert profile["base_url"]  # non-empty from the CLI default


def test_init_refuses_overwrite_without_force(config_dir):
    first = runner.invoke(app, ["tenant", "init", "pilot-a", "--principal", "one"])
    assert first.exit_code == 0, first.output
    before = tenant_config_path(config_dir, "pilot-a").read_text(encoding="utf-8")
    second = runner.invoke(app, ["tenant", "init", "pilot-a", "--principal", "two"])
    assert second.exit_code != 0
    assert "refusing to overwrite" in second.output
    assert tenant_config_path(config_dir, "pilot-a").read_text(encoding="utf-8") == before
    forced = runner.invoke(app, ["tenant", "init", "pilot-a", "--principal", "two", "--force"])
    assert forced.exit_code == 0, forced.output
    profile = load_tenant(config_dir, "pilot-a")
    assert profile["principal"] == "two"


@pytest.mark.parametrize(
    "bad",
    ["", "../x", "a/b", "a\\b", "..", ".hidden", "a b", "a;b", "$HOME"],
)
def test_init_rejects_unsafe_names_and_writes_nothing(config_dir, bad):
    result = runner.invoke(app, ["tenant", "init", bad])
    assert result.exit_code != 0
    assert "invalid tenant name" in result.output
    assert not (config_dir / "tenants").exists() or not list((config_dir / "tenants").iterdir())


def test_init_rejects_unknown_policy_variant(config_dir):
    result = runner.invoke(app, ["tenant", "init", "pilot-a", "--policy-variant", "no-such-variant"])
    assert result.exit_code != 0
    assert "unknown policy variant" in result.output
    assert not tenant_config_path(config_dir, "pilot-a").exists()


# --- tenant list ---


def test_list_renders_builtins_profiles_and_overrides(config_dir):
    result = runner.invoke(app, ["tenant", "list"])
    assert result.exit_code == 0, result.output
    assert "staff" in result.output
    assert "corpus/staff" in result.output
    assert "built-in" in result.output

    profiles = config_dir / "tenants"
    profiles.mkdir(parents=True)
    (profiles / "pilot-a.json").write_text(json.dumps({"principal": "pilot-a"}), encoding="utf-8")
    listed = runner.invoke(app, ["tenant", "list"])
    assert listed.exit_code == 0, listed.output
    assert "pilot-a" in listed.output
    assert "profile" in listed.output

    # A profile file for the built-in name is marked as an override.
    (profiles / "staff.json").write_text(json.dumps({"principal": "staff-override"}), encoding="utf-8")
    overridden = runner.invoke(app, ["tenant", "list"])
    assert overridden.exit_code == 0, overridden.output
    assert "staff-override" in overridden.output
    # rich may wrap inside the table cell, so assert on the short fragment.
    assert "profile override" in overridden.output


def test_list_surfaces_an_invalid_profile_without_crashing(config_dir):
    profiles = config_dir / "tenants"
    profiles.mkdir(parents=True)
    (profiles / "broken.json").write_text(json.dumps({"principal": "x", "bogus_field": 1}), encoding="utf-8")
    result = runner.invoke(app, ["tenant", "list"])
    assert result.exit_code == 0, result.output
    assert "broken" in result.output
    assert "INVALID" in result.output


# --- doctor --strict ---


def test_doctor_strict_empty_corpus_exits_nonzero(config_dir, workspace):
    result = runner.invoke(app, ["--tenant", "staff", "doctor", "--strict"])
    assert result.exit_code != 0
    assert "empty or missing" in result.output


def test_doctor_strict_seeded_corpus_exits_zero(config_dir, workspace):
    corpus = workspace / "corpus" / "staff"
    corpus.mkdir(parents=True)
    (corpus / "policy.md").write_text("Remote-work policy: three days per week.\n", encoding="utf-8")
    result = runner.invoke(app, ["--tenant", "staff", "doctor", "--strict"])
    assert result.exit_code == 0, result.output
    assert "empty or missing" not in result.output


def test_doctor_without_strict_warns_but_exits_zero(config_dir, workspace):
    result = runner.invoke(app, ["--tenant", "staff", "doctor"])
    assert result.exit_code == 0, result.output
    assert "warning" in result.output
    assert "empty or missing" in result.output
