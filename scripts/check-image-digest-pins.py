#!/usr/bin/env python3
"""Require registry image references to pin a sha256 digest.

Scans GitHub workflows, Justfiles, Containerfiles, and any extra paths passed
with --extra. This is a dependency-free text check, not a YAML or shell parser;
it recognizes image fields, image assignments, and common container CLI
commands. Images published under ghcr.io/tuna-os/ are exempt.

Usage:
    python3 scripts/check-image-digest-pins.py [ROOT] [--extra PATH]
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

IMAGE_REFERENCE_RE = re.compile(
    r"""
    (?:(?P<registry>[A-Za-z0-9.-]+(?::[0-9]+)?)/)?
    (?P<name>[A-Za-z0-9_][A-Za-z0-9_./-]*?)
    (?::(?P<tag>[^:\s"'`,;@)\]}]+))?
    (?:@(?P<digest>[^\s"'`,;)\]}]+))?
    (?=$|[\s"'`,;)\]}])
    """,
    re.VERBOSE,
)
IMAGE_FIELD_RE = re.compile(
    r"""(?:^|[\s,{])["']?(?:image|container)["']?\s*:\s*["']?$""",
    re.IGNORECASE,
)
IMAGE_ASSIGNMENT_RE = re.compile(
    r"""(?:^|[\s,{])["']?(?:[A-Za-z_][A-Za-z0-9_-]*_)?IMAGE["']?\s*(?::=|=|:)\s*["']?$""",
    re.IGNORECASE,
)
DOCKER_ACTION_REFERENCE_RE = re.compile(
    r"""(?:^|[\s,{])["']?uses["']?\s*:\s*["']?docker://""",
    re.IGNORECASE,
)
CONTAINER_COMMAND_RE = re.compile(r"\b(?:docker|podman|buildah|skopeo)\s+", re.IGNORECASE)
SHELL_SEPARATOR_RE = re.compile(r"&&|\|\||[;|]")
CONTAINERFILE_COMMAND_RE = re.compile(r"^\s*(?:FROM\b|COPY\b.*--from=)", re.IGNORECASE)
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$", re.IGNORECASE)
PYTHON_ARG_ATTRIBUTE_RE = re.compile(r"\b_args\.[A-Za-z_][A-Za-z0-9_]*")
PARTIAL_IMAGE_NAME_ASSIGNMENT_RE = re.compile(
    r"""(?:^|[\s,{])["']?cache_image["']?\s*(?::=|=|:)\s*["']?$""",
    re.IGNORECASE,
)
DYNAMIC_OPTION_VARIABLE_RE = re.compile(r"^\$[A-Za-z_][A-Za-z0-9_]*_flag$")
SHELL_REDIRECTION_RE = re.compile(r"^(?:\d+)?(?:>>?|<<?|&>>?)")
LOCAL_ARGUMENT_RE = re.compile(
    r"^(?:oci(?:-archive)?:|dev/null(?:/|$)|\.{1,2}/|/|tmp/)"
)
CONTAINER_OPTIONS_WITH_VALUES = {
    "-h",
    "-m",
    "-e",
    "--add-host",
    "--cap-add",
    "--cap-drop",
    "--cidfile",
    "--cpus",
    "--device",
    "--dns",
    "--env",
    "--env-file",
    "--hostname",
    "--ipc",
    "--label-file",
    "-l",
    "--label",
    "--log-driver",
    "--memory",
    "--mount",
    "--name",
    "--network",
    "--platform",
    "--pid",
    "-p",
    "--publish",
    "--pull",
    "--restart",
    "--security-opt",
    "--shm-size",
    "--tmpfs",
    "--ulimit",
    "-u",
    "--user",
    "--userns",
    "-v",
    "--volume",
    "-w",
    "--workdir",
    "--entrypoint",
}


def _first_container_cli_image(arguments: str) -> str | None:
    """Find the image after CLI options and their separate values."""
    tokens = arguments.split()
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if "$" in token or "{{" in token:
            if DYNAMIC_OPTION_VARIABLE_RE.fullmatch(token.strip("'\"")):
                continue
            return None
        if SHELL_REDIRECTION_RE.match(token):
            continue
        if not token.startswith("-"):
            return token
        if "=" not in token and token in CONTAINER_OPTIONS_WITH_VALUES:
            index += 1
    return None


def _is_image_reference_line(line: str, path: Path) -> bool:
    """Whether a line places references in a known container-image context."""
    if path.name.startswith("Containerfile") and CONTAINERFILE_COMMAND_RE.match(line):
        return True
    if DOCKER_ACTION_REFERENCE_RE.search(line):
        return True
    for match in IMAGE_REFERENCE_RE.finditer(line):
        prefix = line[: match.start()]
        if (
            IMAGE_FIELD_RE.search(prefix)
            or IMAGE_ASSIGNMENT_RE.search(prefix)
            or CONTAINER_COMMAND_RE.search(prefix)
        ):
            return True
    return False


def _logical_lines(text: str) -> list[tuple[int, str]]:
    """Join backslash-continued physical lines, retaining their starting line."""
    logical_lines = []
    current_lines = []
    start_line = 1
    for line_number, line in enumerate(text.splitlines(), 1):
        if not current_lines:
            start_line = line_number
        if line.endswith("\\"):
            current_lines.append(line[:-1])
            continue
        current_lines.append(line)
        logical_lines.append((start_line, " ".join(current_lines)))
        current_lines = []
    if current_lines:
        logical_lines.append((start_line, " ".join(current_lines)))
    return logical_lines


def _check_file(path: Path, root: Path) -> list[str]:
    violations = []
    stage_aliases = set()
    stage_count = 0
    try:
        relative_path = path.relative_to(root).as_posix()
    except ValueError:
        relative_path = str(path)

    content = path.read_text(encoding="utf-8")
    for line_number, line in _logical_lines(content):
        if line.lstrip().startswith("#") or not _is_image_reference_line(line, path):
            continue
        reference_line = line
        allow_unqualified_command = False
        is_from = False
        stage_alias = None
        if path.name.startswith("Containerfile"):
            from_match = re.match(r"^\s*FROM\b", line, re.IGNORECASE)
            copy_match = re.search(r"--from=", line, re.IGNORECASE)
            if from_match:
                is_from = True
                reference_line = line[from_match.end() :].lstrip()
                platform_match = re.match(
                    r"--platform=\S+\s+", reference_line, re.IGNORECASE
                )
                if platform_match:
                    reference_line = reference_line[platform_match.end() :]
                alias_match = re.search(
                    r"\s+AS\s+([A-Za-z0-9_.-]+)(?:\s|$)",
                    reference_line,
                    re.IGNORECASE,
                )
                if alias_match:
                    stage_alias = alias_match.group(1).lower()
                image_match = IMAGE_REFERENCE_RE.match(reference_line)
                if image_match:
                    image_name = image_match.group("name")
                    is_local_stage = (
                        image_match.group("registry") is None
                        and image_match.group("tag") is None
                        and image_match.group("digest") is None
                        and image_name.lower() in stage_aliases
                    )
                    if is_local_stage or (
                        image_name.lower() == "scratch"
                        and image_match.group("registry") is None
                        and image_match.group("tag") is None
                        and image_match.group("digest") is None
                    ):
                        reference_line = ""
            elif copy_match:
                reference_line = line[copy_match.end() :]
                source_match = re.match(r"\s*([^\s]+)", reference_line)
                if source_match:
                    source = source_match.group(1).strip("'\"")
                    is_local_stage = (
                        source.lower() in stage_aliases
                        or (source.isdecimal() and int(source) < stage_count)
                    )
                    if is_local_stage:
                        reference_line = ""
                    elif (
                        "/" not in source
                        and ":" not in source
                        and not source.isdecimal()
                    ):
                        reference_line = ""
                if reference_line:
                    reference_line = reference_line.lstrip()
            reference_candidates = [(reference_line, allow_unqualified_command)]
        else:
            command_matches = list(CONTAINER_COMMAND_RE.finditer(line))
            if command_matches:
                reference_candidates = []
                for index, command_match in enumerate(command_matches):
                    segment_start = command_match.end()
                    segment_end = (
                        command_matches[index + 1].start()
                        if index + 1 < len(command_matches)
                        else len(line)
                    )
                    separator_match = SHELL_SEPARATOR_RE.search(
                        line, segment_start, segment_end
                    )
                    if separator_match:
                        segment_end = separator_match.start()

                    reference_line = line[segment_start:segment_end]
                    allow_unqualified_command = False
                    verb_match = re.match(r"\s*\S+", reference_line)
                    if verb_match:
                        verb = verb_match.group().strip().lower()
                        reference_line = reference_line[verb_match.end() :]
                        if verb in {"create", "from", "pull", "run"}:
                            image = _first_container_cli_image(reference_line)
                            reference_line = image or ""
                            allow_unqualified_command = image is not None
                        if verb in {
                            "buildx",
                            "compose",
                            "container",
                            "image",
                            "manifest",
                        }:
                            subcommand_match = re.match(r"\s*\S+", reference_line)
                            if subcommand_match:
                                subcommand = subcommand_match.group().strip().lower()
                                reference_line = reference_line[
                                    subcommand_match.end() :
                                ]
                                if (
                                    verb == "compose" and subcommand == "run"
                                ) or (
                                    verb in {"container", "image"}
                                    and subcommand in {"create", "from", "pull", "run"}
                                ):
                                    image = _first_container_cli_image(reference_line)
                                    reference_line = image or ""
                                    allow_unqualified_command = image is not None
                    reference_candidates.append(
                        (reference_line, allow_unqualified_command)
                    )
            else:
                reference_candidates = [(reference_line, allow_unqualified_command)]

        for reference_line, allow_unqualified_command in reference_candidates:
            if (
                "$" in reference_line
                or "{{" in reference_line
                or PYTHON_ARG_ATTRIBUTE_RE.search(reference_line)
            ):
                continue
            # Start after `docker://`: otherwise a tagless reference parses as an
            # image named `docker` with the tag `//owner/name`.
            action_match = DOCKER_ACTION_REFERENCE_RE.search(reference_line)
            scan_start = action_match.end() if action_match else 0
            for index, match in enumerate(
                IMAGE_REFERENCE_RE.finditer(reference_line, scan_start)
            ):
                # Only the reference right after the scheme is the action image;
                # later words may be a trailing comment.
                is_docker_action = (
                    action_match is not None and match.start() == scan_start
                )
                if path.name.startswith("Containerfile") and index > 0:
                    break
                token_start = reference_line.rfind(" ", 0, match.start()) + 1
                token_end = reference_line.find(" ", match.end())
                if token_end < 0:
                    token_end = len(reference_line)
                raw_token = reference_line[token_start:token_end].strip("'\"")
                if LOCAL_ARGUMENT_RE.match(raw_token):
                    continue
                prefix = reference_line[: match.start()]
                if (
                    PARTIAL_IMAGE_NAME_ASSIGNMENT_RE.search(prefix)
                    and match.group("registry") is None
                    and "/" not in match.group("name")
                    and match.group("tag") is None
                    and match.group("digest") is None
                ):
                    continue
                if not (
                    IMAGE_FIELD_RE.search(prefix)
                    or IMAGE_ASSIGNMENT_RE.search(prefix)
                    or CONTAINER_COMMAND_RE.search(line)
                    or is_docker_action
                    or (
                        path.name.startswith("Containerfile")
                        and CONTAINERFILE_COMMAND_RE.match(line)
                    )
                ):
                    continue
                registry = match.group("registry")
                if registry and registry.lower().split(":", 1)[0] == "localhost":
                    continue
                if (
                    registry is None
                    and not IMAGE_FIELD_RE.search(prefix)
                    and not IMAGE_ASSIGNMENT_RE.search(prefix)
                    and not is_docker_action
                    and not (
                        path.name.startswith("Containerfile")
                        and CONTAINERFILE_COMMAND_RE.match(line)
                    )
                    and not allow_unqualified_command
                ):
                    continue
                name = match.group("name")
                reference = f"{registry.lower()}/{name}" if registry else name
                if match.group("tag"):
                    reference += f":{match.group('tag')}"
                if reference.startswith("ghcr.io/tuna-os/"):
                    continue

                digest = match.group("digest")
                if digest and DIGEST_RE.fullmatch(digest):
                    continue
                if digest:
                    reason = f"has invalid digest `@{digest}`"
                else:
                    reason = "has no `@sha256:<64 hex>` digest"
                violations.append(
                    f"{relative_path}:{line_number}: registry image "
                    f"`{reference}` {reason}"
                )
        if is_from:
            if stage_alias is not None:
                stage_aliases.add(stage_alias)
            stage_count += 1
    return violations


def _files_to_scan(root: Path, extra_files: list[str]) -> list[Path]:
    files = set()
    workflows = root / ".github/workflows"
    if workflows.is_dir():
        files.update(path for path in workflows.rglob("*") if path.is_file())

    for path in (root / "Justfile",):
        if path.is_file():
            files.add(path)
    just_dir = root / "just"
    if just_dir.is_dir():
        files.update(path for path in just_dir.glob("*.just") if path.is_file())
    files.update(path for path in root.glob("Containerfile*") if path.is_file())

    for extra in extra_files:
        path = Path(extra)
        if not path.is_absolute():
            path = root / path
        if not path.is_file():
            raise FileNotFoundError(f"extra file does not exist: {extra}")
        files.add(path)
    return sorted(files)


def check_directory(root: Path, extra_files: list[str] | None = None) -> list[str]:
    """Return digest-pin violations in the configured files under root."""
    root = Path(root).resolve()
    violations = []
    for path in _files_to_scan(root, extra_files or []):
        violations.extend(_check_file(path, root))
    return violations


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Require registry image references to pin a sha256 digest."
    )
    parser.add_argument(
        "root",
        nargs="?",
        type=Path,
        default=Path("."),
        help="Repository root to scan (defaults to the current directory).",
    )
    parser.add_argument(
        "--extra",
        action="append",
        default=[],
        metavar="PATH",
        help="Additional image-reference file to scan; may be supplied more than once.",
    )
    parser.add_argument("--json", action="store_true", help="Emit violations as JSON.")
    parser.add_argument("--quiet", action="store_true", help="Suppress text output.")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    if not root.is_dir():
        print(f"{root}: no such directory", file=sys.stderr)
        return 2
    try:
        violations = check_directory(root, args.extra)
    except (OSError, UnicodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps({"violations": violations}))
    elif not args.quiet:
        if violations:
            print(f"❌ {len(violations)} registry image reference(s) need a sha256 digest:")
            for violation in violations:
                print(f"  • {violation}")
        else:
            print("✅ All registry image references are pinned to sha256 digests.")
    return 1 if violations else 0


if __name__ == "__main__":
    sys.exit(main())
