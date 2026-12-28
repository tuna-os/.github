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
(b) replacing every `uses:` ref with a fixed 40-hex SHA leaves no action-pins
    violation, so pinning never creates one. A mutant runs next to a copy of
    its corpus `actions.lock`, so the unmodified workflows pass with their tag
    refs (`@v7.0.1`) and the rewrite swaps real mutable refs for SHAs. The
    pinned text is then checked in a directory with no lockfile, so a lock
    entry cannot mask a checker that rejects a valid pin. Only an unpinned
    `docker://` image is exempt: the rewrite does not touch it.

Mutants are bytes. Besides character edits they carry NUL bytes, lone CR and
CRLF, and invalid UTF-8, which the file readers meet as UnicodeDecodeError.

Standard library only, like the checks themselves, so it runs on a bare runner.

Usage:
    python3 scripts/fuzz-workflow-checkers.py --iterations 2000 --seed 1

On success it reports how often oracle (b) ran and how many of those runs
rewrote a mutable ref, so a run that never reaches a real ref is visible. On
failure it prints the seed, the iteration, the oracle that failed and the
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
# A `uses:` line as the action-pins checker reads it, split into key and value.
USES_LINE_RE = re.compile(r"^(?P<head>\s*(?:-\s+)?uses:\s*)(?P<value>.+?)\s*$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
LOCKFILE_NAME = "actions.lock"

# Characters worth inserting: YAML structure, quotes, comments and plain text.
MUTATION_ALPHABET = list("#:[]{}|>-@'\"!*&?,.= \t\nabcdefghijklmnopqrstuvwxyz0123456789")
# Byte-level oddities, as text: NUL, lone carriage returns and CRLF splits.
BYTE_INJECTIONS = ["\x00", "\r", "\r\n"]
# Byte sequences that are not valid UTF-8: a stray continuation byte, a lead
# byte with no continuation, a truncated multi-byte sequence, an encoded
# surrogate and an overlong NUL.
INVALID_UTF8 = [b"\xff", b"\x80", b"\xc3(", b"\xe2\x82", b"\xed\xa0\x80", b"\xc0\x80"]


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
    """Return [(name, filename, data, lock), ...] for every workflow file.

    `name` is the repo-relative path, `filename` the bare file name that the
    lockfile keys on, `data` the file as bytes and `lock` the bytes of the
    `actions.lock` beside it (None when the directory has none).
    """
    corpus = []
    for directory in directories:
        if not directory.is_dir():
            continue
        lockfile = directory / LOCKFILE_NAME
        lock = lockfile.read_bytes() if lockfile.is_file() else None
        paths = sorted(directory.glob("*.yml")) + sorted(directory.glob("*.yaml"))
        for path in paths:
            corpus.append((str(path.relative_to(ROOT)), path.name, path.read_bytes(), lock))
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
        operation = rng.randrange(7)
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
        elif operation == 5:  # Cut the rest of a line after an `@` (an empty ref).
            positions = [i for i, char in enumerate(chars) if char == "@"]
            if positions:
                start = rng.choice(positions) + 1
                end = start
                while end < len(chars) and chars[end] != "\n":
                    end += 1
                del chars[start:end]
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


def mutate_bytes(rng, data):
    """Return a mutant of `data`: text edits, then sometimes invalid UTF-8."""
    mutant = mutate(rng, data.decode("utf-8")).encode("utf-8")
    if rng.random() < 0.15:
        position = rng.randrange(len(mutant) + 1)
        mutant = mutant[:position] + rng.choice(INVALID_UTF8) + mutant[position:]
    return mutant


def _pin_uses_refs(text):
    """Return (`text` with every `uses:` ref replaced by PIN_SHA, rewrite count).

    The count is the number of refs that were not a SHA already. Comment lines
    and values without `@` (relative paths) are left alone, and so is a
    `docker://` image, which pins with a sha256 digest and not a commit SHA.
    """
    pinned = []
    rewritten = 0
    for line in text.splitlines():
        match = None if line.lstrip().startswith("#") else USES_LINE_RE.match(line)
        if match is None:
            pinned.append(line)
            continue
        value = match.group("value")
        if value.lstrip().startswith("#"):
            pinned.append(line)
            continue
        hash_index = value.find(" #")
        if hash_index != -1:
            value = value[:hash_index]
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value.strip().startswith("docker://") or "@" not in value:
            pinned.append(line)
            continue
        name, _, ref = value.partition("@")
        if not SHA_RE.match(ref):
            rewritten += 1
        pinned.append(match.group("head") + name + "@" + PIN_SHA)
    return "\n".join(pinned), rewritten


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


def _is_unpinned_docker(violation):
    return violation.startswith("uses reference `docker://")


def check_mutant(sandbox, filename, lock, data, stats=None):
    """Run both oracles on one mutant; return [(oracle, detail), ...] failures.

    `sandbox` is a scratch directory. The mutant is written as `filename` next
    to a copy of `lock` (the corpus `actions.lock`, or None), so lockfile
    entries apply as they do in the repository. `stats`, when given, counts
    the oracle (b) runs ("property_checks") and those that rewrote a mutable
    ref ("property_mutable_refs").
    """
    failures = []
    locked_dir = sandbox / "locked"
    bare_dir = sandbox / "bare"
    locked_dir.mkdir(exist_ok=True)
    bare_dir.mkdir(exist_ok=True)
    lock_path = locked_dir / LOCKFILE_NAME
    if lock is None:
        lock_path.unlink(missing_ok=True)
    else:
        lock_path.write_bytes(lock)
    path = locked_dir / filename
    path.write_bytes(data)
    calls = [
        ("check-workflow-permissions.check_file", lambda: permissions_mod.check_file(path)),
        ("check-workflow-action-pins.check_file", lambda: pins_mod.check_file(path)),
        (
            "find_pr_path_filters",
            lambda: filters_mod.find_pr_path_filters(data.decode("utf-8")),
        ),
        (
            "find_unreadable_triggers",
            lambda: filters_mod.find_unreadable_triggers(data.decode("utf-8")),
        ),
        (
            "scan_workflow_text",
            lambda: installs_mod.scan_workflow_text(data.decode("utf-8"), "<fuzz-input>"),
        ),
    ]
    readable = False
    for name, func in calls:
        result, error = _attempt(func)
        if error is not None:
            failures.append((name, _format_error(error)))
        elif name == "check-workflow-action-pins.check_file" and result is not None:
            # A None result means a documented exception: the input is
            # unreadable, so the SHA-pinning property does not apply to it.
            readable = True
    if readable:
        # Oracle (b) runs on every readable mutant, passing or not: whatever
        # mutable refs the mutant holds, pinning them must leave no violation.
        pinned_text, rewritten = _pin_uses_refs(data.decode("utf-8"))
        bare_path = bare_dir / filename
        bare_path.write_text(pinned_text, encoding="utf-8", newline="\n")
        result, error = _attempt(lambda: pins_mod.check_file(bare_path))
        if stats is not None:
            stats["property_checks"] = stats.get("property_checks", 0) + 1
            if rewritten:
                stats["property_mutable_refs"] = stats.get("property_mutable_refs", 0) + 1
        if error is not None:
            failures.append(("action-pins-sha-property", _format_error(error)))
        else:
            remaining = [v for v in result or [] if not _is_unpinned_docker(v)]
            if remaining:
                failures.append(
                    (
                        "action-pins-sha-property",
                        "pinning every uses: ref to a 40-hex SHA left violations: "
                        + "; ".join(remaining),
                    )
                )
    return failures


def run_fuzz(corpus, iterations, seed, stats=None):
    """Fuzz `corpus`; return (iteration, name, mutant, failures) or None."""
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="fuzz-workflow-checkers-") as directory:
        sandbox = Path(directory)
        for iteration in range(iterations):
            name, filename, base, lock = rng.choice(corpus)
            mutant = mutate_bytes(rng, base)
            failures = check_mutant(sandbox, filename, lock, mutant, stats)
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
    stats = {}
    outcome = run_fuzz(corpus, args.iterations, args.seed, stats)
    if outcome is None:
        print(
            f"fuzz-workflow-checkers: {args.iterations} iterations over "
            f"{len(corpus)} workflows (seed={args.seed}): no failures; "
            f"SHA-pinning property ran {stats.get('property_checks', 0)} times, "
            f"{stats.get('property_mutable_refs', 0)} on a mutable ref"
        )
        return 0
    iteration, name, mutant, failures = outcome
    print(f"fuzz-workflow-checkers FAIL: seed={args.seed} iteration={iteration} base={name}")
    for oracle, detail in failures:
        print(f"  oracle {oracle}: {detail}")
    print("--- failing input (text, undecodable bytes escaped) ---")
    print(mutant.decode("utf-8", errors="backslashreplace"))
    print("--- failing input (exact bytes) ---")
    print(repr(mutant))
    print("--- end of failing input ---")
    return 1


if __name__ == "__main__":
    sys.exit(main())
