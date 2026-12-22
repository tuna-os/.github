#!/usr/bin/env python3
"""Tests for check-closing-keywords.py. Run with: python3 test_check_closing_keywords.py"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().parent / "check-closing-keywords.py"
_spec = importlib.util.spec_from_file_location("check_closing_keywords", str(SCRIPT_PATH))
ck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ck)

LANE = {"412": ["hive/workflows-lane"]}
DOCS = ["docs/a.md"]
WF = ["docs/a.md", ".github/workflows/ci.yml"]


class CheckTests(unittest.TestCase):
    def test_needs_human_on_line_fails(self):
        out = ck.check("Fixes #5 (needs-human: rest is in workflows)", DOCS, {})
        self.assertEqual(len(out), 1)
        self.assertIn("Part of #5", out[0])

    def test_workflows_lane_without_workflow_change_fails(self):
        out = ck.check("Closes #412", DOCS, LANE)
        self.assertEqual(len(out), 1)
        self.assertIn("Refs #412", out[0])

    def test_workflows_lane_with_workflow_change_passes(self):
        self.assertEqual(ck.check("resolves #412", WF, LANE), [])

    def test_refs_and_part_of_pass(self):
        body = "Refs #412 (needs-human: x)\nPart of #412 (needs-human: y)"
        self.assertEqual(ck.check(body, DOCS, LANE), [])

    def test_cross_repo_reference(self):
        out = ck.check(
            "FIXED tuna-os/docs#803", DOCS, {"tuna-os/docs#803": ["hive/workflows-lane"]}
        )
        self.assertEqual(len(out), 1)
        self.assertIn("Part of tuna-os/docs#803", out[0])
        self.assertEqual(ck.check("Fixes tuna-os/docs#9 (needs-human)", WF, {}) != [], True)

    def test_plain_close_passes(self):
        self.assertEqual(ck.check("Fixes #7", DOCS, {"7": ["bug"]}), [])

    def test_no_keywords(self):
        self.assertEqual(ck.check("Just a change.\nSee #412.", DOCS, LANE), [])

    def test_one_message_per_line(self):
        out = ck.check("ok\nFixes #1 needs-human\nCloses #412", DOCS, LANE)
        self.assertEqual(len(out), 2)
        self.assertTrue(out[0].startswith("line 2"))


class CliTests(unittest.TestCase):
    def run_cli(self, body, files, labels):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "b").write_text(body)
            (d / "f").write_text("\n".join(files))
            (d / "l").write_text(json.dumps(labels))
            buf = io.StringIO()
            with redirect_stdout(buf):
                code = ck.main(["--body", str(d / "b"), "--changed-files", str(d / "f"),
                                "--issue-labels", str(d / "l")])
            return code, buf.getvalue()

    def test_exit_codes(self):
        self.assertEqual(self.run_cli("Closes #412", DOCS, LANE)[0], 1)
        self.assertEqual(self.run_cli("Closes #412", WF, LANE)[0], 0)

    def test_missing_file_is_usage_error(self):
        self.assertEqual(ck.main(["--body", "/nonexistent", "--changed-files", "/nonexistent",
                                  "--issue-labels", "/nonexistent"]), 2)


if __name__ == "__main__":
    unittest.main()
