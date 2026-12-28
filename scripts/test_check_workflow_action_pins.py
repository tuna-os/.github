#!/usr/bin/env python3
"""Tests for check-workflow-action-pins.py.

The script is dependency-free (no PyYAML), so these tests import it by path and
exercise its ref parser and CLI directly. Run with either:

    python3 test_check_workflow_action_pins.py
    python3 -m unittest scripts.test_check_workflow_action_pins
"""
import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SCRIPT_PATH = SCRIPT_DIR / "check-workflow-action-pins.py"

_spec = importlib.util.spec_from_file_location(
    "check_workflow_action_pins", str(SCRIPT_PATH)
)
check = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check)

SHA = "3d3c42e5aac5ba805825da76410c181273ba90b1"  # actions/checkout pinned SHA


class TestExtractRef(unittest.TestCase):
    def test_sha_ref(self):
        self.assertEqual(check._extract_ref(f"actions/checkout@{SHA}"), SHA)

    def test_main_ref(self):
        self.assertEqual(
            check._extract_ref("tuna-os/.github/.github/actions/count-ratchet@main"), "main"
        )

    def test_version_tag_ref(self):
        self.assertEqual(check._extract_ref("ossf/scorecard-action@v2.4.4"), "v2.4.4")

    def test_relative_ref_has_no_ref(self):
        self.assertIsNone(check._extract_ref("./.github/workflows/reusable-lint.yml"))

    def test_trailing_at_sign_has_empty_ref(self):
        self.assertEqual(check._extract_ref("actions/checkout@"), "")


class TestStripInlineComment(unittest.TestCase):
    def test_trips_at_space_hash(self):
        self.assertEqual(
            check._strip_inline_comment(f"actions/checkout@{SHA} # v7.0.1"),
            f"actions/checkout@{SHA}",
        )

    def test_leading_hash_has_no_value(self):
        self.assertEqual(check._strip_inline_comment("# v7.0.1"), "")

    def test_no_comment_returns_value(self):
        ref = f"actions/checkout@{SHA}"
        self.assertEqual(check._strip_inline_comment(ref), ref)


class TestCheckUsesValue(unittest.TestCase):
    def test_sha_is_compliant(self):
        self.assertIsNone(check.check_uses_value(f"actions/checkout@{SHA}"))

    def test_main_is_violation(self):
        violation = check.check_uses_value("tuna-os/.github/.github/actions/count-ratchet@main")
        self.assertIn("@main", violation)

    def test_version_tag_is_violation(self):
        self.assertIn("@v2.4.4", check.check_uses_value("ossf/scorecard-action@v2.4.4"))

    def test_relative_ref_is_compliant(self):
        self.assertIsNone(check.check_uses_value("./.github/workflows/reusable-lint.yml"))

    def test_trailing_at_sign_is_violation(self):
        violation = check.check_uses_value("actions/checkout@")
        self.assertIn("mutable ref", violation)

    def test_docker_tag_is_violation(self):
        self.assertIn("docker://alpine:3.19", check.check_uses_value("docker://alpine:3.19"))

    def test_docker_digest_is_compliant(self):
        self.assertIsNone(check.check_uses_value(f"docker://alpine@sha256:{'a' * 64}"))

    def test_docker_short_digest_is_violation(self):
        self.assertIsNotNone(check.check_uses_value("docker://alpine@sha256:abc"))

    def test_sha_with_inline_comment_is_compliant(self):
        self.assertIsNone(check.check_uses_value(f"actions/checkout@{SHA} # v7"))

    def test_quoted_sha_is_compliant(self):
        for quote in ('"', "'"):
            self.assertIsNone(check.check_uses_value(f"{quote}actions/checkout@{SHA}{quote} # v7"))

    def test_quoted_tag_is_violation(self):
        violation = check.check_uses_value('"actions/checkout@v4"')
        self.assertIn("`@v4`", violation)

    def test_self_repo_ref_is_exempt(self):
        self.assertIsNone(
            check.check_uses_value(
                "tuna-os/.github/.github/actions/count-ratchet@main", self_repo="tuna-os/.github"
            )
        )

    def test_other_repo_ref_still_flagged_with_self_repo(self):
        self.assertIn(
            "@main",
            check.check_uses_value(
                "tuna-os/.github-extra/.github/actions/x@main", self_repo="tuna-os/.github"
            ),
        )

    def test_empty_value_is_violation(self):
        for value in ("", "   ", "# ref on the next line"):
            with self.subTest(value=value):
                violation = check.check_uses_value(value)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_block_scalar_value_is_violation(self):
        for marker in (">", ">-", ">+", "|", "|-", "|+"):
            with self.subTest(marker=marker):
                violation = check.check_uses_value(marker)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_tagged_value_is_violation(self):
        for ref in ("main", SHA):
            with self.subTest(ref=ref):
                violation = check.check_uses_value(f"!!str actions/checkout@{ref}")
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_alias_or_anchor_value_is_violation(self):
        for value in ("*a", "&a actions/checkout@main", f"&a actions/checkout@{SHA}"):
            with self.subTest(value=value):
                violation = check.check_uses_value(value)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_escape_in_double_quoted_value_is_violation(self):
        # YAML decodes `\x40`, `\u0040` and `\U00000040` to `@` inside double quotes.
        for value in (
            '"actions/checkout\\x40main"',
            '"actions/checkout\\u0040main"',
            '"actions/checkout\\U00000040main"',
            f'"actions/checkout\\x40{SHA}"',
            '"actions/checkout\\"',
            '"actions\\/checkout@main"',
        ):
            with self.subTest(value=value):
                violation = check.check_uses_value(value)
                self.assertIn("cannot follow", violation)
                self.assertIn("escape", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_backslash_in_single_quoted_value_is_literal(self):
        # Single quotes have no escapes: the text is read as written.
        self.assertIsNone(check.check_uses_value("'actions/checkout\\x40main'"))
        self.assertIn("mutable ref", check.check_uses_value("'actions/checkout@ma\\in'"))

    def test_unclosed_quoted_value_is_violation(self):
        for value in ('"actions/checkout', "'actions/checkout", '"', "'"):
            with self.subTest(value=value):
                violation = check.check_uses_value(value)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)


class TestCheckLine(unittest.TestCase):
    def test_list_item_uses(self):
        self.assertIn("@main", check.check_line("      - uses: foo/bar@main"))

    def test_indented_uses(self):
        self.assertIn("@master", check.check_line("        uses: foo/bar@master"))

    def test_comment_line_ignored(self):
        self.assertIsNone(check.check_line("        # uses: foo/bar@main"))

    def test_non_uses_line_ignored(self):
        self.assertIsNone(check.check_line("        runs-on: ubuntu-24.04"))

    def test_sha_line_compliant(self):
        self.assertIsNone(check.check_line(f"        uses: actions/checkout@{SHA}"))

    def test_empty_uses_is_violation(self):
        for line in (
            "      - uses:",
            "        uses:",
            "      - uses:   ",
            "      - uses: # ref on the next line",
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_block_scalar_uses_is_violation(self):
        for marker in (">", ">-", ">+", "|", "|-", "|+"):
            with self.subTest(marker=marker):
                violation = check.check_line(f"      - uses: {marker}")
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_flow_mapping_uses_is_violation(self):
        for line in (
            "      - { uses: actions/checkout@main }",
            "      - {uses:actions/checkout@main}",
            '      - { "uses": actions/checkout@main }',
            f"      - {{ uses: actions/checkout@{SHA} }}",
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_flow_mapping_without_uses_is_ignored(self):
        self.assertIsNone(check.check_line('      - { run: "uses: hi" }'))

    def test_quoted_uses_key_is_violation(self):
        for quote in ('"', "'"):
            for ref in ("main", SHA):
                with self.subTest(quote=quote, ref=ref):
                    line = f"      - {quote}uses{quote}: actions/checkout@{ref}"
                    violation = check.check_line(line)
                    self.assertIn("cannot follow", violation)
                    self.assertIn("uses: owner/repo@<sha>", violation)

    def test_tagged_uses_is_violation(self):
        violation = check.check_line("      - uses: !!str actions/checkout@main")
        self.assertIn("cannot follow", violation)
        self.assertIn("uses: owner/repo@<sha>", violation)

    def test_space_before_colon_is_still_checked(self):
        self.assertIn("@main", check.check_line("      - uses : actions/checkout@main"))
        self.assertIn("@main", check.check_line("        uses  :  actions/checkout@main"))
        self.assertIsNone(check.check_line(f"      - uses : actions/checkout@{SHA}"))

    def test_space_before_colon_empty_or_block_value_is_violation(self):
        for line in ("      - uses :", "      - uses : # next line", "      - uses : >-"):
            with self.subTest(line=line):
                self.assertIn("cannot follow", check.check_line(line))

    def test_nested_flow_mapping_uses_is_violation(self):
        for line in (
            "      - [ { uses: actions/checkout@main } ]",
            "    steps: [{uses: actions/checkout@main}]",
            f"    steps: [{{ uses: actions/checkout@{SHA} }}]",
            '    steps: [ { "uses" : actions/checkout@main } ]',
            "    - !!map { uses: actions/checkout@main }",
            "    - { name: x, uses: actions/checkout@main }",
            "    - { &a uses: actions/checkout@main }",
            '    - { "us\\u0065s": actions/checkout@main }',
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_flow_mapping_continuation_line_is_violation(self):
        # The `uses` key sits on a later line of a flow mapping that opened earlier.
        for lines in (
            ["  - {", "      name: x,", "      uses: actions/checkout@main", "    }"],
            ["  - { name: x,", "      uses: actions/checkout@main }"],
            ["  - { name: x,", f"      uses: actions/checkout@{SHA} }}"],
            ["  - { name: x,", '      "uses": actions/checkout@main }'],
            ["  - [", "      { name: x,", "        uses: actions/checkout@main } ]"],
            ["  - { name: x, run: 'a, b',", "      uses: actions/checkout@main }"],
        ):
            with self.subTest(lines=lines):
                violations = check.check_lines(lines)
                self.assertEqual(len(violations), 1)
                self.assertIn("cannot follow", violations[0])
                self.assertIn("uses: owner/repo@<sha>", violations[0])

    def test_explicit_key_inside_flow_mapping_is_violation(self):
        for line in (
            "  - { ? uses : actions/checkout@main }",
            f"  - {{ ? uses : actions/checkout@{SHA} }}",
            "  - {? uses: actions/checkout@main}",
            '  - { ? "uses" : actions/checkout@main }',
            "  - { ? &a uses : actions/checkout@main }",
            "  - { name: x, ? uses : actions/checkout@main }",
            "  - [ ? uses : actions/checkout@main ]",
            "  - [ { ? uses : actions/checkout@main } ]",
            '  - { ? "us\\u0065s" : actions/checkout@main }',
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_explicit_key_inside_flow_mapping_continuation_is_violation(self):
        for lines in (
            ["  - { name: x,", "      ? uses : actions/checkout@main }"],
            ["  - {", "      ? uses : actions/checkout@main", "    }"],
            ["  - { name: x, ?", "      uses : actions/checkout@main }"],
            ["  - { name: x, ?", "      uses", "      : actions/checkout@main }"],
            ["  - [", "      { ? uses : actions/checkout@main } ]"],
        ):
            with self.subTest(lines=lines):
                violations = check.check_lines(lines)
                self.assertEqual(len(violations), 1)
                self.assertIn("cannot follow", violations[0])
                self.assertIn("uses: owner/repo@<sha>", violations[0])

    def test_explicit_key_inside_flow_mapping_other_keys_are_ignored(self):
        for line in (
            "  - { ? name : uses }",
            "  - { ? name : x, run: y }",
            "  - { ?uses: x }",
            "  - { ? 'run' : echo hi }",
            "  - { name: ? , run: x }",
        ):
            with self.subTest(line=line):
                self.assertIsNone(check.check_line(line))

    def test_explicit_key_in_flow_mapping_ends_with_the_mapping(self):
        lines = [
            "  - { name: x, ?",
            "      run : y }",
            "  - uses: actions/checkout@main",
            f"  - uses: actions/checkout@{SHA}",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 1)
        self.assertIn("@main", violations[0])

    def test_explicit_key_on_a_later_line_is_violation(self):
        # `?` alone: the key is on a following line that the reader does not tie to it.
        for line in ("  - ?", "    ?", "  - ? # key follows"):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_flow_mapping_state_ends_with_the_mapping(self):
        lines = [
            "  - { name: x,",
            "      run: 'echo, uses: y' }  # uses: z",
            "  - uses: actions/checkout@main",
            f"  - uses: actions/checkout@{SHA}",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 1)
        self.assertIn("@main", violations[0])

    def test_flow_mapping_continuation_without_uses_is_ignored(self):
        lines = [
            "  - { name: x,",
            '      run: "uses: a, uses: b@main",',
            "      # uses: c@main",
            "      env: { A: 1, B: [uses, 2] } }",
        ]
        self.assertEqual(check.check_lines(lines), [])

    def test_node_properties_before_uses_key_are_violations(self):
        for line in (
            "  - &x uses: actions/checkout@main",
            f"  - &x uses: actions/checkout@{SHA}",
            "  - !!str uses: actions/checkout@main",
            "    !!str uses: actions/checkout@main",
            "  - &x !!str uses: actions/checkout@main",
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_explicit_key_uses_is_violation(self):
        for line in ("  - ? uses", "    ? uses", '  - ? "uses"', "  - ? uses # key"):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_explicit_key_file_is_flagged_once(self):
        lines = ["steps:", "  - ? uses", "    : actions/checkout@main"]
        self.assertEqual(len(check.check_lines(lines)), 1)

    def test_escaped_quoted_uses_key_is_violation(self):
        for line in (
            '  - "us\\u0065s": actions/checkout@main',
            '  - "\\x75ses": actions/checkout@main',
            '  - "u\\u0073es": actions/checkout@main',
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_explicit_value_marker_uses_is_violation(self):
        # tuna-os/.github#526: after `? steps`, a `:` marker introduces the value.
        for value in (
            "[{uses: actions/checkout@main}]",
            "{ uses: actions/checkout@main }",
            "- { uses: actions/checkout@main }",
            "uses: actions/checkout@main",
        ):
            with self.subTest(value=value):
                violations = check.check_lines(["? steps", f"  : {value}"])
                self.assertEqual(len(violations), 1)
                self.assertTrue(
                    "cannot follow" in violations[0] or "@main" in violations[0]
                )
        self.assertIn("@main", check.check_line("  : uses: actions/checkout@main"))
        self.assertEqual(
            check.check_lines(["? steps", f"  : uses: actions/checkout@{SHA}"]), []
        )

    def test_explicit_value_marker_flow_spans_lines(self):
        lines = ["? steps", "  : [", "    { uses: actions/checkout@main } ]"]
        self.assertEqual(len(check.check_lines(lines)), 1)

    def test_explicit_value_marker_other_values_are_ignored(self):
        for lines in (
            ["? steps", "  : [{name: x}]"],
            ["? steps", "  : run: echo hi"],
            ["? steps", "  :"],
            ["  :foo: bar"],
        ):
            with self.subTest(lines=lines):
                self.assertEqual(check.check_lines(lines), [])

    def test_flow_collection_after_document_start_is_violation(self):
        for line in (
            "--- {uses: actions/checkout@main}",
            "--- [{uses: actions/checkout@main}]",
            "---   { uses: actions/checkout@main }",
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_document_start_other_content_is_ignored(self):
        for line in ("---", "--- {name: x}", "--- [a, b]", "--- # comment"):
            with self.subTest(line=line):
                self.assertIsNone(check.check_line(line))

    def test_out_of_range_escape_in_key_is_violation(self):
        # `\UFFFFFFFF` is past U+10FFFF; it must not raise out of chr().
        for line in (
            '  - "\\UFFFFFFFF": x',
            '  - { "\\UFFFFFFFF": x }',
            '  - { a: 1, "\\U00110000": x }',
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_out_of_range_escape_keeps_other_findings(self):
        lines = [
            '  - "\\UFFFFFFFF": x',
            "  - uses: actions/checkout@main",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 2)
        self.assertIn("@main", violations[1])

    def test_valid_escapes_in_other_keys_are_still_ignored(self):
        for line in ('  - "\\U0001F600": x', '  - { "\\U0010FFFF": x }'):
            with self.subTest(line=line):
                self.assertIsNone(check.check_line(line))

    def test_folded_quoted_key_is_violation(self):
        for lines in (
            ['  - "u\\', '  ses": actions/checkout@main'],
            ['  - { "u\\', '  ses": actions/checkout@main }'],
            ["  - 'us", "  es': actions/checkout@main"],
            ['  - { a: 1, "u\\', '  ses": actions/checkout@main }'],
        ):
            with self.subTest(lines=lines):
                violations = check.check_lines(lines)
                self.assertGreaterEqual(len(violations), 1)
                for violation in violations:
                    self.assertIn("cannot follow", violation)

    def test_folded_quoted_flow_key_state_ends_with_the_mapping(self):
        lines = [
            '  - { "u\\',
            '  ses": actions/checkout@main }',
            f"  - uses: actions/checkout@{SHA}",
            "  - uses: actions/checkout@main",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 2)
        self.assertIn("@main", violations[1])

    def test_other_quoted_keys_are_ignored(self):
        for line in (
            '  - "run": echo hi',
            "  - 'name': uses",
            '  - "uses-not": x',
            '  - "a\\u0062": x',
            "  - &x name: foo",
            "  - !!str name: foo",
            "  - ? name",
        ):
            with self.subTest(line=line):
                self.assertIsNone(check.check_line(line))

    def test_alias_uses_is_violation(self):
        for line in (
            "      - uses: *a",
            "      - uses : *a",
            "      - uses: &a actions/checkout@main",
        ):
            with self.subTest(line=line):
                self.assertIn("cannot follow", check.check_line(line))

    def test_multiline_quoted_uses_is_violation(self):
        for line in ('      - uses: "actions/checkout', "      - uses: 'actions/checkout"):
            with self.subTest(line=line):
                self.assertIn("cannot follow", check.check_line(line))

    def test_escaped_double_quoted_uses_value_is_violation(self):
        for line in (
            '  - uses: "actions/checkout\\x40main"',
            '  - uses: "actions/checkout\\u0040main"',
            '  - uses: "actions/checkout\\U00000040main"',
            '  - uses : "actions/checkout\\x40main" # note',
        ):
            with self.subTest(line=line):
                violation = check.check_line(line)
                self.assertIn("cannot follow", violation)
                self.assertIn("uses: owner/repo@<sha>", violation)

    def test_closed_quoted_uses_still_accepted(self):
        for quote in ('"', "'"):
            line = f"      - uses: {quote}actions/checkout@{SHA}{quote}"
            self.assertIsNone(check.check_line(line))

    def test_string_mentioning_uses_is_ignored(self):
        for line in (
            '      - run: echo "uses: foo/bar@main"',
            "      - name: reusable, see uses docs",
            "        run: echo uses",
            "      echo a, uses: b",
            '      echo "a, uses: b@main"',
            "      - name: hello, uses: foo",
            "      run: echo {uses: b@main}",
            "      run: echo a - { uses: b@main }",
            "      if: ${{ matrix.os == 'x', uses: b@main }}",
            f"      - uses: actions/checkout@{SHA} # pinned, uses: v4",
            f"      - uses: actions/checkout@{SHA} # {{ uses: v4 }}",
        ):
            with self.subTest(line=line):
                self.assertIsNone(check.check_line(line))

    def test_block_scalar_content_is_not_read_as_workflow_keys(self):
        lines = [
            "    steps:",
            "      - run: |",
            "          echo a, uses: b",
            "          { uses: x@main }",
            "          uses: x@main",
            "",
            "          - uses: y@main",
            "      - name: z",
            "        run: >-  # folded",
            "          uses: x@main",
            "      - uses: actions/checkout@main",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 1)
        self.assertIn("actions/checkout@main", violations[0])

    def test_block_scalar_ends_at_the_key_indent(self):
        lines = [
            "      - run: |",
            "          echo hi",
            "        uses: actions/checkout@main",
        ]
        violations = check.check_lines(lines)
        self.assertEqual(len(violations), 1)
        self.assertIn("@main", violations[0])


class TestCheckFile(unittest.TestCase):
    def test_flags_only_unpinned_refs(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text(
                f"jobs:\n"
                f"  build:\n"
                f"    uses: actions/checkout@{SHA}\n"
                f"    uses: tuna-os/.github/.github/actions/count-ratchet@main\n"
            )
            violations = check.check_file(Path(d) / "ci.yml")
        self.assertEqual(len(violations), 1)
        self.assertIn("count-ratchet@main", violations[0])

    def test_compliant_file_reports_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text(f"uses: actions/checkout@{SHA}\n")
            self.assertEqual(check.check_file(Path(d) / "ci.yml"), [])

    def test_unparsed_spellings_all_flagged(self):
        # tuna-os/.github#519: each spelling below hides a mutable `@main` ref
        # from the line reader, so each is a violation.
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "ci.yml").write_text(
                "steps:\n"
                "  - uses:\n"
                "      actions/checkout@main\n"
                "  - { uses: actions/checkout@main }\n"
                "  - uses: >-\n"
                "      actions/checkout@main\n"
                '  - "uses": actions/checkout@main\n'
                "  - uses: !!str actions/checkout@main\n"
            )
            violations = check.check_file(Path(d) / "ci.yml")
        self.assertEqual(len(violations), 5)
        for violation in violations:
            self.assertIn("cannot follow", violation)


LOCKFILE = """\
# This file is machine-generated by `gh actions-lock`.
version: 'v0.0.3'
workflows:
    '.github/workflows/ci.yml':
        - 'actions/checkout@v7.0.1'
        - 'github/codeql-action@v4.39.3'
        - 'homebrew/actions@main'
    '.github/workflows/empty.yml': []
dependencies:
    'ossf/scorecard-action@v2.5.0':
        ref: 'v2.5.0'
        commit: 'sha1-fa7117db83c52d787ae5a89f350999701505d78e'
"""


class TestLockfile(unittest.TestCase):
    def _write(self, workflow, lockfile=LOCKFILE, name="ci.yml"):
        d = Path(tempfile.mkdtemp())
        (d / name).write_text(workflow)
        if lockfile is not None:
            (d / "actions.lock").write_text(lockfile)
        return d / name

    def test_load_lockfile_reads_workflows_map_only(self):
        path = self._write("")
        self.assertEqual(
            check.load_lockfile(path.parent),
            {
                "ci.yml": {
                    "actions/checkout@v7.0.1",
                    "github/codeql-action@v4.39.3",
                    "homebrew/actions@main",
                },
                "empty.yml": set(),
            },
        )

    def test_missing_lockfile_is_empty(self):
        path = self._write("", lockfile=None)
        self.assertEqual(check.load_lockfile(path.parent), {})

    def test_locked_tag_is_compliant(self):
        path = self._write("    - uses: actions/checkout@v7.0.1\n")
        self.assertEqual(check.check_file(path), [])

    def test_locked_subdirectory_action_is_compliant(self):
        path = self._write("uses: github/codeql-action/upload-sarif@v4.39.3\n")
        self.assertEqual(check.check_file(path), [])

    def test_owner_and_repo_match_case_insensitively(self):
        path = self._write("uses: Homebrew/actions/setup-homebrew@main\n")
        self.assertEqual(check.check_file(path), [])

    def test_ref_must_match_exactly(self):
        path = self._write("uses: actions/checkout@v7\n")
        self.assertEqual(len(check.check_file(path)), 1)

    def test_unlocked_tag_still_flagged(self):
        path = self._write("uses: actions/checkout@v7.0.1\n", lockfile=None)
        self.assertEqual(len(check.check_file(path)), 1)

    def test_entry_for_another_workflow_does_not_count(self):
        path = self._write("uses: actions/checkout@v7.0.1\n", name="empty.yml")
        self.assertEqual(len(check.check_file(path)), 1)

    def test_dependencies_section_does_not_count(self):
        path = self._write("uses: ossf/scorecard-action@v2.5.0\n")
        self.assertEqual(len(check.check_file(path)), 1)

    def test_reusable_workflow_call_needs_a_sha(self):
        lockfile = LOCKFILE.replace("homebrew/actions@main", "tuna-os/.github@main")
        path = self._write(
            "uses: tuna-os/.github/.github/workflows/reusable-lint.yml@main\n", lockfile=lockfile
        )
        self.assertEqual(len(check.check_file(path)), 1)

    def test_main_accepts_locked_directory(self):
        path = self._write("uses: actions/checkout@v7.0.1\n")
        self.assertEqual(check.main([str(path.parent), "--quiet"]), 0)


class TestDistributedTemplates(unittest.TestCase):
    def test_distributed_templates_have_immutable_action_pins(self):
        root = SCRIPT_DIR.parent
        for directory in (root / "workflow-templates", root / "project-starter/.github/workflows"):
            for path in check.find_workflow_files(directory):
                with self.subTest(path=path):
                    self.assertEqual(check.check_file(path), [])

    def test_starter_checker_matches_canonical_source(self):
        self.assertEqual(
            SCRIPT_PATH.read_bytes(),
            (
                SCRIPT_DIR.parent / "project-starter/scripts/check-workflow-action-pins.py"
            ).read_bytes(),
        )


class TestMain(unittest.TestCase):
    def _write_dir(self, **files):
        d = tempfile.mkdtemp()
        for name, content in files.items():
            (Path(d) / name).write_text(content)
        return d

    def test_exit_zero_when_pinned(self):
        d = self._write_dir(**{"ci.yml": f"uses: actions/checkout@{SHA}\n"})
        self.assertEqual(check.main([d]), 0)

    def test_exit_one_when_unpinned(self):
        d = self._write_dir(**{"ci.yml": "uses: foo/bar@main\n"})
        self.assertEqual(check.main([d]), 1)

    def test_self_repo_flag_exempts_own_refs(self):
        d = self._write_dir(
            **{"ci.yml": "uses: tuna-os/.github/.github/actions/count-ratchet@main\n"}
        )
        self.assertEqual(check.main([d, "--quiet", "--self-repo", "tuna-os/.github"]), 0)

    def test_missing_directory_exits_two(self):
        self.assertEqual(check.main(["/nonexistent/workflows-dir", "--quiet"]), 2)

    def test_json_output(self):
        d = self._write_dir(**{"ci.yml": "uses: foo/bar@main\n"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = check.main([d, "--json"])
        self.assertEqual(rc, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(len(payload["violations"]), 1)

    def test_quiet_suppresses_output(self):
        d = self._write_dir(**{"ci.yml": "uses: foo/bar@main\n"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = check.main([d, "--quiet"])
        self.assertEqual(rc, 1)
        self.assertEqual(buf.getvalue(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
