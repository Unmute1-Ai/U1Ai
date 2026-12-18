from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class DesktopDashboardContractTests(unittest.TestCase):
    def test_dashboard_source_discloses_unimplemented_capabilities(self):
        from u1cli.desktop_server import HTML
        self.assertIn("Live screen observation and remote takeover are not enabled", HTML)
        self.assertIn("Tasks are queued as records and are not executed", HTML)
        self.assertIn("Skill runner not connected", HTML)

    def test_server_module_compiles(self):
        import u1cli.desktop_server as module
        self.assertTrue(callable(module.main))


if __name__ == "__main__":
    unittest.main()
