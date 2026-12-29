#!/usr/bin/env python3
"""Self-tests for the declared-checks reusable workflow."""

import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, redirect_stderr, redirect_stdout
from pathlib import Path
from textwrap import dedent
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/declared-checks.yml"


TOOLS_DIR = ".github/workflows/declared-checks-tools/"


def git(repo, *args, check=False):
    return subprocess.run(
        [
            "git",
            "-c", "user.name=test",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            "-C", str(repo),
            *args,
        ],
        capture_output=True,
        text=True,
        check=check,
    )


def revision(repo, rev):
    result = git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return result.stdout.strip() if result.returncode == 0 else None


def manifest_baseline(repo, base_candidates):
    """Return the commit whose manifest the pinned ref must match.

    A pull request that edits the manifest cannot pin a commit holding its own
    edit, so the comparison uses the commit the change starts from: the merge
    base with the first base branch that exists. When HEAD is already on that
    branch (a push to main), it uses HEAD's first parent. Returns None when
    neither exists.
    """
    head = revision(repo, "HEAD")
    base = base_branch(repo, base_candidates)
    if base is not None:
        merge_base = git(repo, "merge-base", "HEAD", base).stdout.strip()
        if merge_base and merge_base != head:
            return merge_base
    return revision(repo, "HEAD^1")


def base_branch(repo, base_candidates):
    """Return the first base-branch candidate that exists, or None."""
    for candidate in base_candidates:
        if revision(repo, candidate) is not None:
            return candidate
    return None


def pinned_ref_problems(repo, ref, base_candidates):
    """List the reasons the pinned tool-manifest ref is wrong; empty when fine.

    The ref must be an ancestor of HEAD and of the base branch. In PR CI, HEAD
    is a merge commit that contains every commit on the PR branch, so the HEAD
    check alone accepts a pin on a PR-branch commit. A squash merge orphans
    that commit, and the push to main then fails.
    """
    if git(repo, "merge-base", "--is-ancestor", ref, "HEAD").returncode != 0:
        return [f"pinned ref {ref} is not an ancestor of HEAD"]
    base = base_branch(repo, base_candidates)
    if base is None:
        return [
            f"no base branch found among {base_candidates}; "
            f"cannot verify pinned ref {ref} is on base"
        ]
    if git(repo, "merge-base", "--is-ancestor", ref, base).returncode != 0:
        return [
            f"pinned ref {ref} is not on the base branch {base}; "
            "update ref: to a commit on main"
        ]
    baseline = manifest_baseline(repo, base_candidates)
    if baseline is None:
        return []
    if git(repo, "diff", "--quiet", ref, baseline, "--", TOOLS_DIR).returncode != 0:
        return [
            f"pinned ref {ref} lags the locked manifest on {baseline[:12]}; "
            "update ref: to a commit on main that carries the current manifest"
        ]
    return []


def init_repo(path):
    git(path, "init", "-q", "-b", "main", check=True)


def commit(repo, files, message):
    for name, content in files.items():
        target = Path(repo) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    git(repo, "add", "-A", check=True)
    git(repo, "commit", "-q", "-m", message, check=True)
    return revision(repo, "HEAD")


def load_workflow_script():
    text = WORKFLOW.read_text(encoding="utf-8")
    start = "# DECLARED_CHECKS_BEGIN\n"
    end = "# DECLARED_CHECKS_END\n"
    if start not in text or end not in text:
        raise AssertionError("workflow does not contain its declared-checks script")
    source = text.split(start, 1)[1].split(end, 1)[0]
    with tempfile.NamedTemporaryFile("w", suffix=".py", encoding="utf-8") as file:
        file.write(dedent(source))
        file.flush()
        spec = importlib.util.spec_from_file_location("declared_checks", file.name)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class DeclaredChecksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.checks = load_workflow_script()

    def test_installs_node_tools_from_locked_manifest(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        tool_dir = ROOT / ".github/workflows/declared-checks-tools"
        manifest = json.loads((tool_dir / "package.json").read_text(encoding="utf-8"))

        self.assertIn("repository: tuna-os/.github", workflow)
        self.assertIn("path: declared-checks-tools-lockfile", workflow)
        self.assertRegex(workflow, r"(?m)^\s+ref: [0-9a-f]{40}$")
        self.assertIn('npm ci --prefix "$tool_prefix"', workflow)
        self.assertNotIn("npm install --prefix", workflow)
        lockfile = json.loads(
            (tool_dir / "package-lock.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            set(manifest["dependencies"]),
            {"eslint", "oxlint"},
        )
        self.assertEqual(
            lockfile["packages"][""]["dependencies"], manifest["dependencies"]
        )

    def test_pinned_manifest_ref_tracks_main(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        match = re.search(r"(?m)^\s+ref: ([0-9a-f]{40})$", workflow)
        self.assertIsNotNone(match)
        if not (ROOT / ".git").exists():
            self.skipTest("no .git directory; pinned ref history not checked")
        if git(ROOT, "rev-parse", "--is-shallow-repository").stdout.strip() != "false":
            self.skipTest("shallow clone; pinned ref history not checked")
        base_ref = os.environ.get("GITHUB_BASE_REF")
        candidates = ([f"origin/{base_ref}"] if base_ref else []) + [
            "origin/main",
            "main",
        ]
        if base_branch(ROOT, candidates) is None:
            if os.environ.get("CI"):
                self.fail(
                    f"no base branch found among {candidates}; "
                    f"cannot verify pinned ref {match.group(1)} is on base"
                )
            self.skipTest("no base branch ref found; pinned ref history not checked")
        self.assertEqual(pinned_ref_problems(ROOT, match.group(1), candidates), [])

    def test_pinned_manifest_ref_tracks_main_missing_base_behavior(self):
        if not (ROOT / ".git").exists():
            self.skipTest("no .git directory; pinned ref history not checked")
        if git(ROOT, "rev-parse", "--is-shallow-repository").stdout.strip() != "false":
            self.skipTest("shallow clone; pinned ref history not checked")
        with patch.object(sys.modules[__name__], "base_branch", return_value=None):
            env_without_ci = {k: v for k, v in os.environ.items() if k != "CI"}
            with patch.dict(os.environ, env_without_ci, clear=True):
                with self.assertRaises(unittest.SkipTest) as skip_ctx:
                    self.test_pinned_manifest_ref_tracks_main()
                self.assertEqual(
                    str(skip_ctx.exception),
                    "no base branch ref found; pinned ref history not checked",
                )
            with patch.dict(os.environ, {"CI": "true"}):
                with self.assertRaises(AssertionError):
                    self.test_pinned_manifest_ref_tracks_main()

    def test_pinned_ref_check_tolerates_pr_that_changes_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            pin = commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            git(temp, "switch", "-q", "-c", "pr", check=True)
            commit(temp, {TOOLS_DIR + "package.json": "v2"}, "pr bumps manifest")
            self.assertEqual(pinned_ref_problems(temp, pin, ["main"]), [])

    def test_pinned_ref_check_tolerates_push_that_changes_manifest(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            pin = commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            commit(temp, {TOOLS_DIR + "package.json": "v2"}, "merged bump")
            self.assertEqual(pinned_ref_problems(temp, pin, ["main"]), [])

    def test_pinned_ref_check_rejects_ref_behind_manifest_on_base(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            pin = commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            commit(temp, {TOOLS_DIR + "package.json": "v2"}, "merged bump")
            git(temp, "switch", "-q", "-c", "pr", check=True)
            commit(temp, {"unrelated.txt": "x"}, "unrelated pr")
            problems = pinned_ref_problems(temp, pin, ["main"])
            self.assertEqual(len(problems), 1)
            self.assertIn("lags the locked manifest", problems[0])

    def test_pinned_ref_check_rejects_ref_only_on_pr_branch(self):
        # In PR CI, HEAD is a merge commit of the PR branch into the base, so a
        # pin on a PR-branch commit is an ancestor of HEAD. After a squash merge
        # that commit is orphaned, so it must be rejected here already.
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            git(temp, "switch", "-q", "-c", "pr", check=True)
            side = commit(temp, {"side.txt": "x"}, "pr commit")
            git(temp, "switch", "-q", "main", check=True)
            commit(temp, {"unrelated.txt": "x"}, "main moves on")
            git(temp, "branch", "base", check=True)
            git(temp, "merge", "-q", "--no-ff", "-m", "merge pr", "pr", check=True)
            problems = pinned_ref_problems(temp, side, ["base"])
            self.assertEqual(len(problems), 1)
            self.assertIn("not on the base branch", problems[0])

    def test_pinned_ref_check_rejects_missing_base(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            git(temp, "switch", "-q", "-c", "pr", check=True)
            side = commit(temp, {"side.txt": "x"}, "pr commit")
            git(temp, "switch", "-q", "main", check=True)
            commit(temp, {"unrelated.txt": "x"}, "main moves on")
            git(temp, "merge", "-q", "--no-ff", "-m", "merge pr", "pr", check=True)
            problems = pinned_ref_problems(temp, side, ["nonexistent"])
            self.assertEqual(len(problems), 1)
            self.assertIn("no base branch found", problems[0])

    def test_pinned_ref_check_accepts_ref_on_base_with_merge_head(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            pin = commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            git(temp, "switch", "-q", "-c", "pr", check=True)
            commit(temp, {"side.txt": "x"}, "pr commit")
            git(temp, "switch", "-q", "main", check=True)
            commit(temp, {"unrelated.txt": "x"}, "main moves on")
            git(temp, "branch", "base", check=True)
            git(temp, "merge", "-q", "--no-ff", "-m", "merge pr", "pr", check=True)
            self.assertEqual(pinned_ref_problems(temp, pin, ["base"]), [])

    def test_pinned_ref_check_rejects_ref_outside_head_history(self):
        with tempfile.TemporaryDirectory() as temp:
            init_repo(temp)
            commit(temp, {TOOLS_DIR + "package.json": "v1"}, "manifest v1")
            git(temp, "switch", "-q", "-c", "orphan-branch", check=True)
            orphan = commit(temp, {"side.txt": "x"}, "side commit")
            git(temp, "switch", "-q", "main", check=True)
            commit(temp, {"unrelated.txt": "x"}, "main moves on")
            problems = pinned_ref_problems(temp, orphan, ["main"])
            self.assertEqual(len(problems), 1)
            self.assertIn("not an ancestor", problems[0])

    def test_discovers_declared_check_types(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ruff.toml").touch()
            (root / ".eslintrc.json").touch()
            (root / ".oxlintrc.json").touch()
            (root / "clippy.toml").touch()
            (root / ".golangci.yml").touch()
            (root / "Cargo.toml").touch()
            (root / "go.mod").touch()
            (root / "Makefile").write_text("check:\n\t@true\n", encoding="utf-8")
            (root / "tests").mkdir()
            (root / "tests/example.test.mjs").touch()

            checks, errors = self.checks.discover_checks(root)
            self.assertEqual(errors, [])

            self.assertEqual(
                {check["id"] for check in checks},
                {
                    "ruff",
                    "eslint",
                    "oxlint",
                    "cargo-clippy",
                    "cargo-test",
                    "go-vet",
                    "go-test",
                    "golangci-lint",
                    "node-test",
                    "make-check",
                },
            )

    def test_pyproject_ruff_and_eslint_config_discovery(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pyproject.toml").write_text(
                "[tool.ruff]\nline-length = 88\n", encoding="utf-8"
            )
            (root / "eslint.config.mjs").touch()
            checks, _ = self.checks.discover_checks(root)
            self.assertIn("ruff", {check["id"] for check in checks})
            self.assertIn("eslint", {check["id"] for check in checks})

    def test_runs_ruff_from_each_nested_config_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            toml_dir = root / "apps/one"
            pyproject_dir = root / "packages/two"
            toml_dir.mkdir(parents=True)
            pyproject_dir.mkdir(parents=True)
            (toml_dir / "ruff.toml").touch()
            (pyproject_dir / "pyproject.toml").write_text(
                "[tool.ruff]\nline-length = 88\n", encoding="utf-8"
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            self.assertEqual(
                [check["cwd"] for check in checks if check["id"] == "ruff"],
                [toml_dir, pyproject_dir],
            )

    def test_runs_eslint_from_nested_flat_config_directory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            app_dir = root / "packages/app"
            app_dir.mkdir(parents=True)
            (app_dir / "eslint.config.js").touch()

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            self.assertEqual(
                [check["cwd"] for check in checks if check["id"] == "eslint"],
                [app_dir],
            )

    def test_preserves_root_flat_and_legacy_eslint_checks(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "eslint.config.js").touch()
            checks, _ = self.checks.discover_checks(root)
            flat_check = next(check for check in checks if check["id"] == "eslint")
            self.assertEqual(flat_check["cwd"], root)
            self.assertNotIn("ESLINT_USE_FLAT_CONFIG", flat_check.get("env", {}))

            (root / "eslint.config.js").unlink()
            (root / ".eslintrc.json").touch()
            checks, _ = self.checks.discover_checks(root)
            legacy_check = next(check for check in checks if check["id"] == "eslint")
            self.assertEqual(legacy_check["cwd"], root)
            self.assertEqual(
                legacy_check["env"], {"ESLINT_USE_FLAT_CONFIG": "false"}
            )

    def test_invalid_utf8_config_files_are_reported(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "pyproject.toml").write_bytes(b"\xff")
            (root / "Makefile").write_bytes(b"\xff")

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(checks, [])
            self.assertEqual(len(errors), 2)
            self.assertTrue(any("pyproject.toml" in error for error in errors))
            self.assertTrue(any("Makefile" in error for error in errors))

            summary = root / "summary.md"
            environment = {
                "DECLARED_CHECKS_BASELINE": ".github/declared-checks.yml",
                "DECLARED_CHECKS_BLOCKING": "false",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            with chdir(root), patch.dict(os.environ, environment), redirect_stderr(
                io.StringIO()
            ):
                self.assertEqual(self.checks.main(), 0)
                self.assertIn("pyproject.toml", summary.read_text(encoding="utf-8"))
                os.environ["DECLARED_CHECKS_BLOCKING"] = "true"
                self.assertEqual(self.checks.main(), 1)

    def test_uses_project_local_eslint_binary(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / ".eslintrc.json").touch()
            local_bin = root / "node_modules/.bin"
            local_bin.mkdir(parents=True)
            eslint = local_bin / "eslint"
            eslint.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            eslint.chmod(0o755)
            checks, _ = self.checks.discover_checks(root)
            check = next(check for check in checks if check["id"] == "eslint")

            with redirect_stdout(io.StringIO()):
                code, detail = self.checks.run_check(check)

            self.assertEqual(code, 0)
            self.assertEqual(detail, "")

    def test_paperwm_node_test_requires_no_package_test_script(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tests").mkdir()
            (root / "tests/example.test.js").touch()
            self.assertIn(
                "node-test",
                {check["id"] for check in self.checks.discover_checks(root)[0]},
            )
            (root / "package.json").write_text(
                json.dumps({"scripts": {"test": "node --test"}}), encoding="utf-8"
            )
            self.assertNotIn(
                "node-test",
                {check["id"] for check in self.checks.discover_checks(root)[0]},
            )

    def test_unreferenced_tests_flags_orphan_files_and_reports_findings(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_smoke.py").touch()
            (tests / "test_orphan.py").touch()
            (root / "Makefile").write_text(
                "check:\n\tpython -m unittest tests.test_smoke\n",
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            check = next(check for check in checks if check["id"] == "unreferenced-tests")
            self.assertEqual(check["findings"], ["tests/test_orphan.py"])

            summary = root / "summary.md"
            environment = {
                "DECLARED_CHECKS_BASELINE": ".github/declared-checks.yml",
                "DECLARED_CHECKS_BLOCKING": "false",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            with chdir(root), patch.dict(os.environ, environment), patch.object(
                self.checks, "run_check", return_value=(0, "")
            ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(self.checks.main(), 0)
                self.assertIn("unreferenced-tests", summary.read_text(encoding="utf-8"))
                self.assertIn("tests/test_orphan.py", summary.read_text(encoding="utf-8"))
                summary.write_text("", encoding="utf-8")
                os.environ["DECLARED_CHECKS_BLOCKING"] = "true"
                self.assertEqual(self.checks.main(), 1)

                (root / ".github").mkdir()
                (root / ".github/declared-checks.yml").write_text(
                    json.dumps(
                        {"baseline": {"unreferenced-tests": "Legacy test suite"}}
                    ),
                    encoding="utf-8",
                )
                summary.write_text("", encoding="utf-8")
                self.assertEqual(self.checks.main(), 0)
                self.assertIn(
                    "tests/test_orphan.py", summary.read_text(encoding="utf-8")
                )

    def test_unreferenced_tests_does_not_match_short_names_inside_other_words(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_smoke.py").touch()
            (tests / "test_it.py").touch()
            (root / "Makefile").write_text(
                "check:\n\tpython -m unittest tests.test_smoke\n",
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            check = next(check for check in checks if check["id"] == "unreferenced-tests")
            self.assertEqual(check["findings"], ["tests/test_it.py"])

    def test_unreferenced_tests_ignores_incidental_workflow_mentions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "module.test.mjs").touch()
            (tests / "smoke.test.mjs").touch()
            (root / "Makefile").write_text(
                "check:\n\tnode --test tests/smoke.test.mjs\n",
                encoding="utf-8",
            )
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "ci.yml").write_text(
                "# This module handles requests.\n"
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - run: node --test tests/smoke.test.mjs\n",
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            check = next(check for check in checks if check["id"] == "unreferenced-tests")
            self.assertEqual(check["findings"], ["tests/module.test.mjs"])

    def test_unreferenced_tests_accepts_workflow_references(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_smoke.py").touch()
            (tests / "test_ci.py").touch()
            (tests / "other_test.go").touch()
            (tests / "module.test.mjs").touch()
            (root / "Justfile").write_text(
                "check:\n    python -m unittest tests.test_smoke\n",
                encoding="utf-8",
            )
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "tests.yml").write_text(
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - run: |\n"
                "          python -m unittest tests.test_ci\n"
                "          go test ./tests/other_test.go\n"
                "          node tests/module.test.mjs\n",
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            self.assertEqual(
                next(check for check in checks if check["id"] == "unreferenced-tests")[
                    "findings"
                ],
                [],
            )

    def test_unreferenced_tests_accepts_quoted_inline_workflow_references(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "smoke.test.mjs").touch()
            (tests / "quoted.test.mjs").touch()
            (tests / "test_dq.py").touch()
            (tests / "orphan.test.mjs").touch()
            (root / "Makefile").write_text(
                "check:\n\tnode --test tests/smoke.test.mjs\n",
                encoding="utf-8",
            )
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "tests.yml").write_text(
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - run: 'node --test tests/quoted.test.mjs'\n"
                '      - run: "python -m unittest tests.test_dq"\n',
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            self.assertEqual(
                next(check for check in checks if check["id"] == "unreferenced-tests")[
                    "findings"
                ],
                ["tests/orphan.test.mjs"],
            )

    def unreferenced_findings(self, recipe, files, workflow=None):
        """Return the unreferenced-tests findings, or None when not discovered."""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "tests").mkdir()
            for name in files:
                path = root / "tests" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            (root / "Makefile").write_text(recipe, encoding="utf-8")
            if workflow is not None:
                workflows = root / ".github/workflows"
                workflows.mkdir(parents=True)
                (workflows / "ci.yml").write_text(workflow, encoding="utf-8")
            checks, errors = self.checks.discover_checks(root)
            self.assertEqual(errors, [])
            return next(
                (
                    check["findings"]
                    for check in checks
                    if check["id"] == "unreferenced-tests"
                ),
                None,
            )

    def test_unreferenced_tests_joins_backslash_continuations(self):
        files = ("test_a.py", "test_b.py", "test_c.py")
        for command in (
            "python3 -m unittest \\\n{0}tests.test_a \\\n{0}tests.test_b\n",
            "python3 -m unittest tests.test_a \\\n{0}tests.test_b\n",
            "cd tests && python3 -m unittest \\\n{0}test_a \\\n{0}test_b\n",
        ):
            with self.subTest(command=command, source="recipe"):
                self.assertEqual(
                    self.unreferenced_findings(
                        "check:\n\t" + command.format("\t\t"), files
                    ),
                    ["tests/test_c.py"],
                )
            with self.subTest(command=command, source="workflow"):
                self.assertEqual(
                    self.unreferenced_findings(
                        "check:\n\tpytest tests/test_smoke.py\n",
                        (*files, "test_smoke.py"),
                        "jobs:\n  test:\n    steps:\n      - run: |\n          "
                        + command.format(" " * 12),
                    ),
                    ["tests/test_c.py"],
                )

    def test_unreferenced_tests_accepts_prefixed_commands(self):
        for command in (
            "$(PYTHON) -m unittest tests.test_a",
            "$(PYTHON) -m unittest test_a",
            "uv run pytest tests/test_a.py",
            "uv run pytest tests/test_a*.py",
            "-pytest tests/test_a.py",
            "@-pytest tests/test_a.py",
            "xvfb-run pytest tests/test_a.py",
            "python3 -W error -m unittest tests.test_a",
        ):
            with self.subTest(command=command, source="recipe"):
                self.assertEqual(
                    self.unreferenced_findings(
                        f"check:\n\t{command}\n", ("test_a.py", "test_c.py")
                    ),
                    ["tests/test_c.py"],
                )
            with self.subTest(command=command, source="workflow"):
                self.assertEqual(
                    self.unreferenced_findings(
                        "check:\n\tpytest tests/test_smoke.py\n",
                        ("test_smoke.py", "test_a.py", "test_c.py"),
                        "jobs:\n  test:\n    steps:\n"
                        f"      - run: |\n          {command}\n",
                    ),
                    ["tests/test_c.py"],
                )

    def test_unreferenced_tests_accepts_block_scalar_headers(self):
        for header in ("|  # comment", "|2-", "|-2", ">+ # comment"):
            with self.subTest(header=header):
                self.assertEqual(
                    self.unreferenced_findings(
                        "check:\n\tpytest tests/test_smoke.py\n",
                        ("test_smoke.py", "test_a.py", "test_c.py"),
                        "jobs:\n  test:\n    steps:\n"
                        f"      - run: {header}\n"
                        "          pytest tests/test_a.py\n",
                    ),
                    ["tests/test_c.py"],
                )

    def test_unreferenced_tests_ignores_comments_and_other_step_keys(self):
        self.assertEqual(
            self.unreferenced_findings(
                "check:  ## not tests/test_d.py\n"
                "\tpytest tests/test_a.py  # not tests/test_b.py\n"
                "\t# python -m unittest tests.test_b \\\n",
                ("test_a.py", "test_b.py", "test_c.py", "test_d.py"),
                "jobs:\n  test:\n    steps:\n"
                "      - run: |\n"
                "          echo hello\n"
                "        env:\n"
                "          SKIPPED: tests/test_c.py\n",
            ),
            ["tests/test_b.py", "tests/test_c.py", "tests/test_d.py"],
        )

    def test_unreferenced_tests_does_not_match_the_runner_itself(self):
        self.assertEqual(
            self.unreferenced_findings(
                "check:\n\tpython -m unittest tests.test_a\n",
                ("test_a.py", "test_unittest.py"),
            ),
            ["tests/test_unittest.py"],
        )

    def test_unreferenced_tests_accepts_recipe_and_workflow_globs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_listed.py").touch()
            (tests / "test_matched.py").touch()
            (tests / "workflow.test.mjs").touch()
            (root / "Makefile").write_text(
                "check:\n\tpytest tests/test_listed.py tests/test_*.py\n",
                encoding="utf-8",
            )
            workflows = root / ".github/workflows"
            workflows.mkdir(parents=True)
            (workflows / "ci.yml").write_text(
                "jobs:\n"
                "  test:\n"
                "    steps:\n"
                "      - run: node --test tests/*.test.mjs\n",
                encoding="utf-8",
            )

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            check = next(
                check for check in checks if check["id"] == "unreferenced-tests"
            )
            self.assertEqual(check["findings"], [])

    def test_unreferenced_tests_matches_recursive_globs_at_every_depth(self):
        files = (
            "top.test.mjs",
            "a/one.test.mjs",
            "a/b/two.test.mjs",
            "a/b/test_orphan.py",
        )
        for command in (
            "node --test 'tests/**/*.test.mjs'",
            "node --test './tests/**/*.test.mjs'",
            "node --test '**/*.test.mjs'",
        ):
            with self.subTest(command=command, source="recipe"):
                self.assertEqual(
                    self.unreferenced_findings(f"check:\n\t{command}\n", files),
                    ["tests/a/b/test_orphan.py"],
                )
            with self.subTest(command=command, source="workflow"):
                self.assertEqual(
                    self.unreferenced_findings(
                        "check:\n\tnode --test tests/smoke.test.mjs\n",
                        (*files, "smoke.test.mjs"),
                        "jobs:\n  test:\n    steps:\n"
                        f"      - run: |\n          {command}\n",
                    ),
                    ["tests/a/b/test_orphan.py"],
                )

    def test_unreferenced_tests_recursive_globs_respect_other_directories(self):
        files = ("a/one.test.mjs", "a/b/two.test.mjs", "c/three.test.mjs")
        for command in (
            "node --test 'tests/a/**/*.test.mjs'",
            "node --test 'tests/a/**'",
            # Relative to a directory the command changed into.
            "cd tests && node --test 'a/**/*.test.mjs'",
        ):
            with self.subTest(command=command):
                self.assertEqual(
                    self.unreferenced_findings(f"check:\n\t{command}\n", files),
                    ["tests/c/three.test.mjs"],
                )

    def test_unreferenced_tests_continues_recipe_after_column_zero_comment(self):
        self.assertEqual(
            self.unreferenced_findings(
                "check:\n"
                "\tpython3 tests/test_a.py\n"
                "\n"
                "# note: not tests/test_c.py\n"
                "\tpython3 tests/test_b.py\n"
                "# another target\n"
                "other:\n"
                "\tpython3 tests/test_d.py\n",
                ("test_a.py", "test_b.py", "test_c.py", "test_d.py"),
            ),
            ["tests/test_c.py", "tests/test_d.py"],
        )

    def test_unreferenced_tests_allow_list_requires_reasons_and_exempts_paths(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_smoke.py").touch()
            (tests / "test_opt_in.py").touch()
            (root / "Makefile").write_text(
                "check:\n\tpython -m unittest tests.test_smoke\n",
                encoding="utf-8",
            )
            baseline_path = root / ".github/declared-checks.yml"
            baseline_path.parent.mkdir()
            baseline_path.write_text(
                json.dumps({"allow": {"tests/test_opt_*.py": "Requires a live service"}}),
                encoding="utf-8",
            )

            config = self.checks.load_baseline(baseline_path)
            checks, errors = self.checks.discover_checks(root, config)

            self.assertEqual(errors, [])
            self.assertEqual(
                next(check for check in checks if check["id"] == "unreferenced-tests")[
                    "findings"
                ],
                [],
            )
            baseline_path.write_text(
                json.dumps({"allow": {"tests/test_opt_*.py": "  "}}),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                self.checks.load_baseline(baseline_path)

    def test_unreferenced_tests_is_not_discovered_without_recipe_module_names(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tests = root / "tests"
            tests.mkdir()
            (tests / "test_orphan.py").touch()
            (root / "Makefile").write_text("check:\n\tpython -m unittest\n", encoding="utf-8")
            (root / "justfile").write_text("check:\n    cargo test\n", encoding="utf-8")

            checks, errors = self.checks.discover_checks(root)

            self.assertEqual(errors, [])
            self.assertNotIn("unreferenced-tests", {check["id"] for check in checks})

    def test_baseline_and_skip_entries_require_reasons(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "declared-checks.yml"
            path.write_text(
                json.dumps(
                    {
                        "baseline": {"ruff": "Existing lint debt"},
                        "skip": {"node-test": "Opt-in integration suite"},
                    }
                ),
                encoding="utf-8",
            )
            config = self.checks.load_baseline(path)
            self.assertEqual(config["baseline"]["ruff"], "Existing lint debt")
            self.assertEqual(config["skip"]["node-test"], "Opt-in integration suite")

            path.write_text('{"skip": {"ruff": ""}}', encoding="utf-8")
            with self.assertRaises(ValueError):
                self.checks.load_baseline(path)

    def test_report_only_and_blocking_modes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ruff.toml").touch()
            summary = root / "summary.md"
            environment = {
                "DECLARED_CHECKS_BASELINE": ".github/declared-checks.yml",
                "DECLARED_CHECKS_BLOCKING": "false",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            with chdir(root), patch.dict(os.environ, environment), patch.object(
                self.checks.shutil, "which", return_value=None
            ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(self.checks.main(), 0)
                os.environ["DECLARED_CHECKS_BLOCKING"] = "true"
                self.assertEqual(self.checks.main(), 1)

            (root / ".github").mkdir()
            (root / ".github/declared-checks.yml").write_text(
                json.dumps({"baseline": {"ruff": "Existing lint debt"}}),
                encoding="utf-8",
            )
            with chdir(root), patch.dict(os.environ, environment), patch.object(
                self.checks.shutil, "which", return_value=None
            ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(self.checks.main(), 0)

    def test_baselined_missing_command_still_fails_blocking_mode(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ruff.toml").touch()
            (root / ".github").mkdir()
            (root / ".github/declared-checks.yml").write_text(
                json.dumps({"baseline": {"ruff": "Existing lint debt"}}),
                encoding="utf-8",
            )
            summary = root / "summary.md"
            environment = {
                "DECLARED_CHECKS_BASELINE": ".github/declared-checks.yml",
                "DECLARED_CHECKS_BLOCKING": "false",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            with chdir(root), patch.dict(os.environ, environment), patch.object(
                self.checks.shutil, "which", return_value=None
            ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(self.checks.main(), 0)
                self.assertIn(
                    "required command not found", summary.read_text(encoding="utf-8")
                )

                summary.write_text("", encoding="utf-8")
                os.environ["DECLARED_CHECKS_BLOCKING"] = "true"
                self.assertEqual(self.checks.main(), 1)
                self.assertIn(
                    "required command not found", summary.read_text(encoding="utf-8")
                )

    def test_launch_error_is_reported_in_report_only_and_blocking_modes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "ruff.toml").touch()
            summary = root / "summary.md"
            environment = {
                "DECLARED_CHECKS_BASELINE": ".github/declared-checks.yml",
                "DECLARED_CHECKS_BLOCKING": "false",
                "GITHUB_STEP_SUMMARY": str(summary),
            }
            launch_error = OSError("bad interpreter")
            with chdir(root), patch.dict(os.environ, environment), patch.object(
                self.checks.shutil, "which", return_value="/usr/bin/ruff"
            ), patch.object(
                self.checks.subprocess, "run", side_effect=launch_error
            ), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                self.assertEqual(self.checks.main(), 0)
                self.assertIn("ruff` failed", summary.read_text(encoding="utf-8"))
                self.assertIn("bad interpreter", summary.read_text(encoding="utf-8"))

                summary.write_text("", encoding="utf-8")
                os.environ["DECLARED_CHECKS_BLOCKING"] = "true"
                self.assertEqual(self.checks.main(), 1)
                self.assertIn("ruff` failed", summary.read_text(encoding="utf-8"))
                self.assertIn("bad interpreter", summary.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
