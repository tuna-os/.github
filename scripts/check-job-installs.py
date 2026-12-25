#!/usr/bin/env python3
"""Find unsafe package installs and mutable downloaded code in GitHub Actions jobs.

Usage:
    python3 check-job-installs.py .github/workflows [--report-only] [--json]

By default, findings produce exit code 1. `--report-only` prints the same
findings but exits successfully, so the check can be adopted without gating CI.
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import sys
from pathlib import Path
from urllib.parse import urlsplit

RUN_STEP = re.compile(r"^(\s*)(-\s+)?run\s*:\s*(.*)$")
PACKAGE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*")
EXACT_PYPI_PIN = re.compile(r"^(?:==|===)[A-Za-z0-9][A-Za-z0-9.!+_-]*$")
EXACT_NPM_PIN = re.compile(
    r"^(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
SHELL_BOUNDARIES = {";", "&&", "||", "|", "&", "\n"}
OPTIONS_WITH_VALUES = {
    "-c",
    "-C",
    "-f",
    "-i",
    "-r",
    "--config-settings",
    "--constraint",
    "--extra-index-url",
    "--find-links",
    "--hash",
    "--index-url",
    "--requirement",
    "--trusted-host",
}
PIP_GLOBAL_OPTIONS_WITH_VALUES = {
    "--cache-dir",
    "--cert",
    "--client-cert",
    "--exists-action",
    "--keyring-provider",
    "--log",
    "--proxy",
    "--python",
    "--retries",
    "--timeout",
    "--trusted-host",
    "--use-deprecated",
    "--use-feature",
}
PIP_GLOBAL_OPTIONS = {
    "--debug",
    "--disable-pip-version-check",
    "--isolated",
    "--no-cache-dir",
    "--no-color",
    "--no-input",
    "--no-python-version-warning",
    "--require-virtualenv",
    "--verbose",
    "--quiet",
}
NPM_OPTIONS_WITH_VALUES = {
    "-C",
    "-w",
    "--audit-level",
    "--before",
    "--cache",
    "--globalconfig",
    "--include",
    "--install-strategy",
    "--loglevel",
    "--omit",
    "--otp",
    "--prefix",
    "--registry",
    "--scope",
    "--tag",
    "--userconfig",
    "--workspace",
}
NPX_OPTIONS_WITH_VALUES = NPM_OPTIONS_WITH_VALUES | {"-c", "--call"}
GO_OPTIONS_WITH_VALUES = {
    "C",
    "asmflags",
    "buildmode",
    "compiler",
    "covermode",
    "coverpkg",
    "exec",
    "gccgoflags",
    "gcflags",
    "installsuffix",
    "ldflags",
    "mod",
    "modfile",
    "overlay",
    "p",
    "pgo",
    "pkgdir",
    "tags",
    "toolexec",
}
SECRET_CONTEXT_REFERENCE = re.compile(
    r"\bsecrets\s*(?:\.|\[\s*['\"])\s*[A-Za-z_]"
    r"|\bgithub\s*(?:\.\s*token\b|\[\s*['\"]token['\"]\s*\])",
    re.IGNORECASE,
)


def _run_blocks(text):
    """Yield (line number, shell text) for `run:` steps in workflow YAML."""
    lines = text.splitlines()
    index = 0
    while index < len(lines):
        match = RUN_STEP.match(lines[index])
        if match is None:
            index += 1
            continue

        start = index + 1
        inline = match.group(3).strip()
        if inline and inline[0] not in "|>":
            if len(inline) >= 2 and inline[0] == inline[-1] and inline[0] in {"'", '"'}:
                inline = inline[1:-1]
            yield start, inline
            index += 1
            continue

        folded = inline.startswith(">")
        key_indent = len(match.group(1)) + (2 if match.group(2) else 0)
        block = []
        index += 1
        while index < len(lines):
            line = lines[index]
            if line.strip() and len(line) - len(line.lstrip()) <= key_indent:
                break
            block.append(line)
            index += 1
        yield start, " ".join(line.strip() for line in block) if folded else "\n".join(block)


def _tokens(text):
    """Tokenize shell text while retaining shell command boundaries."""
    nixpkgs_fragment = "nixpkgs__fragment__"
    text = text.replace("nixpkgs#", nixpkgs_fragment)
    text = re.sub(
        r"(github:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.+-]+)?)#",
        r"\1__flake_fragment__",
        text,
    )
    lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|\n>")
    lexer.whitespace_split = True
    lexer.whitespace = " \t\r"
    lexer.commenters = "#"
    lexer.wordchars += "#"
    punctuation = set(";&|\n")
    tokens = []
    for token in lexer:
        if token and all(character in punctuation for character in token):
            tokens.extend(token)
        else:
            tokens.append(
                token.replace(nixpkgs_fragment, "nixpkgs#").replace(
                    "__flake_fragment__", "#"
                )
            )
    return tokens


def _is_package_argument(token):
    return (
        token
        and not token.startswith("-")
        and not token.startswith((".", "/", "file:", "git+", "http:", "https:"))
    )


def _pypi_name_and_pin(argument):
    name = PACKAGE_NAME.match(argument)
    if name is None:
        return None, None
    remainder = argument[name.end() :]
    extras = re.match(r"^\[[A-Za-z0-9_,.-]+\]", remainder)
    if extras:
        remainder = remainder[extras.end() :]
    return name.group(), remainder


def _npm_name_and_pin(argument):
    if argument.startswith("@"):
        slash = argument.find("/")
        if slash < 0:
            return None, None
        separator = argument.find("@", slash + 1)
        name = argument if separator < 0 else argument[:separator]
        pin = "" if separator < 0 else argument[separator + 1 :]
    else:
        name, separator, pin = argument.rpartition("@")
        if not separator:
            name, pin = argument, ""
    if not name or name.startswith((".", "/", "file:", "git+", "http:", "https:")):
        return None, None
    return name, pin


def _package_arguments(tokens, options_with_values=OPTIONS_WITH_VALUES):
    """Return non-option arguments from an install command."""
    result = []
    skip_next = False
    for token in tokens:
        if token in SHELL_BOUNDARIES:
            break
        if skip_next:
            skip_next = False
            continue
        if token in options_with_values:
            skip_next = True
            continue
        if token.startswith("-"):
            continue
        if _is_package_argument(token):
            result.append(token)
    return result


def _pip_direct_references(arguments):
    """Return whether pip arguments contain a direct URL or VCS reference."""
    skip_next = False
    for argument in arguments:
        if skip_next:
            skip_next = False
            continue
        if argument in OPTIONS_WITH_VALUES:
            skip_next = True
            continue
        if argument.startswith("--") and "=" in argument:
            continue
        if argument.startswith(
            ("http://", "https://", "git+", "hg+", "svn+", "bzr+")
        ):
            return True
    return False


def _npx_package_arguments(arguments):
    """Return npx package operands, excluding the command and its arguments."""
    packages = []
    index = 0
    while index < len(arguments):
        token = arguments[index]
        if token in SHELL_BOUNDARIES:
            break
        if token in {"-p", "--package"}:
            if index + 1 < len(arguments):
                packages.append(arguments[index + 1])
            index += 2
            continue
        if token.startswith("--package="):
            packages.append(token.partition("=")[2])
            index += 1
            continue
        if token in NPX_OPTIONS_WITH_VALUES:
            index += 2
            continue
        if token.startswith("-"):
            index += 1
            continue
        if _is_package_argument(token):
            if packages:
                break
            return [token]
        index += 1
    return packages


def _commands(tokens):
    """Yield package-install commands and their arguments."""
    segments = []
    current = []
    for token in tokens:
        if token in SHELL_BOUNDARIES:
            if current:
                segments.append(current)
                current = []
        else:
            current.append(token)
    if current:
        segments.append(current)

    for segment in segments:
        index = _command_start(segment)
        if index >= len(segment):
            continue

        token = segment[index]
        kind = None
        start = index + 1
        pip_index = None
        if re.fullmatch(r"pip(?:\d+(?:\.\d+)?)?", token):
            pip_index = index
        elif (
            re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", token)
            and index + 2 < len(segment)
            and segment[index + 1] == "-m"
            and segment[index + 2] == "pip"
        ):
            pip_index = index + 2
        if pip_index is not None:
            install_index = _pip_install_index(segment, pip_index + 1)
            if install_index is not None:
                kind = "pip"
                start = install_index + 1
        elif token == "npm":
            npm_index = index + 1
            while npm_index < len(segment):
                npm_token = segment[npm_index]
                if npm_token in {"install", "i"}:
                    kind = "npm"
                    start = npm_index + 1
                    break
                if npm_token == "ci":
                    kind = "npm-ci"
                    start = npm_index + 1
                    break
                if npm_token == "exec":
                    kind = "npm-exec"
                    start = npm_index + 1
                    break
                if not npm_token.startswith("-"):
                    break
                if (
                    npm_token in NPM_OPTIONS_WITH_VALUES
                    and npm_index + 1 < len(segment)
                ):
                    npm_index += 2
                else:
                    npm_index += 1
        elif token == "npx":
            kind = "npx"

        if kind is not None:
            yield kind, segment[start:]


def _pip_install_index(segment, index):
    """Return the pip install subcommand after any recognized global options."""
    while index < len(segment):
        token = segment[index]
        if token == "install":
            return index
        if token in PIP_GLOBAL_OPTIONS_WITH_VALUES:
            index += 2
            continue
        if any(
            token.startswith(option + "=") for option in PIP_GLOBAL_OPTIONS_WITH_VALUES
        ):
            index += 1
            continue
        if token in PIP_GLOBAL_OPTIONS or re.fullmatch(r"-[vq]+", token):
            index += 1
            continue
        break
    return None


def _command_start(segment):
    """Return the index of the command after shell wrappers and assignments."""
    index = 0
    while index < len(segment):
        if segment[index] == "command":
            index += 1
            if index < len(segment) and segment[index] in {"-p", "--"}:
                index += 1
            continue
        if (
            segment[index]
            in {"do", "env", "exec", "if", "!", "sudo", "then", "time"}
            or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", segment[index])
        ):
            index += 1
            continue
        break
    return index


def _download_segments(tokens):
    """Yield command segments and their following shell operators."""
    current = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        if token and all(character in ";&|\n" for character in token):
            if current:
                operator = token
                index += 1
                while (
                    index < len(tokens)
                    and tokens[index]
                    and all(character in ";&|\n" for character in tokens[index])
                ):
                    operator += tokens[index]
                    index += 1
                yield current, operator
                current = []
                continue
        else:
            current.append(token)
        index += 1
    if current:
        yield current, None


def _shell_command_streams(tokens):
    """Yield shell command tokens, including bodies passed to shell `-c`."""
    shells = {"ash", "bash", "dash", "ksh", "sh", "zsh"}
    yield tokens
    for segment, _ in _download_segments(tokens):
        start = _command_start(segment)
        if start >= len(segment) or segment[start] not in shells:
            continue
        arguments = segment[start + 1 :]
        command_option = next(
            (
                index
                for index, argument in enumerate(arguments)
                if argument == "-c"
                or (
                    argument.startswith("-")
                    and not argument.startswith("--")
                    and "c" in argument[1:]
                )
            ),
            None,
        )
        if command_option is not None and command_option + 1 < len(arguments):
            yield from _shell_command_streams(_tokens(arguments[command_option + 1]))


def _curl_output_value(arguments):
    """Return the value of curl's -o/--output option, attached or separate."""
    for index, argument in enumerate(arguments):
        if argument.startswith("--output="):
            return argument.partition("=")[2]
        # In a short-option cluster, an earlier option that takes a value
        # consumes the rest, so an "o" after it is not the output option.
        cluster = re.fullmatch(r"-[^-AbcCdDeEFHKmoPQrtTuUwxXyYz]*o(.*)", argument)
        if cluster and cluster.group(1):
            return cluster.group(1)
        if cluster or argument == "--output":
            return arguments[index + 1] if index + 1 < len(arguments) else None
    return None


def _download_target(command, arguments):
    """Return an explicit or inferred destination for curl/wget downloads."""
    wget_cluster_option = None
    wget_cluster_value = None
    if command == "wget":
        for index, argument in enumerate(arguments):
            if argument == "--":
                break
            if not argument.startswith("-") or argument.startswith("--"):
                continue
            cluster = argument[1:]
            for position, option in enumerate(cluster):
                if option in {"O", "P"}:
                    wget_cluster_option = option
                    wget_cluster_value = (
                        cluster[position + 1 :]
                        if position + 1 < len(cluster)
                        else (
                            arguments[index + 1]
                            if index + 1 < len(arguments)
                            else None
                        )
                    )
                    break
            if wget_cluster_option:
                break

    redirect_target = None
    for index, argument in enumerate(arguments):
        if argument in {">", ">>", "&>", "&>>"}:
            if index > 0 and arguments[index - 1] == "2":
                continue
            redirect_target = (
                arguments[index + 1] if index + 1 < len(arguments) else None
            )
    if command == "curl":
        output = _curl_output_value(arguments)
        if output is not None:
            return output if output != "-" else redirect_target
    if command == "wget" and redirect_target:
        writes_to_stdout = any(
            (
                argument == "-O"
                and index + 1 < len(arguments)
                and arguments[index + 1] == "-"
            )
            or (argument.startswith("-O") and argument[2:] == "-")
            or (
                argument == "--output-document"
                and index + 1 < len(arguments)
                and arguments[index + 1] == "-"
            )
            or argument == "--output-document=-"
            for index, argument in enumerate(arguments)
        )
        writes_to_stdout = writes_to_stdout or (
            wget_cluster_option == "O" and wget_cluster_value == "-"
        )
        if writes_to_stdout:
            return redirect_target
    for index, argument in enumerate(arguments):
        if command == "wget" and argument in {"-O", "--output-document"}:
            target = arguments[index + 1] if index + 1 < len(arguments) else None
            return target if target != "-" else None
        if command == "wget" and argument.startswith("--output-document="):
            target = argument.partition("=")[2]
            return target if target != "-" else None
    if command == "wget" and wget_cluster_option == "O":
        return (
            wget_cluster_value
            if wget_cluster_value is not None and wget_cluster_value != "-"
            else None
        )
    if command == "curl" and any(argument == "-O" for argument in arguments):
        url = next(
            (argument for argument in arguments if argument.startswith(("http://", "https://"))),
            None,
        )
        return Path(url.split("?", 1)[0]).name if url else None
    if command == "wget":
        # -P/--directory-prefix (including short-option clusters) and
        # --content-disposition can change the name, so inference skips them.
        has_directory_prefix = any(
            argument == "-P"
            or argument == "--directory-prefix"
            or argument.startswith("--directory-prefix=")
            for argument in arguments
        ) or wget_cluster_option == "P"
        has_output_option = any(
            argument == "-O"
            or argument == "--output-document"
            or argument.startswith("--output-document=")
            for argument in arguments
        ) or wget_cluster_option == "O"
        if (
            not redirect_target
            and not has_directory_prefix
            and not has_output_option
            and "--content-disposition" not in arguments
        ):
            urls = [
                argument
                for argument in arguments
                if argument.startswith(("http://", "https://"))
            ]
            if len(urls) == 1:
                return Path(urlsplit(urls[0]).path).name
    if command == "curl":
        return redirect_target
    return None


def _downloaded_file_is_verified(segments, download_index, execution_index, target):
    verifiers = {"sha256sum", "sha384sum", "sha512sum", "shasum", "gpg"}
    normalized_target = target.removeprefix("./")
    for index in range(download_index + 1, execution_index):
        segment, _ = segments[index]
        start = _command_start(segment)
        if start >= len(segment) or segment[start] not in verifiers:
            continue
        if not any(
            option in {"-c", "--check", "--verify"}
            for option in segment[start + 1 :]
        ):
            continue
        path_tokens = list(segment)
        if index > 0 and segments[index - 1][1] == "|":
            path_tokens.extend(segments[index - 1][0])
        if any(
            token.removeprefix("./") == normalized_target
            for item in path_tokens
            for token in item.split()
        ):
            return True
    return False


def _is_mutable_flake_reference(argument):
    if argument.startswith("nixpkgs#"):
        return True
    if not argument.startswith("github:") or "#" not in argument:
        return False
    source = argument.partition("#")[0].split("?", 1)[0].removeprefix("github:")
    components = source.split("/")
    if len(components) < 2:
        return False
    revision = components[2] if len(components) > 2 else None
    return revision is None or re.fullmatch(
        r"[0-9a-f]{40}", revision, re.IGNORECASE
    ) is None


def _go_package_operands(subcommand, arguments):
    """Return the packages that `go run` or `go install` builds."""
    index = 0
    while index < len(arguments) and arguments[index].startswith("-"):
        option = arguments[index]
        index += 1
        if option == "--":
            break
        # Go accepts one or two dashes; `-flag=value` carries its own value.
        if option.lstrip("-") in GO_OPTIONS_WITH_VALUES:
            index += 1
    operands = arguments[index:]
    # Everything after the package of `go run` goes to the program it runs.
    return operands[:1] if subcommand == "run" else operands


def _is_mutable_go_reference(argument):
    # The tokenizer leaves a subshell's closing parenthesis on the last word.
    match = re.search(r"@([^@]+)$", argument.rstrip(")"))
    if match is None:
        return False
    query = match.group(1)
    exact_version = re.fullmatch(
        r"v\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?",
        query,
    )
    commit = re.fullmatch(r"[0-9a-fA-F]{7,40}", query)
    return exact_version is None and commit is None


def _executes_downloaded_file(segments, download_index, target):
    interpreters = {
        "bash",
        "dash",
        "node",
        "perl",
        "php",
        "python",
        "python2",
        "python3",
        "ruby",
        "sh",
        "zsh",
    }
    normalized_target = target.removeprefix("./")
    remaining = segments[download_index + 1 :]
    for index, (segment, _) in enumerate(remaining, download_index + 1):
        start = _command_start(segment)
        if start >= len(segment):
            continue
        command = segment[start]
        arguments = segment[start + 1 :]
        paths = [argument.removeprefix("./") for argument in arguments]
        if command in interpreters and normalized_target in paths:
            return index
        if command in {"source", "."}:
            # Only the first operand is sourced; the rest are its arguments.
            operands = paths[1:] if paths[:1] == ["--"] else paths
            if operands[:1] == [normalized_target]:
                return index
        if command.removeprefix("./") == normalized_target:
            return index
    return None


def _downloaded_code_execution_indices(tokens):
    """Return command-segment indexes that execute downloaded or mutable code."""
    segments = list(_download_segments(tokens))
    executions = set()
    for index, (segment, following_operator) in enumerate(segments):
        start = _command_start(segment)
        if start >= len(segment):
            continue
        command = segment[start]
        arguments = segment[start + 1 :]

        if (
            command == "nix"
            and arguments
            and arguments[0] == "run"
            and any(
                _is_mutable_flake_reference(argument) for argument in arguments[1:]
            )
        ):
            executions.add(index)

        if (
            command == "go"
            and arguments
            and arguments[0] in {"install", "run"}
            and any(
                _is_mutable_go_reference(operand)
                for operand in _go_package_operands(arguments[0], arguments[1:])
            )
        ):
            executions.add(index)

        if following_operator == "|" and command in {"curl", "wget", "cat"}:
            pipeline_index = index + 1
            pipes_to_interpreter = False
            while pipeline_index < len(segments):
                previous_operator = segments[pipeline_index - 1][1]
                if previous_operator != "|":
                    break
                pipeline_segment = segments[pipeline_index][0]
                pipeline_start = _command_start(pipeline_segment)
                if (
                    pipeline_start < len(pipeline_segment)
                    and pipeline_segment[pipeline_start]
                    in {
                        "sh",
                        "bash",
                        "dash",
                        "zsh",
                        "python",
                        "python2",
                        "python3",
                        "perl",
                        "ruby",
                    }
                ):
                    pipes_to_interpreter = True
                    break
                pipeline_index += 1
            if pipes_to_interpreter and command in {"curl", "wget"}:
                executions.add(index)
            elif pipes_to_interpreter:
                for download_index, (download_segment, _) in enumerate(
                    segments[:index]
                ):
                    download_start = _command_start(download_segment)
                    if download_start >= len(download_segment):
                        continue
                    download_command = download_segment[download_start]
                    if download_command not in {"curl", "wget"}:
                        continue
                    target = _download_target(
                        download_command, download_segment[download_start + 1 :]
                    )
                    if target and any(
                        argument.removeprefix("./") == target.removeprefix("./")
                        for argument in arguments
                    ) and not _downloaded_file_is_verified(
                        segments, download_index, index, target
                    ):
                        executions.add(index)
                        break

        if command in {"curl", "wget"}:
            target = _download_target(command, arguments)
            if target:
                execution_index = _executes_downloaded_file(segments, index, target)
                if execution_index is not None and not _downloaded_file_is_verified(
                    segments, index, execution_index, target
                ):
                    executions.add(execution_index)
    return executions


def _goreleaser_action_findings(text, source, job_contexts):
    """Report mutable GoReleaser versions requested by its GitHub Action."""
    lines = text.splitlines()
    findings = []
    action = re.compile(
        r"^(\s*)-\s*uses:\s*goreleaser/goreleaser-action(?:@[^\s#]+)?(?:\s+#.*)?$",
        re.IGNORECASE,
    )
    mutable_version = re.compile(
        r"""^\s*version\s*:\s*["']?~>\s*v?\d+(?:\.\d+)?["']?\s*(?:#.*)?$"""
    )
    for index, line in enumerate(lines):
        match = action.match(line)
        if match is None:
            continue
        indent = len(match.group(1))
        end = index + 1
        while end < len(lines):
            candidate = lines[end]
            if candidate.strip() and len(candidate) - len(candidate.lstrip()) <= indent:
                break
            if re.match(rf"^ {{{indent}}}-\s", candidate):
                break
            end += 1
        line_number = index + 1
        if (
            _is_sensitive_job(line_number, job_contexts)
            and any(mutable_version.match(candidate) for candidate in lines[index + 1 : end])
        ):
            findings.append(
                f"{source}:{line_number}: GoReleaser action uses a mutable version "
                "constraint in a credentialed or write-enabled job"
            )
    return findings


def _unpinned_packages(kind, arguments):
    if kind == "pip":
        packages = []
        require_hashes = "--require-hashes" in arguments
        has_hash = any(
            token == "--hash" or token.startswith("--hash=") for token in arguments
        )
        for argument in _package_arguments(arguments):
            name, pin = _pypi_name_and_pin(argument)
            if name is None:
                continue
            if not EXACT_PYPI_PIN.fullmatch(pin) and not (require_hashes and has_hash):
                packages.append(name)
        return packages

    if kind in {"npx", "npm-exec"}:
        arguments = _npx_package_arguments(arguments)

    packages = []
    for argument in _package_arguments(arguments, NPM_OPTIONS_WITH_VALUES):
        name, pin = _npm_name_and_pin(argument)
        if name is None:
            continue
        if not EXACT_NPM_PIN.fullmatch(pin):
            packages.append(name)
    return packages


def _permission_block_has_write(lines, key_indent):
    key = re.compile(rf"^ {{0,{key_indent}}}permissions\s*:\s*(.*)$")
    for index, line in enumerate(lines):
        match = key.match(line)
        if match is None or len(line) - len(line.lstrip()) != key_indent:
            continue
        values = [match.group(1)]
        for child in lines[index + 1 :]:
            if child.strip() and len(child) - len(child.lstrip()) <= key_indent:
                break
            values.append(child)
        return bool(
            re.search(
                r"(?m)(?:^|[{,\s])(?:[A-Za-z_][A-Za-z0-9_-]*:\s*)?"
                r"write(?:-all)?(?=$|[},\s#])",
                "\n".join(values),
            )
        )
    return False


def _job_contexts(text):
    """Return (start, end, sensitive) ranges for workflow jobs."""
    lines = text.splitlines()
    jobs_start = next(
        (
            index
            for index, line in enumerate(lines)
            if re.match(r"^jobs:\s*(?:#.*)?$", line)
        ),
        None,
    )
    if jobs_start is None:
        return []

    job_starts = []
    for index in range(jobs_start + 1, len(lines)):
        line = lines[index]
        if line.strip() and len(line) - len(line.lstrip()) == 0:
            break
        if re.match(r"^  [A-Za-z0-9_-]+\s*:\s*(?:#.*)?$", line):
            job_starts.append(index)

    global_write = _permission_block_has_write(lines, 0)
    job_lines = {
        line_index
        for position, start in enumerate(job_starts)
        for line_index in range(
            start,
            job_starts[position + 1] if position + 1 < len(job_starts) else len(lines),
        )
    }
    global_secrets = any(
        SECRET_CONTEXT_REFERENCE.search(line)
        for index, line in enumerate(lines)
        if index not in job_lines
    )
    contexts = []
    for position, start in enumerate(job_starts):
        end = (
            job_starts[position + 1]
            if position + 1 < len(job_starts)
            else len(lines)
        )
        job_lines = lines[start:end]
        has_job_permissions = _permission_block_has_write(job_lines, 4)
        declares_permissions = any(
            re.match(r"^ {4}permissions\s*:", line) for line in job_lines
        )
        writes = has_job_permissions if declares_permissions else global_write
        has_secrets = global_secrets or any(
            SECRET_CONTEXT_REFERENCE.search(line) for line in job_lines
        )
        contexts.append((start + 1, end, writes or has_secrets))
    return contexts


def _is_sensitive_job(line_number, contexts):
    return any(
        start <= line_number <= end and sensitive
        for start, end, sensitive in contexts
    )


def _has_npm_lockfile(source):
    workflow = Path(source)
    if not workflow.is_file():
        return False
    root = workflow.parent.parent.parent
    return any(
        (root / name).is_file()
        for name in ("package-lock.json", "npm-shrinkwrap.json")
    )


def scan_workflow_text(text, source):
    """Return human-readable findings for a single workflow's `run:` steps."""
    job_contexts = _job_contexts(text)
    findings = _goreleaser_action_findings(text, source, job_contexts)
    has_npm_lockfile = _has_npm_lockfile(source)
    sensitive_job_tokens = {}
    for line_number, shell_text in _run_blocks(text):
        normalized = re.sub(r"\\\s*\n", " ", shell_text)
        try:
            token_streams = list(_shell_command_streams(_tokens(normalized)))
        except ValueError as error:
            findings.append(
                f"{source}:{line_number}: could not parse shell command: {error}"
            )
            continue
        tokens = token_streams[0]
        for nested_tokens in token_streams[1:]:
            tokens.extend(["\n", *nested_tokens])
        sensitive = _is_sensitive_job(line_number, job_contexts)
        if sensitive:
            job_index = next(
                index
                for index, (start, end, _) in enumerate(job_contexts)
                if start <= line_number <= end
            )
            sensitive_job_tokens.setdefault(job_index, []).append((line_number, tokens))
        for kind, arguments in _commands(tokens):
            if kind in {"npx", "npm-exec"} and sensitive:
                command = "npm exec" if kind == "npm-exec" else "npx"
                findings.append(
                    f"{source}:{line_number}: {command} can fetch packages outside the "
                    "committed npm lockfile in credentialed or write-enabled jobs; "
                    "use npm ci and a locked local executable"
                )
                continue
            if kind == "npm":
                if sensitive:
                    findings.append(
                        f"{source}:{line_number}: npm install is not allowed in "
                        "credentialed or write-enabled jobs; use npm ci with a "
                        "committed lockfile"
                    )
                    continue
                if not _package_arguments(arguments, NPM_OPTIONS_WITH_VALUES):
                    findings.append(
                        f"{source}:{line_number}: bare npm install can install "
                        "unpinned manifest dependencies; use npm ci with a lockfile"
                    )
                    continue
            elif kind == "npm-ci" and sensitive and not has_npm_lockfile:
                findings.append(
                    f"{source}:{line_number}: privileged npm ci requires a "
                    "committed npm lockfile (package-lock.json or npm-shrinkwrap.json)"
                )
                continue
            if kind == "pip" and "--require-hashes" not in arguments:
                has_requirements_file = (
                    "--requirement" in arguments
                    or "-r" in arguments
                    or any(
                        argument.startswith("--requirement=")
                        for argument in arguments
                    )
                    or any(
                        argument.startswith("-r") and len(argument) > 2
                        for argument in arguments
                    )
                )
                if has_requirements_file:
                    findings.append(
                        f"{source}:{line_number}: pip requirements installs must "
                        "use --require-hashes"
                    )
                    continue
            if kind == "pip" and _pip_direct_references(arguments):
                findings.append(
                    f"{source}:{line_number}: pip direct reference is unsupported; "
                    "use a requirements file with --require-hashes and explicit "
                    "package hashes"
                )
            if kind == "pip" and sensitive and "--require-hashes" not in arguments:
                packages = [
                    name
                    for argument in _package_arguments(arguments)
                    if (name := _pypi_name_and_pin(argument)[0]) is not None
                ]
                if packages:
                    findings.append(
                        f"{source}:{line_number}: credentialed or write-enabled "
                        "pip install of "
                        f"{', '.join(repr(name) for name in packages)} requires "
                        "--require-hashes and package hashes"
                    )
                    continue
            for package in _unpinned_packages(kind, arguments):
                command = "npm exec" if kind == "npm-exec" else kind
                findings.append(
                    f"{source}:{line_number}: {command} install of {package!r} "
                    "has no exact version pin or hash"
                )
    for blocks in sensitive_job_tokens.values():
        combined_tokens = []
        segment_blocks = []
        for block_index, (_, tokens) in enumerate(blocks):
            if combined_tokens:
                combined_tokens.append("\n")
            segment_blocks.extend(
                block_index for _ in _download_segments(tokens)
            )
            combined_tokens.extend(tokens)
        execution_blocks = {
            segment_blocks[index]
            for index in _downloaded_code_execution_indices(combined_tokens)
        }
        for block_index in sorted(execution_blocks):
            line_number = blocks[block_index][0]
            findings.append(
                f"{source}:{line_number}: downloaded or mutable code is executed "
                "in a credentialed or write-enabled job; pin the source and verify "
                "its integrity"
            )
    return findings


def find_workflow_files(directory):
    """Return sorted workflow YAML files directly inside `directory`."""
    return sorted([*directory.glob("*.yml"), *directory.glob("*.yaml")])


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Report unsafe installs and mutable downloaded code in workflow jobs."
    )
    parser.add_argument(
        "directory", type=Path, help="Directory containing workflow YAML files."
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Print findings but exit successfully, without gating CI.",
    )
    parser.add_argument("--json", action="store_true", help="Emit findings as JSON.")
    args = parser.parse_args(argv)

    if not args.directory.is_dir():
        parser.error(f"not a directory: {args.directory}")

    findings = []
    for path in find_workflow_files(args.directory):
        findings.extend(scan_workflow_text(path.read_text(encoding="utf-8"), str(path)))

    if args.json:
        print(json.dumps({"findings": findings}))
    elif findings:
        print(f"Found {len(findings)} unsafe install or code execution finding(s):")
        for finding in findings:
            print(f"  {finding}")
    else:
        print("No unsafe installs or mutable downloaded code found.")

    return 0 if args.report_only or not findings else 1


if __name__ == "__main__":
    sys.exit(main())
