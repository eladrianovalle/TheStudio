from __future__ import annotations

import filecmp
import fnmatch
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

if hasattr(signal, "SIGALRM"):
    signal.alarm(8)

ARTIFACT_DIRECTORIES = (".studio/output", "studio/output", "reviewer-concerns")
MAXIMUM_NAMED_FILES = 5
MAXIMUM_DIRECTORIES = 32
UNFOLLOWABLE_REMOVAL = (
    "Studio guard (worktree-artifacts): this command changes directory too many times to tell "
    "which worktree `git worktree remove` would delete. Run the removal on its own line."
)
SEPARATOR_CHARACTERS = "\n;|(&"
COMMAND_PREFIX_WORDS = {"do", "then", "else", "elif", "if", "while", "until", "!", "{", "time", "env", "command"}
REDIRECT_CHARACTERS = "<>"
GIT_OPTIONS_TAKING_A_VALUE = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
    "--attr-source",
}
GIT_PATH_OPTIONS = ("--git-dir", "--work-tree")
GIT_PATH_VARIABLES = {"GIT_DIR": "--git-dir", "GIT_WORK_TREE": "--work-tree"}
SWITCHING_CHECKOUT_OPTIONS = {"-b", "-B", "--detach", "--orphan"}
RESTORING_CHECKOUT_OPTIONS = {"-p", "--patch", "--pathspec-from-file"}
PUSH_VALUE_OPTIONS = {"--repo", "--receive-pack", "--exec", "-o", "--push-option"}
PR_HEAD_OPTIONS = {"-H", "--head"}
PR_BASE_OPTIONS = {"-B", "--base"}
POLICY_PR_VERBS = ("create", "edit", "merge")
PR_TITLE_OPTIONS = {"-t", "--title"}
PR_BODY_OPTIONS = {"-b", "--body"}
PR_BODY_FILE_OPTIONS = {"-F", "--body-file"}
PULL_REQUEST_REFERENCE = re.compile(r"(?i)\b(?:PRs?|pull requests?)\s*#\d+|/pull/\d+")
EMBEDDED_PICTURE = re.compile(r"(?i)!\[[^\]]*\]\([^)\s]+[^)]*\)|<img\b")
FENCED_CODE = re.compile(r"(?ms)^[ \t]*(([`~])\2{2,}).*?(?:^[ \t]*\1\2*[ \t]*\r?$|\Z)")
PICTURES_A_REVIEWER_NEEDS = 2
POLICY_FILE_NAME = "guard.toml"
PR_VALUE_OPTIONS = PR_HEAD_OPTIONS | PR_BASE_OPTIONS | {
    "-a", "--assignee", "-b", "--body", "-F", "--body-file",
    "-l", "--label", "-m", "--milestone", "-p", "--project", "-r", "--reviewer",
    "-R", "--repo", "-T", "--template", "-t", "--title",
    "--attach", "--recover", "--add-assignee", "--add-label", "--add-project", "--add-reviewer",
    "--remove-assignee", "--remove-label", "--remove-project", "--remove-reviewer",
}
LOOP_RECORD_NAME = "studio-forge.json"
LOOP_RECORD_TEXT_FIELDS = ("unit_id", "branch", "tree", "started_at")
BRANCH_LOCK_HOURS = 4
ASKING_PERMISSION_MODES = {"default", "plan", "acceptEdits", "auto"}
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


class ShellCommand(NamedTuple):
    assignments: list[str]
    words: list[str]


def commands_in(tokens: list[tuple[str, bool]]) -> list[ShellCommand]:
    commands = [ShellCommand([], [])]
    skip_redirect_target = False
    for token, is_operator in tokens:
        if is_operator:
            if any(character in REDIRECT_CHARACTERS for character in token):
                skip_redirect_target = True
            elif any(character in SEPARATOR_CHARACTERS for character in token):
                commands.append(ShellCommand([], []))
            continue
        if skip_redirect_target:
            skip_redirect_target = False
            continue
        command = commands[-1]
        if not command.words and ASSIGNMENT.match(token):
            command.assignments.append(token)
            continue
        if not command.words and token in COMMAND_PREFIX_WORDS:
            continue
        command.words.append(token)
    return [command for command in commands if command.words]


def git_options_from_variables(assignments: list[str]) -> list[str]:
    options = []
    for assignment in assignments:
        name, _, value = assignment.partition("=")
        if name in GIT_PATH_VARIABLES:
            options.append(f"{GIT_PATH_VARIABLES[name]}={value}")
    return options


def joined_directory(base: str, relative: str) -> str:
    return os.path.normpath(os.path.join(base, os.path.expanduser(relative)))


class FoundCommand(NamedTuple):
    program: str
    directories: list[str]
    arguments: list[str]


def guarded_commands(text: str, cwd: str) -> list[FoundCommand]:
    tokens = shell_tokens(text)
    straight_chain = all(
        not is_operator or token == "&&" or any(character in REDIRECT_CHARACTERS for character in token)
        for token, is_operator in tokens
    )
    found = []
    directories = [cwd]
    last_directory = cwd
    for command in commands_in(tokens):
        words = command.words
        if words[0] == "cd":
            destinations = [word for word in words[1:] if not word.startswith("-")]
            if destinations:
                reached = [joined_directory(directory, destinations[0]) for directory in directories]
                directories = list(dict.fromkeys(directories + reached))[: MAXIMUM_DIRECTORIES + 1]
            followable = destinations and not any(character in destinations[0] for character in "$`")
            last_directory = (
                joined_directory(last_directory, destinations[0])
                if followable and last_directory is not None
                else None
            )
            continue
        candidates = [last_directory] if straight_chain and last_directory is not None else directories
        if words[0] == "git":
            arguments = [*git_options_from_variables(command.assignments), *words[1:]]
            found.append(FoundCommand("git", candidates, arguments))
        if words[0] == "gh":
            verb_and_arguments = gh_pr_verb_and_arguments(words[1:])
            if verb_and_arguments is not None:
                found.append(FoundCommand("gh", candidates, verb_and_arguments))
    return found


def gh_pr_verb_and_arguments(arguments: list[str]) -> list[str] | None:
    options_before_verb = []
    subcommands = []
    remaining = iter(arguments)
    for word in remaining:
        if not word.startswith("-"):
            subcommands.append(word)
            if len(subcommands) == 2:
                break
            continue
        options_before_verb.append(word)
        takes_next_word = word.startswith("--") or len(word) == 2
        if takes_next_word and "=" not in word:
            options_before_verb.append(next(remaining, ""))
    if len(subcommands) < 2 or subcommands[0] != "pr" or subcommands[1] not in POLICY_PR_VERBS:
        return None
    return [subcommands[1], *options_before_verb, *remaining]


class GitLocation(NamedTuple):
    directory: str
    git_directory: str | None = None
    work_tree: str | None = None


def without_git_options(directory: str, arguments: list[str]) -> tuple[GitLocation, list[str]]:
    path_options = {}
    index = 0
    while index < len(arguments):
        word = arguments[index]
        option, equals, attached_value = word.partition("=")
        if equals and option in GIT_PATH_OPTIONS:
            path_options[option] = attached_value
            index += 1
            continue
        if word in GIT_OPTIONS_TAKING_A_VALUE and index + 1 < len(arguments):
            if word == "-C":
                directory = joined_directory(directory, arguments[index + 1])
            if word in GIT_PATH_OPTIONS:
                path_options[word] = arguments[index + 1]
            index += 2
            continue
        if word.startswith("-"):
            index += 1
            continue
        break
    git_directory = path_options.get("--git-dir")
    work_tree = path_options.get("--work-tree")
    if work_tree is not None:
        work_tree = joined_directory(directory, work_tree)
    if git_directory is not None:
        git_directory = joined_directory(directory, git_directory)
    return GitLocation(directory, git_directory, work_tree), arguments[index:]


def removal_target(removal_arguments: list[str]) -> str | None:
    arguments = iter(removal_arguments)
    for word in arguments:
        if word == "--":
            word = next(arguments, "")
        elif word.startswith("-"):
            continue
        if word:
            return word
    return None


def registered_worktrees(location: GitLocation) -> list[str]:
    try:
        listing = git_output(location, "worktree", "list", "--porcelain", "-z")
    except subprocess.CalledProcessError:
        return []
    return [field.removeprefix("worktree ") for field in listing.split("\0") if field.startswith("worktree ")]


def git_command(location: GitLocation, *arguments: str) -> list[str]:
    command = ["git", "-C", location.directory]
    if location.git_directory is not None:
        command.append("--git-dir=" + location.git_directory)
    if location.work_tree is not None:
        command.append("--work-tree=" + location.work_tree)
    return [*command, *arguments]


def git_output(location: GitLocation, *arguments: str) -> str:
    output = subprocess.check_output(git_command(location, *arguments), stderr=subprocess.PIPE)
    return os.fsdecode(output)


def registered_worktree(location: GitLocation, argument: str) -> str:
    paths = registered_worktrees(location)
    matches = [path for path in paths if path == argument or path.endswith("/" + argument)]
    if len(matches) == 1:
        return matches[0]
    return joined_directory(location.directory, argument)


def kept_beside(main_copy: Path, worktree: Path) -> Path:
    candidate = main_copy.with_name(f"{main_copy.stem}.{worktree.name}{main_copy.suffix}")
    number = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = main_copy.with_name(f"{main_copy.stem}.{worktree.name}.{number}{main_copy.suffix}")
        number += 1
    return candidate


def copy_command(worktree: Path, main_checkout: Path, missing: list[str], differing: list[str]) -> str:
    steps = []
    for path in differing:
        source = shlex.quote(str(worktree / path))
        destination = shlex.quote(str(kept_beside(main_checkout / path, worktree)))
        steps.append(f"mv -n {source} {destination}")
    for directory in ARTIFACT_DIRECTORIES:
        if not any(path.startswith(directory + "/") for path in missing):
            continue
        source = shlex.quote(str(worktree / directory))
        destination = shlex.quote(str(main_checkout / directory))
        steps.append(f"mkdir -p {destination} && cp -Rn {source}/. {destination}/")
    return "; ".join(steps)


def worktree_artifacts_message(worktree_path: str) -> str | None:
    location = GitLocation(worktree_path)
    try:
        top_level = git_output(location, "rev-parse", "--show-toplevel")
    except subprocess.CalledProcessError:
        return None
    worktree = Path(worktree_path).resolve()
    if Path(top_level.removesuffix("\n")).resolve() != worktree:
        return None
    listing = git_output(location, "ls-files", "--others", "-z", "--", *ARTIFACT_DIRECTORIES)
    untracked = [path for path in listing.split("\0") if path]
    if not untracked:
        return None
    worktrees = git_output(location, "worktree", "list", "--porcelain", "-z")
    first = worktrees.split("\0", 1)[0]
    if not first.startswith("worktree "):
        raise ValueError("git returned no main checkout")
    main_checkout = Path(first.removeprefix("worktree ")).resolve()
    if main_checkout == worktree:
        return None
    missing = []
    differing = []
    for path in untracked:
        copy = main_checkout / path
        if not copy.is_file() or copy.resolve().is_relative_to(worktree):
            missing.append(path)
        elif not filecmp.cmp(worktree / path, copy, shallow=False):
            differing.append(path)
    unsaved = missing + differing
    if not unsaved:
        return None
    named = ", ".join(unsaved[:MAXIMUM_NAMED_FILES])
    if len(unsaved) > MAXIMUM_NAMED_FILES:
        named += f", and {len(unsaved) - MAXIMUM_NAMED_FILES} more"
    differing_note = ""
    if differing:
        differing_note = (
            " Where the main checkout holds a different file at the same path, the command moves the "
            f"worktree's version in beside it, with `.{worktree.name}` before the extension."
        )
    return (
        f"Studio guard (worktree-artifacts): {worktree} holds run artifacts that exist nowhere "
        f"else and that `git worktree remove` would delete: {named}.{differing_note} Copy them first with "
        f"`{copy_command(worktree, main_checkout, missing, differing)}`, then remove the worktree."
    )


class Decision(NamedTuple):
    kind: str
    message: str


class LoopRecord(NamedTuple):
    path: Path
    fields: dict | None
    unreadable_because: str | None


def asking(permission_mode: str | None, message: str) -> Decision:
    if permission_mode in ASKING_PERMISSION_MODES:
        return Decision("ask", message)
    return Decision("deny", message)


def checked_record_fields(path: Path) -> dict:
    record = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(record, dict):
        raise ValueError("it does not hold a JSON object")
    for name in LOOP_RECORD_TEXT_FIELDS:
        if not isinstance(record.get(name), str):
            raise ValueError(f"its {name} is missing or is not text")
    if "checked_at" not in record or not (record["checked_at"] is None or isinstance(record["checked_at"], str)):
        raise ValueError("its checked_at is missing or is neither text nor null")
    if not isinstance(record.get("problems"), list):
        raise ValueError("its problems is missing or is not a list")
    started_at = datetime.fromisoformat(record["started_at"])
    if started_at.tzinfo is None:
        raise ValueError("its started_at has no time zone")
    record["started_at"] = started_at
    return record


def loop_record(location: GitLocation) -> LoopRecord | None:
    try:
        git_directory = git_output(location, "rev-parse", "--absolute-git-dir")
    except subprocess.CalledProcessError:
        return None
    path = Path(git_directory.removesuffix("\n")) / LOOP_RECORD_NAME
    try:
        return LoopRecord(path, checked_record_fields(path), None)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as error:
        return LoopRecord(path, None, str(error))


def lock_lifts_at(fields: dict) -> datetime:
    return fields["started_at"] + timedelta(hours=BRANCH_LOCK_HOURS)


def is_live(fields: dict) -> bool:
    return fields["checked_at"] is None and datetime.now(timezone.utc) < lock_lifts_at(fields)


def live_record_fields(location: GitLocation) -> dict | None:
    record = loop_record(location)
    if record is None or record.fields is None or not is_live(record.fields):
        return None
    return record.fields


def current_branch(location: GitLocation) -> str:
    try:
        return git_output(location, "branch", "--show-current").strip()
    except subprocess.CalledProcessError:
        return ""


def resolves_to_commit(location: GitLocation, argument: str) -> bool:
    completed = subprocess.run(
        git_command(location, "rev-parse", "--verify", "--quiet", "--end-of-options", argument + "^{commit}"),
        capture_output=True,
    )
    return completed.returncode == 0


class CheckoutTree(NamedTuple):
    top_level: str
    prefix: str


def checkout_tree(location: GitLocation) -> CheckoutTree | None:
    try:
        output = git_output(location, "rev-parse", "--show-toplevel", "--show-prefix")
    except subprocess.CalledProcessError:
        return None
    top_level, prefix = output.split("\n")[:2]
    return CheckoutTree(top_level, prefix)


def guesses_tracking_branch(
    location: GitLocation, tree: CheckoutTree, branch: str, arguments: list[str]
) -> bool:
    guess = next((word for word in reversed(arguments) if word in ("--guess", "--no-guess")), None)
    same_named_path = os.path.join(tree.top_level, tree.prefix, branch)
    if guess == "--no-guess" or os.path.lexists(same_named_path):
        return False
    try:
        if guess is None and git_output(
            location, "config", "--type=bool", "--default", "true", "--get", "checkout.guess"
        ).strip() == "false":
            return False
        refs = git_output(
            location, "for-each-ref", "--format=%(refname)", f"refs/remotes/*/{branch}"
        ).splitlines()
        refs = [ref for ref in refs if ref.endswith("/" + branch)]
        if len(refs) <= 1:
            return bool(refs)
        remote = git_output(location, "config", "--get", "checkout.defaultRemote").strip()
        return f"refs/remotes/{remote}/{branch}" in refs
    except subprocess.CalledProcessError:
        return False


def switches_branch(location: GitLocation, tree: CheckoutTree, verb_and_arguments: list[str]) -> bool:
    if verb_and_arguments[0] == "switch":
        return True
    arguments = verb_and_arguments[1:]
    if "--" in arguments:
        separator = arguments.index("--")
        if separator + 1 < len(arguments):
            return False
        arguments = arguments[:separator]
    options = set()
    for word in arguments:
        if word.startswith("--"):
            options.add(word.split("=", 1)[0])
        elif word.startswith("-"):
            for character in word[1:]:
                options.add("-" + character)
                if character in "bB":
                    break
    if options & RESTORING_CHECKOUT_OPTIONS:
        return False
    if options & SWITCHING_CHECKOUT_OPTIONS:
        return True
    positional = [word for word in arguments if word == "-" or not word.startswith("-")]
    if len(positional) != 1:
        return False
    target = positional[0]
    return (
        target == "-"
        or resolves_to_commit(location, target)
        or guesses_tracking_branch(location, tree, target, arguments)
    )


def check_command(tree: str) -> str:
    impl_loop_script = Path(__file__).resolve().parent / "impl_loop.py"
    return shlex.join([sys.executable, str(impl_loop_script), "--check", "--work-dir", tree])


def branch_lock_decision(location: GitLocation, verb_and_arguments: list[str]) -> Decision | None:
    tree = checkout_tree(location)
    if tree is None:
        return None
    fields = live_record_fields(location)
    if fields is None:
        fields = live_record_fields(GitLocation(tree.top_level))
    if fields is None or not switches_branch(location, tree, verb_and_arguments):
        return None
    return Decision(
        "deny",
        f"Studio guard (forge-branch-lock): A `/motora:forge` loop for {fields['unit_id']} has been running in "
        f"{fields['tree']} on {fields['branch']} since {fields['started_at'].isoformat()}. Switching branches "
        "here would land its commits on the wrong branch. If you are that loop's own agent: restore files "
        "with `git restore <path>`, and never switch. Otherwise work in another worktree. The lock lifts at "
        f"{lock_lifts_at(fields).isoformat()}, or sooner when the user runs this unit's check.",
    )


def commit_branch_decision(location: GitLocation) -> Decision | None:
    fields = live_record_fields(location)
    if fields is None:
        return None
    branch_now = current_branch(location)
    if branch_now == fields["branch"]:
        return None
    return Decision(
        "deny",
        f"Studio guard (forge-commit-branch): {fields['tree']} is running `/motora:forge` for {fields['unit_id']} on "
        f"{fields['branch']} but is now on {branch_now or 'a detached HEAD'}. Do not commit here and do not "
        "switch it back yourself. Stop and tell the user: something moved this checkout mid-run.",
    )


def push_branches(arguments: list[str]) -> set[str]:
    positional = []
    remaining = iter(arguments)
    for word in remaining:
        if word == "--":
            positional.extend(remaining)
            break
        if word in PUSH_VALUE_OPTIONS:
            next(remaining, None)
        elif not word.startswith("-"):
            positional.append(word)
    return {
        ref.removeprefix("+").removeprefix("refs/heads/")
        for refspec in positional[1:]
        for ref in refspec.split(":", 1)
    }


def pr_option_value(arguments: list[str], options: set[str]) -> str | None:
    result = None
    remaining = iter(arguments)
    for word in remaining:
        if word == "--":
            break
        if word.startswith("--"):
            option, equals, value = word.partition("=")
            if option in PR_VALUE_OPTIONS:
                if not equals:
                    value = next(remaining, "")
                if option in options:
                    result = value
        elif word.startswith("-"):
            for position in range(1, len(word)):
                option = "-" + word[position]
                attached = word[position + 1 :]
                if option in PR_VALUE_OPTIONS:
                    value = attached.removeprefix("=") if attached else next(remaining, "")
                    if option in options:
                        result = value
                    break
                if attached.startswith("="):
                    break
    return result


def pr_branches(arguments: list[str]) -> set[str]:
    head = pr_option_value(arguments, PR_HEAD_OPTIONS)
    return {head.split(":", 1)[-1]} if head else set()


def selected_project() -> Path | None:
    project = os.environ.get("STUDIO_PROJECT_ROOT")
    return Path(project) if project else None


def control_file(project: Path, relative: Path) -> Path:
    path = project / relative
    if path.exists() or not (project / ".git").is_file():
        return path
    worktrees = registered_worktrees(GitLocation(str(project)))
    if not worktrees:
        return path
    return Path(worktrees[0]) / relative


def policy_path() -> Path:
    project = selected_project()
    if project is not None:
        if (project / "studio" / "run_phase.py").is_file() and not (project / ".studio" / "VERSION").is_file():
            return control_file(project, Path("studio") / ".studio" / POLICY_FILE_NAME)
        return control_file(project, Path(".studio") / POLICY_FILE_NAME)
    script_directory = Path(__file__).resolve().parent
    if script_directory.name == "source" and script_directory.parent.name == ".studio":
        return script_directory.parent / POLICY_FILE_NAME
    return script_directory / ".studio" / POLICY_FILE_NAME


def common_git_directory(directory: str) -> Path | None:
    try:
        output = git_output(GitLocation(directory), "rev-parse", "--path-format=absolute", "--git-common-dir")
    except (subprocess.CalledProcessError, OSError):
        return None
    return Path(output.removesuffix("\n")).resolve()


def belongs_to_guard_repository(directory: str) -> bool:
    tree_git_directory = common_git_directory(directory)
    if tree_git_directory is None:
        return False
    guard_repository = selected_project() or Path(__file__).resolve().parent
    return tree_git_directory == common_git_directory(str(guard_repository))


def toml_parser():
    try:
        import tomllib
    except ImportError:
        raise ValueError("tomllib cannot be imported to read it; run the guard on Python 3.11 or newer") from None
    return tomllib


def read_policy(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    policy = toml_parser().loads(text)
    if "ask_before_merge" in policy and not isinstance(policy["ask_before_merge"], bool):
        raise ValueError("its ask_before_merge is not true or false")
    if "pr_base" in policy and not isinstance(policy["pr_base"], str):
        raise ValueError("its pr_base is not text")
    visible_paths = policy.get("visible_paths", [])
    if not isinstance(visible_paths, list) or not all(isinstance(pattern, str) for pattern in visible_paths):
        raise ValueError("its visible_paths is not a list of text")
    return policy


def policy_decision(
    directory: str, verb_and_arguments: list[str], permission_mode: str | None
) -> Decision | None:
    verb, arguments = verb_and_arguments[0], verb_and_arguments[1:]
    if not belongs_to_guard_repository(directory):
        return None
    rule = "ask-before-merge" if verb == "merge" else "pr-base"
    path = policy_path()
    try:
        policy = read_policy(path)
    except (OSError, ValueError) as error:
        return Decision(
            "deny",
            f"Studio guard ({rule}): {path} holds this repository's pull request policy but cannot be read "
            f"({error}), so `gh pr {verb}` is stopped instead of going through unchecked. Fix or delete "
            "that file, or ask the user to run the command.",
        )
    if verb == "merge":
        if policy.get("ask_before_merge") is not True:
            return None
        return asking(
            permission_mode,
            "Studio guard (ask-before-merge): This repository asks a person to approve every merge. "
            f"Merge `{shlex.join(['gh', 'pr', 'merge', *arguments])}`?",
        )
    expected_base = policy.get("pr_base")
    base = pr_option_value(arguments, PR_BASE_OPTIONS)
    if expected_base is not None and base is not None and base != expected_base:
        return Decision(
            "deny",
            f"Studio guard (pr-base): Pull requests in this repository target {expected_base}; this one targets "
            f"{base}. A fix to an open pull request is a commit on that pull request's branch, not a second pull "
            "request aimed at it.",
        )
    if verb == "create":
        return screenshots_decision(
            directory, arguments, base or expected_base, policy.get("visible_paths", []), permission_mode
        )
    return None


def body_file_text(directory: str, path: str | None) -> str | None:
    if path is None or path == "-":
        return None
    candidates = [Path(path)]
    try:
        candidates.insert(0, Path(path).expanduser())
    except RuntimeError:
        pass
    texts = []
    for candidate in dict.fromkeys(Path(directory) / candidate for candidate in candidates):
        try:
            texts.append(candidate.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
    return "\n".join(texts) if texts else None


def pr_reference_decision(directory: str, arguments: list[str], permission_mode: str | None) -> Decision | None:
    texts = [
        pr_option_value(arguments, PR_TITLE_OPTIONS),
        pr_option_value(arguments, PR_BODY_OPTIONS),
        body_file_text(directory, pr_option_value(arguments, PR_BODY_FILE_OPTIONS)),
    ]
    for text in texts:
        if text is None:
            continue
        reference = PULL_REQUEST_REFERENCE.search(text)
        if reference is None:
            continue
        return asking(
            permission_mode,
            f"Studio guard (no-pr-references): This title or body names another pull request "
            f"(`{reference.group(0)}`). A pull request stands on what is in the branch it merges into, and a "
            "mention of another one goes stale as soon as that one merges or closes. Fix: take the mention "
            "out, or keep it only if this change cannot be understood without it. See CLAUDE.md. Send it anyway?",
        )
    return None


def changed_paths(directory: str, base_branch: str | None, head: str) -> list[str]:
    bases = [f"origin/{base_branch}", base_branch] if base_branch else ["origin/HEAD"]
    for base in bases:
        try:
            listing = git_output(
                GitLocation(directory),
                "diff", "--name-only", "--no-renames", "-z", "--end-of-options", f"{base}...{head}",
            )
        except subprocess.CalledProcessError:
            continue
        return [path for path in listing.split("\0") if path]
    return []


def screenshots_decision(
    directory: str,
    arguments: list[str],
    base_branch: str | None,
    visible_paths: list[str],
    permission_mode: str | None,
) -> Decision | None:
    if not visible_paths:
        return None
    named_head = pr_option_value(arguments, PR_HEAD_OPTIONS)
    head = named_head.split(":", 1)[-1] if named_head else "HEAD"
    visible_changes = [
        path
        for path in changed_paths(directory, base_branch, head)
        if any(fnmatch.fnmatchcase(path, pattern) for pattern in visible_paths)
    ]
    if not visible_changes:
        return None
    descriptions = [
        pr_option_value(arguments, PR_BODY_OPTIONS),
        body_file_text(directory, pr_option_value(arguments, PR_BODY_FILE_OPTIONS)),
    ]
    pictures = sum(
        len(EMBEDDED_PICTURE.findall(FENCED_CODE.sub("", text))) for text in descriptions if text is not None
    )
    if pictures >= PICTURES_A_REVIEWER_NEEDS:
        return None
    return asking(
        permission_mode,
        f"Studio guard (before-after-screenshots): This pull request changes {visible_changes[0]}, which this "
        f"repository lists as something a person sees, and its description embeds {pictures} of the "
        f"{PICTURES_A_REVIEWER_NEEDS} pictures a reviewer needs. A reviewer should be able to check a visible "
        "change at a glance, without checking out or running anything. Fix: capture the same view before this "
        "change and after it, commit the images to a records/pr-screenshots branch, never to this pull request's "
        "branch, and embed both in the description as "
        "![before](https://github.com/<owner>/<repo>/raw/<commit>/<path>). See CLAUDE.md. Open it anyway?",
    )


def gh_decisions(directory: str, verb_and_arguments: list[str], permission_mode: str | None) -> list:
    decisions = [policy_decision(directory, verb_and_arguments, permission_mode)]
    if verb_and_arguments[0] in ("create", "edit"):
        decisions.append(pr_reference_decision(directory, verb_and_arguments[1:], permission_mode))
    if verb_and_arguments[0] == "create":
        branches = pr_branches(verb_and_arguments[1:])
        decisions.append(check_before_push_decision(GitLocation(directory), branches, permission_mode))
    return decisions


def check_before_push_decision(
    location: GitLocation, branches: set[str], permission_mode: str | None
) -> Decision | None:
    record = loop_record(location)
    if record is None:
        return None
    if record.fields is None:
        return asking(
            permission_mode,
            f"Studio guard (forge-check-before-push): {record.path} should hold this tree's /motora:forge loop "
            f"record but cannot be read ({record.unreadable_because}), so nothing can tell whether its unit "
            "was checked. Push anyway?",
        )
    fields = record.fields
    if fields["branch"] not in branches and current_branch(location) != fields["branch"]:
        return None
    if fields["checked_at"] is not None:
        problems = "; ".join(str(problem) for problem in fields["problems"])
        return asking(
            permission_mode,
            f"Studio guard (forge-check-before-push): The check on {fields['unit_id']} found: {problems}. "
            "Push anyway?",
        )
    if is_live(fields):
        return Decision(
            "deny",
            f"Studio guard (forge-check-before-push): A `/motora:forge` loop for {fields['unit_id']} has been running "
            f"in {fields['tree']} on {fields['branch']} since {fields['started_at'].isoformat()} and has not "
            "finished. The push waits for this unit's check, which `/motora:forge` runs when the loop finishes; the "
            "user can run it sooner if the loop has stopped.",
        )
    return Decision(
        "deny",
        f"Studio guard (forge-check-before-push): `/motora:forge` built {fields['unit_id']} in {fields['tree']} and "
        f"nothing has checked it. Run `{check_command(fields['tree'])}` first; it runs this repository's test "
        "command itself.",
    )


def worktree_removal_decision(
    location: GitLocation, arguments: list[str], candidate_count: int
) -> Decision | None:
    if candidate_count > MAXIMUM_DIRECTORIES:
        return Decision("deny", UNFOLLOWABLE_REMOVAL)
    target = removal_target(arguments)
    if target is None:
        return None
    if any(character in target for character in "$`"):
        possible_paths = registered_worktrees(location)
    else:
        possible_paths = [registered_worktree(location, target)]
    for removal_path in possible_paths:
        message = worktree_artifacts_message(removal_path)
        if message is not None:
            return Decision("deny", message)
    return None


def git_decision(found: FoundCommand, directory: str, permission_mode: str | None) -> Decision | None:
    location, verb_and_arguments = without_git_options(directory, found.arguments)
    if not verb_and_arguments:
        return None
    verb = verb_and_arguments[0]
    if verb_and_arguments[:2] == ["worktree", "remove"]:
        return worktree_removal_decision(location, verb_and_arguments[2:], len(found.directories))
    if verb == "commit":
        return commit_branch_decision(location)
    if verb == "push":
        return check_before_push_decision(location, push_branches(verb_and_arguments[1:]), permission_mode)
    if verb in ("switch", "checkout"):
        return branch_lock_decision(location, verb_and_arguments)
    return None


def decision_for(command: str, cwd: str, permission_mode: str | None) -> Decision | None:
    prompt = None
    for found in guarded_commands(command, cwd):
        for directory in found.directories:
            if found.program == "gh":
                decisions = gh_decisions(directory, found.arguments, permission_mode)
            else:
                decisions = [git_decision(found, directory, permission_mode)]
            for decision in decisions:
                if decision is None:
                    continue
                if decision.kind == "deny":
                    return decision
                if prompt is None:
                    prompt = decision
    return prompt


def hook_output(decision: Decision) -> dict:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": decision.kind,
            "permissionDecisionReason": decision.message,
        }
    }


def read_payload(text: str) -> tuple[str, str, str | None]:
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("the hook input is not a JSON object")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        raise ValueError("the hook input has no tool_input.command string")
    cwd = payload.get("cwd", os.getcwd())
    if not isinstance(cwd, str):
        raise ValueError("the hook input's cwd is not a string")
    permission_mode = payload.get("permission_mode")
    if not (permission_mode is None or isinstance(permission_mode, str)):
        raise ValueError("the hook input's permission_mode is not a string")
    return tool_input["command"], cwd, permission_mode


def main() -> None:
    command, cwd, permission_mode = read_payload(sys.stdin.read())
    decision = decision_for(command, cwd, permission_mode)
    if decision is not None:
        print(json.dumps(hook_output(decision)))


if __name__ == "__main__":
    main()
