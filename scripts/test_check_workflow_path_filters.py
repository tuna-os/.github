#!/usr/bin/env python3
"""Tests for check-workflow-path-filters.py.

The script is dependency-free (no PyYAML), so these tests import it by path and
exercise its `on:` reader and CLI directly. Run with either:

    python3 test_check_workflow_path_filters.py
    python3 -m unittest scripts.test_check_workflow_path_filters
"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
SCRIPT_PATH = SCRIPT_DIR / "check-workflow-path-filters.py"

_spec = importlib.util.spec_from_file_location("check_workflow_path_filters", str(SCRIPT_PATH))
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

FILTERED = """\
name: Self-tests
on:
  push:
    branches: [main]
    paths:
      - "scripts/**"
  pull_request:
    branches: [main]
    paths:
      - "scripts/**"
  workflow_dispatch:
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-26.04
"""

UNFILTERED = """\
name: Self-tests
on:
  push:
    branches: [main]
    paths:
      - "scripts/**"
  pull_request:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: read
jobs:
  test:
    runs-on: ubuntu-26.04
    steps:
      - run: echo paths:
"""


class TestFindPrPathFilters(unittest.TestCase):
    def test_pull_request_paths_found(self):
        self.assertEqual(check.find_pr_path_filters(FILTERED), ["pull_request.paths"])

    def test_push_paths_alone_is_allowed(self):
        self.assertEqual(check.find_pr_path_filters(UNFILTERED), [])

    def test_paths_ignore_found(self):
        text = "on:\n  pull_request:\n    paths-ignore:\n      - docs/**\n"
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request.paths-ignore"])

    def test_pull_request_target_found(self):
        text = "on:\n  pull_request_target:\n    types: [opened]\n    paths: ['a']\n"
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request_target.paths"])

    def test_pull_request_listed_before_push(self):
        # The filter under push, after pull_request, must not be attributed to it.
        text = "on:\n  pull_request:\n    branches: [main]\n  push:\n    paths: ['a']\n"
        self.assertEqual(check.find_pr_path_filters(text), [])

    def test_quoted_on_key(self):
        text = '"on":\n  pull_request:\n    paths: ["a"]\n'
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request.paths"])

    def test_flow_mapping_under_event(self):
        text = "on:\n  pull_request: {branches: [main], paths: ['a']}\n"
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request.paths"])

    def test_flow_mapping_on_key(self):
        text = "on: {push: {paths: ['a']}, pull_request: {paths-ignore: ['b']}}\n"
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request.paths-ignore"])

    def test_list_on_has_no_filter(self):
        self.assertEqual(check.find_pr_path_filters("on: [push, pull_request]\n"), [])

    def test_commented_filter_ignored(self):
        text = "on:\n  pull_request:\n    branches: [main]\n    # paths:\n    #   - a\n"
        self.assertEqual(check.find_pr_path_filters(text), [])

    def test_paths_key_outside_on_ignored(self):
        text = "on:\n  pull_request:\njobs:\n  x:\n    with:\n      paths: a\n"
        self.assertEqual(check.find_pr_path_filters(text), [])


# Valid YAML that puts a path filter on a pull request trigger in a spelling
# other than plain block style. Each must be reported, as a filter or as an
# `on:` block the reader cannot follow. None may read as "no filter".
OTHER_SPELLINGS = {
    "trigger aliased to an anchor": (
        "on:\n  push: &f\n    paths:\n      - a\n  pull_request: *f\n"
    ),
    "alias on the line after the trigger": (
        "on:\n  push: &f\n    paths:\n      - a\n  pull_request:\n    *f\n"
    ),
    "json flow mapping on the on key": 'on: {"pull_request": {"paths": ["a"]}}\n',
    "quoted filter key in a flow mapping": 'on:\n  pull_request: {"paths": [a]}\n',
    "flow mapping on the line after the trigger": (
        "on:\n  pull_request:\n    { paths: [a] }\n"
    ),
    "flow mapping on the line after on": "on:\n  { pull_request: { paths: [a] } }\n",
    "on flow mapping split over two lines": (
        "on: {pull_request: {branches: [main],\n  paths: [b]}}\n"
    ),
    "trigger flow mapping split over two lines": (
        "on:\n  pull_request: {branches: [main],\n    types: [opened], paths: [a]}\n"
    ),
    "closing brace inside a quoted string": (
        "on: {pull_request: {branches: ['a}b'], paths: [x]}}\n"
    ),
    "top-level keys indented": "  name: x\n  on:\n    pull_request:\n      paths: [a]\n",
    "whole workflow as json": '{\n  "on": {\n    "pull_request": {"paths": ["a"]}\n  }\n}\n',
    "byte order mark before on": "\ufeffon:\n  pull_request:\n    paths: [a]\n",
    "explicit key": "on:\n  ? pull_request\n  : paths: [a]\n",
}

# A reusable workflow: text under another trigger is not the reader's concern.
CALLABLE = """\
name: Reusable
on:
  workflow_call:
    inputs:
      archs:
        description: >
          JSON array of architectures, e.g. '["x86_64"]'. A value outside
          {x86_64,aarch64} fails: paths are not read here.
        type: string
  pull_request:
    branches:
      - main
permissions:
  contents: read
"""


class TestUnreadableOn(unittest.TestCase):
    def test_other_spellings_never_read_as_no_filter(self):
        for name, text in OTHER_SPELLINGS.items():
            with self.subTest(spelling=name):
                reported = check.find_pr_path_filters(text) or check.find_unreadable_triggers(text)
                self.assertTrue(reported, f"{name}: the filter passed unseen")

    def test_plain_spellings_are_readable(self):
        plain = {
            "filtered": FILTERED,
            "unfiltered": UNFILTERED,
            "list": "on: [push, pull_request]\n",
            "scalar": "on: pull_request\n",
            "block list": "on:\n  - push\n  - pull_request\n",
            "flow without a filter": "on:\n  pull_request: {branches: [main]}\n",
            "alias on the filter key": (
                "on:\n  push:\n    paths: &p\n      - a\n  pull_request:\n    paths: *p\n"
            ),
            "reusable": CALLABLE,
        }
        for name, text in plain.items():
            with self.subTest(spelling=name):
                self.assertEqual(check.find_unreadable_triggers(text), [])

    def test_alias_on_the_filter_key_is_a_filter(self):
        text = "on:\n  push:\n    paths: &p\n      - a\n  pull_request:\n    paths: *p\n"
        self.assertEqual(check.find_pr_path_filters(text), ["pull_request.paths"])

    def test_push_filter_in_flow_mapping_is_not_attributed(self):
        text = "on: {push: {paths: ['a}b']}, pull_request: {branches: [main]}}\n"
        self.assertEqual(check.find_pr_path_filters(text), [])
        self.assertEqual(check.find_unreadable_triggers(text), [])

    def test_unreadable_names_the_line(self):
        text = "name: x\non:\n  push: &f\n    paths: [a]\n  pull_request: *f\n"
        self.assertIn("line 5", check.find_unreadable_triggers(text)[0])

    def test_workflow_without_on_is_unreadable(self):
        self.assertTrue(check.find_unreadable_triggers("name: x\njobs: {}\n"))


class TestCheckDirectory(unittest.TestCase):
    def _dir(self, **files):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for name, text in files.items():
            (d / name).write_text(text, encoding="utf-8")
        return d

    def test_unlisted_filter_is_violation(self):
        violations = check.check_directory(self._dir(**{"a.yml": FILTERED}), {})
        self.assertEqual(len(violations), 1)
        self.assertIn("a.yml", violations[0])

    def test_listed_filter_passes(self):
        d = self._dir(**{"a.yml": FILTERED, "b.yml": UNFILTERED})
        self.assertEqual(check.check_directory(d, {"a.yml": "slow"}), [])

    def test_exception_without_filter_is_stale(self):
        violations = check.check_directory(self._dir(**{"b.yml": UNFILTERED}), {"b.yml": "slow"})
        self.assertEqual(len(violations), 1)
        self.assertIn("stale", violations[0])

    def test_exception_for_missing_workflow_is_stale(self):
        violations = check.check_directory(self._dir(**{"b.yml": UNFILTERED}), {"gone.yml": "slow"})
        self.assertEqual(len(violations), 1)
        self.assertIn("gone.yml", violations[0])

    def test_unreadable_on_is_violation(self):
        aliased = OTHER_SPELLINGS["trigger aliased to an anchor"]
        violations = check.check_directory(self._dir(**{"a.yml": aliased}), {})
        self.assertEqual(len(violations), 1)
        self.assertIn("a.yml", violations[0])
        self.assertIn("cannot read", violations[0])

    def test_exception_does_not_cover_unreadable_on(self):
        aliased = OTHER_SPELLINGS["trigger aliased to an anchor"]
        violations = check.check_directory(self._dir(**{"a.yml": aliased}), {"a.yml": "slow"})
        self.assertTrue(any("cannot read" in v for v in violations))


class TestLoadExceptions(unittest.TestCase):
    def _file(self, text):
        with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as f:
            f.write(text)
        path = Path(f.name)
        self.addCleanup(path.unlink)
        return path

    def test_reads_name_and_reason(self):
        exceptions, errors = check.load_exceptions(
            self._file("# comment\n\na.yml  runs for 20 minutes\n")
        )
        self.assertEqual(exceptions, {"a.yml": "runs for 20 minutes"})
        self.assertEqual(errors, [])

    def test_entry_without_reason_is_error(self):
        exceptions, errors = check.load_exceptions(self._file("a.yml\n"))
        self.assertEqual(exceptions, {})
        self.assertIn("no reason", errors[0])

    def test_duplicate_entry_is_error(self):
        _, errors = check.load_exceptions(self._file("a.yml x\na.yml y\n"))
        self.assertIn("twice", errors[0])


class TestMain(unittest.TestCase):
    def test_missing_directory_is_usage_error(self):
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check.main(["/nonexistent-workflows-dir", "--quiet"]), 2)

    def test_json_output(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        (d / "a.yml").write_text(FILTERED, encoding="utf-8")
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = check.main([str(d), "--json"])
        self.assertEqual(rc, 1)
        self.assertEqual(len(json.loads(buf.getvalue())["violations"]), 1)


class TestRepositoryExceptions(unittest.TestCase):
    def test_no_exception_is_stale(self):
        # Every listed workflow exists and still has a pull request filter.
        exceptions, errors = check.load_exceptions(REPO_ROOT / ".github/path-filter-exceptions.txt")
        self.assertEqual(errors, [])
        violations = check.check_directory(REPO_ROOT / ".github/workflows", exceptions)
        self.assertEqual([v for v in violations if "stale" in v], [])

    def test_every_on_block_is_readable(self):
        # Failing closed must not flag the workflows this repository has, the
        # starter's, or the templates other repositories copy.
        directories = (
            ".github/workflows",
            "project-starter/.github/workflows",
            "workflow-templates",
        )
        for directory in directories:
            for path in check.find_workflow_files(REPO_ROOT / directory):
                with self.subTest(workflow=str(path.relative_to(REPO_ROOT))):
                    text = path.read_text(encoding="utf-8")
                    self.assertEqual(check.find_unreadable_triggers(text), [])

    def test_starter_passes_its_own_check(self):
        # project-starter/ is copied into new repositories; it must start green.
        starter = REPO_ROOT / "project-starter"
        rc = check.main(
            [
                str(starter / ".github/workflows"),
                "--exceptions",
                str(starter / ".github/path-filter-exceptions.txt"),
                "--quiet",
            ]
        )
        self.assertEqual(rc, 0)


class TestDistributedCopy(unittest.TestCase):
    def test_starter_checker_matches_canonical_source(self):
        # project-starter/ is copied verbatim into new repositories, which never
        # run this test; a divergent copy ships unnoticed unless it fails here.
        starter = REPO_ROOT / "project-starter/scripts/check-workflow-path-filters.py"
        self.assertEqual(SCRIPT_PATH.read_bytes(), starter.read_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
