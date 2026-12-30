"""Split a shell script into the words of its commands, for ``fork_safety``.

Not a shell: it follows only what decides where a command starts and ends and
which words are its own. That is quotes, escapes, comments, here-documents,
``$( )``, backticks and GitHub's ``${{ }}``. Nothing is expanded.
"""
from __future__ import annotations

import re

# A ``${{ }}`` expression and its body; a quoted string in it may contain ``}}``.
EXPRESSION = re.compile(r"\$\{\{((?:'[^']*'|(?!\}\})[^'])*)\}\}")
HEREDOC = re.compile(r"""<<-?[ \t]*(["']?)\\?([A-Za-z_]\w*)\1""")
ANSI_STRING = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.DOTALL)
# Stands in a word for output that is only known when the script runs.
UNKNOWN = "$()"


def shell_commands(script: str) -> list[list[str]]:
    """Return each command in ``script``, substituted ones included, as words."""
    commands: list[list[str]] = []
    _scan(script, 0, "", commands)
    return commands


def _scan(s: str, i: int, closer: str, commands: list) -> int:
    """Read commands from ``s[i:]`` up to ``closer``; return the index after it."""
    words: list[str] = []
    word = None  # None between words, so that '' is still a word.
    heredocs: list[str] = []

    def end_word():
        nonlocal word
        if word is not None:
            words.append(word)
            word = None

    def end_command():
        nonlocal words
        end_word()
        if words:
            commands.append(words)
            words = []

    while i < len(s):
        c = s[i]
        if c == closer:
            end_command()
            return i + 1
        if c in " \t":
            end_word()
            i += 1
        elif c == "\n":
            end_command()
            i = _skip_heredocs(s, i + 1, heredocs, commands)
        elif c == "#" and word is None:
            newline = s.find("\n", i)
            i = len(s) if newline < 0 else newline
        elif s.startswith("\\\n", i):
            i += 2
        elif c in "<>" or s.startswith("&>", i):
            heredoc = HEREDOC.match(s, i)
            if s.startswith("<<<", i):
                operator = "<<<"
            elif heredoc:
                heredocs.append(heredoc[2])
                operator = heredoc[0]
            else:
                # ``2>&1``, ``>|`` and ``&>`` are redirections, not operators.
                operator = re.compile(r"&?[<>]+[&|]?").match(s, i)[0]
            word = (word or "") + operator
            i += len(operator)
        elif c in ";&|)":
            end_command()
            i += 1
        elif c == "(":
            end_command()
            i = _scan(s, i + 1, ")", commands)
        else:
            piece, i = _piece(s, i, commands)
            word = (word or "") + piece
    end_command()
    return i


def _piece(s: str, i: int, commands: list) -> tuple[str, int]:
    """Read the quoted string, expansion or character at ``s[i]``."""
    c = s[i]
    if c == "\\":
        return s[i + 1:i + 2], i + 2
    if c == "'":
        end = s.find("'", i + 1)
        if end > 0:
            return s[i + 1:end], end + 1
    ansi = ANSI_STRING.match(s, i)
    if ansi:
        return ansi[1], ansi.end()
    if c == '"':
        quoted = _double_quoted(s, i + 1, commands)
        if quoted:
            return quoted
    expansion = _expansion(s, i, commands)
    # An unmatched quote is an ordinary character, so it cannot hide what follows.
    return expansion or (c, i + 1)


def _expansion(s: str, i: int, commands: list) -> tuple[str, int] | None:
    """Read the expression or substitution at ``s[i]``, if there is one."""
    expression = EXPRESSION.match(s, i)
    if expression:
        return expression[0], expression.end()
    if s.startswith("$(", i):
        return UNKNOWN, _scan(s, i + 2, ")", commands)
    if s[i] == "`":
        return UNKNOWN, _scan(s, i + 1, "`", commands)
    if s.startswith("${", i):
        end = i + 2
        while end < len(s) and s[end] != "}":
            _, end = _piece(s, end, commands)
        return s[i:end + 1], end + 1
    return None


def _double_quoted(s: str, i: int, commands: list) -> tuple[str, int] | None:
    """Read up to the closing ``"``; None if there is none."""
    text = ""
    while i < len(s):
        if s[i] == '"':
            return text, i + 1
        if s[i] == "\\" and i + 1 < len(s):
            # The backslash stays unless it escapes one of these.
            text += s[i + 1] if s[i + 1] in '$`"\\' else s[i:i + 2].replace("\\\n", "")
            i += 2
            continue
        piece, i = _expansion(s, i, commands) or (s[i], i + 1)
        text += piece
    return None


def _skip_heredocs(s: str, i: int, heredocs: list, commands: list) -> int:
    """Read the bodies of the pending here-documents, which start at ``s[i]``.

    Each body is scanned on its own (it may be a script fed to a shell), so a
    quote in it cannot run on into the commands after it.
    """
    while heredocs:
        end = re.compile(rf"^\t*{heredocs.pop(0)}$", re.MULTILINE).search(s, i)
        if end:
            _scan(s[i:end.start()], 0, "", commands)
            i = end.end()
    return i
