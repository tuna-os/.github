#!/usr/bin/env python3
"""Check that no workflow skips pull requests by path unless a reason is listed.

tuna-os/.github#412: a `paths:` (or `paths-ignore:`) filter on a pull request
trigger is a second, hand-kept list of the files a check reads. Nothing checks
that list against what the check reads, so it goes stale each time a test gains
an input. A pull request that changes only the missed file then starts no check,
and the check passes by not running (#189, #369, #412).

This script fails when a workflow puts `paths:` or `paths-ignore:` under
`on.pull_request` or `on.pull_request_target` and the workflow is not named in
an exceptions file. Each entry in that file gives the workflow file name and the
reason the filter is worth its risk, for example a job that takes many minutes
and whose inputs are exactly the filtered paths:

    # <workflow file name>  <reason>
    capture-screenshots-test.yml  installs X11 clients and runs the action for real

An entry for a workflow that does not exist, or that has no pull request path
filter, is also a violation, so the list cannot keep a stale exception.
`push:` filters are not checked: a push to the default branch has already passed
the pull request.

The reader follows one spelling of `on:`: the key at column 0, each trigger and
each of its keys on a line of its own, or a flow mapping on the trigger's line.
YAML has other spellings that GitHub accepts and this reader cannot follow: a
trigger that takes its value from an anchor (`pull_request: *filtered`), a flow
mapping on the line after its key, an explicit `? key`, a document whose
top-level keys are indented. A filter written that way must not pass as "no
filter", so a workflow whose `on:` has such a line is a violation too, and no
exception covers it. The fix is to write the trigger out in the plain spelling.

It is intentionally dependency-free: it reads the `on:` block by indentation,
like check-workflow-permissions.py, so it runs on the ubuntu runner without a
`pip install`.

Usage:
    python3 check-workflow-path-filters.py .github/workflows \
        [--exceptions .github/path-filter-exceptions.txt] [--json] [--quiet]

Exit code is 0 when every `on:` block is readable, every pull request path
filter has a listed reason and every listed reason has a filter, 1 on a
violation, and 2 on a usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# A mapping key, optionally quoted, with the rest of the line as its value.
KEY_RE = re.compile(
    r"""^(?P<indent>[ ]*)(?P<q>['"]?)(?P<key>[A-Za-z_][A-Za-z0-9_-]*)(?P=q)"""
    r"""\s*:(?:\s+(?P<value>.*))?$"""
)
DOC_SEPARATOR = re.compile(r"^---\s*$")
PR_EVENTS = ("pull_request", "pull_request_target")
FILTER_KEYS = ("paths", "paths-ignore")
# A filter written in flow style, e.g. `pull_request: {paths: [src/**]}`.
# Keys may be quoted (`{"pull_request": {"paths": [...]}}` is the JSON spelling).
FLOW_FILTER_RE = re.compile(r"""(?<![\w-])(paths-ignore|paths)['"]?\s*:""")
FLOW_EVENT_RE = re.compile(r"""(?<![\w-])(pull_request_target|pull_request)['"]?\s*:\s*\{""")


def _strip_inline_comment(value):
    """Drop a YAML inline comment (` #...`) from a value."""
    if value.lstrip().startswith("#"):
        return ""
    index = value.find(" #")
    return (value[:index] if index != -1 else value).strip()


def _flow_mapping_body(value, start):
    """Return the inside of the flow mapping that opens at `value[start]`.

    None when it does not close on this line: the rest is on later lines, which
    the reader does not join.
    """
    depth = 0
    quote = None
    for index in range(start, len(value)):
        char = value[index]
        if quote:
            if char == quote:
                quote = None
        elif char in "'\"":
            quote = char
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return value[start + 1 : index]
    return None


def _scan_on(text):
    """Return (filters, unreadable) for the `on:` block of the workflow `text`.

    `filters` is the set of `event.key` filters on pull request triggers.
    `unreadable` lists, in file order, what the reader could not follow.
    """
    found = set()
    unreadable = []
    seen_on = False
    in_on = False
    child_indent = None
    event = None
    event_indent = None
    for number, raw in enumerate(text.lstrip("\ufeff").splitlines(), 1):
        line = raw.rstrip()
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if DOC_SEPARATOR.match(line):
            in_on, child_indent, event = False, None, None
            continue
        indent = len(line) - len(line.lstrip(" "))
        if event is not None and indent <= event_indent:
            event = None
        if indent == 0:
            in_on = False
        match = KEY_RE.match(line)
        if match is None:
            # A trigger, or a line inside a pull request trigger, that is
            # neither `key:` nor a list item. Other triggers may hold any text
            # (a `workflow_call` input description).
            if in_on and indent > 0 and not line.lstrip().startswith("-"):
                if child_indent is None:
                    child_indent = indent
                if indent == child_indent or event is not None:
                    unreadable.append(f"line {number} `{line.strip()}` is not a `key:` line")
            continue
        key = match.group("key")
        value = _strip_inline_comment(match.group("value") or "")
        if indent == 0:
            in_on = key == "on"
            child_indent = None
            if in_on:
                seen_on = True
                if value.startswith("*"):
                    unreadable.append(
                        f"line {number} `on` takes its value from the anchor `{value}`"
                    )
                if value.startswith("{") and _flow_mapping_body(value, 0) is None:
                    unreadable.append(
                        f"line {number} `on` opens a flow mapping that ends on a later line"
                    )
                for flow in FLOW_EVENT_RE.finditer(value):
                    body = _flow_mapping_body(value, flow.end() - 1)
                    for filt in FLOW_FILTER_RE.finditer(body or ""):
                        found.add(f"{flow.group(1)}.{filt.group(1)}")
            continue
        if not in_on:
            continue
        if child_indent is None:
            child_indent = indent
        if event is None:
            if indent == child_indent and key in PR_EVENTS:
                event, event_indent = key, indent
                if value.startswith("*"):
                    unreadable.append(
                        f"line {number} `{key}` takes its value from the anchor `{value}`"
                    )
                if value.startswith("{") and _flow_mapping_body(value, 0) is None:
                    unreadable.append(
                        f"line {number} `{key}` opens a flow mapping that ends on a later line"
                    )
                for filt in FLOW_FILTER_RE.finditer(value):
                    found.add(f"{key}.{filt.group(1)}")
            continue
        if key in FILTER_KEYS:
            found.add(f"{event}.{key}")
    if not seen_on:
        unreadable.append("no `on:` key at column 0")
    return found, unreadable


def find_pr_path_filters(text):
    """Return the sorted `event.key` filters on pull request triggers in `text`.

    For example `["pull_request.paths"]`. An `on:` written as a scalar or a
    list (`on: [push, pull_request]`) cannot carry a filter.
    """
    return sorted(_scan_on(text)[0])


def find_unreadable_triggers(text):
    """Return what the reader could not follow in the `on:` block of `text`.

    An empty list means `find_pr_path_filters` saw every pull request trigger.
    Anything else means a filter may be there unseen.
    """
    return _scan_on(text)[1]


def load_exceptions(path):
    """Return ({workflow file name: reason}, [errors]) read from `path`.

    Blank lines and lines starting with `#` are ignored. Every other line is a
    workflow file name, whitespace, and a reason. A line with no reason, or a
    name listed twice, is an error.
    """
    exceptions = {}
    errors = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        name, _, reason = stripped.partition(" ")
        reason = reason.strip()
        if not reason:
            errors.append(f"{path}:{number}: exception for `{name}` gives no reason")
        elif name in exceptions:
            errors.append(f"{path}:{number}: `{name}` is listed twice")
        else:
            exceptions[name] = reason
    return exceptions, errors


def find_workflow_files(directory):
    """Return the .yml and .yaml files directly inside `directory`, sorted."""
    return sorted(list(directory.glob("*.yml")) + list(directory.glob("*.yaml")))


def check_directory(directory, exceptions):
    """Return a list of violation strings for the workflows in `directory`."""
    violations = []
    filtered = set()
    for path in find_workflow_files(directory):
        found, unreadable = _scan_on(path.read_text(encoding="utf-8"))
        filters = sorted(found)
        if unreadable:
            violations.append(
                f"{path}: cannot read the `on:` block ({'; '.join(unreadable)}), so a "
                f"pull request path filter may be there unseen -- write `on:` at column "
                f"0 with each trigger and each of its keys on a line of its own"
            )
        if not filters:
            continue
        filtered.add(path.name)
        if path.name not in exceptions:
            violations.append(
                f"{path}: `on.{', on.'.join(filters)}` skips pull requests that change "
                f"other files -- remove the filter, or list `{path.name}` with a reason "
                f"in the exceptions file"
            )
    for name in sorted(set(exceptions) - filtered):
        violations.append(
            f"exception for `{name}` is stale: {directory}/{name} does not exist or has "
            f"no pull request path filter -- remove the entry"
        )
    return violations


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Flag pull request path filters that have no listed reason."
    )
    parser.add_argument(
        "directory",
        type=Path,
        help="Directory to scan for workflow files (e.g. .github/workflows).",
    )
    parser.add_argument(
        "--exceptions",
        type=Path,
        metavar="FILE",
        help="File of `<workflow file name> <reason>` lines that may keep a filter.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON instead of human-readable text.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Emit no output; exit code alone reports the result.",
    )
    args = parser.parse_args(argv)

    if not args.directory.is_dir():
        print(f"{args.directory}: no such directory", file=sys.stderr)
        return 2
    exceptions, violations = {}, []
    if args.exceptions is not None:
        if not args.exceptions.is_file():
            print(f"{args.exceptions}: no such file", file=sys.stderr)
            return 2
        exceptions, violations = load_exceptions(args.exceptions)

    violations.extend(check_directory(args.directory, exceptions))

    if args.json:
        print(json.dumps({"violations": violations}))
        return 1 if violations else 0

    if not args.quiet:
        if violations:
            print(f"❌ {len(violations)} pull request path filter problem(s):")
            for violation in violations:
                print(f"  • {violation}")
            print()
            print("A check whose filter misses a file it reads passes by not running.")
            print("Run the check on every pull request, or give the reason it may not.")
        else:
            print("✅ Every pull request path filter has a listed reason.")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
