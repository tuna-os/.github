#!/usr/bin/env python3
"""Tests for fuzz-workflow-checkers.py.

A fuzzer that exits 0 proves nothing unless it can also fail, so these tests
check both sides: the fixed-seed baseline passes on the current readers, and
the same run fails once a known bug is put back or a reader is stubbed to
misbehave. The full baseline is:

    python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1
"""
import contextlib
import importlib.util
import io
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

    def test_unreadable_spelling_violation_does_not_fail_property(self):
        data = (
            b'on:\n  schedule:\n    - cron: "0 7 * * 1\r\n"\n'
            b"steps:\n  - uses: |actions/checkout@v1\n  - uses: actions/setup-python@v7\n"
        )
        stats = {}
        self.assertEqual(_check(data, stats), [])
        self.assertEqual(stats["property_mutable_refs"], 1)

    def test_property_still_fails_on_pinning_error_alongside_unreadable_spelling(self):
        real = fuzz.pins_mod.check_file

        def rejects_pins(path, self_repo=None):
            if fuzz.PIN_SHA in path.read_text(encoding="utf-8"):
                return ["valid pin rejected"]
            return real(path, self_repo)

        data = b'"unclosed\nsteps:\n  - uses: actions/checkout@v1\n'
        with mock.patch.object(fuzz.pins_mod, "check_file", rejects_pins):
            failures = _check(data)
        self.assertEqual([name for name, _ in failures], ["action-pins-sha-property"])
        self.assertIn("valid pin rejected", failures[0][1])

    def test_property_fails_if_rewrite_introduces_unreadable_spelling(self):
        data = b"steps:\n  - uses: actions/checkout@v1\n"
        broken = f'steps:\n  - uses: "actions/checkout@{fuzz.PIN_SHA}\n'
        with mock.patch.object(fuzz, "_pin_uses_refs", return_value=(broken, 1)):
            failures = _check(data)
        self.assertEqual([name for name, _ in failures], ["action-pins-sha-property"])
        self.assertIn("quoted scalar", failures[0][1])


def _run_main(*argv):
    """Call `fuzz.main(argv)`; return (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = fuzz.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class TestCliFailurePath(unittest.TestCase):
    """`main` must exit 1 and name the seed and the input when a reader fails."""

    def test_reader_crash_exits_1_and_reports_seed_oracle_and_input(self):
        seed = 5
        rng = random.Random(seed)
        _, _, base = rng.choice(CORPUS)
        first_mutant = fuzz.mutate_bytes(rng, base)
        with mock.patch.object(fuzz.filters_mod, "find_pr_path_filters", side_effect=ValueError):
            code, out, _ = _run_main("--iterations", "3", "--seed", str(seed))
        self.assertEqual(code, 1, msg=out)
        self.assertIn(f"seed={seed}", out)
        self.assertIn("iteration=0", out)
        self.assertIn("oracle find_pr_path_filters", out)
        self.assertIn("ValueError", out)
        self.assertIn("failing input", out)
        self.assertIn(repr(first_mutant), out)
        self.assertIn(first_mutant.decode("utf-8", errors="backslashreplace"), out)
        self.assertNotIn("no failures", out)

    def test_pin_property_failure_exits_1_and_names_the_oracle(self):
        real = fuzz.pins_mod.check_file

        def rejects_pins(path, self_repo=None):
            if fuzz.PIN_SHA in path.read_text(encoding="utf-8"):
                return ["valid pin rejected"]
            return real(path, self_repo)

        with mock.patch.object(fuzz.pins_mod, "check_file", rejects_pins):
            code, out, _ = _run_main("--iterations", "20", "--seed", "9")
        self.assertEqual(code, 1, msg=out)
        self.assertIn("seed=9", out)
        self.assertIn("oracle action-pins-sha-property", out)
        self.assertIn("valid pin rejected", out)
        self.assertIn("failing input", out)

    def test_report_names_the_iteration_of_a_later_failure(self):
        # Fail from the third mutant on: the report must name that iteration
        # and its input, not the first one.
        real = fuzz.filters_mod.find_pr_path_filters
        seen = []

        def fails_on_third(text):
            seen.append(text)
            if len(seen) == 3:
                raise ValueError("third")
            return real(text)

        with mock.patch.object(fuzz.filters_mod, "find_pr_path_filters", fails_on_third):
            code, out, _ = _run_main("--iterations", "10", "--seed", "4")
        self.assertEqual(code, 1, msg=out)
        self.assertIn("seed=4", out)
        self.assertIn("iteration=2", out)
        self.assertIn(repr(seen[2].encode("utf-8")), out)

    def test_cli_failure_in_a_subprocess_prints_the_failing_input(self):
        # The exit code and report must also survive a real process boundary.
        stub = (
            "import importlib.util, sys\n"
            f"spec = importlib.util.spec_from_file_location('f', {str(FUZZ_SCRIPT)!r})\n"
            "f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)\n"
            "def boom(text): raise ValueError('stub')\n"
            "f.filters_mod.find_pr_path_filters = boom\n"
            "sys.exit(f.main(['--iterations', '2', '--seed', '3']))\n"
        )
        proc = subprocess.run(
            [sys.executable, "-c", stub], capture_output=True, text=True, timeout=600
        )
        self.assertEqual(proc.returncode, 1, msg=proc.stdout + proc.stderr)
        self.assertIn("seed=3", proc.stdout)
        self.assertIn("failing input", proc.stdout)


class TestCliUsageErrors(unittest.TestCase):
    def test_zero_iterations_exits_2(self):
        code, out, err = _run_main("--iterations", "0")
        self.assertEqual(code, 2)
        self.assertIn("--iterations", err)
        self.assertEqual(out, "")

    def test_negative_iterations_exits_2(self):
        code, _, err = _run_main("--iterations", "-5")
        self.assertEqual(code, 2)
        self.assertIn("--iterations", err)

    def test_empty_corpus_exits_2(self):
        with mock.patch.object(fuzz, "load_corpus", return_value=[]):
            code, out, err = _run_main("--iterations", "5")
        self.assertEqual(code, 2)
        self.assertIn("no workflow files", err)
        self.assertEqual(out, "")

    def test_non_integer_option_exits_2(self):
        for argv in (["--iterations", "many"], ["--seed", "x"]):
            with self.subTest(argv=argv):
                with contextlib.redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as raised:
                        fuzz.main(argv)
                self.assertEqual(raised.exception.code, 2)

    def test_usage_error_exits_2_in_a_subprocess(self):
        proc = subprocess.run(
            [sys.executable, str(FUZZ_SCRIPT), "--iterations", "0"],
            capture_output=True,
            text=True,
            timeout=600,
        )
        self.assertEqual(proc.returncode, 2, msg=proc.stdout + proc.stderr)


class TestSeedIsReproducible(unittest.TestCase):
    def test_same_seed_gives_the_same_report(self):
        with mock.patch.object(fuzz.filters_mod, "find_pr_path_filters", side_effect=ValueError):
            first = _run_main("--iterations", "5", "--seed", "8")
            second = _run_main("--iterations", "5", "--seed", "8")
        self.assertEqual(first[0], 1)
        self.assertEqual(first[:2], second[:2])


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

    def test_space_before_colon_and_block_lead_marks_are_rewritten(self):
        text = "uses : a/b@v1\n: uses: c/d@v2\n- : uses: e/f@v3\n"
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 3)
        self.assertEqual(
            pinned.splitlines(),
            [
                f"uses : a/b@{fuzz.PIN_SHA}",
                f": uses: c/d@{fuzz.PIN_SHA}",
                f"- : uses: e/f@{fuzz.PIN_SHA}",
            ],
        )

    def test_block_scalar_and_flow_collection_lines_are_skipped(self):
        text = (
            "steps:\n"
            "  - run: |\n"
            "      uses: a/b@v1\n"
            "  - uses: c/d@v2\n"
            "  - {\n"
            "      uses: e/f@v3\n"
            "    }\n"
        )
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 1)
        self.assertIn("      uses: a/b@v1", pinned)
        self.assertIn(f"  - uses: c/d@{fuzz.PIN_SHA}", pinned)
        self.assertIn("      uses: e/f@v3", pinned)

    def test_fail_closed_uses_spellings_are_left_untouched(self):
        text = (
            "uses: |a/b@v1\n"
            "uses: >a/b@v1\n"
            "uses: !tag a/b@v1\n"
            "uses: *alias@v1\n"
            "uses: &anchor a/b@v1\n"
            'uses: "a/b@v1\n'
            'uses: "a/b\\x40v1"\n'
            '"uses": a/b@v1\n'
            "? uses: a/b@v1\n"
            "&a uses: a/b@v1\n"
            "uses:   # comment\n"
        )
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 0)
        self.assertEqual(pinned.splitlines(), text.splitlines())

    def test_quoted_values_starting_with_yaml_indicators_keep_quotes(self):
        text = "uses: \"!a/b@v1\"\nuses: \"'c/d@v2'\"\nuses: \"#e/f@v3\"\n"
        pinned, count = fuzz._pin_uses_refs(text)
        self.assertEqual(count, 3)
        self.assertEqual(fuzz.pins_mod.check_lines(pinned.splitlines()), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
