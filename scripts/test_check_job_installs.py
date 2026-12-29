#!/usr/bin/env python3
"""Tests for check-job-installs.py."""
import importlib.util
import io
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = SCRIPT_DIR / "check-job-installs.py"

_spec = importlib.util.spec_from_file_location("check_job_installs", SCRIPT_PATH)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class TestScanWorkflowText(unittest.TestCase):
    def scan_repository(self, text, *, lockfile=False):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workflows = root / ".github" / "workflows"
            workflows.mkdir(parents=True)
            workflow = workflows / "ci.yml"
            workflow.write_text(text)
            if lockfile:
                (root / "package-lock.json").write_text("{}")
            return check.scan_workflow_text(text, str(workflow))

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

    def test_pip_global_options_before_install_are_scanned(self):
        text = """\
jobs:
  build:
    steps:
      - run: python -m pip --quiet install requests
      - run: pip --isolated --timeout 30 install urllib3
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(any("requests" in finding for finding in findings))
        self.assertTrue(any("urllib3" in finding for finding in findings))

    def test_pip_global_options_before_install_require_hashes_in_sensitive_jobs(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: python -m pip --quiet install requests==2.32.3
      - run: pip --isolated install urllib3==2.3.0
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("--require-hashes" in finding for finding in findings))

    def test_npm_value_option_operands_are_not_packages(self):
        for option in ("--workspace", "--prefix"):
            with self.subTest(option=option):
                text = f"""\
jobs:
  build:
    steps:
      - run: npm install {option} app
"""
                findings = check.scan_workflow_text(text, "ci.yml")
                self.assertEqual(len(findings), 1)
                self.assertIn("bare npm install", findings[0])
                self.assertNotIn("'app'", findings[0])

    def test_npm_exec_and_npx_value_option_operands_are_not_packages(self):
        for command in ("npm exec", "npx"):
            for arguments in (
                "--workspace app eslint",
                "-w app eslint",
                "--prefix app eslint",
                "--prefix app -- eslint",
                "--workspace app --package=eslint -- eslint",
                "-f eslint",
                "-c 'eslint .' --package eslint",
                "--call 'eslint .' --package eslint",
                "--package eslint --call 'eslint .'",
                "--call 'eslint .' eslint",
            ):
                with self.subTest(command=command, arguments=arguments):
                    text = f"""\
jobs:
  build:
    steps:
      - run: {command} {arguments}
"""
                    findings = check.scan_workflow_text(text, "ci.yml")
                    self.assertEqual(len(findings), 1, findings)
                    self.assertIn("'eslint'", findings[0])

    def test_more_npm_value_option_operands_are_not_packages(self):
        for option in (
            "--audit-level",
            "--before",
            "--globalconfig",
            "--include",
            "--otp",
            "--tag",
        ):
            with self.subTest(option=option):
                text = f"""\
jobs:
  build:
    steps:
      - run: npm install {option} value left-pad
"""
                findings = check.scan_workflow_text(text, "ci.yml")
                self.assertEqual(len(findings), 1, findings)
                self.assertIn("'left-pad'", findings[0])

    def test_npm_force_short_option_does_not_hide_package(self):
        text = """\
jobs:
  build:
    steps:
      - run: npm install -f left-pad
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("'left-pad'", findings[0])

    def test_pip_disable_version_check_before_install_is_scanned(self):
        text = """\
jobs:
  build:
    steps:
      - run: pip --disable-pip-version-check install requests
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("'requests'", findings[0])

    def test_shell_command_strings_are_scanned_for_unpinned_installs(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: bash -c 'pip install requests'
      - run: sh -c 'npm install left-pad'
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(any("requests" in finding for finding in findings))
        self.assertTrue(any("npm install" in finding for finding in findings))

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

    def test_npm_exec_package_operands_are_version_checked(self):
        text = """\
jobs:
  build:
    steps:
      - run: npm exec --yes --package=prettier@latest -- prettier
      - run: npm exec --yes --package=eslint@8.57.0 -- eslint .
"""
        findings = check.scan_workflow_text(text, "ci.yml")
        self.assertEqual(len(findings), 1)
        self.assertIn("prettier", findings[0])
        self.assertIn("npm exec", findings[0])

    def test_write_enabled_job_requires_hashed_pip_installs(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: pip install requests==2.32.3
      - run: pip install -r requirements.txt
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("hash" in finding.lower() for finding in findings))

    def test_direct_pip_references_are_reported_in_privileged_jobs(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: pip install git+https://example.invalid/project.git
      - run: pip install https://example.invalid/package.tar.gz
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(
            all("direct reference" in finding.lower() for finding in findings)
        )

    def test_direct_pip_references_are_reported_in_ordinary_jobs(self):
        text = """\
jobs:
  build:
    steps:
      - run: pip install git+https://example.invalid/project.git
      - run: pip install https://example.invalid/package.tar.gz
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(
            all("direct reference" in finding.lower() for finding in findings)
        )

    def test_bracket_form_job_secret_requires_hashed_pip_install(self):
        text = """\
jobs:
  build:
    env:
      TOKEN: ${{ secrets['TOKEN'] }}
    steps:
      - run: pip install requests==2.32.3
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("--require-hashes", findings[0])

    def test_bracket_form_global_github_token_requires_hashed_pip_install(self):
        text = """\
env:
  TOKEN: ${{ github['token'] }}
jobs:
  build:
    steps:
      - run: pip install requests==2.32.3
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("--require-hashes", findings[0])

    def test_jobs_key_with_comment_keeps_job_permission_checks(self):
        text = """\
jobs: # workflow jobs
  build:
    permissions:
      packages: write
    steps:
      - run: npm install left-pad@1.3.0
"""
        findings = self.scan_repository(text, lockfile=True)
        self.assertEqual(len(findings), 1)
        self.assertIn("npm install", findings[0])

    def test_requirements_file_without_hash_enforcement_is_reported(self):
        text = """\
jobs:
  build:
    steps:
      - run: pip install -r requirements.txt
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("--require-hashes", findings[0])

    def test_workflow_write_permission_applies_to_jobs(self):
        text = """\
permissions:
  contents: write
jobs:
  build:
    steps:
      - run: pip install requests==2.32.3
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("--require-hashes", findings[0])

    def test_job_permissions_override_workflow_write_permission(self):
        text = """\
permissions:
  contents: write
jobs:
  build:
    permissions:
      contents: read
    steps:
      - run: pip install requests==2.32.3
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_secret_bearing_job_requires_npm_ci(self):
        text = """\
jobs:
  build:
    env:
      NPM_TOKEN: ${{ secrets.NPM_TOKEN }}
    steps:
      - run: npm install left-pad@1.3.0
"""
        findings = self.scan_repository(text, lockfile=True)
        self.assertEqual(len(findings), 1)
        self.assertIn("npm ci", findings[0])

    def test_write_enabled_job_rejects_pinned_npx(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: npx prettier@3.5.3 --check .
"""
        findings = self.scan_repository(text, lockfile=True)
        self.assertEqual(len(findings), 1)
        self.assertIn("committed npm lockfile", findings[0])

    def test_write_enabled_job_rejects_npm_exec_package_download(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: npm exec --yes --package=prettier@latest -- prettier
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("npm exec", findings[0])
        self.assertIn("credentialed or write-enabled", findings[0])

    def test_bare_npm_install_is_reported(self):
        text = """\
jobs:
  build:
    steps:
      - run: npm install
"""
        findings = self.scan_repository(text, lockfile=True)
        self.assertEqual(len(findings), 1)
        self.assertIn("lockfile", findings[0])

    def test_privileged_npm_ci_requires_a_lockfile(self):
        text = """\
jobs:
  build:
    permissions:
      contents: write
    steps:
      - run: npm ci
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("lockfile", findings[0])

    def test_privileged_npm_ci_with_lockfile_is_clean(self):
        text = """\
jobs:
  build:
    permissions:
      contents: write
    steps:
      - run: npm ci
"""
        self.assertEqual(self.scan_repository(text, lockfile=True), [])

    def test_write_enabled_job_reports_downloaded_code_execution(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL https://example.invalid/install.sh | bash
      - run: curl -fsSLo /tmp/tool https://example.invalid/tool && chmod +x /tmp/tool && /tmp/tool
      - run: >-
          curl -fsSLo /tmp/tool https://example.invalid/releases/latest/download/tool &&
          chmod +x /tmp/tool &&
          /tmp/tool
      - run: nix run nixpkgs#hello
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 4)
        self.assertTrue(all("downloaded" in finding.lower() for finding in findings))

    def test_download_piped_through_cat_to_shell_is_reported(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL https://example.invalid/install.sh | cat | bash
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_code_downloaded_with_redirection(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL https://example.invalid/install.sh > /tmp/install.sh && bash /tmp/install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_code_downloaded_with_attached_redirection(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL https://example.invalid/install.sh >/tmp/install.sh && bash /tmp/install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_code_downloaded_with_combined_redirection(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: >-
          curl -fsSL https://example.invalid/install.sh &> /tmp/install.sh &&
          bash /tmp/install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_wget_stdout_redirection_does_not_infer_download_target(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: wget https://example.invalid/install.sh > /tmp/install.sh && bash /tmp/install.sh
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_wget_stdout_mode_redirection_is_a_download_target(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: wget -O - https://example.invalid/install.sh > /tmp/install.sh && bash /tmp/install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_sourced_downloads(self):
        for execution in (
            "source /tmp/tool",
            ". /tmp/tool",
            "source -- /tmp/tool",
            "bash -c '. /tmp/tool'",
        ):
            with self.subTest(execution=execution):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL -o /tmp/tool https://example.invalid/tool && {execution}
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_relative_download_path_spelling_does_not_hide_execution(self):
        for execution in ("source ./tool", ". ./tool", "bash ./tool"):
            with self.subTest(execution=execution):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSL -o tool https://example.invalid/tool
      - run: {execution}
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("ci.yml:7:", findings[0])

    def test_sourcing_verified_or_unrelated_files_is_clean(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: |
          curl -fsSL -o /tmp/tool https://example.invalid/tool
          source ./local.sh /tmp/tool
          echo "$SHA256  /tmp/tool" | sha256sum -c -
          source /tmp/tool
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_write_enabled_job_reports_go_branch_queries(self):
        text = """\
jobs:
  build:
    permissions:
      contents: write
    steps:
      - run: go install example.com/tool@main
      - run: go run example.com/tool@release-branch
      - run: go install example.com/pinned@v1.2.3
      - run: go run example.com/commit@abcdef1234567
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("downloaded" in finding.lower() for finding in findings))

    def _scan_write_enabled_command(self, command):
        return self.scan_repository(f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: {command}
""")

    def test_pinned_or_local_go_commands_with_at_arguments_are_clean(self):
        for command in (
            "go run example.com/cosign@v2.4.1 sign --yes ghcr.io/o/i@sha256:abcd",
            "go run ./cmd/release --image ghcr.io/o/i@sha256:abcd",
            "go run main.go user@host",
            "go run example.com/tool@v1.2.3 user@host",
            "go run -tags release -exec run@host example.com/tool@v1.2.3 user@host",
            "go run -ldflags='-s -w' -- example.com/tool@v1.2.3 user@host",
            "go install -ldflags '-X main.by=user@host' example.com/tool@v1.2.3",
            "(cd x && go install example.com/tool@v1.2.3)",
            "(cd x && go run example.com/tool@v1.2.3)",
        ):
            with self.subTest(command=command):
                self.assertEqual(self._scan_write_enabled_command(command), [])

    def test_mutable_go_package_operands_are_reported(self):
        for command in (
            "go run example.com/tool@latest sign ghcr.io/o/i@sha256:abcd",
            "go run -race example.com/tool@main",
            "go run -tags release example.com/tool@main",
            "go run --mod=mod example.com/tool@main",
            "go install -v example.com/a@v1.2.3 example.com/b@main",
            "(cd x && go install example.com/tool@main)",
        ):
            with self.subTest(command=command):
                findings = self._scan_write_enabled_command(command)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_compact_curl_download_destinations(self):
        text = """\
jobs:
  build:
    permissions:
      contents: write
    steps:
      - run: curl -fsSL https://example.invalid/install.sh >/tmp/install.sh && bash /tmp/install.sh
      - run: curl -fsSL -o/tmp/tool https://example.invalid/tool && /tmp/tool
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("downloaded" in finding.lower() for finding in findings))

    def test_curl_output_option_is_parsed_like_curl_does(self):
        for options in (
            "-fsSLo/tmp/tool",
            "--proto '=https' -o /tmp/tool",
            "-uroot:pw -o /tmp/tool",
            "-fsSLo- > /tmp/tool",
        ):
            with self.subTest(options=options):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: |
          curl https://example.invalid/tool {options}
          bash /tmp/tool
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_stderr_redirection_is_not_a_download_destination(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: >-
          curl -fsSL https://example.invalid/install.sh 2> /tmp/install.sh &&
          bash /tmp/install.sh
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_downloaded_code_scanner_ignores_unprivileged_jobs(self):
        text = """\
jobs:
  build:
    steps:
      - run: curl -fsSL https://example.invalid/install.sh | bash
      - run: nix run nixpkgs#hello
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_write_enabled_job_reports_code_downloaded_and_executed_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSLo /tmp/tool https://example.invalid/tool
      - run: /tmp/tool
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_wget_infers_downloaded_filename_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: wget https://example.invalid/downloads/install.sh?version=1
      - run: bash install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_wget_infers_filename_without_url_fragment_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: wget 'https://example.invalid/downloads/install.sh#section'
      - run: bash install.sh
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_wget_does_not_infer_when_filename_can_change(self):
        for download_command in (
            "wget -P /tmp https://example.invalid/install.sh",
            "wget --content-disposition https://example.invalid/install.sh",
        ):
            with self.subTest(download_command=download_command):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: {download_command}
      - run: bash install.sh
"""
                self.assertEqual(self.scan_repository(text), [])

    def test_wget_short_option_clusters_handle_output_and_directory_options(self):
        cases = (
            ("wget -qP /tmp https://example.invalid/install.sh", "bash install.sh", 0),
            ("wget -qP/tmp https://example.invalid/install.sh", "bash install.sh", 0),
            ("wget -qO- https://example.invalid/install.sh", "bash install.sh", 0),
            (
                "wget -qO- https://example.invalid/install.sh > /tmp/install.sh",
                "bash /tmp/install.sh",
                1,
            ),
            (
                "wget -qO /tmp/install.sh https://example.invalid/install.sh",
                "bash /tmp/install.sh",
                1,
            ),
            (
                "wget -qO/tmp/install.sh https://example.invalid/install.sh",
                "bash /tmp/install.sh",
                1,
            ),
        )
        for download_command, execution_command, expected_findings in cases:
            with self.subTest(download_command=download_command):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: {download_command}
      - run: {execution_command}
"""
                self.assertEqual(
                    len(self.scan_repository(text)), expected_findings
                )

    def test_wget_download_verification_still_exempts_execution(self):
        for verification_command in (
            'echo "$SHA256  install.sh" | sha256sum -c -',
            "gpg --verify install.sh.sig install.sh",
        ):
            with self.subTest(verification_command=verification_command):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: wget https://example.invalid/install.sh
      - run: {verification_command}
      - run: bash install.sh
"""
                self.assertEqual(self.scan_repository(text), [])

    def test_attached_output_argument_reports_downloaded_code_across_steps(self):
        for download_command in (
            "curl -fsSL -o/tmp/install.sh https://example.invalid/install.sh",
            "wget -O/tmp/install.sh https://example.invalid/install.sh",
        ):
            with self.subTest(download_command=download_command):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: {download_command}
      - run: bash /tmp/install.sh
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_curl_stdout_redirection_is_reported_across_steps(self):
        for output_option in ("-o -", "-o-", "--output -", "--output=-"):
            with self.subTest(output_option=output_option):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: >-
          curl -fsSL {output_option}
          https://example.invalid/install.sh > /tmp/install.sh
      - run: bash /tmp/install.sh
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_wget_stdout_redirection_is_reported_across_steps(self):
        for output_option in ("-O -", "-O-", "--output-document -"):
            with self.subTest(output_option=output_option):
                text = f"""\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: >-
          wget {output_option}
          https://example.invalid/install.sh > /tmp/install.sh
      - run: bash /tmp/install.sh
"""
                findings = self.scan_repository(text)
                self.assertEqual(len(findings), 1)
                self.assertIn("downloaded", findings[0].lower())

    def test_relative_interpreter_execution_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSLo tool https://example.invalid/tool
      - run: curl -fsSLo other-tool https://example.invalid/other-tool
      - run: bash ./tool
      - run: python3 ./other-tool
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("downloaded" in finding.lower() for finding in findings))

    def test_write_enabled_job_reports_cat_of_downloaded_code_piped_to_shell_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSLo /tmp/tool https://example.invalid/tool
      - run: cat /tmp/tool | bash
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_write_enabled_job_reports_sourced_downloaded_code_across_steps(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: curl -fsSLo /tmp/tool https://example.invalid/tool
      - run: curl -fsSLo /tmp/other-tool https://example.invalid/other-tool
      - run: source /tmp/tool
      - run: . /tmp/other-tool
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 2)
        self.assertTrue(all("downloaded" in finding.lower() for finding in findings))

    def test_pinned_nixpkgs_reference_is_clean(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: nix run github:NixOS/nixpkgs/0123456789abcdef0123456789abcdef01234567#hello
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_mutable_github_flake_reference_is_reported_but_commit_pin_is_clean(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: nix run github:NixOS/nixpkgs#hello
      - run: nix run github:NixOS/nixpkgs/0123456789abcdef0123456789abcdef01234567#hello
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_goreleaser_action_with_mutable_version_is_reported(self):
        text = """\
jobs:
  release:
    permissions:
      contents: write
    steps:
      - uses: goreleaser/goreleaser-action@v6
        with:
          version: "~> v2"
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("goreleaser", findings[0].lower())

    def test_goreleaser_action_with_exact_version_is_clean(self):
        text = """\
jobs:
  release:
    permissions:
      contents: write
    steps:
      - uses: goreleaser/goreleaser-action@v6
        with:
          version: v2.4.8
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_pinned_download_verified_before_execution_is_clean(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: |
          curl -fsSLo /tmp/tool.py \
          https://example.invalid/0123456789abcdef0123456789abcdef01234567/tool.py
          echo "$SHA256  /tmp/tool.py" | sha256sum -c -
          python3 /tmp/tool.py
"""
        self.assertEqual(self.scan_repository(text), [])

    def test_download_verification_of_unrelated_file_does_not_suppress_finding(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: |
          curl -fsSLo /tmp/tool.py https://example.invalid/tool.py
          sha256sum -c /tmp/other.sha256
          python3 /tmp/tool.py
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_download_verification_after_execution_does_not_suppress_finding(self):
        text = """\
jobs:
  build:
    permissions:
      packages: write
    steps:
      - run: |
          curl -fsSLo /tmp/tool.py https://example.invalid/tool.py
          python3 /tmp/tool.py
          echo "$SHA256  /tmp/tool.py" | sha256sum -c -
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("downloaded", findings[0].lower())

    def test_npm_prefix_before_install_is_scanned(self):
        text = """\
jobs:
  build:
    steps:
      - run: npm --prefix ./app install left-pad
"""
        findings = self.scan_repository(text)
        self.assertEqual(len(findings), 1)
        self.assertIn("left-pad", findings[0])


class TestRepositoryWorkflows(unittest.TestCase):
    def test_script_self_tests_pip_installs_require_hashes(self):
        # check-job-installs.py does not report a version pin without a hash in
        # a read-only job, so assert the stricter rule for this workflow here.
        path = SCRIPT_DIR.parent / ".github" / "workflows" / "script-self-tests.yml"
        text = path.read_text(encoding="utf-8").replace("\\\n", " ")
        installs = [line for line in text.splitlines() if "pip install" in line]
        self.assertTrue(installs)
        for line in installs:
            self.assertIn("--require-hashes", line)

    def test_pip_installs_in_issue_529_workflows_are_hash_locked(self):
        workflows = SCRIPT_DIR.parent / ".github" / "workflows"
        for name in ("publish-flatpak.yml", "enrollment-prototype-test.yml"):
            path = workflows / name
            findings = check.scan_workflow_text(
                path.read_text(encoding="utf-8"), str(path)
            )
            self.assertEqual(findings, [], name)

    def test_enrollment_requirements_pin_every_package_with_a_hash(self):
        path = SCRIPT_DIR / "enrollment-requirements.txt"
        text = path.read_text(encoding="utf-8").replace("\\\n", " ")
        requirements = [
            line
            for line in text.splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertTrue(requirements)
        for line in requirements:
            self.assertRegex(line, r"^[A-Za-z0-9._-]+==\S+ +--hash=sha256:[0-9a-f]{64}$")

    def test_publish_flatpak_generate_cargo_sources_guards_python_floor(self):
        workflow = SCRIPT_DIR.parent / ".github" / "workflows" / "publish-flatpak.yml"
        text = workflow.read_text(encoding="utf-8")
        step_marker = "      - name: Generate offline cargo sources\n"
        self.assertIn(step_marker, text)
        step_text = text.split(step_marker, 1)[1].split("\n      - name: ", 1)[0]
        run_blocks = list(check._run_blocks(step_text))
        self.assertEqual(len(run_blocks), 1)
        script = textwrap.dedent(run_blocks[0][1])

        def run_with_python(major: int, minor: int):
            with tempfile.TemporaryDirectory() as directory:
                bin_dir = Path(directory) / "bin"
                bin_dir.mkdir()
                marker = Path(directory) / "pip_called"
                python_stub = bin_dir / "python3"
                python_stub.write_text(
                    f"#!{sys.executable}\n"
                    "import collections, sys\n"
                    "VersionInfo = collections.namedtuple(\n"
                    "    'version_info', 'major minor micro releaselevel serial'\n"
                    ")\n"
                    f"sys.version_info = VersionInfo({major}, {minor}, 0, 'final', 0)\n"
                    "if len(sys.argv) >= 3 and sys.argv[1] == '-c':\n"
                    "    exec(compile(sys.argv[2], '<inline>', 'exec'), {'__name__': '__main__'})\n"
                    "else:\n"
                    "    sys.exit(98)\n",
                    encoding="utf-8",
                )
                python_stub.chmod(python_stub.stat().st_mode | stat.S_IXUSR)
                pip_stub = bin_dir / "pip3"
                pip_stub.write_text(
                    f"#!/bin/sh\ntouch {marker}\nexit 42\n",
                    encoding="utf-8",
                )
                pip_stub.chmod(pip_stub.stat().st_mode | stat.S_IXUSR)
                env = {
                    **os.environ,
                    "PATH": f"{bin_dir}:{os.environ.get('PATH', '')}",
                    "CARGO_LOCK_PATH": "Cargo.lock",
                    "CARGO_SOURCES_OUTPUT": "build-aux/cargo-sources.json",
                }
                result = subprocess.run(
                    ["bash", "-c", script],
                    env=env,
                    capture_output=True,
                    text=True,
                )
                return result, marker.exists()

        old_result, old_pip_called = run_with_python(3, 10)
        self.assertEqual(old_result.returncode, 1, old_result.stdout + old_result.stderr)
        self.assertFalse(old_pip_called)
        combined = old_result.stdout + old_result.stderr
        self.assertIn("Python >= 3.11", combined)
        self.assertIn("3.10", combined)

        ok_result, ok_pip_called = run_with_python(3, 11)
        self.assertTrue(ok_pip_called, ok_result.stdout + ok_result.stderr)
        self.assertEqual(ok_result.returncode, 42)

    def test_publish_flatpak_docs_document_python_floor(self):
        docs = (SCRIPT_DIR.parent / "docs" / "WORKFLOWS.md").read_text(encoding="utf-8")
        section = docs.split("### publish-flatpak.yml\n", 1)[1].split("\n**Secrets.**", 1)[0]
        for input_name in ("flatpak-builder-image", "generate-cargo-sources"):
            match = re.search(rf"^\| `{re.escape(input_name)}` \|.*$", section, re.M)
            self.assertIsNotNone(match, f"missing {input_name} row in docs/WORKFLOWS.md")
            self.assertIn("Python >= 3.11", match.group(0), input_name)

        workflow = (
            SCRIPT_DIR.parent / ".github" / "workflows" / "publish-flatpak.yml"
        ).read_text(encoding="utf-8")
        inputs_block = workflow.split("\npermissions:", 1)[0]
        for input_name in ("flatpak-builder-image", "generate-cargo-sources"):
            match = re.search(
                rf"^      {re.escape(input_name)}:\n(?P<body>(?:        .*\n)*)",
                inputs_block,
                re.M,
            )
            self.assertIsNotNone(match, f"missing {input_name} input in publish-flatpak.yml")
            self.assertIn("Python >= 3.11", match.group("body"), input_name)


class TestCompositeActions(unittest.TestCase):
    def test_composite_actions_scan_clean(self):
        # find_workflow_files only covers .github/workflows, so scan actions here.
        actions = sorted(
            (Path(__file__).resolve().parents[1] / ".github" / "actions").glob("*/action.yml")
        )
        self.assertTrue(actions, "no composite actions found")
        for path in actions:
            with self.subTest(action=path.parent.name):
                self.assertEqual(
                    check.scan_workflow_text(path.read_text(encoding="utf-8"), str(path)), []
                )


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
