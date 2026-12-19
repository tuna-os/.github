#!/usr/bin/env python3
"""Pin the document-rewriting logic in roadmap-index.py.

Plain python3, no test framework -- matches how scripts/ is already run in CI
(``python3 scripts/test-roadmap-index.py``). The ``gh``-backed network layer is
exercised only by a manual smoke run (``scripts/roadmap-index.py --diff``), not
here, so this suite is deterministic and offline.
"""

from __future__ import annotations

import importlib.util
import os
import pathlib
import sys
import tempfile
from datetime import date

_src = pathlib.Path(__file__).with_name("roadmap-index.py")
_spec = importlib.util.spec_from_file_location("roadmap_index", _src)
ri = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ri)

FAILURES: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        FAILURES.append(msg)


def eq(actual: object, expected: object, msg: str) -> None:
    check(actual == expected, f"{msg}\n  expected: {expected!r}\n  actual:   {actual!r}")


# --------------------------------------------------------------------------- #
# coverage_count
# --------------------------------------------------------------------------- #

def test_coverage_count():
    rows = [("a", "main", True), ("b", "main", False), ("c", "dev", True)]
    eq(ri.coverage_count(rows), (2, 3), "coverage_count counts yes/total")
    eq(ri.coverage_count([]), (0, 0), "coverage_count empty")


# --------------------------------------------------------------------------- #
# render_table
# --------------------------------------------------------------------------- #

def test_render_table():
    rows = [("Tavern", "main", True), ("hive", "v4", False)]
    expected = (
        ri.TABLE_HEADER
        + "\n"
        + ri.TABLE_SEP
        + "\n"
        + "| Tavern | main | ✅ |"
        + "\n"
        + "| hive | v4 | ❌ |"
    )
    eq(ri.render_table(rows), expected, "render_table header/sep/cells")

    ordered = ri.render_table([("zeta", "main", True), ("alpha", "main", True)])
    check(ordered.index("zeta") < ordered.index("alpha"),
          "render_table preserves given row order")


# --------------------------------------------------------------------------- #
# _replace_table_region
# --------------------------------------------------------------------------- #

_DOC = """# Title

Some preamble.

## Coverage: 1 / 2 active repos

The one repo without a roadmap:

- `hive` — active, default branch `v4`.

| Repo | Default branch | ROADMAP.md? |
|---|---|---|
| Tavern | main | ✅ |
| hive | v4 | ❌ |

## A note

body
"""


def test_replace_table_region():
    out = ri._replace_table_region(_DOC, [("Tavern", "main", True), ("hive", "v4", True)])
    check("Some preamble." in out, "preamble preserved")
    check("## Coverage: 1 / 2 active repos" in out, "count heading preserved")
    check("- `hive` — active, default branch `v4`." in out, "prose bullets preserved")
    check("## A note" in out, "following section preserved")
    check("| hive | v4 | ✅ |" in out, "hive row flipped to yes")
    check("| hive | v4 | ❌ |" not in out, "old hive row gone")
    eq(out.count(ri.TABLE_HEADER), 1, "exactly one table block remains")


def test_replace_table_region_adds_repo():
    out = ri._replace_table_region(
        _DOC, [("Tavern", "main", True), ("hive", "v4", False), ("spindle", "main", False)]
    )
    check("| spindle | main | ❌ |" in out, "new repo row added")
    eq(out.count(ri.TABLE_HEADER), 1, "still exactly one table block")


def test_replace_table_region_missing_appends():
    out = ri._replace_table_region("# Title\n\nno table here\n", [("a", "main", True)])
    check(ri.TABLE_HEADER in out, "table appended when none present")
    check("| a | main | ✅ |" in out, "appended row present")


# --------------------------------------------------------------------------- #
# apply_updates
# --------------------------------------------------------------------------- #

_APPLY_DOC = """# Org-wide ROADMAP inventory

**Last verified**: 2026-09-02 · **Source**: some source, currently **40** repositories.

## Coverage: 36 / 40 active repos

| Repo | Default branch | ROADMAP.md? |
|---|---|---|
| Tavern | main | ✅ |
| hive | v4 | ❌ |

## A note
"""


def test_apply_updates():
    out = ri.apply_updates(
        _APPLY_DOC,
        [("Tavern", "main", True), ("hive", "v4", True), ("spindle", "main", False)],
        date(2026, 10, 8),
    )
    check("**Last verified**: 2026-10-08" in out, "date updated")
    check("## Coverage: 2 / 3 active repos" in out, "count heading updated")
    check("| hive | v4 | ✅ |" in out, "table row flipped")
    check("| spindle | main | ❌ |" in out, "new row in table")
    check("currently **40** repositories" in out,
          "unrelated bold number in prose is not rewritten")
    check("2026-09-02" not in out, "old date fully replaced")


# --------------------------------------------------------------------------- #
# regenerate  (source + rows -> new_text, changed)
# --------------------------------------------------------------------------- #

_REGEN_DOC = """**Last verified**: 2026-09-02

## Coverage: 1 / 2 active repos

| Repo | Default branch | ROADMAP.md? |
|---|---|---|
| Tavern | main | ✅ |
| hive | v4 | ❌ |
"""


def test_regenerate_drift():
    new_text, changed = ri.regenerate(
        _REGEN_DOC, [("Tavern", "main", True), ("hive", "v4", True)], date(2026, 10, 8)
    )
    check(changed, "drift reported when rows change")
    check("2026-10-08" in new_text, "new date present")


def test_regenerate_no_drift():
    rows = [("Tavern", "main", True), ("hive", "v4", False)]
    new_text, changed = ri.regenerate(_REGEN_DOC, rows, date(2026, 9, 2))
    check(not changed, "no change when rows and date are unchanged")
    eq(new_text, _REGEN_DOC, "document byte-identical when nothing changed")


# --------------------------------------------------------------------------- #
# report-only ROADMAP status checks (tuna-os/remora#219, tuna-os/.github#421)
# --------------------------------------------------------------------------- #

_STATUS_ROADMAP = """# demo Roadmap

**Last updated**: 2026-11-20 | **Maintainer**: tuna-os

## Current Quarter (2026 Q4)

| Priority | Item | Tracking | Status |
|----------|------|----------|--------|
| P0 | Closed issue on an open row | #11 | 🔴 Open |
| P1 | Open issue on a done row | [#12](https://github.com/tuna-os/demo/issues/12) | ✅ Done |
| P1 | Closed issue on a done row | #13 | ✅ Done — merged |
| P1 | Open issue on an open row | #14 | 🟡 In progress |
| P1 | Cross-repo refs are not checked | tunaOS#15, other/repo#16 | ⬜ Not started |
| P1 | Dropped work is terminal, not drift | #17 | ❌ Dropped — superseded by #18 |
| P2 | No status vocabulary in a descriptive cell | #19 | See the quarterly notes |

### Q3 2026: a heading without "Current Quarter" is not checked

- [ ] A task item with no #N is out of scope.
"""


def _state_for(repo, number):
    return {"demo": {11: "closed", 12: "open", 13: "closed", 14: "open",
                     17: "closed", 19: "closed"}}.get(repo, {}).get(number)


def test_issue_state_findings():
    findings = ri.issue_state_findings("demo", _STATUS_ROADMAP, _state_for)
    details = [f.detail for f in findings]
    eq([f.kind for f in findings], ["issue-state", "issue-state"],
       "only contradictory rows are reported")
    check("cites #11" in details[0] and "closed" in details[0]
          and "not complete" in details[0],
          "closed #N on an open row is a finding")
    check("cites #12" in details[1] and "open" in details[1]
          and "complete" in details[1],
          "open #N on a done row is a finding")
    check(not any("#13" in d for d in details),
          "closed #N on a done row is consistent")
    check(not any("#14" in d for d in details),
          "open #N on an open row is consistent")
    check(not any("#15" in d or "#16" in d or "other/repo#16" in d
                  for d in details),
          "cross-repo #N references are not treated as same-repo issues")
    check(not any("#17" in d for d in details),
          "dropped rows are terminal, not drift")
    check(not any("#19" in d for d in details),
          "a status cell without a known marker is left alone")


def test_same_repo_issue_ref_regex():
    refs = ri.row_issue_refs([
        "#1, #2", "tunaOS#3", "owner/repo#4", "[link](https://x/issues/5)",
        "see #6.", "issue#7", "(#8)",
    ])
    eq(refs, [1, 2, 6, 8], "only bare same-repo issue references are kept")


def test_current_quarter_findings():
    ended = "### Current Quarter (2026 Q3)\n"
    findings = ri.current_quarter_findings("demo", ended, date(2026, 12, 7))
    eq(len(findings), 1, "an ended Current Quarter is a finding")
    eq(findings[0].kind, "current-quarter", "current-quarter kind")
    check("2026-09-30" in findings[0].detail, "quarter end date is reported")

    eq(ri.current_quarter_findings(
        "demo", "### Current Quarter (2026 Q4)\n", date(2026, 12, 7)),
       [], "the running quarter is not stale")
    eq(ri.current_quarter_findings(
        "demo", "### Current Quarter (2026 Q4)\n", date(2027, 1, 1)),
       [ri.Finding(
           "demo", "current-quarter",
           "`Current Quarter (2026 Q4)` names a quarter that ended on 2026-12-31",
       )],
       "a quarter that has just ended is stale")
    eq(ri.current_quarter_findings(
        "demo", "### 2026 Q3 (July-September) — closing\n", date(2026, 12, 7)),
       [], "a heading without 'Current Quarter' is not checked")
    eq(ri.current_quarter_findings(
        "demo", "### Current Quarter\n", date(2026, 12, 7)),
       [], "a quarter heading with no year/quarter is left alone")


def test_last_updated_findings():
    old = "**Last updated**: 2026-09-18 | **Maintainer**: x\n"
    eq(ri.last_updated_findings("demo", old, date(2026, 12, 7)), [],
       "90 days is not stale")
    findings = ri.last_updated_findings("demo", old, date(2026, 12, 18))
    eq(len(findings), 1, "91 days is stale")
    check("2026-09-18" in findings[0].detail and "91 days" in findings[0].detail,
          "stale date and age are reported")
    eq(ri.last_updated_findings("demo", "No date here\n", date(2026, 12, 7)), [],
       "a roadmap without a Last updated date is left alone")
    eq(ri.last_updated_findings(
        "demo", "**Last updated**: 2026-09-08\n", date(2026, 12, 7)), [],
       "exactly 90 days is not stale")


def test_check_roadmap_clean():
    clean = """# demo

**Last updated**: 2026-12-01

### Current Quarter (2026 Q4)

| Item | Tracking | Status |
|------|----------|--------|
| Ship it | #1 | ✅ Done |
| Keep going | #2 | 🟡 In progress |
"""
    def state(repo, number):
        return {1: "closed", 2: "open"}.get(number)

    eq(ri.check_roadmap("demo", clean, state, date(2026, 12, 7)), [],
       "a clean roadmap reports nothing")


def test_status_section_roundtrip():
    findings = [
        ri.Finding("demo", "issue-state", "`row` cites #1 but the issue is open"),
        ri.Finding("demo", "last-updated", "stale"),
    ]
    out = ri.apply_status_section(_APPLY_DOC, findings)
    check(ri.STATUS_BEGIN in out and ri.STATUS_END in out,
          "generated markers inserted")
    check("## Status findings (report-only)" in out, "section heading inserted")
    check("citations #1" not in out and "cites #1" in out,
          "finding text rendered")
    check(out.index(ri.STATUS_BEGIN) > out.index("## A note"),
          "section appended after the table when no Related section exists")

    replaced = ri.apply_status_section(out, [])
    check("No ROADMAP status drift found." in replaced,
          "section replaced with a clean report")
    check(replaced.count(ri.STATUS_BEGIN) == 1, "no duplicate section")
    check("`row` cites #1" not in replaced, "old finding removed")

    with_related = "# T\n\n## Related\n\n- link\n"
    positioned = ri.apply_status_section(with_related, findings)
    check(positioned.index(ri.STATUS_BEGIN) < positioned.index("## Related"),
          "section goes before Related when that section exists")
    check(positioned.index("## Related") > positioned.index(ri.STATUS_END),
          "Related section preserved after the generated block")


def test_regenerate_includes_status_findings():
    findings = [ri.Finding("demo", "issue-state", "`row` cites #1")]
    new_text, changed = ri.regenerate(
        _REGEN_DOC,
        [("demo", "main", True)],
        date(2026, 10, 8),
        findings=findings,
    )
    check(changed, "status finding changes the document")
    check(ri.STATUS_BEGIN in new_text, "generated section present")
    check("cites #1" in new_text, "finding present")

    # Without findings the status section is left untouched, so existing
    # table-only callers keep their behaviour.
    unchanged, _ = ri.regenerate(
        _REGEN_DOC, [("demo", "main", True)], date(2026, 10, 8)
    )
    check(ri.STATUS_BEGIN not in unchanged,
          "no status section when findings are not supplied")


def test_write_step_summary():
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "summary.md"
        env = {"GITHUB_STEP_SUMMARY": str(path)}
        ri.write_step_summary("## Status findings\n\nfirst\n", env)
        ri.write_step_summary("second\n", env)
        body = path.read_text()
        check("first" in body and "second" in body,
              "both reports appended to the job summary")
        eq(body.count("## Status findings"), 1, "heading not duplicated")

        # An unwritable path is report-only, never an exception.
        stderr = sys.stderr
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
        try:
            ri.write_step_summary(
                "x", {"GITHUB_STEP_SUMMARY": str(pathlib.Path(tmp) / "no" / "x")}
            )
        finally:
            sys.stderr.close()
            sys.stderr = stderr

    # No exception and no file written when the variable is unset.
    ri.write_step_summary("no-op when the variable is unset", {})


def test_status_findings_are_stable_when_unchanged():
    # The workflow comment contract: findings are not errors. The default
    # --check exit code stays 0 when the table itself is in sync.
    rows = [("demo", "main", True)]
    source = ri.regenerate(
        _REGEN_DOC, rows, date(2026, 10, 8),
        findings=[ri.Finding("demo", "issue-state", "drift")],
    )[0]
    new_text, changed = ri.regenerate(
        source, rows, date(2026, 10, 8),
        findings=[ri.Finding("demo", "issue-state", "different drift")],
    )
    check(changed, "a new finding is a document change for the refresh PR")

    same, changed = ri.regenerate(
        source, rows, date(2026, 10, 8),
        findings=[ri.Finding("demo", "issue-state", "drift")],
    )
    check(not changed and same == source, "same findings are stable")


def test_collect_status_findings_skips_missing_and_unreadable():
    rows = [("a", "main", True), ("b", "main", False), ("c", "dev", True)]

    def text_of(repo, branch, env=None):
        if repo == "c":
            return None
        return _STATUS_ROADMAP.replace(
            "**Last updated**: 2026-11-20", "**Last updated**: 2026-09-01"
        )

    findings = ri.collect_status_findings(
        rows,
        text_of=text_of,
        state_of=_state_for,
        today=date(2026, 12, 7),
    )
    check(findings, "roadmaps with findings are reported")
    check(all(f.repo == "a" for f in findings),
          "repos without a roadmap and unreadable files are skipped")
    check([f.kind for f in findings].count("last-updated") == 1,
          "stale date reported for the available roadmap")


def test_render_status_markdown():
    empty = ri.render_status_markdown([])
    check("No ROADMAP status drift found." in empty, "clean report text")
    findings = [ri.Finding("demo", "issue-state", "`row` cites #1")]
    rendered = ri.render_status_markdown(findings)
    check(rendered.startswith("## Status findings (report-only)"),
          "report heading")
    check("- **demo** (issue-state): `row` cites #1" in rendered,
          "finding line rendered")


# --------------------------------------------------------------------------- #
# collect_rows with the network layer stubbed
# --------------------------------------------------------------------------- #

def test_collect_rows_skips_unreadable():
    def branch_of(repo, env=None):
        return None if repo == "gone" else "main"

    def roadmap_of(repo, branch, env=None):
        return repo != "b"

    rows = ri.collect_rows(
        active=lambda: ["a", "gone", "b"],
        branch_of=branch_of,
        roadmap_of=roadmap_of,
    )
    eq(rows, [("a", "main", True), ("b", "main", False)], "unreadable repo skipped")


def main() -> int:
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)} check(s)):")
        for f in FAILURES:
            print(f"  - {f}")
        return 1
    print("all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
