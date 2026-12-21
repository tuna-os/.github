#!/usr/bin/env python3
"""Tests for check-job-installs.py."""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = SCRIPT_DIR / "check-job-installs.py"

_spec = importlib.util.spec_from_file_location("check_job_installs", SCRIPT_PATH)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class TestScanWorkflowText(unittest.TestCase):
    def test_reports_unpinned_pypi_and_npm_installs(self):
        text = """\
jobs:
  build:
    steps:
      - run: python -m pip install requests
      - run: npm install left-pad
      - run: npx prettier
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 3)
        self.assertTrue(any("requests" in finding for finding in findings))
        self.assertTrue(any("left-pad" in finding for finding in findings))
        self.assertTrue(any("prettier" in finding for finding in findings))

    def test_exact_package_versions_are_clean(self):
        text = """\
jobs:
  build:
    steps:
      - run: pip3 install requests==2.32.3
      - run: npm install left-pad@1.3.0
      - run: npx prettier@3.5.3 --check .
"""
        self.assertEqual(check.scan_workflow_text(text, "ci.yml"), [])

    def test_ranges_are_not_exact_pins(self):
        text = """\
jobs:
  build:
    steps:
      - run: python -m pip install 'requests>=2,<3'
      - run: npm install left-pad@^1.3.0
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 2)

    def test_multiline_run_and_shell_fallback_are_scanned(self):
        text = """\
jobs:
  build:
    steps:
      - name: Install
        run: |
          pip3 install --break-system-packages aiohttp tomlkit || pip3 install aiohttp tomlkit
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 4)

    def test_folded_run_wrapping_is_scanned_as_one_command(self):
        text = """\
jobs:
  build:
    steps:
      - run: >-
          python -m pip install
          requests
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("requests", findings[0])

    def test_non_run_content_and_npm_ci_are_ignored(self):
        text = """\
jobs:
  build:
    steps:
      - name: pip install should not be scanned
        uses: actions/setup-python@v7
      - run: npm ci
"""
        self.assertEqual(check.scan_workflow_text(text, "ci.yml"), [])

    def test_shell_arguments_are_not_treated_as_commands(self):
        text = """\
jobs:
  build:
    steps:
      - run: echo "pip install demo"
      - run: 'pip install pinned==1.2.3'
"""
        self.assertEqual(check.scan_workflow_text(text, "ci.yml"), [])

    def test_version_constraints_without_exact_versions_are_reported(self):
        text = """\
jobs:
  build:
    steps:
      - run: python -m pip install 'jsonschema>=4,<5' 'PyYAML>=6,<7'
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 2)

    def test_command_wrapper_does_not_hide_unpinned_pip_install(self):
        text = """\
jobs:
  build:
    steps:
      - run: command pip install demo
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("demo", findings[0])

    def test_pinned_npx_package_option_is_clean(self):
        text = """\
jobs:
  build:
    steps:
      - run: npx -p prettier@3.5.3 prettier --check .
      - run: npx --package=eslint@8.57.0 eslint .
"""
        self.assertEqual(check.scan_workflow_text(text, "ci.yml"), [])

    def test_unpinned_npx_package_option_is_reported(self):
        text = """\
jobs:
  build:
    steps:
      - run: npx --package prettier prettier --check .
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("prettier", findings[0])


class TestMain(unittest.TestCase):
    def test_report_only_prints_findings_but_exits_successfully(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ci.yml"
            path.write_text("jobs:\n  build:\n    steps:\n      - run: pip install demo\n")
            output = io.StringIO()
            with redirect_stdout(output):
                result = check.main([directory, "--report-only"])
        self.assertEqual(result, 0)
        self.assertIn("demo", output.getvalue())

    def test_default_mode_fails_on_findings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ci.yml"
            path.write_text("jobs:\n  build:\n    steps:\n      - run: pip install demo\n")
            self.assertEqual(check.main([directory]), 1)

    def test_json_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ci.yml"
            path.write_text("jobs:\n  build:\n    steps:\n      - run: pip install demo\n")
            output = io.StringIO()
            with redirect_stdout(output):
                result = check.main([directory, "--json", "--report-only"])
        self.assertEqual(result, 0)
        payload = json.loads(output.getvalue())
        self.assertEqual(len(payload["findings"]), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
