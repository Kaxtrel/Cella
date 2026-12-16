"""Decide which terminal input requires local confirmation."""

from __future__ import annotations

import re
import shlex
import tomllib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_PACKAGE = Path(__file__).resolve().parents[1]
_SOURCE = _PACKAGE.parent
POLICY_PATH = (_SOURCE.parent if _SOURCE.name == "src" else _PACKAGE) / "cella-policy.toml"
_NAME = re.compile(r"[\w.+-]+")
_RULE_COMMAND = re.compile(r"[\w.+-]+\*?")
_RULE_ARGUMENT = re.compile(r"(?:!--?\w[\w.+-]*|[\w.+-]+)\*?")


@dataclass(frozen=True)
class InputPolicy:
    path: Path
    mode: Literal["blacklist", "whitelist"]
    blacklist: tuple[tuple[str, ...], ...]
    whitelist: frozenset[str]


def load_policy(path: Path = POLICY_PATH) -> InputPolicy:
    path = path.resolve()
    with path.open("rb") as file:
        data = tomllib.load(file)
    if extra := data.keys() - {"mode", "blacklist", "whitelist"}:
        raise ValueError(f"Unknown input policy keys: {', '.join(sorted(extra))}.")
    mode = data.get("mode", "blacklist")
    if mode != "blacklist" and mode != "whitelist":
        raise ValueError('mode must be "blacklist" or "whitelist".')

    def strings(key: str, default: list[str] | None = None) -> list[str]:
        values = data.get(key, default)
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not value.strip() for value in values
        ):
            raise ValueError(f"{key} must be an array of nonempty strings.")
        return values

    whitelist = frozenset(strings("whitelist", []))
    if any(not _NAME.fullmatch(name) for name in whitelist):
        raise ValueError("whitelist entries must be command names without paths or arguments.")

    blacklist = tuple(tuple(rule.split()) for rule in strings("blacklist"))
    if any(
        not _RULE_COMMAND.fullmatch(command)
        or any(not _RULE_ARGUMENT.fullmatch(arg) for arg in args)
        for command, *args in blacklist
    ):
        raise ValueError("Use command and argument tokens, * suffixes, or !-flag exclusions.")
    return InputPolicy(path, mode, blacklist, whitelist)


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
_COMPLEX_WORD = re.compile(r"[$`<>]|\\\r?\n")
_SHELL_TOKENS = re.compile(
    r"""(?P<comment>\#[^\r\n]*) | (?P<newline>\r\n?|\n) | (?P<boundary>[;|&()]+) |
    (?P<heredoc><<-?(?!<)) | (?P<redirect><+) |
    (?P<word>(?:\\[\s\S]|'[^']*'|"(?:\\[\s\S]|[^"\\])*"|[^\\'"\s;|&()<])+) |
    (?P<unclosed>['"][\s\S]*)""",
    re.VERBOSE,
)


def _simple_commands(text: str, *, strict: bool = False) -> Iterator[list[str]]:
    """Read simple commands, skipping quoted separators and here-document bodies."""
    words: list[str] = []
    pending: list[tuple[str, bool]] = []
    heredoc: bool | None = None
    position = 0
    while token := _SHELL_TOKENS.search(text, position):
        position = token.end()
        kind = token.lastgroup
        if strict and (
            kind in ("heredoc", "redirect", "unclosed")
            or (kind == "boundary" and token[0] not in (";", "&&", "||", "|"))
            or (
                kind == "word"
                and _COMPLEX_WORD.search(token[0])
                and not re.fullmatch(r"'[^']*'", token[0])
            )
        ):
            raise ValueError("Shell syntax requires confirmation in whitelist mode.")
        if kind == "word":
            word = shlex.split(token[0])[0]
            if heredoc is None:
                words.append(word)
            else:
                pending.append((word, heredoc))
                heredoc = None
        elif kind == "heredoc":
            heredoc = token[0] == "<<-"
        elif kind in ("boundary", "newline"):
            if words:
                yield words
                words = []
            heredoc = None
            if kind == "newline":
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


def _matches(pattern: str, word: str) -> bool:
    return word.startswith(pattern[:-1]) if pattern.endswith("*") else word == pattern


def _blacklist_match(program: str, args: list[str], policy: InputPolicy) -> str | None:
    rules = [rule for rule in policy.blacklist if _matches(rule[0], program)]
    if not rules:
        return None

    subcommand = ""
    if program == "git":
        _, args = _leading_options(args, _GIT_VALUE_OPTIONS)
        if args:
            subcommand, *args = args
    if subcommand == "push":
        args = list(_push_flags_and_operands(args))
    if args in (["--help"], ["--version"]):
        return None

    before_end = args[: args.index("--")] if "--" in args else args
    flags = {word.partition("=")[0] for word in before_end if word.startswith("-")}
    if subcommand:
        flags |= {
            f"-{letter}" for flag in flags if not flag.startswith("--") for letter in flag[1:]
        }
    operands = [word for word in before_end if not word.startswith("-")]
    if len(before_end) < len(args):
        operands.extend(args[len(before_end) + 1 :])

    def matches_argument(pattern: str) -> bool:
        if pattern.startswith("!"):
            return not any(_matches(pattern[1:], flag) for flag in flags)
        words = flags if pattern.startswith("-") else operands
        return any(_matches(pattern, word) for word in words)

    for rule in rules:
        conditions = rule[1:]
        if subcommand and conditions and not conditions[0].startswith(("-", "!")):
            if not _matches(conditions[0], subcommand):
                continue
            conditions = conditions[1:]
        if all(matches_argument(token) for token in conditions):
            return " ".join(token for token in rule if not token.startswith("!"))
    return None


def _command_risk(words: list[str], policy: InputPolicy) -> str | None:
    while words:
        command, *args = words
        if _ASSIGNMENT.match(command) or command in {"!", "then", "do", "else"}:
            words = args
            continue
        program = command.rsplit("/", 1)[-1]
        if policy.mode == "whitelist" and command not in policy.whitelist:
            return f"{command!r} is outside the command whitelist."
        if rule := _blacklist_match(program, args, policy):
            return f"{rule} requires confirmation under the command blacklist."
        if program not in _WRAPPERS:
            return None
        flags, words = _leading_options(args, _WRAPPERS[program])
        if (program == "command" and flags & {"-v", "-V"}) or (
            program == "sudo" and flags & {"-l", "--list"}
        ):
            return None
    if policy.mode == "whitelist":
        return "Input without an explicit command requires confirmation."
    return None


def approval_reason(payload: str, policy: InputPolicy) -> str | None:
    """Return a risk named by the visible payload, if any."""
    strict = policy.mode == "whitelist"
    if strict and re.search(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]", payload):
        return "Control characters require confirmation in whitelist mode."
    try:
        for words in _simple_commands(payload, strict=strict):
            if reason := _command_risk(words, policy):
                return reason
    except ValueError:
        return "Unrecognized shell syntax requires confirmation."
    return None
