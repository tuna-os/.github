#!/usr/bin/env python3
"""Tests for fork_safety.py.

Extracted from the heredoc in reusable-fork-safety.yml (tuna-os/.github#275).
Loaded by path; the scripts directory is put on sys.path so the sibling
``workflow_introspector`` import resolves. Run with either:

    python3 test_fork_safety.py
    python3 -m unittest .test_fork_safety
"""
import importlib.util
import os
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

import yaml

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

_spec = importlib.util.spec_from_file_location("fork_safety", SCRIPT_DIR / "fork_safety.py")
fork_safety = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fork_safety)


class TestForkSafety(unittest.TestCase):
    PRT_MESSAGE = "uses `pull_request_target` which exposes secrets to untrusted code."

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.workflows = Path(self.dir.name) / "workflows"
        self.workflows.mkdir()

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        (self.workflows / name).write_text(text)

    def check(self, name, text):
        self.write(name, text)
        return fork_safety.validate_fork_safety(str(self.workflows))

    def test_no_workflows_directory_is_clean(self):
        self.assertEqual(
            fork_safety.validate_fork_safety(str(Path(self.dir.name) / "none")), [])

    def test_pull_request_target_only_is_violation(self):
        # The usual pull_request_target workflow carries no `pull_request`
        # trigger. Each shape `on:` can take must be reported, and reported
        # once: a string, a list, and a mapping.
        body = (
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo hi\n"
        )
        for name, trigger in {
            "string.yml": "on: pull_request_target\n",
            "list.yml": "on: [push, pull_request_target]\n",
            "mapping.yml": "on:\n  pull_request_target:\n    types: [opened]\n",
        }.items():
            with self.subTest(name=name):
                violations = self.check(name, trigger + body)
                self.assertEqual(
                    [v for v in violations if v.startswith(name)],
                    [f"{name}: {self.PRT_MESSAGE}"],
                )

    def test_pull_request_target_only_fails_main(self):
        self.write("prt.yml", "on: pull_request_target\njobs: {}\n")
        self.assertEqual(fork_safety.main(["--workflows-dir", str(self.workflows)]), 1)

    def test_pull_request_target_beside_pull_request_is_violation(self):
        # Both triggers on one workflow: reported once, by the same rule.
        violations = self.check(
            "prt.yml",
            "on: [pull_request, pull_request_target]\n"
            "permissions:\n"
            "  contents: write\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo hi\n",
        )
        self.assertEqual(
            [v for v in violations if "pull_request_target" in v],
            [f"prt.yml: {self.PRT_MESSAGE}"],
        )

    def test_write_action_without_guard_is_violation(self):
        violations = self.check(
            "bad-write.yml",
            "name: Bad\n"
            "on: pull_request\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: git push https://x@github.com/o/r.git\n",
        )
        self.assertTrue(any("write action" in v for v in violations))

    def test_secret_without_guard_is_violation(self):
        violations = self.check(
            "secret.yml",
            "name: Secret\n"
            "on: pull_request\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo done\n"
            "        env:\n"
            "          TOKEN: ${{ secrets.TOKEN }}\n",
        )
        self.assertTrue(any("secrets TOKEN" in v for v in violations))

    def test_missing_top_level_permissions_is_violation(self):
        violations = self.check(
            "noperms.yml",
            "name: NoPerms\n"
            "on: pull_request\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo hi\n",
        )
        self.assertTrue(any("lack explicit" in v for v in violations))

    def test_fork_guarded_write_is_allowed(self):
        violations = self.check(
            "good.yml",
            "name: Good\n"
            "on: pull_request\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    if: github.event_name != 'pull_request'\n"
            "    steps:\n"
            "      - run: git push https://x@github.com/o/r.git\n",
        )
        self.assertEqual(violations, [])

    def test_secrets_token_is_not_a_secret_reference(self):
        # GITHUB_TOKEN is the read-only fork token; referencing it is not a violation.
        violations = self.check(
            "gh.yml",
            "name: GH\n"
            "on: pull_request\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: echo done\n"
            "        env:\n"
            "          TOKEN: ${{ secrets.GITHUB_TOKEN }}\n",
        )
        self.assertEqual(violations, [])

    def test_continue_on_error_disarms_write_check(self):
        # The guard reads the STEP's continue-on-error (not the job's): a write
        # step that tolerates failure is treated as acceptable (faithful).
        violations = self.check(
            "coe.yml",
            "name: CoE\n"
            "on: pull_request\n"
            "permissions:\n"
            "  contents: read\n"
            "jobs:\n"
            "  build:\n"
            "    permissions:\n"
            "      contents: read\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: git push https://x@github.com/o/r.git\n"
            "        continue-on-error: true\n",
        )
        self.assertEqual(violations, [])

    def test_pull_request_caller_not_flagged(self):
        # A workflow with only workflow_call is not a pull_request workflow and
        # is skipped entirely by validate_fork_safety.
        violations = self.check(
            "called.yml",
            "name: Called\n"
            "on: workflow_call\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            "      - run: git push https://x@github.com/o/r.git\n",
        )
        self.assertEqual(violations, [])

    def check_step(self, step):
        return self.check(
            "step.yml",
            "on: pull_request\n"
            "permissions: {}\n"
            "jobs:\n"
            "  build:\n"
            "    runs-on: ubuntu-latest\n"
            "    steps:\n"
            + textwrap.indent(yaml.safe_dump([step], sort_keys=False), "      "),
        )

    def test_gh_mutating_subcommands_are_writes(self):
        for group, verbs in {
            "pr": "close reopen ready lock unlock",
            "issue": "close reopen delete lock unlock transfer pin unpin",
            "label": "create edit delete",
            "workflow": "run enable disable",
        }.items():
            for verb in verbs.split():
                with self.subTest(command=f"gh {group} {verb}"):
                    violations = self.check_step({"run": f"gh {group} {verb} 1"})
                    self.assertTrue(any("a write action" in v for v in violations))

    def test_gh_read_only_subcommands_are_allowed(self):
        for command in (
            "pr view", "pr list", "pr diff", "pr checks", "issue view",
            "issue list", "label list", "workflow view", "workflow list",
        ):
            with self.subTest(command=command):
                self.assertEqual(self.check_step({"run": f"gh {command} 1"}), [])

    def test_gh_api_fields_are_writes(self):
        url = "gh api repos/o/r/issues/1/comments"
        long_url = "gh api repos/an-organisation/a-repository-with-a-long-name/issues/1/comments"
        for run in (
            f"{url} -f body=hi",
            f"{url} -fbody=hi",
            f"{url} -F body=@f",
            f"{url} --raw-field body=hi",
            f"{url} --field=body=hi",
            f"{long_url} -f body=hi",
            f"{url} \\\n  -f body=hi",
            f"{url} --jq '.a | .b' -f body=hi",
            f"gh api -X GET search/issues -f q=x\n{url} -f body=hi",
            # A quoted substitution must not hide the next command.
            f'n="$(gh api repos/o/r --jq .name)"\n{url} -F body="hi"',
            f'n="$(gh api repos/o/r --jq .name)"\n{url} -f body="hi"',
            f'n="`gh api repos/o/r`"\n{url} -f body="hi"',
            f'n="$({url} -f body=hi)"',
            # Operators inside an expression or substitution do not end it.
            "gh api repos/o/r/issues/${{ github.event.number || 1 }}/comments -F body=hi",
            'gh api repos/o/r/issues/$(echo "$U" | cut -d/ -f7)/comments -F body=hi',
            "gh api repos/o/r/issues/`echo 1 | head -n1`/comments -f body=hi",
            "gh api repos/o/r/issues/${N:-$(cat n; echo)}/comments -f body=hi",
            # Text inside a value is not a method.
            f'{url} -f body="retry with -X GET"',
            f"{url} -f body='use --method GET'",
            f"{url} -H '-X GET' -f body=hi",
            f"{url} -f body=hi # not -X GET",
            f"{url} -X GET -X POST",
            # Combined short flags and other ways to write.
            f"{url} -if body=hi",
            f"{url} -iF body=hi",
            f"{url} --input body.json",
            f'{url} -X "POST"',
            f"{url} --method=DELETE",
            f"{url} \\\n  -iXPATCH",
            # Quotes in comments and here-documents do not swallow commands.
            f"# don't\n{url} -f body='hi'",
            f"cat <<EOF\ndon't\nEOF\n{url} -f body='hi'",
            f"bash <<'EOF'\n{url} -f body=hi\nEOF",
            f"echo $((1<<2))\n{url} -f body=hi",
            f"echo $'don\\'t'; {url} -f body=hi",
            # Commands handed to another shell, or run through a path.
            f"bash -c '{url} -F body=hi'",
            f'eval "{url} -f body=hi"',
            "/usr/bin/gh api repos/o/r/issues/1/comments -f body=hi",
            f"({url} 2>&1 -f body=hi)",
            f'echo "unmatched\n{url} -f body=hi',
        ):
            with self.subTest(run=run):
                violations = self.check_step({"run": run})
                self.assertTrue(any("a write action" in v for v in violations))

    def assert_writes(self, *runs):
        for run in runs:
            with self.subTest(run=run):
                violations = self.check_step({"run": run})
                self.assertTrue(any("a write action" in v for v in violations))

    def assert_allowed(self, *steps):
        for step in steps:
            with self.subTest(step=step):
                self.assertEqual(self.check_step(step), [])

    def test_quotes_comments_and_case_do_not_hide_later_writes(self):
        write = "gh api repos/o/r/issues/1/comments -F a=b"
        self.assert_writes(
            # An apostrophe in a quoted default is a literal character.
            f"echo \"${{X:-don't}}\"\necho 'x'\n{write}",
            f"x=\"${{X:-it's}}\"; {write[:-3]}a='b'",
            f"echo \"${{X-can't}} ${{Y:=won't}} ${{Z:+isn't}} ${{W:?ain't}}\"; {write} 'x'",
            f"cat <<EOF\n${{X:-don't}} $({write})\nEOF",
            # A backtick ends its substitution even inside a comment or a quote.
            f"x=`true # c`; {write}",
            f"echo \"`date #`\"; {write}",
            f"x=`echo don't`; {write} 'x'",
            # A process substitution is a word, not the end of the command.
            f"{write[:-6]}<(date) -F a=b",
            f"{write[:-6]}> >(tee log) -f a=b",
            # A case pattern's ")" does not close the substitution around it.
            "gh api repos/o/r/issues/1/comments/$(case $a in b) echo 1;; esac) -F a=b",
            f'n="$(case $a in b) {write[:-6]}-f body=hi;; esac)"',
            f"n=$(if true; then case $a in b|c) echo;; esac; fi; {write[:-6]}-f a=b)",
        )

    def test_commands_handed_to_runners_are_writes(self):
        url = "gh api repos/o/r/issues/1/comments"
        for field in ("-F a=b", "-f a=b"):
            call = f"{url} {field}"
            self.assert_writes(
                f"ssh h '{call}'",
                f"ssh h '{url}' '{field}'",
                f"retry '{call}'",
                f"with_retry 3 '{call}'",
                f"su user -c -- '{call}'",
                f"flock /tmp/l -c '{call}'",
                f"bash -c -- '{call}'",
                f"/bin/sh -ec '{call}'",
                f"bash -o pipefail -c '{call}'",
                f"eval -- '{call}'",
                f"eval '{url}' '{field}'",
                f"bash <<< '{call}'",
                f"bash<<'EOF'\n{call}\nEOF",
                f"sh -s <<EOF\n{call}\nEOF",
                f"ssh h <<EOF\n{call}\nEOF",
                f"cat <<'EOF' | bash\n{call}\nEOF",
                f"sudo bash <<-END-OF\n\t{call}\n\tEND-OF",
            )
        # A quoted -F command was reported before, whatever it is handed to.
        self.assert_writes(
            f"cmd='{url} -F a=b'\n$cmd",
            f"unknown-wrapper '{url} -F a=b'",
            f"cat > s.sh <<'EOF'\ndon't\n{url} -F a=b\nEOF\nbash ./s.sh",
        )
        for step in (
            {"uses": "nick-fields/retry@v3", "with": {"command": f"{url} -f a=b"}},
            {"uses": "appleboy/ssh-action@v1", "with": {"script": f"{url} -f a=b"}},
            {"run": "$CMD", "env": {"CMD": f"{url} -F a=b"}},
        ):
            with self.subTest(step=step):
                self.assertTrue(self.check_step(step))

    def test_flags_from_expansions_are_writes(self):
        url = "gh api repos/o/r/issues/1/comments"
        for flag in ("-F", "-f", "-if", "--field", "--raw-field", "--input"):
            field = f"{flag} a=b"
            self.assert_writes(
                f'{url} ${{BODY:+{flag} body="$BODY"}}',
                f"{url} ${{X:-{field}}}",
                f"{url} ${{X-{field}}} ${{Y:={field}}}",
                f'{url} "${{X:+{field}}}"',
                f"{url} ${{A:+${{B:+{field}}}}}",
                f"{url} ${{X/y/{field}}}",
                f"{url} ${{{{ inputs.dry && '' || '{field}' }}}}",
                f"{url} \"${{{{ inputs.dry && '' || '{field}' }}}}\"",
                f"{url} ${{X:+${{{{ '{field}' }}}}}}",
                f"{url} $(echo {field})",
                f"{url} `echo {field}`",
                f'{url} $([ -n "$B" ] && echo "{flag} body=$B")',
                f"{url} $(if true; then printf -- '{field}'; fi)",
                f"{url} ${{X:+$(echo {field})}}",
                f'{url} "$(echo {field})"',
                f'bash -c "{url} $(echo {field})"',
            )

    def test_field_on_the_gh_api_line_is_a_write(self):
        # The line match catches what the parser does not follow.
        url = "gh api repos/o/r/issues/1/comments"
        self.assert_writes(*(f"{url} {rest}" for rest in (
            '${X:+-H "Accept: ${T}" -F a=b}',
            "$(/bin/echo -F a=b)",
            "$(/usr/bin/printf -- '-F a=b')",
            "--paginate${X:+ -F a=b}",
            "-i${X:+ -F a=b}",
            "-H x${X:+ -F a=b}",
            "--silent$([ -n x ] && echo ' -F a=b')",
        )))
        # A GET on another line of the script does not excuse it, even where
        # the YAML dump of the step puts both lines on one.
        self.assert_writes(f"\tgh api -X GET x\n\t{url} $(/bin/echo -F a=b)")

    def test_here_documents_run_by_su_are_writes(self):
        call = "gh api repos/o/r/issues/1/comments -f a=b"
        self.assert_writes(
            f"su <<EOF\n{call}\nEOF",
            f"runuser -u nobody <<EOF\n{call}\nEOF",
            f"cat <<EOF | sudo su\n{call}\nEOF",
        )

    def test_expansions_that_supply_no_flag_are_allowed(self):
        url = "gh api repos/o/r/issues"
        self.assert_allowed(*({"run": run} for run in (
            f'{url}/$(echo "$U" | cut -d/ -f7)',
            f"{url}/`echo \"$U\" | cut -d/ -f7`",
            f"{url}/${{N:-$(cut -d/ -f7 n)}}",
            f"{url}/$(awk -F/ '{{print $7}}' u)",
            f"{url} $(echo --paginate)",
            f"{url} ${{P:+--paginate}} ${{Q:?pass -f first}} ${{R#-f}}",
            f"{url} ${{{{ inputs.all && '--paginate' || '' }}}}",
            f"{url}/${{{{ inputs.n || 'x-f' }}}}",
            f'{url} --jq "${{J:- -f }}"',
            f"{url} -X GET ${{B:+-f q=x}}",
            f"{url} --method GET $(echo -F q=x)",
            f"{url} -XGET ${{{{ '-f q=x' }}}}",
        )))

    def test_text_that_is_not_run_is_allowed(self):
        call = "gh api x -f a=b"
        self.assert_allowed(
            {"name": f"Explain why {call} fails", "run": "echo"},
            {"run": "echo", "env": {"HELP": call}},
            {"uses": "o/comment@v1", "with": {"body": call}},
            {"run": f'cat >> "$GITHUB_STEP_SUMMARY" <<EOF\n{call}\nEOF'},
            {"run": f"cat <<'EOF'\n$({call})\n`{call}`\nEOF"},
            {"run": f"cat <<\\EOF\n$({call})\nEOF"},
            {"run": f"bash x.sh\ncat <<-EOF\n\t{call}\n\tEOF"},
        )

    def test_gh_api_reads_are_allowed(self):
        for run in (
            "gh api -X GET search/issues -f q=x",
            "gh api search/issues --method GET --field q=x",
            "gh api search/issues --method=GET --raw-field q=x",
            "gh api -XGET search/issues \\\n  -F per_page=1",
            "gh api repos/o/r && rm -f tmp",
            "gh api repos/o/r --jq '.[] | \" -f \"'",
            "gh api repos/o/r # add -f later",
            'n="$(gh api repos/o/r)"\necho "use -f here"',
            'echo "$(gh api repos/o/r) -f"',
            'gh api search/issues -X "GET" -f q=x',
            "gh api search/issues -iXGET -f q=x",
            "gh api repos/o/r -H '-f' --jq -F",
            'echo "gh api repos/o/r -f a=b"',
            "cat <<EOF\nit's\nEOF\ngh api repos/o/r",
            "grep -c 'gh api x -f' f",
            "git commit -c 'gh api x -f a=b'",
            "bash -c 'gh api -X GET x -f a=b'",
            "gh api -X GET x -f a=b>out",
            "cmd='gh api -X GET x -F a=b'",
            "curl --retry 3 -d 'gh api x -f a=b' u",
        ):
            with self.subTest(run=run):
                self.assertEqual(self.check_step({"run": run}), [])

    def test_secret_anywhere_in_expression_is_violation(self):
        for value in (
            "${{ inputs.t || secrets.TOKEN }}",
            "${{ secrets['TOKEN'] }}",
            '${{ secrets["TOKEN"] }}',
            "${{ format('{{0}}', secrets.TOKEN) }}",
            "${{ inputs.t || secrets[ 'TOKEN' ] }}",
            "${{ SECRETS.TOKEN }}",
        ):
            with self.subTest(value=value):
                violations = self.check_step({"run": "echo", "env": {"T": value}})
                self.assertTrue(any("secrets TOKEN " in v for v in violations))

    def test_github_token_and_non_expressions_are_allowed(self):
        for value in (
            "${{ inputs.t || secrets.GITHUB_TOKEN }}",
            "${{ secrets['GITHUB_TOKEN'] }}",
            "${{ inputs.t }} secrets.TOKEN",
            "${{ secrets.github_token }}",
            "${{ contains(inputs.t, 'secrets.TOKEN') }}",
        ):
            with self.subTest(value=value):
                self.assertEqual(
                    self.check_step({"run": "echo", "env": {"T": value}}), [])

    FORK_ONLY = (
        "github.event.pull_request.head.repo.fork",
        "${{ github.event.pull_request.head.repo.fork }}",
        "github.event.pull_request.head.repo.fork == true",
        "github.event.pull_request.head.repo.fork != false",
        "github.event.pull_request.head.repo.fork && github.actor != 'x'",
        "github.event.pull_request.head.repo.full_name != github.repository",
        "github.repository != github.event.pull_request.head.repo.full_name",
        "github.event_name != 'pull_request' || github.event.pull_request.head.repo.fork",
        "true == github.event.pull_request.head.repo.fork",
        "false != github.event.pull_request.head.repo.fork",
        "!(github.event.pull_request.head.repo.full_name == github.repository)",
        "!(github.event.pull_request.head.repo.fork == false)",
        "!(!github.event.pull_request.head.repo.fork)",
        "${{ !(!(github.event.pull_request.head.repo.fork)) }}",
        "(github.event.pull_request.head.repo.fork) == true",
        "(github.event.pull_request.head.repo.fork == false) == false",
        "!github.event.pull_request.head.repo.fork == false",
        "!(contains(github.actor, 'bot') || !github.event.pull_request.head.repo.fork)",
        "!(github.event['action'] == ')' || !github.event.pull_request.head.repo.fork)",
    )
    SAME_REPO = (
        "!github.event.pull_request.head.repo.fork",
        "${{ !github.event.pull_request.head.repo.fork }}",
        "github.event.pull_request.head.repo.fork == false",
        "false == github.event.pull_request.head.repo.fork",
        "github.event.pull_request.head.repo.fork != true",
        "github.event.pull_request.head.repo.full_name == github.repository",
        "!(github.event_name == 'pull_request' && github.event.pull_request.head.repo.fork)",
        "!(github.event.pull_request.head.repo.full_name != github.repository)",
        "true != github.event.pull_request.head.repo.fork",
        "!(contains(github.actor, 'bot') || github.event.pull_request.head.repo.fork)",
        "!(github.event['action'] == ')' || github.event.pull_request.head.repo.fork)",
        "(github.event.pull_request.head.repo.fork) == false",
        "!(!(!github.event.pull_request.head.repo.fork))",
        "!startsWith(github.head_ref, format('{0}/', 'bot')) && "
        "!(github.event.pull_request.head.repo.fork)",
    )
    SECRET_ENV = {"T": "${{ secrets.TOKEN }}"}
    FORK_FLAG = {"IS_FORK": "${{ github.event.pull_request.head.repo.fork }}"}

    def check_job(self, condition, *steps):
        job = {"runs-on": "ubuntu-latest", "if": condition, "steps": list(steps)}
        return self.check(
            "job.yml",
            "on: pull_request\npermissions: {}\n"
            + yaml.safe_dump({"jobs": {"build": job}}, sort_keys=False),
        )

    def test_inverted_step_condition_is_violation(self):
        for cond in self.FORK_ONLY:
            for step in (
                {"if": cond, "run": "git push"},
                {"if": cond, "run": "echo", "env": self.SECRET_ENV},
                # A fork flag beside it does not make a fork-only step safe.
                {"if": cond, "run": "git push", "env": self.FORK_FLAG},
            ):
                with self.subTest(step=step):
                    self.assertEqual(len(self.check_step(step)), 1)

    def test_inverted_job_condition_is_violation(self):
        for cond in self.FORK_ONLY:
            for step in ({"run": "git push"}, {"run": "git push", "env": self.FORK_FLAG}):
                with self.subTest(cond=cond, step=step):
                    self.assertEqual(len(self.check_job(cond, step)), 1)

    def test_same_repo_conditions_are_allowed(self):
        for cond in self.SAME_REPO:
            with self.subTest(cond=cond):
                self.assert_allowed({"if": cond, "run": "git push"})
                self.assertEqual(self.check_job(cond, {"run": "git push"}), [])

    def test_preflight_fork_flags_are_allowed(self):
        run = 'echo "fork=${{ github.event.pull_request.head.repo.fork }}" >> "$GITHUB_OUTPUT"'
        for preflight in (
            {"id": "pre", "run": run},
            {"id": "pre", "run": "./check.sh", "env": self.FORK_FLAG},
        ):
            with self.subTest(preflight=preflight):
                self.assertEqual(self.check_job(
                    "github.actor != 'x'",
                    preflight,
                    {"if": "steps.pre.outputs.fork != 'true'", "run": "git push"},
                ), [])
        self.assert_allowed({"run": "git push", "env": self.FORK_FLAG})
        # A preflight that runs only on forks may set a skip flag.
        for cond in self.FORK_ONLY:
            with self.subTest(cond=cond):
                self.assertEqual(self.check_job(
                    "github.actor != 'x'",
                    {"id": "pre", "if": cond, "run": 'echo "skip=true" >> "$GITHUB_OUTPUT"'},
                    {"if": "steps.pre.outputs.skip != 'true'", "run": "git push"},
                ), [])

    def test_main_returns_exit_code(self):
        header = (
            "on: pull_request\npermissions:\n  contents: read\njobs:\n  b:\n"
            "    permissions:\n      contents: read\n    runs-on: ubuntu-latest\n    steps:\n"
        )
        for name, text in {
            "ok.yml": header + "      - run: echo\n",
            "bad.yml": header + "      - run: git push https://x@github.com/o/r.git\n",
        }.items():
            self.write(name, text)
        os.environ["WORKFLOWS_DIR"] = str(self.workflows)
        try:
            self.assertEqual(fork_safety.main([]), 1)
        finally:
            del os.environ["WORKFLOWS_DIR"]


if __name__ == "__main__":
    unittest.main(verbosity=2)
