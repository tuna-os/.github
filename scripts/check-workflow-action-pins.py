#!/usr/bin/env python3
"""Check that every GitHub Actions workflow pins its references to commit SHAs.

tuna-os/.github#285 (supply-chain hardening): a `uses:` reference that points at
a mutable ref -- a branch (`@main`, `@master`, ...) or a version tag (`@v7.0.1`,
...) -- runs whatever code exists at that ref on the day CI runs. For third-party
actions that means an upstream maintainer (or an attacker who took over the
repo) can change the pinned commit between the PR and the run. For the org's own
reusable actions and workflows it means a push to tuna-os/.github main cascades
into every consumer repo that references it.

The only ref that is safe is an immutable 40-character commit SHA. This script
flags every `uses:` whose ref is anything else, so the org's existing practice of
pinning third-party actions (cde723d) is enforced going forward and the
self-referential internal actions are caught too.

A workflow directory may instead hold an `actions.lock` written by
`gh actions-lock` (https://gh.io/actions-lockfile). The lockfile pins each
`owner/repo@ref` that a workflow uses to a commit SHA, and the runner enforces
that commit. A tag or branch ref is therefore accepted when that workflow's
lockfile entry lists it. Reusable workflow calls
(`owner/repo/.github/workflows/x.yml@ref`) are not covered by a lockfile and
still need a SHA. `gh actions-lock --verify` checks that the lockfile itself is
current and trustworthy; this script only checks coverage.

It is intentionally dependency-free: it scans plain text for `uses:` lines so it
runs on the ubuntu runner without a `pip install`. It does not parse YAML, so it
ignores any `uses:` that lives inside a comment, a string value or a block scalar
(`run: |`). It keeps just enough state across lines to know when it is inside a
block scalar or a flow collection (`{ ... }`, `[ ... ]`). Spellings it cannot
follow -- an empty value, a block scalar, a YAML tag, an alias or anchor, a quoted
scalar that runs onto the next line, an escape sequence in a double-quoted value, a
quoted or escaped key, a quoted key that does not end on its line or holds an
out-of-range escape, a key with an anchor or tag, an explicit `?` key (also inside a
flow collection), or a `uses` key inside a flow collection -- are
violations, so a mutable ref cannot pass by hiding in unseen syntax.

Usage:
    python3 check-workflow-action-pins.py .github/workflows [--json] [--quiet]

Exit code is 0 when every reference is pinned to a SHA or locked, 1 otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

# What may precede a block-context key: list-item, explicit-key and
# explicit-value markers (`- `, `? `, `: `), e.g. `- uses:`, `- ? uses` or
# `: uses:`.
BLOCK_LEAD_RE = re.compile(r"(?P<indent>\s*)(?P<marks>(?:[-?:](?:\s+|$))*)")
# Node properties (`&anchor`, `!tag`) that may precede a key or a collection.
# In a flow collection they cannot hold `,[]{}`.
PROPS_BLOCK_RE = re.compile(r"(?:[&!]\S*\s+)*")
PROPS_FLOW_RE = re.compile(r"(?:[&!][^\s,\[\]{}]*\s+)*")
# A bare or quoted key whose text is `uses`. Whitespace may precede the colon
# (`uses : ref`); the colon may be absent only after an explicit `?`.
BARE_USES_KEY_RE = re.compile(r"uses\s*(?P<colon>:|(?=#)|$)")
DOUBLE_QUOTED_RE = re.compile(r'"(?P<body>(?:[^"\\]|\\.)*)"')
SINGLE_QUOTED_RE = re.compile(r"'(?P<body>(?:[^']|'')*)'")
ESCAPE_RE = re.compile(r"\\(?:x([0-9a-fA-F]{2})|u([0-9a-fA-F]{4})|U([0-9a-fA-F]{8}))")
# The highest Unicode code point; a `\U` escape above it is not a character.
MAX_CODE_POINT = 0x10FFFF
# A line whose value is a flow collection: `- {`, `steps: [`, `- ? {`, `: [`,
# `--- {`, `k: &a {`. `{` or `[` elsewhere on a line is plain text, e.g.
# `echo ${{ x }}`.
FLOW_START_RE = re.compile(
    r"""\s*(?:---\s+)?(?:[-?:]\s+)*"""
    r"""(?:(?:"[^"]*"|'[^']*'|[^\s'"#:{\[&!][^#:]*?)\s*:\s+)?"""
    r"""(?:[&!]\S*\s+)*(?=[{\[])"""
)
# A line that opens a block scalar: `run: |`, `- run: >-`, `- |`, `run: | # note`.
BLOCK_SCALAR_START_RE = re.compile(
    r"""(?P<lead>\s*(?:-\s+)*)"""
    r"""(?P<key>(?:"[^"]*"|'[^']*'|[^\s'"#:{\[&!|>][^#:]*?)\s*:\s+)?"""
    r"""(?:[&!]\S*\s+)*[|>][-+0-9]*\s*(?:#.*)?$"""
)
# An immutable ref is a full 40-character lowercase hex commit SHA.
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
# A Docker image reference is immutable only when pinned to a sha256 digest.
DOCKER_DIGEST_RE = re.compile(r"@sha256:[0-9a-f]{64}$")
# A ref is everything after the `@` in a `uses:` value.
REF_RE = re.compile(r"@(?P<ref>.+)$")
# The lockfile that `gh actions-lock` writes next to the workflows.
LOCKFILE_NAME = "actions.lock"
# A workflow key in the lockfile's `workflows:` map, e.g.
# `    '.github/workflows/ci.yml':` or `    '.github/workflows/ci.yml': []`.
LOCK_WORKFLOW_RE = re.compile(r"""^\s+(['"]?)(?P<path>[^'"]+)\1:\s*(?:\[\])?\s*$""")
# A dependency listed under a workflow key, e.g. `        - 'actions/checkout@v7.0.1'`.
LOCK_DEP_RE = re.compile(r"""^\s+-\s+(['"]?)(?P<dep>[^'"]+)\1\s*$""")


def _strip_inline_comment(value):
    """Drop a YAML inline comment from a `uses:` value.

    The reference ends before the first ` #`; anything after is a human note
    (e.g. `# v7.0.1`), not part of the ref. A value that starts with `#` has no
    reference at all.
    """
    if value.lstrip().startswith("#"):
        return ""
    hash_index = value.find(" #")
    return value[:hash_index] if hash_index != -1 else value


def _unreadable_uses(detail):
    """Return a fail-closed violation for a `uses:` spelling the reader cannot follow.

    The reader only follows `uses: <ref>` on one line; anything else may hide
    a mutable ref on an unseen line, so it is a violation rather than a skip.
    """
    return (
        f"{detail} -- this reader cannot follow that spelling; write the reference "
        f"as `uses: owner/repo@<sha>` on one line"
    )


def _extract_ref(value):
    """Return the ref part of a `uses:` value, or None if it is unpinned-by-form.

    A relative reference (`./.github/workflows/reusable-lint.yml`) has no `@` and
    is always pinned to the current tree, so it is not a violation. A value that
    ends with `@` has an empty ref, which is never a SHA and so is a violation.
    """
    if "@" not in value:
        return None
    match = REF_RE.search(value)
    return match.group("ref") if match is not None else ""


def _lock_key(value):
    """Return the lockfile key (`owner/repo@ref`) for a `uses:` value, or None.

    A lockfile records actions by repository, so a subdirectory action such as
    `github/codeql-action/upload-sarif@v4` is locked as `github/codeql-action@v4`.
    Owner and repository names are case-insensitive; refs are not. A reusable
    workflow call has no lockfile entry, so it gets no key.
    """
    name, _, ref = value.strip().rpartition("@")
    parts = name.split("/")
    if len(parts) < 2 or "/.github/workflows/" in f"/{name}":
        return None
    return f"{parts[0]}/{parts[1]}".lower() + "@" + ref


def load_lockfile(directory):
    """Return {workflow file name: set of locked `owner/repo@ref`} for a directory.

    Reads `directory/actions.lock`, if present, and returns an empty mapping
    otherwise. Only the top-level `workflows:` map is read; it lists, per
    workflow, every action reference that the lockfile pins.
    """
    lockfile = Path(directory) / LOCKFILE_NAME
    if not lockfile.is_file():
        return {}
    locked = {}
    current = None
    in_workflows = False
    for line in lockfile.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line[0].isspace():
            in_workflows = line.rstrip() == "workflows:"
            current = None
            continue
        if not in_workflows:
            continue
        dep = LOCK_DEP_RE.match(line)
        if dep is not None:
            if current is not None:
                key = _lock_key(dep.group("dep"))
                if key is not None:
                    current.add(key)
            continue
        workflow = LOCK_WORKFLOW_RE.match(line)
        if workflow is not None:
            current = locked.setdefault(Path(workflow.group("path")).name, set())
    return locked


def check_uses_value(value, self_repo=None, locked=frozenset()):
    """Return a violation string for one `uses:` value, or None if pinned.

    A reference into `self_repo` (the repository being checked, e.g.
    `tuna-os/.github/.github/actions/count-ratchet@main` inside tuna-os/.github) is
    exempt: it resolves to the same tree whose workflows are being run, so a
    SHA pin adds no trust boundary and only lets the reference go stale.

    `locked` holds the `owner/repo@ref` keys that this workflow's lockfile
    entry pins; a tag or branch reference listed there is compliant.

    A value the line reader cannot follow -- empty, a block scalar (`|`, `>`
    with `-`/`+` modifiers), a YAML tag (`!...`), an alias or anchor (`*a`,
    `&a`), a quoted scalar with no closing quote, or a double-quoted scalar
    with a backslash escape (`\\x40` decodes to `@`) -- is a violation: the
    reference may sit on an unseen line or be spelled in a form the reader does
    not decode.
    """
    value = _strip_inline_comment(value).strip()
    if not value:
        return _unreadable_uses("`uses:` has no value on its line")
    if value.startswith("!"):
        return _unreadable_uses(f"uses value `{value}` carries a YAML tag")
    if value[0] in ">|":
        return _unreadable_uses(f"uses value `{value}` is a block scalar")
    if value[0] in "*&":
        return _unreadable_uses(f"uses value `{value}` is a YAML alias or anchor")
    if value[0] in "\"'":
        if len(value) < 2 or value[-1] != value[0]:
            return _unreadable_uses(
                f"uses value `{value}` is a quoted scalar that continues on the next line"
            )
        if value[0] == '"' and "\\" in value:
            return _unreadable_uses(
                f"uses value `{value}` has an escape sequence in double quotes "
                f"(`\\x40` is `@`)"
            )
        value = value[1:-1]
    if value.strip().startswith("docker://"):
        if DOCKER_DIGEST_RE.search(value.strip()):
            return None
        return (
            f"uses reference `{value.strip()}` is not pinned to an image digest -- "
            f"use `@sha256:` followed by 64 hex characters"
        )
    ref = _extract_ref(value)
    if ref is None:
        return None
    if SHA_RE.match(ref):
        return None
    if self_repo and value.strip().lower().startswith(self_repo.lower() + "/"):
        return None
    if _lock_key(value) in locked:
        return None
    return (
        f"uses reference `{value.strip()}` is pinned to mutable ref `@{ref}` -- "
        f"use a 40-character commit SHA or lock it with `gh actions-lock`"
    )


class _LineState:
    """What the line reader remembers between lines of one workflow file."""

    def __init__(self):
        # Nesting depth of the open flow collection, 0 outside one.
        self.depth = 0
        # The quote character of a quoted scalar left open inside a flow collection.
        self.quote = ""
        # True when the next token in a flow collection is a mapping key.
        self.expect_key = False
        # True after a `?` marker that begins an explicit key in a flow collection.
        self.explicit = False
        # Indent of the key that opened the current block scalar, else None.
        self.block_indent = None


class _UnreadableKey(Exception):
    """A key at key position that the reader cannot decode or does not see end."""


def _decode_escape(match):
    """Return the character that a `\\x`, `\\u` or `\\U` escape in a key spells."""
    code_point = int("".join(match.groups("")), 16)
    if code_point > MAX_CODE_POINT:
        raise _UnreadableKey("a quoted key with an out-of-range escape")
    return chr(code_point)


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _read_uses_key(text, flow=False, explicit=False):
    """Read a key at the start of `text`; return its parts if it spells `uses`.

    Returns `(has_properties, quoted, rest)`, where `rest` is the text after the
    colon, or None when the key is not `uses`. A quoted key counts after its
    escapes (`\\u0065`) are decoded. Raises `_UnreadableKey` for a quoted key that
    does not end on this line (`"u\\` folded onto the next line) or that holds an
    escape past U+10FFFF.
    """
    props = (PROPS_FLOW_RE if flow else PROPS_BLOCK_RE).match(text)
    has_properties = bool(props.group())
    text = text[props.end():]
    if text[:1] in ("'", '"'):
        quoted = DOUBLE_QUOTED_RE.match(text) if text[0] == '"' else SINGLE_QUOTED_RE.match(text)
        if quoted is None:
            raise _UnreadableKey("a quoted key that does not end on its line")
        body = quoted.group("body")
        if text[0] == '"':
            body = ESCAPE_RE.sub(_decode_escape, body)
        if body != "uses":
            return None
        after = text[quoted.end():].lstrip()
        if not after.startswith(":") and not explicit:
            return None
        return has_properties, True, after[1:]
    bare = BARE_USES_KEY_RE.match(text)
    if bare is None or (not bare.group("colon") and not explicit):
        return None
    return has_properties, False, text[bare.end():]


def _scan_flow(text, state):
    """Walk `text` inside an open flow collection; return a violation or None.

    The collection may have opened on an earlier line. A `uses` key in key
    position (after `{`, `[` or `,`) is a violation; text inside quotes and
    comments is skipped. State is updated, so the scan resumes on the next line.
    The scan runs on to the end of the collection after a violation, so that the
    lines after it are not read as if they were still inside it.
    """
    violation = None
    i = 0
    while i < len(text) and state.depth > 0:
        char = text[i]
        if state.quote:
            if char == "\\" and state.quote == '"':
                i += 1
            elif char == state.quote:
                if state.quote == "'" and text[i + 1:i + 2] == "'":
                    i += 1
                else:
                    state.quote = ""
        elif char == "#" and (i == 0 or text[i - 1].isspace()):
            break
        elif not char.isspace():
            if state.expect_key and char == "?" and not text[i + 1:i + 2].strip():
                # An explicit-key marker: the key follows, here or on a later line.
                state.explicit = True
                i += 1
                continue
            if state.expect_key:
                try:
                    key = _read_uses_key(text[i:], flow=True, explicit=state.explicit)
                except _UnreadableKey as error:
                    violation = _unreadable_uses(str(error))
                else:
                    if key is not None:
                        violation = _unreadable_uses("`uses` key inside a flow mapping")
            state.explicit = False
            state.expect_key = char in "{[,"
            if char in "{[":
                state.depth += 1
            elif char in "}]":
                state.depth -= 1
            elif char in "\"'":
                state.quote = char
        i += 1
    return violation


def _check_block_line(line, self_repo, locked, state):
    """Check one line that is not inside a flow collection or block scalar."""
    lead = BLOCK_LEAD_RE.match(line)
    rest = line[lead.end():]
    if "?" in lead.group("marks") and (not rest.strip() or rest.lstrip().startswith("#")):
        return _unreadable_uses("an explicit `?` key whose key is on a later line")
    try:
        key = _read_uses_key(rest, explicit="?" in lead.group("marks"))
    except _UnreadableKey as error:
        return _unreadable_uses(str(error))
    if key is not None:
        has_properties, quoted, value = key
        if "?" in lead.group("marks"):
            return _unreadable_uses("`uses` is written as an explicit `?` key")
        if quoted:
            return _unreadable_uses("quoted or escaped `uses` key")
        if has_properties:
            return _unreadable_uses("`uses` key carries a YAML anchor or tag")
        return check_uses_value(value, self_repo, locked)
    flow = FLOW_START_RE.match(line)
    if flow is not None:
        state.depth = 1
        state.expect_key = True
        return _scan_flow(line[flow.end() + 1:], state)
    return None


def check_line(line, self_repo=None, locked=frozenset(), state=None):
    """Return a violation string for one workflow line, or None.

    Pass the same `state` for each line of a file so that a flow collection or
    block scalar that spans lines is followed. Without it, the line is read as
    if it began outside both.
    """
    if state is None:
        state = _LineState()
    if state.block_indent is not None:
        # Block scalar content is a string, whatever it looks like.
        if not line.strip() or _indent(line) > state.block_indent:
            return None
        state.block_indent = None
    if state.depth > 0:
        return _scan_flow(line, state)
    # Skip comment lines outright; a `uses:` inside a comment is not a real ref.
    if line.lstrip().startswith("#"):
        return None
    violation = _check_block_line(line, self_repo, locked, state)
    scalar = BLOCK_SCALAR_START_RE.fullmatch(line) if state.depth == 0 else None
    if scalar is not None:
        lead = scalar.group("lead")
        state.block_indent = len(lead) if scalar.group("key") else len(lead.rstrip()) - 1
    return violation


def check_lines(lines, self_repo=None, locked=frozenset()):
    """Return the violation strings for the lines of one workflow file."""
    state = _LineState()
    violations = []
    for line in lines:
        violation = check_line(line, self_repo, locked, state)
        if violation is not None:
            violations.append(violation)
    return violations


def check_file(path, self_repo=None):
    """Return a list of violation strings for one workflow file.

    References that the `actions.lock` beside the file pins for this workflow
    are accepted.
    """
    locked = load_lockfile(path.parent).get(path.name, frozenset())
    lines = path.read_text(encoding="utf-8").splitlines()
    return check_lines(lines, self_repo, locked)


def find_workflow_files(directory):
    """Return the .yml and .yaml files directly inside `directory`, sorted."""
    return sorted(list(directory.glob("*.yml")) + list(directory.glob("*.yaml")))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Flag GitHub Actions references that are not pinned to a commit SHA "
            "or locked in actions.lock."
        )
    )
    parser.add_argument(
        "directory",
        type=Path,
        help="Directory to scan for workflow files (e.g. .github/workflows).",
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
    parser.add_argument(
        "--self-repo",
        metavar="OWNER/REPO",
        help="Exempt references into this repository (the one being checked).",
    )
    args = parser.parse_args(argv)

    if not args.directory.is_dir():
        print(f"{args.directory}: no such directory", file=sys.stderr)
        return 2

    violations = []
    for path in find_workflow_files(args.directory):
        violations.extend(check_file(path, args.self_repo))

    if args.json:
        print(json.dumps({"violations": violations}))
        return 1 if violations else 0

    if not args.quiet:
        if violations:
            print(
                "❌ {} GitHub Actions reference(s) not pinned to a commit SHA or locked:".format(
                    len(violations)
                )
            )
            for violation in violations:
                print(f"  • {violation}")
            print()
            print("Pin each reference to the immutable 40-character SHA of the commit")
            print("you want to run, e.g.:")
            print("  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1")
            print("or run `gh actions-lock` to lock action references in actions.lock.")
        else:
            print("✅ All GitHub Actions references are pinned to commit SHAs or locked.")

    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
