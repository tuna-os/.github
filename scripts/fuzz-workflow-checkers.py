#!/usr/bin/env python3
"""Mutation-fuzz the hand-written workflow readers in scripts/check-*.py.

tuna-os/.github#521: check-workflow-permissions.py, check-workflow-action-pins.py,
check-workflow-path-filters.py and check-job-installs.py parse workflow text with
regexes and indentation rules instead of a YAML parser, and each gates pull
requests. A crash, or a silent pass on input the reader cannot parse, decides
whether a check runs.

This script mutates the repository's own workflows and feeds every mutant to
each reader's entry point (check_file, find_pr_path_filters,
find_unreadable_triggers and scan_workflow_text), asserting two oracles:

(a) the reader raises no exception other than a documented one
    (DOCUMENTED_EXCEPTIONS -- today only UnicodeDecodeError, for input that is
    not valid UTF-8); anything else is a crash.
(b) replacing every `uses:` ref in a file the action-pins check passes with a
    fixed 40-hex SHA never introduces a new action-pins violation: pinning a
    passing file must keep it passing.

Standard library only, like the checks themselves, so it runs on a bare runner.

Usage:
    python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1

On failure it prints the seed, the iteration, the oracle that failed and the
failing input, and exits 1. Exit 2 is a usage error (no corpus found).
"""
from __future__ import annotations

import argparse
import importlib.util
import random
import re
import sys
import tempfile
import traceback
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
CORPUS_DIRS = (ROOT / ".github/workflows", ROOT / "project-starter/.github/workflows")

# The only exceptions a reader may raise on fuzz input without failing the run.
# Everything else (AttributeError, IndexError, ValueError, ...) is a crash.
DOCUMENTED_EXCEPTIONS = (UnicodeDecodeError,)

# A fixed 40-hex SHA used to pin every `uses:` ref for oracle (b).
PIN_SHA = "0" * 40
# A ref is the text after `@` up to whitespace, a quote or a comment marker.
USES_REF_RE = re.compile(r"@([^@\s#'\"`]+)")

# Characters worth inserting: YAML structure, quotes, comments and plain text.
MUTATION_ALPHABET = list("#:[]{}|>-@'\"!*&?,.= \t\nabcdefghijklmnopqrstuvwxyz0123456789")
# Byte-level oddities, as text: NUL, lone carriage returns and CRLF splits.
BYTE_INJECTIONS = ["\x00", "\r", "\r\n"]


def _load_module(name, filename):
    spec = importlib.util.spec_from_file_location(name, SCRIPT_DIR / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


permissions_mod = _load_module("fuzz_permissions", "check-workflow-permissions.py")
pins_mod = _load_module("fuzz_pins", "check-workflow-action-pins.py")
filters_mod = _load_module("fuzz_filters", "check-workflow-path-filters.py")
installs_mod = _load_module("fuzz_installs", "check-job-installs.py")


def load_corpus(directories=CORPUS_DIRS):
    """Return [(name, text), ...] for every workflow file in `directories`."""
    corpus = []
    for directory in directories:
        if not directory.is_dir():
            continue
        paths = sorted(directory.glob("*.yml")) + sorted(directory.glob("*.yaml"))
        for path in paths:
            corpus.append((str(path.relative_to(ROOT)), path.read_text(encoding="utf-8")))
    return corpus


def mutate(rng, text):
    """Apply 1-5 small random edits to `text` and return the mutant."""
    if not text:
        return rng.choice(MUTATION_ALPHABET)
    chars = list(text)
    for _ in range(rng.randint(1, 5)):
        if not chars:
            chars = [rng.choice(MUTATION_ALPHABET)]
            continue
        operation = rng.randrange(6)
        if operation == 0:  # Insert a character.
            chars.insert(rng.randrange(len(chars) + 1), rng.choice(MUTATION_ALPHABET))
        elif operation == 1:  # Delete a character.
            del chars[rng.randrange(len(chars))]
        elif operation == 2:  # Duplicate a character.
            position = rng.randrange(len(chars))
            chars.insert(position, chars[position])
        elif operation == 3:  # Inject NUL / CR bytes.
            chars.insert(rng.randrange(len(chars) + 1), rng.choice(BYTE_INJECTIONS))
        elif operation == 4:  # Duplicate a line.
            lines = "".join(chars).split("\n")
            index = rng.randrange(len(lines))
            lines.insert(index, lines[index])
            chars = list("\n".join(lines))
        else:  # Odd indentation: spaces, a tab, or a dedent.
            lines = "".join(chars).split("\n")
            index = rng.randrange(len(lines))
            choice = rng.randrange(3)
            if choice == 0:
                lines[index] = " " * rng.randint(1, 8) + lines[index]
            elif choice == 1:
                lines[index] = "\t" + lines[index]
            else:
                lines[index] = lines[index][rng.randint(1, 4) :]
            chars = list("\n".join(lines))
    return "".join(chars)


def _pin_uses_refs(text):
    """Return `text` with every `uses:` ref replaced by PIN_SHA.

    Comment lines and docker:// references are left alone: the former are not
    refs, and the latter pin with a sha256 digest, not a commit SHA.
    """
    pinned = []
    for line in text.splitlines():
        if "uses:" not in line or line.lstrip().startswith("#") or "docker://" in line:
            pinned.append(line)
        else:
            pinned.append(USES_REF_RE.sub(f"@{PIN_SHA}", line))
    return "\n".join(pinned)


def _attempt(func):
    """Run a reader; return (result, None), (None, None), or (None, error).

    (None, None) means the reader raised a documented exception: the input is
    unreadable and the oracles do not apply to it.
    """
    try:
        return func(), None
    except DOCUMENTED_EXCEPTIONS:
        return None, None
    except Exception as exc:  # The crash oracle must catch everything.
        return None, exc


def _format_error(error):
    return "".join(
        traceback.format_exception(type(error), error, error.__traceback__)
    ).strip()


def check_mutant(tmp_path, text):
    """Run both oracles on one mutant; return [(oracle, detail), ...] failures."""
    failures = []
    tmp_path.write_text(text, encoding="utf-8")
    calls = [
        ("check-workflow-permissions.check_file", lambda: permissions_mod.check_file(tmp_path)),
        ("check-workflow-action-pins.check_file", lambda: pins_mod.check_file(tmp_path)),
        ("find_pr_path_filters", lambda: filters_mod.find_pr_path_filters(text)),
        ("find_unreadable_triggers", lambda: filters_mod.find_unreadable_triggers(text)),
        ("scan_workflow_text", lambda: installs_mod.scan_workflow_text(text, "<fuzz-input>")),
    ]
    pins_violations = None
    pins_ran = False
    for name, func in calls:
        result, error = _attempt(func)
        if error is not None:
            failures.append((name, _format_error(error)))
        elif name == "check-workflow-action-pins.check_file" and result is not None:
            # A None result means a documented exception: the input is
            # unreadable, so the SHA-pinning property does not apply to it.
            pins_violations, pins_ran = result, True
    if pins_ran and not pins_violations:
        tmp_path.write_text(_pin_uses_refs(text), encoding="utf-8")
        result, error = _attempt(lambda: pins_mod.check_file(tmp_path))
        if error is not None:
            failures.append(("action-pins-sha-property", _format_error(error)))
        elif result:
            failures.append(
                (
                    "action-pins-sha-property",
                    "pinning every uses: ref to a 40-hex SHA added violations: "
                    + "; ".join(result),
                )
            )
    return failures


def run_fuzz(corpus, iterations, seed):
    """Fuzz `corpus`; return (iteration, name, mutant, failures) or None."""
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="fuzz-workflow-checkers-") as directory:
        tmp_path = Path(directory) / "mutant.yml"
        for iteration in range(iterations):
            name, base = rng.choice(corpus)
            mutant = mutate(rng, base)
            failures = check_mutant(tmp_path, mutant)
            if failures:
                return iteration, name, mutant, failures
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Mutation-fuzz the hand-written workflow checkers."
    )
    parser.add_argument("--iterations", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args(argv)
    if args.iterations < 1:
        print("error: --iterations must be at least 1", file=sys.stderr)
        return 2
    try:
        corpus = load_corpus()
    except UnicodeDecodeError as exc:
        print(f"error: cannot decode corpus workflow: {exc}", file=sys.stderr)
        return 2
    if not corpus:
        print("error: no workflow files found in the corpus directories", file=sys.stderr)
        return 2
    outcome = run_fuzz(corpus, args.iterations, args.seed)
    if outcome is None:
        print(
            f"fuzz-workflow-checkers: {args.iterations} iterations over "
            f"{len(corpus)} workflows (seed={args.seed}): no failures"
        )
        return 0
    iteration, name, mutant, failures = outcome
    print(f"fuzz-workflow-checkers FAIL: seed={args.seed} iteration={iteration} base={name}")
    for oracle, detail in failures:
        print(f"  oracle {oracle}: {detail}")
    print("--- failing input start ---")
    print(mutant)
    print("--- failing input end ---")
    return 1


if __name__ == "__main__":
    sys.exit(main())
