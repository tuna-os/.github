#!/usr/bin/env python3
"""Check that a pull request body does not close an issue it only resolves in part.

tuna-os/.github#423: a PR that lands one half of a two-half fix, and writes
`Fixes #N`, closes the issue on merge. The other half is then never worked.
This is the check for the hive-open-pr relay (option A on #423). It fails a line
that has a closing keyword (Close, Closes, Closed, Fix, Fixes, Fixed, Resolve,
Resolves, Resolved; any case) followed by `#N` or `owner/repo#N` when either:

  (a) the same line contains `needs-human`, or
  (b) issue N has the label `hive/workflows-lane` and no changed file is under
      `.github/workflows/`.

`Refs #N` and `Part of #N` lines never fail.

Usage:
    python3 check-closing-keywords.py --body body.md \
        --changed-files files.txt --issue-labels labels.json

`--issue-labels` is a JSON map from issue number to a list of label names. For a
cross-repo reference the key `owner/repo#N` is tried first, then `N`.

Exit code is 0 when no line fails, 1 on a failing line, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

CLOSING_RE = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+"
    r"(?P<ref>(?:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)?#(?P<num>\d+))",
    re.IGNORECASE,
)
WORKFLOWS_LANE = "hive/workflows-lane"
WORKFLOWS_PREFIX = ".github/workflows/"


def labels_for(ref: str, num: str, issue_labels: dict) -> list[str]:
    for key in (ref, num, f"#{num}"):
        if key in issue_labels:
            return list(issue_labels[key])
    return []


def check(body: str, changed_files: list[str], issue_labels: dict) -> list[str]:
    """Return one message per offending line."""
    touches_workflows = any(f.strip().startswith(WORKFLOWS_PREFIX) for f in changed_files)
    problems = []
    for lineno, line in enumerate(body.splitlines(), 1):
        for m in CLOSING_RE.finditer(line):
            ref, num = m.group("ref"), m.group("num")
            if "needs-human" in line:
                why = "the line says needs-human, so the PR resolves only part of it"
            elif WORKFLOWS_LANE in labels_for(ref, num, issue_labels) and not touches_workflows:
                why = (
                    f"{ref} has the {WORKFLOWS_LANE} label "
                    f"and this PR changes nothing under {WORKFLOWS_PREFIX}"
                )
            else:
                continue
            problems.append(
                f"line {lineno}: `{m.group(0)}` would close the issue, but {why}. "
                f"Write `Part of {ref}` or `Refs {ref}` instead."
            )
    return problems


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--body", required=True, help="file with the PR body")
    ap.add_argument("--changed-files", required=True, help="file with one changed path per line")
    ap.add_argument("--issue-labels", required=True, help="JSON map of issue number to label names")
    args = ap.parse_args(argv)
    try:
        body = Path(args.body).read_text(encoding="utf-8")
        files = Path(args.changed_files).read_text(encoding="utf-8").splitlines()
        labels = json.loads(Path(args.issue_labels).read_text(encoding="utf-8"))
        if not isinstance(labels, dict):
            raise ValueError("--issue-labels must hold a JSON object")
    except (OSError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    problems = check(body, files, labels)
    for p in problems:
        print(p)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
