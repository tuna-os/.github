"""Split a shell script into the words of its commands, for ``fork_safety``.

Not a shell: it follows only what decides where a command starts and ends and
which words are its own. That is quotes, escapes, comments, here-documents,
``case``, ``$( )``, backticks and GitHub's ``${{ }}``. Nothing is expanded: a
word keeps the text of its expansions.
"""
from __future__ import annotations

import re

# A ``${{ }}`` expression and its body; a quoted string in it may contain ``}}``.
EXPRESSION = re.compile(r"\$\{\{((?:'[^']*'|(?!\}\})[^'])*)\}\}")
HEREDOC = re.compile(r"""<<-?[ \t]*(["']?)(\\?)([A-Za-z_][\w.-]*)\1""")
ANSI_STRING = re.compile(r"\$'((?:\\.|[^'\\])*)'", re.DOTALL)
# Stands in a word for the file name of a process substitution.
UNKNOWN = "$()"
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
# A command with one of these words may run its here-document.
HEREDOC_RUNNERS = SHELLS | {"ssh", "stdin", "su", "runuser"}
# Words after which ``case`` or ``esac`` still starts a command.
KEYWORDS = {"if", "then", "else", "elif", "while", "until", "do", "!", "{"}
# A ``${`` whose operand is a default or message: in quotes, ``'`` is literal there.
DEFAULT_OPERAND = re.compile(r"\$\{!?[\w@*]+(?:\[[^]]*\])?:?[-=?+]")


def shell_commands(script: str) -> list[list[str]]:
    """Return each command in ``script``, substituted ones included, as words.

    A here-document that no shell reads is returned as a command of one word.
    """
    commands: list[list[str]] = []
    _scan(script, 0, "", commands)
    return commands


def split_substitutions(word: str) -> tuple[str, list[list[str]]]:
    """Return ``word`` without its ``$( )`` and backticks, and their commands."""
    text, commands, i = "", [], 0
    while i < len(word):
        found = None
        if word.startswith("$(", i) or word[i] == "`":
            found = _expansion(word, i, commands, False)
        piece, i = (" ", found[1]) if found else (word[i], i + 1)
        text += piece
    return text, commands


def _scan(s: str, i: int, closer: str, commands: list) -> int:
    """Read commands from ``s[i:]`` up to ``closer``; return the index after it."""
    words: list[str] = []
    word = None  # None between words, so that '' is still a word.
    heredocs: list[tuple[str, bool]] = []  # delimiter, and whether it is quoted
    line_start = len(commands)
    cases = 0  # open ``case`` statements, whose patterns end in ")"

    def end_word():
        nonlocal word, cases
        if word is not None:
            if word in ("case", "esac") and all(w in KEYWORDS for w in words):
                cases = cases + 1 if word == "case" else max(cases - 1, 0)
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
            end_word()
            if not cases:
                end_command()
                return i + 1
        if c in " \t":
            end_word()
            i += 1
        elif c == "\n":
            end_command()
            run = any(
                w.rsplit("/", 1)[-1] in HEREDOC_RUNNERS
                for command in commands[line_start:] for w in command
            )
            i = _skip_heredocs(s, i + 1, heredocs, run, commands)
            line_start = len(commands)
        elif c == "#" and word is None:
            newline = s.find("\n", i)
            i = len(s) if newline < 0 else newline
        elif s.startswith("\\\n", i):
            i += 2
        elif c in "<>" and s.startswith("(", i + 1):
            i = _scan(s, i + 2, ")", commands)
            word = (word or "") + UNKNOWN
        elif c in "<>" or s.startswith("&>", i):
            heredoc = HEREDOC.match(s, i)
            # A redirection ends the word before it, unless that is its descriptor.
            if word is not None and not word.isdigit():
                end_word()
            if s.startswith("<<<", i):
                operator = "<<<"
            elif heredoc:
                heredocs.append((heredoc[3], bool(heredoc[1] or heredoc[2])))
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


def _piece(s: str, i: int, commands: list, quoted: bool = False) -> tuple[str, int]:
    """Read the quoted string, expansion or character at ``s[i]``.

    ``quoted`` says that ``'`` is an ordinary character here.
    """
    c = s[i]
    if c == "\\":
        return s[i + 1:i + 2], i + 2
    if c == "'" and not quoted:
        end = s.find("'", i + 1)
        if end > 0:
            return s[i + 1:end], end + 1
    ansi = None if quoted else ANSI_STRING.match(s, i)
    if ansi:
        return ansi[1], ansi.end()
    if c == '"':
        string = _double_quoted(s, i + 1, commands)
        if string:
            return string
    expansion = _expansion(s, i, commands, quoted)
    # An unmatched quote is an ordinary character, so it cannot hide what follows.
    return expansion or (c, i + 1)


def _expansion(s: str, i: int, commands: list, quoted: bool) -> tuple[str, int] | None:
    """Read the expression or substitution at ``s[i]``, if there is one."""
    expression = EXPRESSION.match(s, i)
    if expression:
        return expression[0], expression.end()
    if s.startswith("$(", i):
        end = _scan(s, i + 2, ")", commands)
        return s[i:end], end
    if s[i] == "`":
        # The next unescaped backtick ends it, even in a comment or a quote.
        backtick = re.compile(r"(?:\\.|[^\\`])*`", re.DOTALL).match(s, i + 1)
        if backtick:
            _scan(s[i + 1:backtick.end() - 1], 0, "", commands)
            return s[i:backtick.end()], backtick.end()
    if s.startswith("${", i):
        end = i + 2
        literal = quoted and bool(DEFAULT_OPERAND.match(s, i))
        while end < len(s) and s[end] != "}":
            _, end = _piece(s, end, commands, literal)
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
        piece, i = _expansion(s, i, commands, True) or (s[i], i + 1)
        text += piece
    return None


def _skip_heredocs(s: str, i: int, heredocs: list, run: bool, commands: list) -> int:
    """Read the bodies of the pending here-documents, which start at ``s[i]``.

    Each body is read on its own, so a quote in it cannot run on into the
    commands after it. It is a script if a shell may ``run`` it. Otherwise it is
    text, in which only an unquoted delimiter lets substitutions run.
    """
    while heredocs:
        delimiter, quoted = heredocs.pop(0)
        end = re.compile(rf"^\t*{re.escape(delimiter)}$", re.MULTILINE).search(s, i)
        if not end:
            continue
        body = s[i:end.start()]
        i = end.end()
        if run:
            _scan(body, 0, "", commands)
            continue
        commands.append([body])
        at = 0
        while not quoted and at < len(body):
            if body[at] == "\\":
                at += 2
                continue
            expansion = _expansion(body, at, commands, True)
            at = expansion[1] if expansion else at + 1
    return i
