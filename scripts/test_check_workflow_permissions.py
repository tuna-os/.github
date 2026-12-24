#!/usr/bin/env python3
"""Tests for check-workflow-permissions.py.

The script is dependency-free (no PyYAML), so these tests import it by path and
exercise its parser and CLI directly. Run with either:

    python3 test_check_workflow_permissions.py
    python3 -m unittest scripts.test_check_workflow_permissions
"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = SCRIPT_DIR / "check-workflow-permissions.py"

_spec = importlib.util.spec_from_file_location(
    "check_workflow_permissions", str(SCRIPT_PATH)
)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)


class TestHasTopLevelPermissions(unittest.TestCase):
    def test_present_with_children(self):
        doc = "name: CI\npermissions:\n  contents: read\njobs:\n  build:\n    runs-on: x\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_present_multiple_scopes(self):
        doc = "permissions:\n  contents: write\n  packages: write\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_missing(self):
        doc = "name: CI\njobs:\n  build:\n    runs-on: x\n"
        self.assertFalse(check._has_top_level_permissions(doc))

    def test_empty_mapping(self):
        doc = "permissions:\njobs:\n  build:\n"
        self.assertFalse(check._has_top_level_permissions(doc))

    def test_empty_inline_map_revokes_every_scope(self):
        doc = "permissions: {}\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_comment_only_block(self):
        doc = "permissions:\n  # TODO add scopes\n"
        self.assertFalse(check._has_top_level_permissions(doc))

    def test_job_level_only_is_not_top_level(self):
        doc = "jobs:\n  lint:\n    permissions:\n      contents: read\n"
        self.assertFalse(check._has_top_level_permissions(doc))

    def test_inline_scalar_declares_intent(self):
        doc = "permissions: read\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_comment_only_value_is_not_a_declaration(self):
        doc = "permissions: # TODO\njobs:\n  build:\n"
        self.assertFalse(check._has_top_level_permissions(doc))

    def test_inline_scalar_with_comment(self):
        doc = "permissions: read-all # c\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_empty_inline_map_with_comment(self):
        doc = "permissions: {} # c\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_commented_key_with_children(self):
        doc = "permissions: # c\n  contents: read\n"
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_workflow_call_inputs_then_permissions(self):
        doc = (
            "on:\n  workflow_call:\n    inputs:\n      app-id:\n        type: string\n"
            "permissions:\n  contents: read\n"
        )
        self.assertTrue(check._has_top_level_permissions(doc))

    def test_permissions_before_on(self):
        doc = "permissions:\n  contents: read\non:\n  push:\n"
        self.assertTrue(check._has_top_level_permissions(doc))


class TestIterDocuments(unittest.TestCase):
    def test_single_document(self):
        docs = list(check._iter_documents("permissions:\n  contents: read\n"))
        self.assertEqual(len(docs), 1)

    def test_multi_document(self):
        text = (
            "permissions:\n  contents: read\n"
            "---\n"
            "name: other\n"
        )
        docs = list(check._iter_documents(text))
        self.assertEqual(len(docs), 2)
        self.assertTrue(check._has_top_level_permissions(docs[0]))
        self.assertFalse(check._has_top_level_permissions(docs[1]))


class TestCheckFile(unittest.TestCase):
    def test_missing_file_reports_violation(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text("jobs:\n  build:\n    runs-on: x\n")
            violations = check.check_file(Path(d) / "ci.yml")
        self.assertEqual(len(violations), 1)
        self.assertIn("missing top-level", violations[0])

    def test_present_file_reports_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text("permissions:\n  contents: read\n")
            self.assertEqual(check.check_file(Path(d) / "ci.yml"), [])

    def test_empty_block_is_violation(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text("permissions:\n")
            self.assertEqual(len(check.check_file(Path(d) / "ci.yml")), 1)

    def test_leading_document_marker_passes(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text("---\npermissions:\n  contents: read\n")
            self.assertEqual(check.check_file(Path(d) / "ci.yml"), [])

    def test_comment_only_preamble_before_marker_passes(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text(
                "# header\n\n  # indented\n---\npermissions:\n  contents: read\n"
            )
            self.assertEqual(check.check_file(Path(d) / "ci.yml"), [])

    def test_second_document_without_permissions_is_violation(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text(
                "---\npermissions:\n  contents: read\n---\nname: other\n"
            )
            self.assertEqual(len(check.check_file(Path(d) / "ci.yml")), 1)

    def test_file_without_content_is_violation(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text("---\n# nothing here\n")
            self.assertEqual(len(check.check_file(Path(d) / "ci.yml")), 1)


class TestFindWorkflowFiles(unittest.TestCase):
    def test_finds_and_sorts_yml_and_yaml(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "b.yml").write_text("")
            (Path(d) / "a.yaml").write_text("")
            (Path(d) / "not-a-workflow.txt").write_text("")
            files = check.find_workflow_files(Path(d))
        self.assertEqual(
            [f.name for f in files],
            ["a.yaml", "b.yml"],
        )

    def test_missing_directory_yields_no_paths(self):
        self.assertEqual(check.find_workflow_files(Path("/no/such/dir/here")), [])


class TestMain(unittest.TestCase):
    def _write_dir(self, **files):
        d = tempfile.mkdtemp()
        for name, content in files.items():
            (Path(d) / name).write_text(content)
        return d

    def test_exit_zero_when_compliant(self):
        d = self._write_dir(**{"ci.yml": "permissions:\n  contents: read\n"})
        self.assertEqual(check.main([d]), 0)

    def test_exit_one_when_violation(self):
        d = self._write_dir(**{"ci.yml": "jobs:\n  build:\n    runs-on: x\n"})
        self.assertEqual(check.main([d]), 1)

    def test_json_output(self):
        d = self._write_dir(**{"ci.yml": "jobs:\n  build:\n"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = check.main([d, "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(len(payload["violations"]), 1)

    def test_exit_two_when_directory_missing(self):
        for flags in ([], ["--json"], ["--quiet"]):
            with self.subTest(flags=flags):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    rc = check.main(["/no/such/dir", *flags])
                self.assertEqual(rc, 2)
                self.assertEqual(out.getvalue(), "")
                self.assertEqual(err.getvalue(), "/no/such/dir: no such directory\n")

    def test_quiet_suppresses_output(self):
        d = self._write_dir(**{"ci.yml": "jobs:\n  build:\n"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = check.main([d, "--quiet"])
        self.assertEqual(rc, 1)
        self.assertEqual(buf.getvalue(), "")


class TestDistributedCopy(unittest.TestCase):
    def test_starter_checker_matches_canonical_source(self):
        # project-starter/ is copied verbatim into new repositories, which never
        # run this test; a divergent copy ships unnoticed unless it fails here.
        starter = SCRIPT_DIR.parent / "project-starter/scripts/check-workflow-permissions.py"
        self.assertEqual(SCRIPT_PATH.read_bytes(), starter.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
