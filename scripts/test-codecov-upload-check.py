#!/usr/bin/env python3
"""Self-test for reusable-codecov-upload-check.yml.

The check is shell inside a reusable workflow, so the test extracts that body
and runs it against temporary trees. It proves the report-only and enforcing
modes, the no-op when codecov.yml is absent, both workflow extensions, and that
comments mentioning the action are not accepted as an upload.

Run: python3 scripts/test-codecov-upload-check.py
"""
from __future__ import annotations

import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/reusable-codecov-upload-check.yml"


def check_script() -> str:
    """Return the shell body of the workflow's check step."""
    text = WORKFLOW.read_text(encoding="utf-8")
    try:
        body = text.split("bash <<'SH'\n", 1)[1].rsplit("\n          SH", 1)[0]
    except IndexError as error:
        raise AssertionError("could not locate the check's shell body") from error
    return textwrap.dedent(body) + "\n"


class CodecovUploadCheck(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "check.sh").write_text(check_script(), encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, relative: str, text: str = "") -> None:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text), encoding="utf-8")

    def run_check(
        self, *, enforce: bool, config: str = "codecov.yml"
    ) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", "check.sh"],
            cwd=self.root,
            env={
                "PATH": "/usr/bin:/bin",
                "CONFIG_FILE": config,
                "WORKFLOWS_DIR": ".github/workflows",
                "ACTION": "codecov/codecov-action",
                "ENFORCE": str(enforce).lower(),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_report_only_warns_and_passes_without_upload(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(".github/workflows/ci.yml", "jobs: {}\n")
        result = self.run_check(enforce=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning::", result.stdout)
        self.assertIn("Report-only", result.stdout)

    def test_enforce_fails_without_upload(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(".github/workflows/ci.yml", "jobs: {}\n")
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("::error::", result.stdout)
        self.assertIn("no workflow", result.stdout)

    def test_no_codecov_config_is_noop_even_when_enforcing(self):
        self.write(".github/workflows/ci.yml", "jobs: {}\n")
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("does not declare a Codecov gate", result.stdout)

    def test_upload_in_yml_satisfies_enforce(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yml",
            """\
            jobs:
              test:
                steps:
                  - uses: codecov/codecov-action@0123456789012345678901234567890123456789 # v7.1.1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is fed", result.stdout)

    def test_list_item_upload_satisfies_enforce(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yml",
            """\
            jobs:
              test:
                steps:
                  - name: Upload coverage
                    uses: codecov/codecov-action@v7.1.1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is fed", result.stdout)

    def test_upload_in_yaml_satisfies_enforce(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yaml",
            """\
            jobs:
              test:
                steps:
                  - uses: codecov/codecov-action@v7.1.1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is fed", result.stdout)

    def test_upload_nested_in_workflow_directory(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/nested/coverage.yml",
            """\
            jobs:
              test:
                steps:
                  - uses: codecov/codecov-action@v7.1.1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("is fed", result.stdout)

    def test_locked_action_reference_is_an_upload(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yml",
            """\
            jobs:
              test:
                steps:
                  - uses: codecov/codecov-action@v7.1.1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_action_prefix_is_not_a_match(self):
        # Only a uses: value that starts with "<action>@" counts. A different
        # action whose name begins with the configured action must not pass.
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yml",
            """\
            jobs:
              test:
                steps:
                  - uses: codecov/codecov-action-extra@v1
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("no workflow", result.stdout)

    def test_comment_mention_is_not_an_upload(self):
        self.write("codecov.yml", "coverage: {}\n")
        self.write(
            ".github/workflows/ci.yml",
            """\
            jobs:
              test:
                steps:
                  # uses: codecov/codecov-action@v7.1.1
                  - run: echo not uploaded
            """,
        )
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("no workflow", result.stdout)

    def test_missing_workflow_directory_reports(self):
        self.write("codecov.yml", "coverage: {}\n")
        result = self.run_check(enforce=True)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("does not", result.stdout)
        result = self.run_check(enforce=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("::warning::", result.stdout)


class CallerWorkflow(unittest.TestCase):
    def test_caller_uses_resolves_to_reusable_workflow(self):
        """The in-repo caller must point at the reusable workflow file.

        `$/` is GitHub's self-repository syntax (also used by other workflows
        here, and the form zizmor accepts); `./` is the legacy equivalent.
        """
        caller = ROOT / ".github/workflows/codecov-upload-check.yml"
        for line in caller.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("uses:"):
                ref = line.split(":", 1)[1].strip()
                break
        else:
            self.fail("caller has no uses: line")
        self.assertRegex(ref, r"^(\$|\.)/\.github/workflows/[\w.-]+\.ya?ml$")
        self.assertTrue((ROOT / ref[2:]).is_file(), ref)


if __name__ == "__main__":
    unittest.main(verbosity=2)
