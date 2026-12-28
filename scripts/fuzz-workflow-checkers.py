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
(b) replacing every readable `uses:` ref with a fixed 40-hex SHA leaves no
    pinning violation and introduces no new unreadable-spelling violation, so
    pinning never creates one. The check runs in a directory with no
    `actions.lock`, so no lockfile entry can mask a checker that rejects a
    valid pin. The corpus workflows use tag refs (`@v7.0.1`) that their
    lockfile allows; the rewrite swaps those for SHAs, so the property holds
    only if the SHA form passes on its own. An unpinned `docker://` image is
    exempt because the rewrite does not touch it, and pre-existing fail-closed
    unreadable-spelling violations (such as unclosed quoted keys, block
    scalars, flow mappings, or YAML tags) are preserved unchanged because the
    rewrite leaves unreadable spellings alone.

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
from collections import Counter
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
ROOT = SCRIPT_DIR.parent
CORPUS_DIRS = (ROOT / ".github/workflows", ROOT / "project-starter/.github/workflows")

# The only exceptions a reader may raise on fuzz input without failing the run.
# Everything else (AttributeError, IndexError, ValueError, ...) is a crash.
DOCUMENTED_EXCEPTIONS = (UnicodeDecodeError,)

# A fixed 40-hex SHA used to pin every readable `uses:` ref for oracle (b).
PIN_SHA = "0" * 40
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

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

# Suffix shared by every fail-closed unreadable-spelling violation in pins_mod.
UNREADABLE_SUFFIX = pins_mod._unreadable_uses("")
# YAML indicators that cannot start an unquoted plain `uses:` value safely.
_YAML_LEADING_INDICATORS = "!>|*&\"'#"


def load_corpus(directories=CORPUS_DIRS):
    """Return [(name, filename, data), ...] for every workflow file.

    `name` is the repo-relative path, `filename` the bare file name and `data`
    the file as bytes. Decoding is left to `mutate_bytes`, which fails with
    UnicodeDecodeError on a corpus file that is not UTF-8.
    """
    corpus = []
    for directory in directories:
        if not directory.is_dir():
            continue
        paths = sorted(directory.glob("*.yml")) + sorted(directory.glob("*.yaml"))
        for path in paths:
            corpus.append((str(path.relative_to(ROOT)), path.name, path.read_bytes()))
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


def _split_readable_uses_value(line, raw_value):
    """Return `(prefix, value, quote_char)` if `raw_value` is a rewritable `uses:` ref."""
    value = pins_mod._strip_inline_comment(raw_value).strip()
    if not value or value[0] in "!>|*&":
        return None
    quote_char = ""
    if value[0] in "\"'":
        if len(value) < 2 or value[-1] != value[0]:
            return None
        if value[0] == '"' and "\\" in value:
            return None
        quote_char = value[0]
        value = value[1:-1]
    if value.strip().startswith("docker://") or "@" not in value:
        return None
    head = line[: len(line) - len(raw_value)]
    leading_ws = raw_value[: len(raw_value) - len(raw_value.lstrip())]
    return head + leading_ws, value, quote_char


def _advance_and_extract_uses(line, state):
    """Follow `pins_mod.check_line` state across `line`; return readable `uses:` parts."""
    if state.block_indent is not None:
        if not line.strip() or pins_mod._indent(line) > state.block_indent:
            return None
        state.block_indent = None
    if state.depth > 0:
        pins_mod._scan_flow(line, state)
        return None
    if line.lstrip().startswith("#"):
        return None

    result = None
    lead = pins_mod.BLOCK_LEAD_RE.match(line)
    rest = line[lead.end() :]
    marks = lead.group("marks")
    early_return = "?" in marks and (not rest.strip() or rest.lstrip().startswith("#"))
    if not early_return:
        try:
            key = pins_mod._read_uses_key(rest, explicit="?" in marks)
        except pins_mod._UnreadableKey:
            early_return = True
        else:
            if key is not None:
                early_return = True
                has_properties, quoted, raw_value = key
                if "?" not in marks and not quoted and not has_properties:
                    result = _split_readable_uses_value(line, raw_value)
    if not early_return:
        flow = pins_mod.FLOW_START_RE.match(line)
        if flow is not None:
            state.depth = 1
            state.expect_key = True
            pins_mod._scan_flow(line[flow.end() + 1 :], state)

    scalar = pins_mod.BLOCK_SCALAR_START_RE.fullmatch(line) if state.depth == 0 else None
    if scalar is not None:
        lead_scalar = scalar.group("lead")
        state.block_indent = (
            len(lead_scalar) if scalar.group("key") else len(lead_scalar.rstrip()) - 1
        )
    return result


def _pin_uses_refs(text):
    """Return (`text` with every readable `uses:` ref replaced by PIN_SHA, rewrite count).

    The count is the number of refs that were not a SHA already. Comment lines,
    block scalars, flow collections, fail-closed unreadable spellings, and
    values without `@` (relative paths) are left alone, and so is a `docker://`
    image, which pins with a sha256 digest and not a commit SHA.
    """
    pinned = []
    rewritten = 0
    state = pins_mod._LineState()
    for line in text.splitlines():
        parts = _advance_and_extract_uses(line, state)
        if parts is None:
            pinned.append(line)
            continue
        prefix, value, quote_char = parts
        name, _, ref = value.partition("@")
        if not SHA_RE.match(ref):
            rewritten += 1
        pinned_value = f"{name}@{PIN_SHA}"
        if quote_char and name.lstrip()[:1] in _YAML_LEADING_INDICATORS:
            pinned_value = f"{quote_char}{pinned_value}{quote_char}"
        pinned.append(prefix + pinned_value)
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


def _is_unreadable_spelling(violation):
    return violation.endswith(UNREADABLE_SUFFIX)


def check_mutant(sandbox, filename, data, stats=None):
    """Run both oracles on one mutant; return [(oracle, detail), ...] failures.

    `sandbox` is a scratch directory with no `actions.lock`, so every mutable
    `uses:` ref in the mutant is a violation for the action-pins reader and
    only a SHA passes. `stats`, when given, counts the oracle (b) runs
    ("property_checks") and those that rewrote a mutable ref
    ("property_mutable_refs").
    """
    failures = []
    path = sandbox / filename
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
    pre_violations = None
    for name, func in calls:
        result, error = _attempt(func)
        if error is not None:
            failures.append((name, _format_error(error)))
        elif name == "check-workflow-action-pins.check_file" and result is not None:
            # A None result means a documented exception: the input is
            # unreadable, so the SHA-pinning property does not apply to it.
            pre_violations = result
    if pre_violations is not None:
        # Oracle (b) runs on every UTF-8-readable mutant, passing or not:
        # pinning every readable `uses:` ref must leave no pinning violation
        # (other than unpinned `docker://`) and must neither introduce nor
        # alter fail-closed unreadable-spelling violations.
        pinned_text, rewritten = _pin_uses_refs(data.decode("utf-8"))
        path.write_text(pinned_text, encoding="utf-8", newline="\n")
        result, error = _attempt(lambda: pins_mod.check_file(path))
        if stats is not None:
            stats["property_checks"] = stats.get("property_checks", 0) + 1
            if rewritten:
                stats["property_mutable_refs"] = stats.get("property_mutable_refs", 0) + 1
        if error is not None:
            failures.append(("action-pins-sha-property", _format_error(error)))
        else:
            post_violations = result or []
            pre_unreadable = Counter(v for v in pre_violations if _is_unreadable_spelling(v))
            post_unreadable = Counter(v for v in post_violations if _is_unreadable_spelling(v))
            unexpected_unreadable = list((post_unreadable - pre_unreadable).elements())
            dropped_unreadable = list((pre_unreadable - post_unreadable).elements())
            remaining_pinning = [
                v
                for v in post_violations
                if not _is_unreadable_spelling(v) and not _is_unpinned_docker(v)
            ]
            remaining = remaining_pinning + unexpected_unreadable
            if remaining or dropped_unreadable:
                details = []
                if remaining:
                    details.append(
                        "pinning every uses: ref to a 40-hex SHA left violations: "
                        + "; ".join(remaining)
                    )
                if dropped_unreadable:
                    details.append(
                        "pinning altered pre-existing unreadable-spelling violations: "
                        + "; ".join(dropped_unreadable)
                    )
                failures.append(("action-pins-sha-property", "; ".join(details)))
    return failures


def run_fuzz(corpus, iterations, seed, stats=None):
    """Fuzz `corpus`; return (iteration, name, mutant, failures) or None."""
    rng = random.Random(seed)
    with tempfile.TemporaryDirectory(prefix="fuzz-workflow-checkers-") as directory:
        sandbox = Path(directory)
        for iteration in range(iterations):
            name, filename, base = rng.choice(corpus)
            mutant = mutate_bytes(rng, base)
            failures = check_mutant(sandbox, filename, mutant, stats)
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
    corpus = load_corpus()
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
