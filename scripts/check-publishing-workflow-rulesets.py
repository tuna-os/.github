#!/usr/bin/env python3
"""Fail when a publishing workflow trusts a branch or tag without a ruleset."""
from __future__ import annotations

import base64
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

ORG = "tuna-os"
WRITE_SCOPES = {"packages", "contents", "id-token"}
KEY_VALUE = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$")
BRANCH_REF = re.compile(r"refs/heads/([-A-Za-z0-9._/]+)")
BRANCH_COMPARISON = re.compile(r"(?:==|!=)")
BLOCK_SCALAR = re.compile(r"[>|](?:[+-][1-9]?|[1-9][+-]?)?")
TAG_RULESET_INCLUDES = {"*", "v*", "v**", "~ALL"}


class ScanError(Exception):
    """A GitHub API or input error that prevents a trustworthy scan."""


@dataclass(frozen=True)
class WorkflowRef:
    ref: str
    line: int
    kind: str


def _clean_value(value: str) -> str:
    value = value.split("#", 1)[0].strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    return value


def _entry(raw: str) -> tuple[int, str, str] | None:
    indent = len(raw) - len(raw.lstrip(" "))
    match = KEY_VALUE.match(raw.strip())
    if not match:
        return None
    return indent, match.group(1), match.group(2)


def has_write_permission(text: str) -> bool:
    """Find explicit write scopes under workflow- or job-level permissions."""
    stack: list[tuple[int, str]] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        entry = _entry(raw)
        if not entry:
            continue
        indent, key, value = entry
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parents = tuple(part for _, part in stack)

        if key == "permissions" and (
            not parents or (len(parents) == 2 and parents[0] == "jobs")
        ):
            if _clean_value(value) == "write-all":
                return True
            inline = re.findall(
                r"(packages|contents|id-token)\s*:\s*write\b", value
            )
            if inline:
                return True
            stack.append((indent, key))
            continue

        if parents and parents[-1] == "permissions" and key in WRITE_SCOPES:
            if _clean_value(value) == "write":
                return True
        stack.append((indent, key))
    return False


def _inline_tag_values(value: str) -> list[str]:
    value = value.strip()
    if not (value.startswith("[") and value.endswith("]")):
        return []
    return [_clean_value(item) for item in value[1:-1].split(",") if item.strip()]


def workflow_refs(text: str) -> list[WorkflowRef]:
    """Return branch comparisons and v* push-tag triggers with source lines."""
    refs: list[WorkflowRef] = []
    lines = text.splitlines()
    for index, raw in enumerate(lines):
        if raw.lstrip().startswith("#"):
            continue
        entry = _entry(raw)
        if not entry and raw.lstrip().startswith("- "):
            indent = len(raw) - len(raw.lstrip(" "))
            item_entry = _entry(raw[indent + 2:])
            if item_entry:
                entry = (indent + 2, item_entry[1], item_entry[2])
        if not entry or entry[1] != "if":
            continue
        indent, _, value = entry
        value = value.strip()
        block_scalar = BLOCK_SCALAR.fullmatch(value) is not None
        scalar_lines = [] if block_scalar else [(index + 1, value)]
        for number, continuation in enumerate(lines[index + 1:], start=index + 2):
            if continuation.strip():
                continuation_indent = len(continuation) - len(continuation.lstrip(" "))
                if continuation_indent <= indent:
                    break
                scalar_lines.append((number, continuation.strip()))
            elif block_scalar or scalar_lines:
                scalar_lines.append((number, ""))

        scalar = " ".join(part for _, part in scalar_lines)
        if "github.ref" not in scalar or not BRANCH_COMPARISON.search(scalar):
            continue
        offsets: list[tuple[int, int]] = []
        offset = 0
        for number, part in scalar_lines:
            offsets.append((offset, number))
            offset += len(part) + 1
        for match in BRANCH_REF.finditer(scalar):
            source_line = offsets[0][1]
            for start, number in offsets:
                if start > match.start():
                    break
                source_line = number
            refs.append(
                WorkflowRef(
                    f"refs/heads/{match.group(1)}",
                    source_line,
                    "branch",
                )
            )

    stack: list[tuple[int, str]] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        parents = tuple(part for _, part in stack)

        if stripped.startswith("- "):
            if parents == ("on", "push", "tags"):
                tag = _clean_value(stripped[2:])
                if tag == "v*":
                    refs.append(WorkflowRef("refs/tags/v*", number, "tag"))
            continue

        entry = _entry(raw)
        if not entry:
            continue
        _, key, value = entry
        if parents == ("on", "push") and key == "tags":
            if _clean_value(value) == "v*":
                refs.append(WorkflowRef("refs/tags/v*", number, "tag"))
            for tag in _inline_tag_values(value):
                if tag == "v*":
                    refs.append(WorkflowRef("refs/tags/v*", number, "tag"))
        stack.append((indent, key))

    return sorted(set(refs), key=lambda item: (item.line, item.ref, item.kind))


def _tag_ruleset_covers_vstar(rulesets: list[dict[str, Any]]) -> bool:
    for ruleset in rulesets:
        if ruleset.get("enforcement") != "active" or ruleset.get("target") != "tag":
            continue
        conditions = ruleset.get("conditions")
        if not isinstance(conditions, dict):
            continue
        ref_name = conditions.get("ref_name")
        if not isinstance(ref_name, dict):
            continue
        include = ref_name.get("include")
        exclude = ref_name.get("exclude") or []
        if not isinstance(include, list) or not all(isinstance(item, str) for item in include):
            continue
        if not isinstance(exclude, list) or not all(isinstance(item, str) for item in exclude):
            continue
        include = [pattern.removeprefix("refs/tags/") for pattern in include]
        exclude = [pattern.removeprefix("refs/tags/") for pattern in exclude]
        exclusions_overlap = any(
            pattern == "~ALL" or pattern.startswith(("v", "*", "?", "["))
            for pattern in exclude
        )
        if any(pattern in TAG_RULESET_INCLUDES for pattern in include) and not exclusions_overlap:
            return True
    return False


def check_ref(
    repository: str,
    workflow: str,
    ref: WorkflowRef,
    api_call: Callable[[str], Any],
) -> list[str]:
    """Return a report if the applicable ruleset query does not cover this ref."""
    if ref.kind == "branch":
        branch = ref.ref.removeprefix("refs/heads/")
        endpoint = f"repos/{repository}/rules/branches/{quote(branch, safe='')}"
        result = api_call(endpoint)
        if not isinstance(result, list):
            raise ScanError(f"{endpoint}: expected a JSON array")
        if any(not isinstance(item, dict) for item in result):
            raise ScanError(f"{endpoint}: expected rule objects")
        covered = bool(result)
    else:
        endpoint = f"repos/{repository}/rulesets?includes_parents=true&targets=tag"
        result = api_call(endpoint)
        if not isinstance(result, list):
            raise ScanError(f"{endpoint}: expected a JSON array")
        if any(not isinstance(item, dict) for item in result):
            raise ScanError(f"{endpoint}: expected ruleset objects")
        covered = _tag_ruleset_covers_vstar(result)

    if covered:
        return []
    return [
        f"{repository} .github/workflows/{workflow}:{ref.line}: {ref.ref} has no covering ruleset"
    ]


def check_workflow(
    repository: str,
    workflow: str,
    text: str,
    api_call: Callable[[str], Any],
) -> list[str]:
    refs = workflow_refs(text)
    if not has_write_permission(text):
        refs = [ref for ref in refs if ref.kind == "tag"]
    findings: list[str] = []
    for ref in refs:
        findings.extend(check_ref(repository, workflow, ref, api_call))
    return findings


def scan_repository(repository: str, api_call: Callable[..., Any]) -> list[str]:
    directory = f"repos/{repository}/contents/.github/workflows"
    files = api_call(directory, paginate=True)
    if not isinstance(files, list):
        raise ScanError(f"{directory}: expected a JSON array")

    findings: list[str] = []
    for item in files:
        if not isinstance(item, dict):
            raise ScanError(f"{directory}: expected file objects")
        name = item.get("name", "")
        if item.get("type") != "file" or not isinstance(name, str):
            continue
        if not name.endswith((".yml", ".yaml")):
            continue
        path = f"{directory}/{quote(name, safe='')}"
        content = api_call(path)
        if not isinstance(content, dict) or content.get("encoding") != "base64":
            raise ScanError(f"{path}: expected base64 file content")
        try:
            encoded = re.sub(r"\s", "", content["content"])
            text = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (KeyError, ValueError, UnicodeDecodeError) as error:
            raise ScanError(f"{path}: invalid base64 workflow content: {error}") from error
        findings.extend(check_workflow(repository, name, text, api_call))
    return findings


def _gh_api(endpoint: str, *, paginate: bool = False) -> Any:
    command = ["gh", "api"]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    command.append(endpoint)
    result = subprocess.run(
        command,
        capture_output=True,
        check=False,
        text=True,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise ScanError(f"gh api {endpoint} failed: {detail}")
    try:
        response = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ScanError(f"gh api {endpoint} returned invalid JSON: {error}") from error
    if not paginate:
        return response
    if not isinstance(response, list):
        raise ScanError(f"gh api {endpoint} returned an invalid paginated response")
    if any(isinstance(page, list) for page in response):
        if not all(isinstance(page, list) for page in response):
            raise ScanError(f"gh api {endpoint} returned an invalid paginated response")
        return [item for page in response for item in page]
    return response


def load_repositories(path: Path) -> list[str]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ScanError(f"cannot read repository config {path}: {error}") from error
    repositories = config.get("repositories") if isinstance(config, dict) else None
    if (
        not isinstance(repositories, list)
        or not repositories
        or any(
            not isinstance(name, str)
            or not re.fullmatch(r"[A-Za-z0-9_.-]+", name)
            for name in repositories
        )
        or len(set(repositories)) != len(repositories)
    ):
        raise ScanError(f"{path}: repositories must be a non-empty list of unique repository names")
    return repositories


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    config = Path(args[0]) if args else Path(".github/publishing-workflow-rulesets.json")
    try:
        findings: list[str] = []
        for repository in load_repositories(config):
            findings.extend(scan_repository(f"{ORG}/{repository}", _gh_api))
    except ScanError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    if findings:
        print(f"FAIL: {len(findings)} publishing workflow ref(s) lack ruleset coverage:")
        for finding in findings:
            print(f"  - {finding}")
        return 1
    print("OK: all publishing workflow refs have ruleset coverage.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
