#!/usr/bin/env python3
"""Tests for fuzz-workflow-checkers.py.

Runs a short fixed-seed baseline (200 iterations) and requires it to pass: no
reader may crash on the mutants and the SHA-pinning property must hold. The
full baseline is:

    python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1
"""
import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
FUZZ_SCRIPT = SCRIPT_DIR / "fuzz-workflow-checkers.py"


class TestFuzzWorkflowCheckers(unittest.TestCase):
    def test_fixed_seed_baseline_passes(self):
        proc = subprocess.run(
            [sys.executable, str(FUZZ_SCRIPT), "--iterations", "200", "--seed", "1"],
            capture_output=True,
            text=True,
            timeout=600,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
