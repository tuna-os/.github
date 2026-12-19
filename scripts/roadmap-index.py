#!/usr/bin/env python3
"""Regenerate the org-wide ROADMAP-INDEX.md table from live GitHub data.

The inventory in ``ROADMAP-INDEX.md`` is a point-in-time snapshot of which
``tuna-os`` repositories carry a ``ROADMAP.md`` on their default branch. It was
tracked by hand, and it drifted: the real active repo count grew from 37 to 40
between two verification passes and nobody noticed because the table only ever
re-checked the repos it already listed (tuna-os/.github#110, tunaos#1295,
tunaos#1361).

This script re-derives the table from the GitHub API and rewrites the table
region of the document in place, so a scheduled workflow can open a PR whenever
the committed table has gone stale instead of letting it rot.

It deliberately mirrors the regeneration block documented inside
ROADMAP-INDEX.md, including its one load-bearing detail: a repository is judged
to "have a roadmap" by the *exit status* of the ``gh api`` contents request,
not by whether a ``--jq`` filter captured a non-empty string. On a 404 ``gh
api`` prints the raw JSON error body to stdout *past* a ``--jq`` filter, so a
string-emptiness test produces a false "has a roadmap" positive.

The script touches only the data-derived parts of the document:

* the ``**Last verified:**`` date,
* the ``## Coverage: X / Y active repos`` count,
* the ``| Repo | Default branch | ROADMAP.md? |`` table itself, and
* the generated "Status findings" section.

Everything else in the file (scope note, scope correction, the prose explaining
each repo that lacks a roadmap, the notes, the "Related" links) is human
maintained and is left untouched.

The status check is the report-only gate accepted on tuna-os/remora#219
(tuna-os/.github#421). For every repository that has a ``ROADMAP.md`` on its
default branch it reports:

* a table row that cites a same-repository ``#N`` whose issue state contradicts
  the row's status (a closed issue on a row that is not complete, or an open
  issue on a row marked complete),
* a "Current Quarter" heading that names a quarter that has ended, and
* a "Last updated" date more than 90 days old.

Findings go to the GitHub Actions job summary (``$GITHUB_STEP_SUMMARY``) and to
the generated section of ``ROADMAP-INDEX.md``. They never affect the exit code:
a finding is not an error, and this script is not a per-repository CI gate.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import re
import subprocess
import sys
from datetime import date, datetime, timezone
from typing import Callable, Iterable, NamedTuple, Optional, Sequence, Tuple

ORG = "tuna-os"
INDEX_FILE = "ROADMAP-INDEX.md"

TABLE_HEADER = "| Repo | Default branch | ROADMAP.md? |"
TABLE_SEP = "|---|---|---|"
YES = "✅"
NO = "❌"

# A row is (repo, default_branch, has_roadmap).
Row = Tuple[str, str, bool]


class Finding(NamedTuple):
    """One report-only ROADMAP status finding."""

    repo: str
    kind: str
    detail: str

    def markdown(self) -> str:
        return f"- **{self.repo}** ({self.kind}): {self.detail}"

LAST_VERIFIED_RE = re.compile(r"\*\*Last verified\*\*: \d{4}-\d{2}-\d{2}")
COVERAGE_HEADING_RE = re.compile(r"^## Coverage: \d+ / \d+ active repos$", re.MULTILINE)

STATUS_HEADING = "## Status findings (report-only)"
STATUS_BEGIN = "<!-- BEGIN GENERATED ROADMAP STATUS -->"
STATUS_END = "<!-- END GENERATED ROADMAP STATUS -->"
STATUS_SECTION_RE = re.compile(
    re.escape(STATUS_BEGIN) + r"\n?.*?\n?" + re.escape(STATUS_END),
    re.DOTALL,
)
STALE_AFTER_DAYS = 90

# A bare ``#N`` is a reference to an issue in the repository whose ROADMAP.md
# is being read. The lookbehind keeps ``tunaOS#2083``, ``owner/repo#1`` and URL
# anchors from being mistaken for same-repository issue references.
ISSUE_REF_RE = re.compile(r"(?<![\w/])#(\d+)\b")

# Status cells are free prose, so classify only the leading status marker.
# "Dropped", "retired" and "superseded" are terminal states rather than
# completed work; a closed issue on those rows is consistent, not drift.
# Anything that does not start with a known marker is "unknown" and left alone,
# because prose later in a cell (for example "a run failed") describes the work
# rather than its status.
COMPLETE_STATUS_RE = re.compile(
    r"^(?:done|complete|completed|closed|met|shipped|landed|merged|released|"
    r"published|resolved|implemented|indexed)\b",
    re.IGNORECASE,
)
TERMINAL_STATUS_RE = re.compile(
    r"^(?:dropped|not\s+planned|retired|superseded|cancelled|canceled|"
    r"abandoned|out\s+of\s+scope|wontfix|won't\s+fix)\b",
    re.IGNORECASE,
)
INCOMPLETE_STATUS_RE = re.compile(
    r"^(?:open|opened|reopened|in[\s-]?progress|in\s+part|partial|"
    r"not\s+started|not\s+demonstrated|not\s+written|"
    r"not\s+(?:merged|done|complete|closed|released|published|shipped|landed)|"
    r"blocked|carried\s+forward|unowned|pending|planned|active|ongoing|"
    r"undecided|broken|failing|failed|red|todo|to\s+do|unmet|draft|needs?|"
    r"wip|verification)\b",
    re.IGNORECASE,
)
STATUS_PREFIX_RE = re.compile(r"^[\s\W_]+")

LAST_UPDATED_RE = re.compile(
    r"last\s+updated[^\d\n]{0,20}(\d{4})-(\d{2})-(\d{2})",
    re.IGNORECASE,
)
CURRENT_QUARTER_HEADING_RE = re.compile(
    r"^#{1,6}\s+.*\bcurrent\s+quarter\b",
    re.IGNORECASE,
)
QUARTER_RE = re.compile(
    r"\b(20\d{2})\s*[- ]?Q([1-4])\b|\bQ([1-4])\s*[- ]?(20\d{2})\b",
    re.IGNORECASE,
)
TABLE_SEPARATOR_RE = re.compile(
    r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$"
)


# --------------------------------------------------------------------------- #
# Network layer — thin wrappers around `gh`. All of it is injectable so the
# pure document logic can be unit-tested without touching the network.
# --------------------------------------------------------------------------- #

def _gh(args: Sequence[str], env: Optional[dict] = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["gh", *args],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


def active_repos(org: str = ORG, env: Optional[dict] = None) -> list[str]:
    """Names of every active (non-archived) repo in the org, sorted.

    Mirrors ``gh repo list <org> --limit 200 --json name,isArchived --jq
    '.[] | select(.isArchived==false) | .name' | sort``.
    """
    proc = _gh(
        ["repo", "list", org, "--limit", "200", "--json", "name,isArchived"],
        env=env,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"gh repo list failed (exit {proc.returncode})")
    data = json.loads(proc.stdout)
    return sorted(item["name"] for item in data if not item.get("isArchived", False))


def default_branch(repo: str, env: Optional[dict] = None) -> Optional[str]:
    """Default branch for a repo, or None if the repo cannot be read."""
    proc = _gh(["api", f"repos/{ORG}/{repo}", "--jq", ".default_branch"], env=env)
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() or None


def has_roadmap(repo: str, branch: str, env: Optional[dict] = None) -> bool:
    """True iff ``repo`` has ROADMAP.md on ``branch``.

    Decided by the exit status of the contents request, never by parsing its
    stdout — see the module docstring for why a string test is wrong.
    """
    proc = _gh(
        ["api", f"repos/{ORG}/{repo}/contents/ROADMAP.md?ref={branch}"],
        env=env,
    )
    return proc.returncode == 0


def roadmap_text(repo: str, branch: str, env: Optional[dict] = None) -> Optional[str]:
    """Contents of ``repo``'s ROADMAP.md on ``branch``, or None if unreadable.

    Uses the same contents endpoint as :func:`has_roadmap`; the base64 body is
    decoded here because the status checks need the document text.
    """
    proc = _gh(
        ["api", f"repos/{ORG}/{repo}/contents/ROADMAP.md?ref={branch}", "--jq", ".content"],
        env=env,
    )
    if proc.returncode != 0:
        return None
    try:
        return base64.b64decode(proc.stdout).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        return None


def issue_state(repo: str, number: int, env: Optional[dict] = None) -> Optional[str]:
    """``"open"``/``"closed"`` for a same-repo issue, or None.

    Pull requests share the issues API but are not issues, so a reference to
    one is skipped rather than compared with a row's status. A 404 (issue does
    not exist, or the repo has issues disabled) is also skipped: this is a
    report-only check and must not turn a missing reference into a failure.
    """
    proc = _gh(
        [
            "api",
            f"repos/{ORG}/{repo}/issues/{number}",
            "--jq",
            '.state + "\\t" + (has("pull_request") | tostring)',
        ],
        env=env,
    )
    if proc.returncode != 0:
        return None
    state, _, is_pr = proc.stdout.strip().partition("\t")
    if is_pr == "true":
        return None
    return state or None


def issue_state_lookup(env: Optional[dict] = None) -> Callable[[str, int], Optional[str]]:
    """Return a cached ``(repo, number) -> state`` lookup for one run."""
    cache: dict[Tuple[str, int], Optional[str]] = {}

    def lookup(repo: str, number: int) -> Optional[str]:
        key = (repo, number)
        if key not in cache:
            cache[key] = issue_state(repo, number, env)
        return cache[key]

    return lookup


def collect_rows(
    org: str = ORG,
    env: Optional[dict] = None,
    active: Optional[Callable[[], list[str]]] = None,
    branch_of: Optional[Callable[[str], Optional[str]]] = None,
    roadmap_of: Optional[Callable[[str, str], bool]] = None,
) -> list[Row]:
    """Build the ``(repo, branch, has_roadmap)`` rows for every active repo.

    The three callables let the network layer be swapped for a stub in tests;
    when omitted the real ``gh``-backed functions are used.
    """
    env = env if env is not None else dict(os.environ)
    names = active() if active is not None else active_repos(org, env)
    branch_of = branch_of if branch_of is not None else default_branch
    roadmap_of = roadmap_of if roadmap_of is not None else has_roadmap

    rows: list[Row] = []
    for name in names:
        branch = branch_of(name, env)
        if branch is None:
            # Repo vanished or is unreadable between the list call and this
            # lookup; skip it rather than emitting a bogus row.
            continue
        rows.append((name, branch, roadmap_of(name, branch, env)))
    return rows


# --------------------------------------------------------------------------- #
# Pure document logic — the part that is unit-tested.
# --------------------------------------------------------------------------- #

def coverage_count(rows: Iterable[Row]) -> Tuple[int, int]:
    """Return ``(repos_with_roadmap, total_active_repos)``."""
    rows = list(rows)
    total = len(rows)
    with_roadmap = sum(1 for _, _, has in rows if has)
    return with_roadmap, total


def render_table(rows: Iterable[Row]) -> str:
    """Render the markdown table (header, separator, one row per repo)."""
    rows = list(rows)
    out = [TABLE_HEADER, TABLE_SEP]
    for name, branch, has in rows:
        cell = YES if has else NO
        out.append(f"| {name} | {branch} | {cell} |")
    return "\n".join(out)


def _replace_table_region(text: str, rows: Sequence[Row]) -> str:
    """Replace the ``| Repo | ... |`` table block with freshly rendered rows.

    The block starts at the header row and runs through the last consecutive
    ``|``-prefixed data row. Everything before and after (including the blank
    line and the following ``##`` section) is preserved verbatim.
    """
    lines = text.split("\n")
    start = next(
        (i for i, line in enumerate(lines) if line == TABLE_HEADER),
        None,
    )
    if start is None:
        # No existing table to replace; append a fresh one at the end.
        rendered = render_table(rows).split("\n")
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(rendered)
        return "\n".join(lines)

    # Header, separator, then every consecutive data row.
    end = start + 1
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    # ``end`` now points at the first non-table line (usually a blank line).
    new_lines = lines[:start] + render_table(rows).split("\n") + lines[end:]
    return "\n".join(new_lines)


def _split_table_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _is_table_separator(line: str) -> bool:
    return bool(TABLE_SEPARATOR_RE.match(line))


def iter_tables(text: str) -> Iterable[Tuple[list[str], list[list[str]]]]:
    """Yield ``(header_cells, data_rows)`` for each markdown table in ``text``."""
    lines = text.splitlines()
    i = 0
    while i + 1 < len(lines):
        if lines[i].lstrip().startswith("|") and _is_table_separator(lines[i + 1]):
            header = _split_table_row(lines[i])
            rows: list[list[str]] = []
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                rows.append(_split_table_row(lines[j]))
                j += 1
            yield header, rows
            i = j
        else:
            i += 1


def status_column(header: Sequence[str]) -> Optional[int]:
    """Index of the column that names a row's status, if the table has one."""
    for i, cell in enumerate(header):
        if re.search(r"\b(?:status|state)\b", cell, re.IGNORECASE):
            return i
    return None


def classify_status(status: str) -> str:
    """Return ``complete``, ``terminal``, ``incomplete`` or ``unknown``.

    The status marker leads the cell in the roadmap tables that use one
    (``✅ Done``, ``🟡 In progress``, ``⬜ Not started``). Classification is
    anchored there so a row whose *prose* mentions a merged PR or a failed run
    is not mistaken for its current state.
    """
    lead = STATUS_PREFIX_RE.sub("", status)
    if not lead:
        return "unknown"
    if COMPLETE_STATUS_RE.match(lead):
        return "complete"
    if TERMINAL_STATUS_RE.match(lead):
        return "terminal"
    if INCOMPLETE_STATUS_RE.match(lead):
        return "incomplete"
    return "unknown"


def row_issue_refs(cells: Sequence[str]) -> list[int]:
    """Same-repository ``#N`` references in a table row, in order."""
    refs: list[int] = []
    for cell in cells:
        for match in ISSUE_REF_RE.finditer(cell):
            refs.append(int(match.group(1)))
    return list(dict.fromkeys(refs))


def _row_label(header: Sequence[str], cells: Sequence[str]) -> str:
    lowered = [re.sub(r"[^a-z ]", "", cell.lower()).strip() for cell in header]
    for wanted in ("item", "goal", "outcome", "step", "area", "gate", "variant"):
        if wanted in lowered:
            idx = lowered.index(wanted)
            if idx < len(cells) and cells[idx]:
                label = cells[idx]
                break
    else:
        label = next((cell for cell in cells if cell), "")
    label = " ".join(label.split())
    return label if len(label) <= 80 else label[:77] + "..."


def _one_line(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= 120 else text[:117] + "..."


def issue_state_findings(
    repo: str,
    text: str,
    state_of: Callable[[str, int], Optional[str]],
) -> list[Finding]:
    """Rows whose cited same-repo issue state contradicts their status."""
    findings: list[Finding] = []
    for header, rows in iter_tables(text):
        idx = status_column(header)
        if idx is None:
            continue
        for cells in rows:
            if idx >= len(cells):
                continue
            state = classify_status(cells[idx])
            if state in {"unknown", "terminal"}:
                continue
            refs = row_issue_refs(cells)
            if not refs:
                continue
            label = _row_label(header, cells)
            status = _one_line(cells[idx])
            for number in refs:
                issue = state_of(repo, number)
                if issue == "closed" and state != "complete":
                    findings.append(Finding(
                        repo,
                        "issue-state",
                        f"`{label}` cites #{number} but the issue is closed while "
                        f"the row status is not complete: {status}",
                    ))
                elif issue == "open" and state == "complete":
                    findings.append(Finding(
                        repo,
                        "issue-state",
                        f"`{label}` cites #{number} but the issue is open while "
                        f"the row is marked complete: {status}",
                    ))
    return findings


def _quarter_end(year: int, quarter: int) -> date:
    month = quarter * 3
    day = 31 if month in (3, 12) else 30
    return date(year, month, day)


def current_quarter_findings(repo: str, text: str, today: date) -> list[Finding]:
    """A "Current Quarter" heading that names a quarter that has ended."""
    findings: list[Finding] = []
    for line in text.splitlines():
        if not CURRENT_QUARTER_HEADING_RE.match(line):
            continue
        match = QUARTER_RE.search(line)
        if not match:
            continue
        year = int(match.group(1) or match.group(4))
        quarter = int(match.group(2) or match.group(3))
        if today > _quarter_end(year, quarter):
            heading = line.lstrip("#").strip()
            findings.append(Finding(
                repo,
                "current-quarter",
                f"`{heading}` names a quarter that ended on "
                f"{_quarter_end(year, quarter).isoformat()}",
            ))
    return findings


def last_updated_findings(repo: str, text: str, today: date) -> list[Finding]:
    """A "Last updated" date more than ``STALE_AFTER_DAYS`` days old."""
    match = LAST_UPDATED_RE.search(text)
    if not match:
        return []
    try:
        updated = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return []
    age = (today - updated).days
    if age <= STALE_AFTER_DAYS:
        return []
    return [Finding(
        repo,
        "last-updated",
        f"`Last updated` is {updated.isoformat()}, {age} days before "
        f"{today.isoformat()} (more than {STALE_AFTER_DAYS} days)",
    )]


def check_roadmap(
    repo: str,
    text: str,
    state_of: Callable[[str, int], Optional[str]],
    today: date,
) -> list[Finding]:
    """All three accepted report-only checks for one roadmap document."""
    return [
        *issue_state_findings(repo, text, state_of),
        *current_quarter_findings(repo, text, today),
        *last_updated_findings(repo, text, today),
    ]


def collect_status_findings(
    rows: Sequence[Row],
    env: Optional[dict] = None,
    text_of: Optional[Callable[[str, str, Optional[dict]], Optional[str]]] = None,
    state_of: Optional[Callable[[str, int], Optional[str]]] = None,
    today: Optional[date] = None,
) -> list[Finding]:
    """Run the report-only status checks over every roadmap in ``rows``."""
    env = env if env is not None else dict(os.environ)
    text_of = text_of if text_of is not None else roadmap_text
    state_of = state_of if state_of is not None else issue_state_lookup(env)
    today = today if today is not None else datetime.now(timezone.utc).date()

    findings: list[Finding] = []
    for repo, branch, has in rows:
        if not has:
            continue
        text = text_of(repo, branch, env)
        if text is None:
            continue
        findings.extend(check_roadmap(repo, text, state_of, today))
    return sorted(findings, key=lambda f: (f.repo, f.kind, f.detail))


def render_status_markdown(findings: Sequence[Finding]) -> str:
    """Render the report-only findings for the job summary and the index."""
    lines = [
        STATUS_HEADING,
        "",
        "Report-only checks accepted on tuna-os/remora#219 "
        "(tuna-os/.github#421). Findings never fail a workflow.",
        "",
    ]
    if not findings:
        lines.append("No ROADMAP status drift found.")
    else:
        lines.extend(finding.markdown() for finding in findings)
    return "\n".join(lines)


def apply_status_section(text: str, findings: Sequence[Finding]) -> str:
    """Insert or replace the generated status section in ``ROADMAP-INDEX.md``."""
    block = f"{STATUS_BEGIN}\n{render_status_markdown(findings)}\n{STATUS_END}"
    if STATUS_SECTION_RE.search(text):
        return STATUS_SECTION_RE.sub(lambda _: block, text, count=1)

    lines = text.split("\n")
    related = next(
        (i for i, line in enumerate(lines) if line.startswith("## Related")),
        None,
    )
    if related is None:
        if lines and lines[-1] != "":
            lines.append("")
        lines.extend(block.split("\n"))
        return "\n".join(lines)

    before = lines[:related]
    while before and before[-1] == "":
        before.pop()
    return "\n".join([*before, "", block, "", *lines[related:]])


def write_step_summary(markdown: str, env: Optional[dict] = None) -> None:
    """Append ``markdown`` to ``$GITHUB_STEP_SUMMARY`` when it is set.

    The weekly workflow needs no extra step for this: GitHub sets the variable
    for every step, and the script writes the report itself. A local run with
    no variable simply prints the findings to stdout instead.
    """
    env = env if env is not None else os.environ
    path = env.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    try:
        needs_break = os.path.exists(path) and os.path.getsize(path) > 0
        with open(path, "a", encoding="utf-8") as fh:
            if needs_break:
                fh.write("\n")
            fh.write(markdown.rstrip("\n") + "\n")
    except OSError as exc:
        # Report-only: a summary write problem must not fail the refresh.
        sys.stderr.write(f"warning: could not write job summary: {exc}\n")


def apply_updates(
    text: str,
    rows: Sequence[Row],
    today: date,
    findings: Optional[Sequence[Finding]] = None,
) -> str:
    """Return ``text`` with the date, count, table and status section refreshed.

    ``findings=None`` leaves the status section untouched, which keeps the
    table-only callers (and their tests) independent of the status check.
    """
    with_roadmap, total = coverage_count(rows)
    date_str = today.isoformat()

    text = LAST_VERIFIED_RE.sub(f"**Last verified**: {date_str}", text)
    text = COVERAGE_HEADING_RE.sub(
        f"## Coverage: {with_roadmap} / {total} active repos",
        text,
    )
    text = _replace_table_region(text, rows)
    if findings is not None:
        text = apply_status_section(text, findings)
    return text


def regenerate(
    source: str,
    rows: Sequence[Row],
    today: Optional[date] = None,
    findings: Optional[Sequence[Finding]] = None,
) -> Tuple[str, bool]:
    """Return ``(new_text, changed)`` for the current document ``source``."""
    today = today if today is not None else datetime.now(timezone.utc).date()
    new_text = apply_updates(source, rows, today, findings)
    return new_text, new_text != source


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def _read_index(path: str) -> str:
    with open(path, "r", encoding="utf-8") as fh:
        return fh.read()


def _write_index(path: str, text: str) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Regenerate the tuna-os ROADMAP-INDEX.md table from live data.",
    )
    parser.add_argument(
        "path",
        nargs="?",
        default=INDEX_FILE,
        help=f"Path to the inventory document (default: {INDEX_FILE})",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--write",
        action="store_true",
        help="Rewrite the document in place when it has drifted.",
    )
    mode.add_argument(
        "--diff",
        action="store_true",
        help="Print the proposed table and exit without writing.",
    )
    mode.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 on drift, 0 in sync. This is the default.",
    )
    args = parser.parse_args(argv)

    rows = collect_rows()
    if not rows:
        sys.stderr.write("no active repositories returned; refusing to rewrite\n")
        return 2

    source = _read_index(args.path)
    findings = collect_status_findings(rows)
    new_text, changed = regenerate(source, rows, findings=findings)

    with_roadmap, total = coverage_count(rows)
    print(f"{with_roadmap} / {total} active repos have ROADMAP.md")

    status_markdown = render_status_markdown(findings)
    print()
    print(status_markdown)
    write_step_summary(status_markdown)

    if args.diff:
        print()
        print(render_table(rows))
        return 0

    if not changed:
        print("in sync — no changes needed")
        return 0

    if args.write:
        _write_index(args.path, new_text)
        print("drift detected — wrote new table")
        return 0

    # Default mode: report drift without writing.
    print("drift detected — table is stale", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
