#!/usr/bin/env python3
"""Verify that pull_request workflows survive execution from forks.

tuna-os/.github#275: extracted from the 140-line heredoc in
``reusable-fork-safety.yml``. On a ``pull_request`` raised from a fork GitHub
issues a read-only token and empties every secret, so this checks that:

  1. every ``pull_request`` workflow declares an explicit ``permissions:`` block
     (or a job that only ``uses:`` another workflow),
  2. no workflow uses ``pull_request_target`` (it runs with secrets against
     untrusted code) -- checked for every workflow, with or without a
     ``pull_request`` trigger beside it, and
  3. every step that writes or references a secret is guarded by a fork-aware
     ``if:`` condition.

The YAML loading and trigger normalisation live in ``workflow_introspector``;
this module is the fork-safety rules and the CLI. Run through
``.github/actions/fork-safety-check`` so it executes against the calling
repository's checkout.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path

import yaml
from shell_words import EXPRESSION, SHELLS, shell_commands, split_substitutions
from workflow_introspector import get_triggers, load_workflow

DEFAULT_WORKFLOWS_DIR = ".github/workflows"

# Commands that perform a write against the GitHub API or the filesystem. A
# pull_request-from-fork step running any of these with the (read-only, secretless)
# fork token is the failure mode the check guards against.
WRITE_ACTIONS = re.compile(
    r"git push|gh pr (comment|create|edit|review|merge|close|reopen|ready|lock|unlock)"
    r"|gh issue (comment|create|edit|close|reopen|delete|lock|unlock|transfer|pin|unpin)"
    r"|gh label (create|edit|delete)|gh workflow (run|enable|disable)"
    r"|gh api [^\n]*(--method|-X) ?(POST|PATCH|PUT|DELETE)"
    r"|gh release |actions/github-script"
)
# A ``-F`` written after ``gh api`` on one line is a write, whatever the parser
# makes of it, unless that line sets the method to GET.
FIELD_LINE = re.compile(r"gh api [^\n]*-F ")
EXPLICIT_GET = re.compile(r"""(?:(?<![\w-])-i*X|--method)["']?[ =]*["']?GET\b""")
# The ``gh api`` flags that take a value; the first group puts it in the body.
BODY_FLAGS = {"-f", "-F", "--field", "--raw-field", "--input"}
VALUE_FLAGS = BODY_FLAGS | {
    "-X", "--method", "-H", "--header", "-q", "--jq", "-t", "--template",
    "-p", "--preview", "--hostname", "--cache",
}
WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}
# The start of a ``${X:-word}`` or ``${X/y/word}`` expansion, up to the word it
# may put on the command line. ``${X:?message}`` and ``${X#pattern}`` put none.
OPERATOR = re.compile(r"\$\{!?[\w@*]+(?:\[[^]]*\])?(?::?[-=+]|//?[^/}]*/)")
# Commands whose arguments are their output.
PRINTERS = {"echo", "printf"}
GH_API = re.compile(r"\bgh\s+api\s")
# Commands, besides shells, ``eval``, ``ssh`` and ``*retry*``, that run an argument.
RUNNERS = {"su", "runuser", "flock", "watch"}
# The ``with:`` inputs of actions that are shell scripts.
SCRIPT_INPUTS = {"run", "script", "command", "on_retry_command", "new_command_on_retry"}
# secrets.NAME or secrets['NAME'], but not the read-only GITHUB_TOKEN. A string
# literal is matched first (no group) so that its text is not read as a reference.
SECRET_REF = re.compile(
    r"""(?<![\w.-])secrets\s*(?:\.\s*|\[\s*['"])(?!GITHUB_TOKEN\b)([A-Za-z0-9_]+)"""
    r"""|'[^']*'""",
    re.IGNORECASE,
)
# ``if:`` conditions that prove the step did not run on an untrusted fork push.
FORK_GUARDS = (
    "github.event_name != 'pull_request'",
    'github.event_name != "pull_request"',
    "github.event_name == 'workflow_dispatch'",
    "head.repo.fork",
    "head.repo.full_name",
    "IS_FORK",
    "no_r2_credentials",
)
# The tokens of an ``if:`` expression. ``${{`` and ``}}`` are matched outside the
# group, so they are dropped.
TOKEN = re.compile(
    r"""\$\{\{|\}\}|('[^']*'|&&|\|\||[=!<>]=|[!<>(),]"""
    r"""|(?:[^\s'&|=!<>(),\[\]$}]|\[[^\]]*\])+)"""
)
# Binary operators, loosest first.
PRECEDENCE = (("||",), ("&&",), ("==", "!="), ("<", "<=", ">", ">="))


def _parse(tokens: list[str], level: int = 0):
    """Parse ``tokens`` (next one last) into a name or an ``(op, *operands)`` tuple."""
    if level < len(PRECEDENCE):
        node = _parse(tokens, level + 1)
        while tokens and tokens[-1] in PRECEDENCE[level]:
            node = (tokens.pop(), node, _parse(tokens, level + 1))
        return node
    token = tokens.pop()
    if token == "!":
        return ("!", _parse(tokens, level))
    if token == "(":
        node = _parse(tokens)
        tokens.pop()
        return node
    if tokens and tokens[-1] == "(":  # A function call: its result is unknown.
        tokens.pop()
        while tokens[-1] != ")":
            if tokens[-1] == ",":
                tokens.pop()
            else:
                _parse(tokens)
        tokens.pop()
        return ("call",)
    return token


def _selects_fork(node, negated: bool = False) -> bool:
    """True if ``node``, under an odd number of ``!`` if ``negated``, picks forks."""
    if isinstance(node, str):
        return not negated and node.endswith("head.repo.fork")
    op, *operands = node
    if op == "!":
        return _selects_fork(operands[0], not negated)
    if op in ("||", "&&"):
        return any(_selects_fork(o, negated) for o in operands)
    if op not in ("==", "!="):
        return False
    for literal, other in (operands, operands[::-1]):
        if literal in ("true", "false"):
            # ``== false`` and ``!= true`` negate the other side.
            flips = (op == "==") != (literal == "true")
            return _selects_fork(other, negated != flips)
    names = [o for o in operands if isinstance(o, str)]
    other_repo = "github.repository" in names and any(
        n.endswith("head.repo.full_name") for n in names
    )
    return other_repo and (op == "!=") != negated


def is_inverted_guard(condition: str) -> bool:
    """True if the ``if:`` condition ``condition`` selects fork pull requests."""
    tokens = [t for t in TOKEN.findall(condition) if t][::-1]
    try:
        return bool(tokens) and _selects_fork(_parse(tokens))
    except IndexError:  # Not an expression GitHub would run.
        return False


def is_fork_aware(text: str) -> bool:
    """True if ``text`` contains any fork-aware ``if:`` guard."""
    return any(g in text for g in FORK_GUARDS)


def _strings(node):
    """Yield every string value in ``node``, as loaded (not re-serialised)."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _strings(value)


def _scripts(step: dict):
    """Yield the strings of ``step`` that a shell runs."""
    inputs = step.get("with")
    candidates = [step.get("run")]
    if isinstance(inputs, dict):
        candidates += [value for key, value in inputs.items() if key in SCRIPT_INPUTS]
    yield from (c for c in candidates if isinstance(c, str))


def _handed_on(words: list[str]):
    """Yield the arguments of a command that another shell may run."""
    for i, word in enumerate(words):
        name, args = word.rsplit("/", 1)[-1], words[i + 1:]
        if name == "eval":
            yield " ".join(a for a in args if a != "--")
        elif name == "ssh":
            yield from args
            yield " ".join(args)
        elif name in SHELLS:
            here = any(a.startswith("<<<") for a in args)
            if here or any(re.fullmatch(r"-[A-Za-z]*c[A-Za-z]*", a) for a in args):
                yield from (a.removeprefix("<<<") for a in args)
        elif name in RUNNERS or re.fullmatch(r"(?!-)[\w.-]*retry[\w.-]*", name):
            yield from args


def _field_line(text: str) -> bool:
    """True if a line of ``text`` matches ``FIELD_LINE`` and does not set GET."""
    return any(
        FIELD_LINE.search(line) and not EXPLICIT_GET.search(line)
        for line in text.split("\n")
    )


def _api_writes(script: str, body_flags=BODY_FLAGS) -> bool:
    """True if the shell script ``script`` has a ``gh api`` command that writes."""
    for words in shell_commands(script):
        for i, word in enumerate(words):
            if word.rsplit("/", 1)[-1] == "gh" and words[i + 1:i + 2] == ["api"]:
                if _writes(words[i + 2:], body_flags):
                    return True
            if _quoted_writes(word, script):
                return True
        for inner in _handed_on(words):
            if inner != script and _api_writes(inner, body_flags):
                return True
    return False


def _quoted_writes(text: str, parent: str | None = None) -> bool:
    """True if ``text``, which may never be run, holds ``gh api`` with ``-F``.

    A command kept in a variable or a file is run later. Only ``-F`` counts
    here: it was reported wherever it stood, and ``-f`` in prose must not be.
    """
    return any(
        text[m.start():] != parent and _api_writes(text[m.start():], {"-F"})
        for m in GH_API.finditer(text)
    )


def _expanded_flag(arg: str, body_flags) -> bool:
    """True if an expansion or expression in ``arg`` may supply a body flag.

    That is a flag in the word of a ``${X:+word}``, in a string of a ``${{ }}``
    expression, or printed by a substitution. A flag of another command in a
    substitution, such as ``cut -f7``, is that command's own.
    """
    short = "".join(f[1] for f in body_flags if not f.startswith("--"))
    alternatives = [rf"-i*[{short}]"]
    alternatives += [rf"{f}(?![\w-])" for f in body_flags if f.startswith("--")]
    flag = re.compile(rf"""(?<![^\s"'])(?:{"|".join(alternatives)})""")
    text, commands = split_substitutions(arg)
    supplied = [
        literal
        for expression in EXPRESSION.findall(text)
        for literal in re.findall(r"'([^']*)'", expression)
    ]
    text = EXPRESSION.sub(" ", text)
    supplied += [text[m.end():].split("}")[0] for m in OPERATOR.finditer(text)]
    for words in commands:
        printer = next((i for i, w in enumerate(words) if w in PRINTERS), None)
        if printer is not None:
            supplied += words[printer + 1:]
    return any(flag.search(s) for s in supplied)


def _writes(args, body_flags) -> bool:
    """True if ``gh api`` with these arguments sends anything but a read.

    An explicit method decides. Without one, a field or ``--input`` makes it POST.
    """
    method, has_body = None, False
    rest = iter(args)
    for arg in rest:
        if arg.startswith("--"):
            flag, equals, value = arg.partition("=")
        else:
            # ``-i`` takes no value, so other short flags may follow it: ``-if``.
            short = re.match(r"-i*([A-Za-z])(.*)", arg, re.DOTALL)
            if not short:
                has_body = has_body or _expanded_flag(arg, body_flags)
                continue
            flag, value = "-" + short[1], short[2].removeprefix("=")
            equals = value
        if flag not in VALUE_FLAGS:
            continue
        if not equals:
            value = next(rest, "")
        if flag in ("-X", "--method"):
            method = value.upper()
        elif flag in body_flags:
            has_body = True
    return method in WRITE_METHODS or (has_body and method != "GET")


def validate_fork_safety(workflows_dir: str = DEFAULT_WORKFLOWS_DIR):
    """Return the list of fork-safety violations for ``workflows_dir``."""
    directory = Path(workflows_dir)
    if not directory.is_dir():
        print(f"No workflows directory found at {directory}")
        return []

    files = sorted(directory.glob("*.yml")) + sorted(directory.glob("*.yaml"))
    triggers = {f: get_triggers(load_workflow(f)) for f in files}
    pr_workflows = [f for f in files if "pull_request" in triggers[f]]
    # The usual pull_request_target workflow has no pull_request trigger, so it
    # is not in pr_workflows. Rules 1 and 3 are about the read-only fork token
    # and do not apply to it; rule 2 does.
    target_only = [
        f for f in files
        if "pull_request_target" in triggers[f] and f not in pr_workflows
    ]

    print(f"Checking {len(pr_workflows)} pull_request workflow(s) in {directory}...")
    violations = []
    for wf in pr_workflows:
        violations.extend(_check_workflow(wf))
    for wf in target_only:
        violations.append(_pull_request_target_violation(wf))
    return violations


def _pull_request_target_violation(wf: Path) -> str:
    return f"{wf.name}: uses `pull_request_target` which exposes secrets to untrusted code."


def _check_workflow(wf: Path):
    doc = load_workflow(wf)
    jobs = doc.get("jobs") or {}

    # 1. Top-level permissions declared, or every job is a thin wrapper around
    #    another workflow (which carries its own permissions).
    violations = []
    if "permissions" not in doc:
        missing = [
            j for j, body in jobs.items()
            if "permissions" not in (body or {}) and "uses" not in (body or {})
        ]
        if missing:
            violations.append(
                f"{wf.name}: jobs {missing} lack explicit `permissions:` declaration."
            )

    # 2. pull_request_target runs untrusted code with the secret store attached.
    if "pull_request_target" in get_triggers(doc):
        violations.append(_pull_request_target_violation(wf))

    # 3. Each write/secret step must be guarded against forks.
    for job_id, job in jobs.items():
        job = job or {}
        job_cond = str(job.get("if", ""))
        job_inverted = is_inverted_guard(job_cond)
        job_guard = not job_inverted and is_fork_aware(job_cond)
        steps = job.get("steps") or []
        aware_ids = {
            s.get("id") for s in steps
            if s.get("id") and is_fork_aware(
                str(s.get("if", "")) + yaml.dump(s.get("env") or {}) + str(s.get("run", ""))
            )
        }
        for step in steps:
            texts = list(_strings(step))
            needs_write = (
                bool(WRITE_ACTIONS.search(yaml.dump(step)))
                or any(_api_writes(t) for t in _scripts(step))
                or any(_quoted_writes(t) or _field_line(t) for t in texts)
            )
            secrets = [
                name
                for t in texts
                for expression in EXPRESSION.findall(t)
                for name in SECRET_REF.findall(expression)
                if name
            ]
            if not needs_write and not secrets:
                continue
            cond = str(step.get("if", ""))
            inverted = is_inverted_guard(cond)
            if (
                job_guard
                or (not inverted and is_fork_aware(cond))
                or step.get("continue-on-error")
            ):
                continue
            # A fork flag in ``env:`` or ``run:``, or a preflight output, does
            # not excuse a condition that selects forks.
            if not inverted and not job_inverted:
                env_text = yaml.dump(step.get("env") or {})
                step_text = env_text + "\n" + str(step.get("run", ""))
                guarded_by_preflight = any(f"steps.{sid}.outputs" in cond for sid in aware_ids)
                if guarded_by_preflight or is_fork_aware(step_text):
                    continue
            what = "secrets " + ",".join(sorted(set(secrets))) if secrets else "a write action"
            violations.append(
                f"{wf.name}: job {job_id!r} step {step.get('name', '?')!r} "
                f"uses {what} without fork guard"
            )
    return violations


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Check pull_request workflows for fork safety.")
    parser.add_argument(
        "--workflows-dir", default=os.environ.get("WORKFLOWS_DIR", DEFAULT_WORKFLOWS_DIR)
    )
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    violations = validate_fork_safety(args.workflows_dir)
    if violations:
        print(f"❌ Fork safety violations found ({len(violations)}):")
        for v in violations:
            print(f"  • {v}")
        return 1
    print("✅ All pull_request workflows are fork-safe.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
