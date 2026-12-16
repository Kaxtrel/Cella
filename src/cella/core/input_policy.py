"""Recognize explicit destructive operations in the text Cella is about to send."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator

_DESTRUCTIVE = frozenset(
    "rm rmdir shred unlink truncate dd mkfs mkswap shutdown poweroff halt reboot "
    "kill killall pkill".split()
)
_WRAPPERS = {
    "sudo": frozenset(("-u", "-g", "-h", "-p", "-D", "--user", "--group", "--host", "--chdir")),
    "doas": frozenset(("-u", "-C")),
    "env": frozenset(("-u", "-C", "--unset", "--chdir")),
    "command": frozenset(),
    "exec": frozenset(("-a",)),
    "time": frozenset(("-o", "-f", "--output", "--format")),
    "nohup": frozenset(),
    "xargs": frozenset(("-a", "-d", "-E", "-I", "-L", "-n", "-P", "-s")),
}
_GIT_VALUE_OPTIONS = frozenset(("-C", "-c", "--git-dir", "--work-tree", "--namespace"))
_PUSH_VALUE_OPTIONS = {
    "--push-option",
    "--repo",
    "--receive-pack",
    "--exec",
    "--recurse-submodules",
}
_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z_0-9]*=")
_SHELL_TOKENS = re.compile(
    r"""(?P<comment>\#[^\r\n]*) | (?P<newline>\r\n?|\n) | (?P<boundary>[;|&()]+) |
    (?P<heredoc><<-?(?!<)) | (?P<redirect><+) |
    (?P<word>(?:\\[\s\S]|'[^']*'|"(?:\\[\s\S]|[^"\\])*"|[^\\'"\s;|&()<])+) |
    (?P<unclosed>['"][\s\S]*)""",
    re.VERBOSE,
)


def _simple_commands(text: str) -> Iterator[list[str]]:
    """Read simple commands, skipping quoted separators and here-document bodies."""
    words: list[str] = []
    pending: list[tuple[str, bool]] = []
    heredoc: bool | None = None
    position = 0
    while token := _SHELL_TOKENS.search(text, position):
        position = token.end()
        if token.lastgroup == "word":
            word = shlex.split(token[0])[0]
            if heredoc is None:
                words.append(word)
            else:
                pending.append((word, heredoc))
                heredoc = None
        elif token.lastgroup == "heredoc":
            heredoc = token[0] == "<<-"
        elif token.lastgroup in ("boundary", "newline"):
            if words:
                yield words
                words = []
            heredoc = None
            if token.lastgroup == "newline":
                for delimiter, strip_tabs in pending:
                    prefix = r"\t*" if strip_tabs else ""
                    end = re.compile(rf"(?m)^{prefix}{re.escape(delimiter)}(?:\r?$|\r)").search(
                        text, position
                    )
                    if end is None:
                        return
                    position = end.end()
                    if text[position : position + 1] == "\n":
                        position += 1
                pending.clear()
    if words:
        yield words


def _leading_options(words: list[str], with_value: frozenset[str]) -> tuple[set[str], list[str]]:
    flags: set[str] = set()
    index = 0
    while index < len(words) and words[index].startswith("-"):
        option = words[index]
        index += 1
        if option == "--":
            break
        flags.add(option)
        if option in with_value:
            index += 1
    return flags, words[index:]


def _push_flags_and_operands(args: list[str]) -> Iterator[str]:
    """Leave out option values so they cannot be mistaken for flags or refspecs."""
    remaining = iter(args)
    for word in remaining:
        if word == "--":
            yield word
            yield from remaining
            return
        if word.partition("=")[0] in _PUSH_VALUE_OPTIONS:
            if "=" not in word:
                next(remaining, None)
        elif word.startswith("-") and not word.startswith("--") and "o" in word:
            prefix, _, value = word.partition("o")
            if prefix != "-":
                yield prefix
            if not value:
                next(remaining, None)
        else:
            yield word


def _git_risk(args: list[str]) -> str | None:
    _, args = _leading_options(args, _GIT_VALUE_OPTIONS)
    if not args:
        return None
    command, *options = args
    if command == "push":
        options = list(_push_flags_and_operands(options))
    if options == ["--help"]:
        return None
    flags = options[: options.index("--")] if "--" in options else options
    long_flags = {flag.split("=", 1)[0] for flag in flags if flag.startswith("--")}
    short_flags = "".join(flag[1:] for flag in flags if flag.startswith("-") and flag[1:2] != "-")
    if command == "reset" and "--hard" in flags:
        return "git reset --hard discards local changes."
    if "--dry-run" in long_flags or "n" in short_flags:
        return None
    if command == "clean" and ("f" in short_flags or "--force" in long_flags):
        return "git clean can delete untracked files."
    if command == "push":
        if (
            "f" in short_flags
            or long_flags & {"--force", "--force-with-lease"}
            or any(word.startswith("+") for word in options)
        ):
            return "A forced git push can overwrite remote history."
        if "--delete" in long_flags or "d" in short_flags:
            return "git push --delete can remove remote refs."
    return None


def _command_risk(words: list[str]) -> str | None:
    while words:
        command, *args = words
        if _ASSIGNMENT.match(command) or command in {"!", "then", "do", "else"}:
            words = args
            continue
        program = command.rsplit("/", 1)[-1]
        if program not in _WRAPPERS:
            break
        flags, words = _leading_options(args, _WRAPPERS[program])
        if (program == "command" and flags & {"-v", "-V"}) or (
            program == "sudo" and flags & {"-l", "--list"}
        ):
            return None
    else:
        return None

    if args in (["--help"], ["--version"]):
        return None
    if program == "kill" and args and args[0] in {"-l", "-L", "--list", "--table"}:
        return None
    if program in _DESTRUCTIVE or program.startswith("mkfs."):
        return f"{program} can delete or overwrite data or stop services."
    if program == "git":
        return _git_risk(args)
    return None


def approval_reason(payload: str) -> str | None:
    """Return a risk named by the visible payload, if any."""
    for words in _simple_commands(payload):
        if reason := _command_risk(words):
            return reason
    return None
