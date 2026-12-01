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
PUNCTUATION_CHARACTERS = "();<>|&\n"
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
HEREDOC_START = re.compile(r"(?<!<)<<(?!<)(-?)\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\2")


def without_heredoc_bodies(text: str) -> str:
    kept_lines = []
    pending_terminators: list[tuple[bool, str]] = []
    for line in text.split("\n"):
        if pending_terminators:
            strips_tabs, terminator = pending_terminators[0]
            candidate = line.lstrip("\t") if strips_tabs else line
            if candidate == terminator:
                pending_terminators.pop(0)
            continue
        kept_lines.append(line)
        for match in HEREDOC_START.finditer(line):
            pending_terminators.append((match.group(1) == "-", match.group(3)))
    return "\n".join(kept_lines)


def tokens_of(text: str) -> list[str]:
    lexer = shlex.shlex(text, posix=True, punctuation_chars=PUNCTUATION_CHARACTERS)
    lexer.whitespace = " \t\r"
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def tokens_before_quotes_line_by_line(text: str) -> list[str]:
    tokens = []
    for line in text.split("\n"):
        quote_positions = [line.index(quote) for quote in "'\"" if quote in line]
        unquoted_part = line[: min(quote_positions, default=len(line))]
        try:
            tokens.extend(tokens_of(unquoted_part))
        except ValueError:
            pass
        tokens.append("\n")
    return tokens


def is_punctuation(token: str) -> bool:
    return token != "" and all(character in PUNCTUATION_CHARACTERS for character in token)


def is_redirect(token: str) -> bool:
    return any(character in REDIRECT_CHARACTERS for character in token)


def is_separator(token: str) -> bool:
    if is_redirect(token):
        return False
    return any(character in SEPARATOR_CHARACTERS for character in token)


def commands_in(tokens: list[str]) -> list[list[str]]:
    commands: list[list[str]] = [[]]
    skip_redirect_target = False
    for token in tokens:
        if is_punctuation(token):
            if is_separator(token):
                commands.append([])
            elif is_redirect(token):
                skip_redirect_target = True
            continue
        if skip_redirect_target:
            skip_redirect_target = False
            continue
        if not commands[-1] and ASSIGNMENT.match(token):
            continue
        commands[-1].append(token)
    return [words for words in commands if words]


def commands_of(text: str) -> list[list[str]]:
    text = without_heredoc_bodies(text)
    try:
        tokens = tokens_of(text)
    except ValueError:
        tokens = tokens_before_quotes_line_by_line(text)
    return commands_in(tokens)


def joined_directory(base: str, relative: str) -> str:
    return os.path.normpath(os.path.join(base, os.path.expanduser(relative)))


def git_commands(text: str, cwd: str) -> list[tuple[str, list[str]]]:
    found = []
    directory = cwd
    for words in commands_of(text):
        if words[0] == "cd":
            destinations = [word for word in words[1:] if not word.startswith("-")]
            if destinations:
                directory = joined_directory(directory, destinations[0])
            continue
        if words[0] == "git":
            found.append((directory, words[1:]))
    return found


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
    positionals = [word for word in verb_and_arguments[2:] if not word.startswith("-")]
    if not positionals:
        return None
    return joined_directory(directory, positionals[0])


def git_output(directory: str, *arguments: str) -> str | None:
    completed = subprocess.run(
        ["git", "-C", directory, *arguments],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        return None
    return completed.stdout


def main_checkout_of(worktree: str) -> Path | None:
    listing = git_output(worktree, "worktree", "list", "--porcelain")
    if listing is None:
        return None
    for line in listing.splitlines():
        if line.startswith("worktree "):
            return Path(line[len("worktree "):])
    return None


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
    top_level = git_output(worktree_path, "rev-parse", "--show-toplevel")
    if top_level is None or Path(top_level.strip()).resolve() != Path(worktree_path).resolve():
        return None
    listing = git_output(worktree_path, "ls-files", "--others", "-z", "--", *ARTIFACT_DIRECTORIES)
    if listing is None:
        return None
    untracked = [path for path in listing.split("\0") if path]
    if not untracked:
        return None
    main_checkout = main_checkout_of(worktree_path)
    if main_checkout is None:
        return None
    worktree = Path(worktree_path)
    if main_checkout.resolve() == worktree.resolve():
        return None
    missing = [path for path in untracked if not (main_checkout / path).exists()]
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
