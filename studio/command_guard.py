from __future__ import annotations

import json
import os
import re
import shlex
import signal
import subprocess
import sys
from pathlib import Path

if hasattr(signal, "SIGALRM"):
    signal.alarm(8)

ARTIFACT_DIRECTORIES = (".studio/output", "studio/output", "reviewer-concerns")
MAXIMUM_NAMED_FILES = 5
SEPARATOR_CHARACTERS = "\n;|(&"
REDIRECT_CHARACTERS = "<>"
GIT_OPTIONS_TAKING_A_VALUE = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
OPERATOR_CHARACTERS = "();<>|&"
WORD_BREAKS = " \t\r\n" + OPERATOR_CHARACTERS


def quoted_segment(text: str, start: int) -> tuple[str, int]:
    quote = text[start]
    content = []
    index = start + 1
    while index < len(text):
        character = text[index]
        if character == quote:
            return "".join(content), index + 1
        if quote == '"' and character == "\\" and index + 1 < len(text) and text[index + 1] in '"\\$`':
            content.append(text[index + 1])
            index += 2
            continue
        content.append(character)
        index += 1
    return quote, start + 1


def word_at(text: str, start: int) -> tuple[str, int]:
    content = []
    index = start
    while index < len(text) and text[index] not in WORD_BREAKS:
        character = text[index]
        if character in "'\"":
            segment, index = quoted_segment(text, index)
            content.append(segment)
        elif text.startswith("\\\n", index):
            index += 2
        elif character == "\\" and index + 1 < len(text):
            content.append(text[index + 1])
            index += 2
        else:
            content.append(character)
            index += 1
    return "".join(content), index


def after_heredoc_bodies(text: str, start: int, pending: list[tuple[bool, str]]) -> int:
    index = start
    while pending and index < len(text):
        line_end = text.find("\n", index)
        line_end = len(text) if line_end == -1 else line_end
        strips_tabs, delimiter = pending[0]
        line = text[index:line_end]
        if (line.lstrip("\t") if strips_tabs else line) == delimiter:
            pending.pop(0)
        index = line_end + 1
    return index


def shell_tokens(text: str) -> list[tuple[str, bool]]:
    tokens: list[tuple[str, bool]] = []
    pending_heredocs: list[tuple[bool, str]] = []
    index = 0
    while index < len(text):
        character = text[index]
        if character == "\n":
            tokens.append(("\n", True))
            index = after_heredoc_bodies(text, index + 1, pending_heredocs)
        elif character in " \t\r":
            index += 1
        elif text.startswith("\\\n", index):
            index += 2
        elif character == "#":
            line_end = text.find("\n", index)
            index = len(text) if line_end == -1 else line_end
        elif text.startswith("<<<", index):
            tokens.append(("<<<", True))
            index += 3
        elif text.startswith("<<", index):
            index += 2
            strips_tabs = text.startswith("-", index)
            if strips_tabs:
                index += 1
            while index < len(text) and text[index] in " \t":
                index += 1
            delimiter, index = word_at(text, index)
            if delimiter:
                pending_heredocs.append((strips_tabs, delimiter))
        elif character in OPERATOR_CHARACTERS:
            operator_end = index
            while operator_end < len(text) and text[operator_end] in OPERATOR_CHARACTERS:
                operator_end += 1
            tokens.append((text[index:operator_end], True))
            index = operator_end
        else:
            word, word_end = word_at(text, index)
            raw = text[index:word_end].replace("\\\n", "")
            if not (
                raw.isascii() and raw.isdigit() and text[word_end : word_end + 1] in ("<", ">")
            ):
                tokens.append((word, False))
            index = word_end
    return tokens


def commands_in(tokens: list[tuple[str, bool]]) -> list[tuple[tuple[int, ...], list[str]]]:
    commands: list[tuple[tuple[int, ...], list[str]]] = [((), [])]
    open_scopes: list[int] = []
    scopes_opened = 0
    skip_redirect_target = False
    for token, is_operator in tokens:
        if is_operator:
            if any(character in REDIRECT_CHARACTERS for character in token):
                skip_redirect_target = True
                continue
            for character in token:
                if character == "(":
                    scopes_opened += 1
                    open_scopes.append(scopes_opened)
                elif character == ")" and open_scopes:
                    open_scopes.pop()
            next_scope = tuple(open_scopes)
            control = token.strip("()")
            if control in ("|", "|&", "&"):
                scopes_opened += 1
                previous_scope, previous_words = commands[-1]
                commands[-1] = (previous_scope + (scopes_opened,), previous_words)
            if control in ("|", "|&"):
                scopes_opened += 1
                next_scope = next_scope + (scopes_opened,)
            if any(character in SEPARATOR_CHARACTERS for character in token):
                commands.append((next_scope, []))
            continue
        if skip_redirect_target:
            skip_redirect_target = False
            continue
        if not commands[-1][1] and ASSIGNMENT.match(token):
            continue
        commands[-1][1].append(token)
    return [(scope, words) for scope, words in commands if words]


def commands_of(text: str) -> list[tuple[tuple[int, ...], list[str]]]:
    return commands_in(shell_tokens(text))


def joined_directory(base: str, relative: str) -> str:
    return os.path.normpath(os.path.join(base, os.path.expanduser(relative)))


def git_commands(text: str, cwd: str) -> list[tuple[str, list[str]]]:
    found = []
    directories: dict[tuple[int, ...], str] = {(): cwd}
    for scope, words in commands_of(text):
        directory = directory_in_scope(directories, scope)
        if words[0] == "cd":
            destinations = [word for word in words[1:] if not word.startswith("-")]
            if destinations:
                directories[scope] = joined_directory(directory, destinations[0])
            continue
        if words[0] == "git":
            found.append((directory, words[1:]))
    return found


def directory_in_scope(directories: dict[tuple[int, ...], str], scope: tuple[int, ...]) -> str:
    while scope not in directories:
        scope = scope[:-1]
    return directories[scope]


def without_git_options(directory: str, arguments: list[str]) -> tuple[str, list[str]]:
    index = 0
    while index < len(arguments):
        word = arguments[index]
        if word in GIT_OPTIONS_TAKING_A_VALUE and index + 1 < len(arguments):
            if word == "-C":
                directory = joined_directory(directory, arguments[index + 1])
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        return directory, arguments[index:]
    return directory, []


def worktree_removal_path(directory: str, verb_and_arguments: list[str]) -> str | None:
    if verb_and_arguments[:2] != ["worktree", "remove"]:
        return None
    arguments = iter(verb_and_arguments[2:])
    for word in arguments:
        if word == "--":
            word = next(arguments, "")
        elif word.startswith("-"):
            continue
        if word:
            return registered_worktree(directory, word)
    return None


def git_output(directory: str, *arguments: str) -> str:
    output = subprocess.check_output(["git", "-C", directory, *arguments], stderr=subprocess.PIPE)
    return os.fsdecode(output)


def registered_worktree(directory: str, argument: str) -> str:
    try:
        listing = git_output(directory, "worktree", "list", "--porcelain", "-z")
    except subprocess.CalledProcessError:
        listing = ""
    paths = [
        field.removeprefix("worktree ")
        for field in listing.split("\0")
        if field.startswith("worktree ")
    ]
    matches = [path for path in paths if path == argument or path.endswith("/" + argument)]
    if len(matches) == 1:
        return matches[0]
    return joined_directory(directory, argument)


def copy_command(worktree: Path, main_checkout: Path, missing: list[str]) -> str:
    steps = []
    for directory in ARTIFACT_DIRECTORIES:
        if not any(path.startswith(directory + "/") for path in missing):
            continue
        source = shlex.quote(str(worktree / directory))
        destination = shlex.quote(str(main_checkout / directory))
        steps.append(f"mkdir -p {destination} && cp -Rn {source}/. {destination}/")
    return " && ".join(steps)


def worktree_artifacts_message(worktree_path: str) -> str | None:
    try:
        top_level = git_output(worktree_path, "rev-parse", "--show-toplevel")
    except subprocess.CalledProcessError:
        return None
    worktree = Path(worktree_path).resolve()
    if Path(top_level.removesuffix("\n")).resolve() != worktree:
        return None
    listing = git_output(worktree_path, "ls-files", "--others", "-z", "--", *ARTIFACT_DIRECTORIES)
    untracked = [path for path in listing.split("\0") if path]
    if not untracked:
        return None
    worktrees = git_output(worktree_path, "worktree", "list", "--porcelain", "-z")
    first = worktrees.split("\0", 1)[0]
    if not first.startswith("worktree "):
        raise ValueError("git returned no main checkout")
    main_checkout = Path(first.removeprefix("worktree ")).resolve()
    if main_checkout == worktree:
        return None
    missing = []
    for path in untracked:
        copy = main_checkout / path
        if not copy.is_file() or copy.resolve().is_relative_to(worktree):
            missing.append(path)
    if not missing:
        return None
    named = ", ".join(missing[:MAXIMUM_NAMED_FILES])
    if len(missing) > MAXIMUM_NAMED_FILES:
        named += f", and {len(missing) - MAXIMUM_NAMED_FILES} more"
    return (
        f"Studio guard (worktree-artifacts): {worktree} holds run artifacts that exist nowhere "
        f"else and that `git worktree remove` would delete: {named}. Copy them first with "
        f"`{copy_command(worktree, main_checkout, missing)}`, then remove the worktree."
    )


def decision_message(command: str, cwd: str) -> str | None:
    for directory, git_arguments in git_commands(command, cwd):
        git_directory, verb_and_arguments = without_git_options(directory, git_arguments)
        removal_path = worktree_removal_path(git_directory, verb_and_arguments)
        if removal_path is None:
            continue
        message = worktree_artifacts_message(removal_path)
        if message is not None:
            return message
    return None


def deny(message: str) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }
    }


def read_payload(text: str) -> tuple[str, str]:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("the hook input is not a JSON object")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        raise ValueError("the hook input has no tool_input.command string")
    cwd = payload.get("cwd", os.getcwd())
    if not isinstance(cwd, str):
        raise ValueError("the hook input's cwd is not a string")
    return tool_input["command"], cwd


def main() -> None:
    command, cwd = read_payload(sys.stdin.read())
    message = decision_message(command, cwd)
    if message is not None:
        print(json.dumps(deny(message)))


if __name__ == "__main__":
    main()
