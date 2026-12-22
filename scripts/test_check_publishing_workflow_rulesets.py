#!/usr/bin/env python3
"""Fixture-based tests for publishing workflow ruleset coverage."""
from __future__ import annotations

import importlib.util
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures" / "publishing-workflow-rulesets"
SCRIPT = ROOT / "scripts" / "check-publishing-workflow-rulesets.py"
RULESETS = json.loads((FIXTURES / "rulesets.json").read_text(encoding="utf-8"))

_spec = importlib.util.spec_from_file_location("publishing_rulesets", SCRIPT)
check = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check
_spec.loader.exec_module(check)


class TestWorkflowReferences(unittest.TestCase):
    def test_write_branch_reference_has_report_line(self):
        text = (FIXTURES / "branch.yml").read_text(encoding="utf-8")
        refs = check.workflow_refs(text)
        self.assertEqual([(ref.ref, ref.line, ref.kind) for ref in refs],
                         [("refs/heads/stable", 10, "branch")])

    def test_multiline_branch_reference_reports_match_line(self):
        text = (FIXTURES / "multiline-branch.yml").read_text(encoding="utf-8")
        for indicator in (">-", "|"):
            with self.subTest(indicator=indicator):
                refs = check.workflow_refs(text.replace("if: >-", f"if: {indicator}"))
                self.assertEqual(
                    [(ref.ref, ref.line, ref.kind) for ref in refs],
                    [("refs/heads/stable", 5, "branch")],
                )

    def test_sequence_item_multiline_branch_reference_reports_match_line(self):
        text = (FIXTURES / "sequence-multiline-branch.yml").read_text(encoding="utf-8")
        self.assertEqual(
            [(ref.ref, ref.line, ref.kind) for ref in check.workflow_refs(text)],
            [("refs/heads/stable", 6, "branch")],
        )

    def test_tag_reference_is_checked_without_write_scope(self):
        tags = (FIXTURES / "tags.yml").read_text(encoding="utf-8")
        readonly = (FIXTURES / "read-only.yml").read_text(encoding="utf-8")
        self.assertEqual(
            [(ref.ref, ref.line, ref.kind) for ref in check.workflow_refs(tags)],
            [("refs/tags/v*", 5, "tag")],
        )
        self.assertEqual(check.workflow_refs(readonly), check.workflow_refs(tags))
        api_calls = []
        findings = check.check_workflow(
            "tuna-os/repo", "read-only.yml", readonly,
            lambda endpoint: api_calls.append(endpoint) or [],
        )
        self.assertEqual(
            findings,
            [
                "tuna-os/repo .github/workflows/read-only.yml:5: "
                "refs/tags/v* has no covering ruleset"
            ],
        )
        self.assertEqual(
            api_calls,
            ["repos/tuna-os/repo/rulesets?includes_parents=true&targets=tag"],
        )

    def test_job_level_write_permission_is_detected(self):
        text = (FIXTURES / "branch.yml").read_text(encoding="utf-8")
        self.assertTrue(check.has_write_permission(text))

    def test_write_all_permission_is_detected_at_workflow_and_job_levels(self):
        workflows = (
            "permissions: write-all\n",
            "jobs:\n  publish:\n    permissions: write-all\n",
        )
        for text in workflows:
            with self.subTest(text=text):
                self.assertTrue(check.has_write_permission(text))


class TestRulesetChecks(unittest.TestCase):
    def test_empty_branch_rules_fail_and_nonempty_pass(self):
        ref = check.WorkflowRef("refs/heads/stable", 10, "branch")

        self.assertIn(
            "refs/heads/stable",
            check.check_ref("tuna-os/repo", "build.yml", ref, lambda _: RULESETS["empty"])[0],
        )
        self.assertEqual(
            check.check_ref("tuna-os/repo", "build.yml", ref, lambda _: RULESETS["branch_covered"]),
            [],
        )

    def test_empty_tag_rules_fail_and_matching_active_ruleset_passes(self):
        ref = check.WorkflowRef("refs/tags/v*", 5, "tag")

        self.assertTrue(
            check.check_ref("tuna-os/repo", "release.yml", ref, lambda _: RULESETS["empty"])
        )
        self.assertEqual(
            check.check_ref("tuna-os/repo", "release.yml", ref, lambda _: RULESETS["tag_covered"]),
            [],
        )

    def test_api_tag_ruleset_ref_prefix_covers_v_tags(self):
        ref = check.WorkflowRef("refs/tags/v*", 5, "tag")
        self.assertEqual(
            check.check_ref(
                "tuna-os/repo", "release.yml", ref,
                lambda _: RULESETS["tag_covered_api"],
            ),
            [],
        )

    def test_tag_ruleset_must_cover_v_tags(self):
        ref = check.WorkflowRef("refs/tags/v*", 5, "tag")

        def unrelated(_endpoint):
            return RULESETS["tag_unrelated"]

        self.assertTrue(check.check_ref("tuna-os/repo", "release.yml", ref, unrelated))

    def test_api_endpoint_selection(self):
        ref = check.WorkflowRef("refs/heads/release/candidate", 3, "branch")
        endpoints = []
        check.check_ref("tuna-os/repo", "build.yml", ref,
                        lambda endpoint: endpoints.append(endpoint) or [])
        self.assertEqual(endpoints, ["repos/tuna-os/repo/rules/branches/release%2Fcandidate"])

    def test_hyphenated_branch_ref_and_api_endpoint(self):
        refs = check.workflow_refs(
            "jobs:\n"
            "  publish:\n"
            "    if: github.ref == 'refs/heads/release-candidate'\n"
            "    permissions:\n"
            "      contents: write\n"
        )
        self.assertEqual(
            [(ref.ref, ref.line, ref.kind) for ref in refs],
            [("refs/heads/release-candidate", 3, "branch")],
        )

        endpoints = []
        check.check_ref(
            "tuna-os/repo",
            "build.yml",
            refs[0],
            lambda endpoint: endpoints.append(endpoint) or [],
        )
        self.assertEqual(
            endpoints,
            ["repos/tuna-os/repo/rules/branches/release-candidate"],
        )


class TestConfiguration(unittest.TestCase):
    def test_config_has_managed_repositories(self):
        config = json.loads((ROOT / ".github" / "publishing-workflow-rulesets.json").read_text())
        self.assertEqual(config["repositories"], ["installer", "tromso", "brussels", "tacklebox"])


class TestRepositoryScan(unittest.TestCase):
    def test_scans_workflow_files_and_reports_empty_ruleset(self):
        workflow = (FIXTURES / "branch.yml").read_bytes()
        endpoints = []

        def api(endpoint, *, paginate=False):
            endpoints.append(endpoint)
            if endpoint.endswith("/contents/.github/workflows"):
                self.assertTrue(paginate)
                return [{"name": "build.yml", "type": "file"}]
            if endpoint.endswith("/contents/.github/workflows/build.yml"):
                import base64
                return {
                    "encoding": "base64",
                    "content": base64.b64encode(workflow).decode("ascii"),
                }
            return RULESETS["empty"]

        findings = check.scan_repository("tuna-os/repo", api)
        self.assertEqual(len(findings), 1)
        self.assertIn("build.yml:10: refs/heads/stable", findings[0])
        self.assertEqual(len(endpoints), 3)

    def test_scans_workflows_beyond_the_default_page(self):
        import base64

        encoded = base64.b64encode(b"name: workflow\n").decode("ascii")
        files = [
            {"name": f"workflow-{number}.yml", "type": "file"}
            for number in range(35)
        ]
        content_requests = []

        def api(endpoint, *, paginate=False):
            if endpoint.endswith("/contents/.github/workflows"):
                self.assertTrue(paginate)
                return files
            if "/contents/.github/workflows/" in endpoint:
                content_requests.append(endpoint)
                return {"encoding": "base64", "content": encoded}
            raise AssertionError(f"unexpected API request: {endpoint}")

        self.assertEqual(check.scan_repository("tuna-os/repo", api), [])
        self.assertEqual(len(content_requests), 35)

    def test_gh_api_requests_and_flattens_all_pages(self):
        completed = check.subprocess.CompletedProcess(
            args=[],
            returncode=0,
            stdout=json.dumps([[{"name": "one"}], [{"name": "two"}]]),
            stderr="",
        )
        with patch.object(check.subprocess, "run", return_value=completed) as run:
            result = check._gh_api(
                "repos/tuna-os/repo/contents/.github/workflows",
                paginate=True,
            )

        self.assertEqual(result, [{"name": "one"}, {"name": "two"}])
        self.assertEqual(
            run.call_args.args[0],
            [
                "gh",
                "api",
                "--paginate",
                "--slurp",
                "repos/tuna-os/repo/contents/.github/workflows",
            ],
        )

    def test_scans_workflow_content_with_wrapped_base64(self):
        import base64

        workflow = (FIXTURES / "branch.yml").read_bytes()
        encoded = base64.b64encode(workflow).decode("ascii")
        wrapped = "\n".join(encoded[index:index + 76] for index in range(0, len(encoded), 76))

        def api(endpoint, *, paginate=False):
            if endpoint.endswith("/contents/.github/workflows"):
                self.assertTrue(paginate)
                return [{"name": "build.yml", "type": "file"}]
            if endpoint.endswith("/contents/.github/workflows/build.yml"):
                return {"encoding": "base64", "content": wrapped}
            return RULESETS["empty"]

        findings = check.scan_repository("tuna-os/repo", api)
        self.assertEqual(len(findings), 1)
        self.assertIn("build.yml:10: refs/heads/stable", findings[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
