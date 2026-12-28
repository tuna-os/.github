#!/usr/bin/env python3
"""Tests for fuzz-workflow-checkers.py.

A fuzzer that exits 0 proves nothing unless it can also fail, so these tests
check both sides: the fixed-seed baseline passes on the current readers, and
the same run fails once a known bug is put back or a reader is stubbed to
misbehave. The full baseline is:

    python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1
"""
import importlib.util
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parent
FUZZ_SCRIPT = SCRIPT_DIR / "fuzz-workflow-checkers.py"

_spec = importlib.util.spec_from_file_location("fuzz_workflow_checkers", FUZZ_SCRIPT)
fuzz = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fuzz)

CORPUS = fuzz.load_corpus()
ITERATIONS = 200
SEED = 1


def _extract_ref_before_fix(value):
    """`_extract_ref` as it was before a trailing `@` was handled."""
    if "@" not in value:
        return None
    return fuzz.pins_mod.REF_RE.search(value).group("ref")


def _check(data, stats=None):
    with tempfile.TemporaryDirectory() as directory:
        return fuzz.check_mutant(Path(directory), "mutant.yml", data, stats)


class TestBaseline(unittest.TestCase):
    def test_fixed_seed_baseline_passes(self):
        stats = {}
        self.assertIsNone(fuzz.run_fuzz(CORPUS, ITERATIONS, SEED, stats))
        self.assertGreater(stats["property_checks"], 0)

    def test_property_runs_on_mutable_refs(self):
        # The corpus workflows use tag refs that only their actions.lock allows.
        # Oracle (b) is vacuous unless it rewrites such refs.
        stats = {}
        fuzz.run_fuzz(CORPUS, ITERATIONS, SEED, stats)
        self.assertGreater(stats["property_mutable_refs"], ITERATIONS // 4)

    def test_corpus_passes_unmodified(self):
        with tempfile.TemporaryDirectory() as directory:
            for name, filename, data in CORPUS:
                self.assertEqual(
                    fuzz.check_mutant(Path(directory), filename, data), [], msg=name
                )

    def test_corpus_tag_refs_need_the_lockfile_the_fuzzer_leaves_out(self):
        # Oracle (b) runs with no actions.lock. That only means something if the
        # corpus has tag refs that the checker rejects without one and accepts
        # with one, so the rewrite to a SHA is what makes them pass.
        tag_ref_files = 0
        for directory in fuzz.CORPUS_DIRS:
            lock = directory / "actions.lock"
            if not lock.is_file():
                continue
            for workflow in sorted(directory.glob("*.yml")):
                with tempfile.TemporaryDirectory() as scratch:
                    bare = Path(scratch) / workflow.name
                    bare.write_bytes(workflow.read_bytes())
                    without_lock = fuzz.pins_mod.check_file(bare)
                    (Path(scratch) / "actions.lock").write_bytes(lock.read_bytes())
                    with_lock = fuzz.pins_mod.check_file(bare)
                self.assertEqual(with_lock, [], msg=str(workflow))
                tag_ref_files += bool(without_lock)
        self.assertGreater(tag_ref_files, 0)

    def test_cli_exits_zero(self):
        proc = subprocess.run(
            [sys.executable, str(FUZZ_SCRIPT), "--iterations", "50", "--seed", str(SEED)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertIn("seed=1", proc.stdout)


class TestOracleCanFail(unittest.TestCase):
    """The fuzzer must report a failure for a reader bug, not only pass."""

    def test_trailing_at_crash_found_by_fixed_seed_run(self):
        with mock.patch.object(fuzz.pins_mod, "_extract_ref", _extract_ref_before_fix):
            outcome = fuzz.run_fuzz(CORPUS, ITERATIONS, SEED)
        self.assertIsNotNone(outcome)
        _, _, mutant, failures = outcome
        self.assertEqual(failures[0][0], "check-workflow-action-pins.check_file")
        self.assertIn("AttributeError", failures[0][1])
        self.assertIn(b"@", mutant)

    def test_trailing_at_crash_found_deterministically(self):
        data = b"jobs:\n  a:\n    steps:\n      - uses: actions/checkout@\n"
        self.assertEqual(_check(data), [])
        with mock.patch.object(fuzz.pins_mod, "_extract_ref", _extract_ref_before_fix):
            failures = _check(data)
        self.assertIn("check-workflow-action-pins.check_file", [name for name, _ in failures])

    def test_property_fails_when_checker_rejects_a_valid_pin(self):
        real = fuzz.pins_mod.check_file

        def rejects_pins(path, self_repo=None):
            if fuzz.PIN_SHA in path.read_text(encoding="utf-8"):
                return ["valid pin rejected"]
            return real(path, self_repo)

        data = b"steps:\n  - uses: actions/checkout@v1\n"
        self.assertEqual(_check(data), [])
        with mock.patch.object(fuzz.pins_mod, "check_file", rejects_pins):
            failures = _check(data)
        self.assertEqual([name for name, _ in failures], ["action-pins-sha-property"])
        self.assertIn("valid pin rejected", failures[0][1])

    def test_unmapped_exception_is_a_failure(self):
        with mock.patch.object(fuzz.filters_mod, "find_pr_path_filters", side_effect=ValueError):
            failures = _check(b"on:\n  push:\n")
        self.assertEqual([name for name, _ in failures], ["find_pr_path_filters"])


class TestByteMutations(unittest.TestCase):
    def test_invalid_utf8_is_a_documented_exception(self):
        self.assertIn(UnicodeDecodeError, fuzz.DOCUMENTED_EXCEPTIONS)
        self.assertEqual(_check(b"on: push\n# \xff\xfe\n"), [])

    def test_invalid_utf8_reaches_the_readers(self):
        raised = []
        original = fuzz.permissions_mod.check_file

        def spy(path):
            try:
                return original(path)
            except UnicodeDecodeError as exc:
                raised.append(exc)
                raise

        with mock.patch.object(fuzz.permissions_mod, "check_file", spy):
            self.assertEqual(_check(b"on: push\n# \xff\n"), [])
        self.assertEqual(len(raised), 1)

    def test_mutants_include_invalid_utf8_nul_and_lone_cr(self):
        rng = random.Random(SEED)
        invalid = nul = lone_cr = 0
        for _ in range(ITERATIONS * 2):
            _, _, base = rng.choice(CORPUS)
            mutant = fuzz.mutate_bytes(rng, base)
            try:
                text = mutant.decode("utf-8")
            except UnicodeDecodeError:
                invalid += 1
                continue
            nul += "\x00" in text
            lone_cr += "\r" in text.replace("\r\n", "")
        self.assertGreater(invalid, 0)
        self.assertGreater(nul, 0)
        self.assertGreater(lone_cr, 0)

    def test_raw_cr_is_written_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            seen = []
            original = fuzz.filters_mod.find_pr_path_filters

            def spy(text):
                seen.append(text)
                return original(text)

            with mock.patch.object(fuzz.filters_mod, "find_pr_path_filters", spy):
                fuzz.check_mutant(Path(directory), "m.yml", b"on:\r  push:\r\n")
            self.assertEqual(seen, ["on:\r  push:\r\n"])


class TestPinRewrite(unittest.TestCase):
    def test_tag_branch_and_empty_refs_become_the_sha(self):
        text = "- uses: a/b@v1\n- uses: c/d/e@main # note\n- uses: 'f/g@'\n"
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 3)
        self.assertEqual(
            pinned.splitlines(),
            [
                f"- uses: a/b@{fuzz.PIN_SHA}",
                f"- uses: c/d/e@{fuzz.PIN_SHA}",
                f"- uses: f/g@{fuzz.PIN_SHA}",
            ],
        )

    def test_sha_relative_docker_and_comment_lines_are_not_counted(self):
        text = (
            f"- uses: a/b@{'a' * 40}\n- uses: ./local/action\n"
            "- uses: docker://alpine:3\n# uses: x/y@v1\n"
        )
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 0)
        self.assertIn("docker://alpine:3", pinned)
        self.assertIn("# uses: x/y@v1", pinned)


if __name__ == "__main__":
    unittest.main(verbosity=2)
