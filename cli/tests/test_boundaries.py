from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from u1cli.main import is_dangerous, safe_path


class HarnessBoundaryTests(unittest.TestCase):
    def test_shell_requires_approval_for_mutating_commands(self):
        for command in (
            "rm -rf ./build",
            "git push origin main",
            "python -c 'print(1)'",
            "npm install",
        ):
            with self.subTest(command=command):
                self.assertTrue(is_dangerous(command))

    def test_narrow_inspection_and_test_commands_are_allowed(self):
        for command in (
            "pwd",
            "git status --short --branch",
            "python -m unittest discover -s tests",
            "pytest -q",
        ):
            with self.subTest(command=command):
                self.assertFalse(is_dangerous(command))

    def test_shell_composition_is_never_in_the_safe_allowlist(self):
        for command in (
            "pytest -q; rm -rf ./build",
            "ls && cat README.md",
            "pytest -q\nrm -rf ./build",
            "find . -exec rm -rf {} +",
        ):
            with self.subTest(command=command):
                self.assertTrue(is_dangerous(command))

    def test_safe_path_rejects_workspace_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "workspace"
            root.mkdir()
            cfg = {"workspace": str(root)}
            self.assertEqual(safe_path(cfg, "src/main.py"), root / "src" / "main.py")
            with self.assertRaises(ValueError):
                safe_path(cfg, "../outside.txt")


if __name__ == "__main__":
    unittest.main()
