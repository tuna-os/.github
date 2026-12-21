#!/usr/bin/env python3
"""Find unpinned PyPI and npm packages installed by GitHub Actions jobs.

Usage:
    python3 check-job-installs.py .github/workflows [--report-only] [--json]

By default, findings produce exit code 1. `--report-only` prints the same
findings but exits successfully, so the check can be adopted without gating CI.
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path

RUN_STEP = re.compile(r"^(\s*)(-\s+)?run\s*:\s*(.*)$")
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*")
EXACT_PYPI_PIN = re.compile(r"^(?:==|===)[A-Za-z0-9][A-Za-z0-9.!+_-]*$")
EXACT_NPM_PIN = re.compile(
    r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
SHELL_BOUNDARIES = {";", "&&", "||", "|", "&", "\n"}
OPTIONS_WITH_VALUES = {
    "-c",
    "-C",
    "-f",
    "-i",
    "-r",
    "--config-settings",
    "--constraint",
    "--extra-index-url",
    "--find-links",
    "--hash",
    "--index-url",
    "--requirement",
    "--trusted-host",
}


def _run_blocks(text):
    """Yield (line number, shell text) for `run:` steps in workflow YAML."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = RUN_STEP.match(lines[index])
        if match is None:
            index += 1
            continue

        start = index + 1
        inline = match.group(3).strip()
        if inline and inline[0] not in "|>":
            if len(inline) >= 2 and inline[0] == inline[-1] and inline[0] in {"'", '"'}:
                inline = inline[1:-1]
            yield start, inline
            index += 1
            continue

        folded = inline.startswith(">")
        key_indent = len(match.group(1)) + (2 if match.group(2) else 0)
        block = []
        index += 1
        while index < len(lines):
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) <= key_indent:
                break
            block.append(line)
            index += 1
        yield start, " ".join(line.strip() for line in block) if folded else "\n".join(block)


def _tokens(text):
    """Tokenize shell text while retaining shell command boundaries."""
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|\n")
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    lexer.commenters = "#"
    punctuation = set(";&|\n")
    tokens = []
    for token in lexer:
        if token and all(character in punctuation for character in token):
            tokens.extend(token)
        else:
            tokens.append(token)
    return tokens


def _is_package_argument(token):
    return (
        token
        and not token.startswith("-")
        and not token.startswith((".", "/", "file:", "git+", "http:", "https:"))
    )


def _pypi_name_and_pin(argument):
    name = PACKAGE_NAME.match(argument)
    if name is None:
        return None, None
    remainder = argument[name.end() :]
    extras = re.match(r"^\[[A-Za-z0-9_,.-]+\]", remainder)
    if extras:
        remainder = remainder[extras.end() :]
    return name.group(), remainder


def _npm_name_and_pin(argument):
    if argument.startswith("@"):
        slash = argument.find("/")
        if slash < 0:
            return None, None
        separator = argument.find("@", slash + 1)
        name = argument if separator < 0 else argument[:separator]
        pin = "" if separator < 0 else argument[separator + 1 :]
    else:
        name, separator, pin = argument.rpartition("@")
        if not separator:
            name, pin = argument, ""
    if not name or name.startswith((".", "/", "file:", "git+", "http:", "https:")):
        return None, None
    return name, pin


def _package_arguments(tokens):
    """Return non-option arguments from an install command."""
    result = []
    skip_next = False
    for token in tokens:
        if token in SHELL_BOUNDARIES:
            break
        if skip_next:
            skip_next = False
            continue
        if token in OPTIONS_WITH_VALUES:
            skip_next = True
            continue
        if token.startswith("-"):
            continue
        if _is_package_argument(token):
            result.append(token)
    return result


def _npx_package_arguments(arguments):
    """Return npx package operands, excluding the command and its arguments."""
    packages = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in SHELL_BOUNDARIES:
            break
        if token in {"-p", "--package"}:
            if index + 1 < len(arguments):
                packages.append(arguments[index + 1])
            index += 2
            continue
        if token.startswith("--package="):
            packages.append(token.partition("=")[2])
            index += 1
            continue
        if token in OPTIONS_WITH_VALUES:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        if _is_package_argument(token):
            if packages:
                break
            return [token]
        index += 1
    return packages


def _commands(tokens):
    """Yield (kind, arguments) for pip, npm install, and npx invocations."""
    segments = []
    current = []
    for token in tokens:
        if token in SHELL_BOUNDARIES:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token)
    if current:
        segments.append(current)

    for segment in segments:
        index = 0
        while index < len(segment):
            if segment[index] == "command":
                index += 1
                if index < len(segment) and segment[index] in {"-p", "--"}:
                    index += 1
                continue
            if (
                segment[index] in {"do", "env", "exec", "if", "!", "sudo", "then", "time"}
                or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", segment[index])
            ):
                index += 1
                continue
            break
        if index >= len(segment):
            continue

        token = segment[index]
        kind = None
        start = index + 1
        if (
            re.fullmatch(r"pip(?:\d+(?:\.\d+)?)?", token)
            and index + 1 < len(segment)
            and segment[index + 1] == "install"
        ):
            kind = "pip"
            start = index + 2
        elif (
            re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", token)
            and index + 3 < len(segment)
            and segment[index + 1] == "-m"
            and segment[index + 2] == "pip"
            and segment[index + 3] == "install"
        ):
            kind = "pip"
            start = index + 4
        elif token == "npm" and index + 1 < len(segment):
            if segment[index + 1] in {"install", "i"}:
                kind = "npm"
                start = index + 2
        elif token == "npx":
            kind = "npx"

        if kind is not None:
            yield kind, segment[start:]


def _unpinned_packages(kind, arguments):
    if kind == "pip":
        packages = []
        require_hashes = "--require-hashes" in arguments
        has_hash = any(
            token == "--hash" or token.startswith("--hash=") for token in arguments
        )
        for argument in _package_arguments(arguments):
            name, pin = _pypi_name_and_pin(argument)
            if name is None:
                continue
            if not EXACT_PYPI_PIN.fullmatch(pin) and not (require_hashes and has_hash):
                packages.append(name)
        return packages

    if kind == "npx":
        arguments = _npx_package_arguments(arguments)

    packages = []
    for argument in _package_arguments(arguments):
        name, pin = _npm_name_and_pin(argument)
        if name is None:
            continue
        if not EXACT_NPM_PIN.fullmatch(pin):
            packages.append(name)
    return packages


def scan_workflow_text(text, source):
    """Return human-readable findings for a single workflow's `run:` steps."""
    findings = []
    for line_number, shell_text in _run_blocks(text):
        normalized = re.sub(r"\\\s*\n", " ", shell_text)
        try:
            tokens = _tokens(normalized)
        except ValueError as error:
            findings.append(f"{source}:{line_number}: could not parse shell command: {error}")
            continue
        for kind, arguments in _commands(tokens):
            for package in _unpinned_packages(kind, arguments):
                findings.append(
                    f"{source}:{line_number}: {kind} install of {package!r} "
                    "has no exact version pin or hash"
                )
    return findings


def find_workflow_files(directory):
    """Return sorted workflow YAML files directly inside `directory`."""
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Report PyPI/npm installs without exact pins in workflow jobs."
    )
    parser.add_argument("directory", type=Path, help="Directory containing workflow YAML files.")
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Print findings but exit successfully, without gating CI.",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON.")
    args = parser.parse_args(argv)

    if not args.directory.is_dir():
        parser.error(f"not a directory: {args.directory}")

    findings = []
    for path in find_workflow_files(args.directory):
        findings.extend(scan_workflow_text(path.read_text(encoding="utf-8"), str(path)))

    if args.json:
        print(json.dumps({"findings": findings}))
    elif findings:
        print(f"Found {len(findings)} unpinned package install(s):")
        for finding in findings:
            print(f"  {finding}")
    else:
        print("No unpinned PyPI/npm package installs found.")

    return 0 if args.report_only or not findings else 1


if __name__ == "__main__":
    sys.exit(main())
