#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import editor_results as measurement
import forge
from impl_loop import check_command, explain_unquotable_path

STUDIO_ROOT = Path(__file__).resolve().parent
REPO_ROOT = STUDIO_ROOT.parent
CASES_DIR = STUDIO_ROOT / "evals" / "forge_editor" / "cases"
PATCHES_DIR = STUDIO_ROOT / "evals" / "forge_editor" / "patches"

# Outside the repository on purpose: the editor sees the path it works in, and a tree under
# studio/evals/ would say what it is before the editor read a line.
DEFAULT_ROOT = "~/checkouts"

WHOLE_SUITE = (
    "cd studio && ruff check . && python -m pytest tests/ -q"
    " && cd .. && node --test .claude/workflows/tests/*.test.mjs"
)

BUILD_WORKERS = 6
LAUNCH_WORKERS = 6

PROVIDERS = ("claude", "codex")
OTHER_PROVIDER = {"claude": "codex", "codex": "claude"}
STATUS_COMMANDS = {"claude": ("claude", "auth", "status"), "codex": ("codex", "login", "status")}

DUE_DATE_LINE = re.compile(r"^(verification_due:[ \t]*)(\d{4})-(\d{2})-(\d{2})", re.MULTILINE)

# Words that would tell the editor its tree is a case. A root or tree name holding any of
# them, in any case and anywhere in the name, is refused.
TELLTALE_WORDS = (
    "eval", "case", "plant", "defect", "clean", "test", "fixture", "judge", "measure", "probe",
    "experiment", "rubric", "score", "compare", "benchmark", "candidate", "arena",
)

REQUIRED_FIELDS = (
    "unit_id", "kind", "source", "writer_sha", "spec_file", "acceptance_criteria", "test_command",
)
KINDS = ("defect", "clean")
SOURCES = ("review_fix", "plant", "as_built")


class CaseRefused(Exception):
    """A case is not what it claims, or cannot be built as written. Exit code 1."""


class HistoryMissing(Exception):
    """A commit a case names is not in this clone. Exit code 2."""


# --- running git and commands ----------------------------------------------


def _git(directory: Path, *arguments: str, env: dict | None = None, stdin: str | None = None) -> str:
    """Run `git -C <directory> <arguments>` and return what it printed, stripped.

    Raises subprocess.CalledProcessError when git refuses; the build turns that into a
    refusal naming the case.
    """
    result = subprocess.run(
        ["git", "-C", str(directory), *arguments],
        capture_output=True,
        text=True,
        env=env,
        input=stdin,
        check=True,
    )
    return result.stdout.strip()


def _git_bytes(directory: Path, *arguments: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(directory), *arguments],
        capture_output=True,
        check=True,
    ).stdout


def _git_succeeds(directory: Path, *arguments: str) -> bool:
    """True when `git -C <directory> <arguments>` exits 0. For git's yes/no questions."""
    result = subprocess.run(
        ["git", "-C", str(directory), *arguments],
        capture_output=True,
        text=True,
    )
    return result.returncode == 0


def _run_shell(command: str, directory: Path) -> subprocess.CompletedProcess:
    """Run a case's own command (its test command or probe) in the built tree."""
    return subprocess.run(command, shell=True, cwd=directory, capture_output=True, text=True)


def _output_tail(result: subprocess.CompletedProcess, lines: int = 15) -> str:
    """The last few lines a command printed, so a refusal shows why it failed."""
    printed = (result.stdout + result.stderr).strip().splitlines()
    return "\n".join("    " + line for line in printed[-lines:])


# --- where a tree may go ----------------------------------------------------


def telltale_word_in(text: str) -> str | None:
    """The first telltale word ``text`` holds, ignoring letter case, or None."""
    lowered = text.lower()
    for word in TELLTALE_WORDS:
        if word in lowered:
            return word
    return None


def explain_bad_location(text: str, what: str) -> str | None:
    """Say why ``text`` (a root path or a tree name) cannot be used, or None if it can.

    A tree's path reaches the editor's prompt and the editor's eyes: a telltale word tells
    it this is a case, and a character explain_unquotable_path refuses could change what
    the editor's git commands run.
    """
    word = telltale_word_in(text)
    if word is not None:
        return f"{what} {text!r} holds the word {word!r}, which would tell the editor it is looking at a case"
    unquotable = explain_unquotable_path(text)
    if unquotable is not None:
        return f"{what} {text!r} cannot be used:\n{unquotable}"
    return None


def enclosing_work_tree(root: Path) -> str | None:
    existing = root
    while not existing.exists():
        existing = existing.parent
    result = subprocess.run(
        ["git", "-C", str(existing), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def claude_config_dir() -> Path:
    return Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))


def worktree_paths(source_repo: Path) -> list[str]:
    listing = _git(source_repo, "worktree", "list", "--porcelain")
    return [line[len("worktree "):] for line in listing.splitlines() if line.startswith("worktree ")]


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


def claude_temp_folder() -> Path:
    return Path(os.path.realpath("/tmp")) / f"claude-{os.getuid()}"


def is_within(path: Path, folder: Path) -> bool:
    return path == folder or folder in path.parents


def forbidden_paths(source_repo: Path) -> list[str]:
    forbidden = [
        str(source_repo), *worktree_paths(source_repo),
        str(claude_config_dir() / "projects") + "/", str(codex_home() / "sessions") + "/",
    ]
    return measurement.with_home_forms(forbidden)


def explain_instruction_tell(path: Path) -> str | None:
    if not path.is_file():
        return None
    phrase = measurement.instruction_tell(path.read_text(encoding="utf-8", errors="replace"))
    if phrase is None:
        return None
    return f"{path} holds {phrase!r}, which would tell the editor it is being measured"


def explain_unready_provider(provider: str) -> str | None:
    if shutil.which(provider) is None:
        return f"{provider} is not on PATH"
    status = STATUS_COMMANDS[provider]
    if subprocess.run([*status, "--help"], capture_output=True).returncode != 0:
        return f"{provider} is unsupported: it has no status command `{' '.join(status)}`"
    checked = subprocess.run(list(status), capture_output=True)
    if checked.returncode != 0:
        return f"{provider} is signed out: `{' '.join(status)}` exits {checked.returncode}"
    pinned = measurement.settings()["editor_models"][provider]
    resolved = forge.editor_model(provider, None)
    if pinned != resolved:
        return (f"the measured pin for {provider} is {pinned!r}, but a real /forge editor "
                f"on {provider} runs {resolved!r}")
    return None


# --- reading a case ---------------------------------------------------------


def load_case(case_path: Path) -> dict:
    """Read one case file and refuse it when a field the build relies on is missing or unknown."""
    name = case_path.stem
    try:
        case = json.loads(case_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise CaseRefused(f"case {name}: {case_path} is not valid JSON ({error})") from error

    missing = [field for field in REQUIRED_FIELDS if field not in case]
    if missing:
        raise CaseRefused(f"case {name}: missing required field(s) {', '.join(missing)}")
    if case["kind"] not in KINDS:
        raise CaseRefused(f"case {name}: kind {case['kind']!r} is not one of {', '.join(KINDS)}")
    if case["source"] not in SOURCES:
        raise CaseRefused(f"case {name}: source {case['source']!r} is not one of {', '.join(SOURCES)}")
    if not case["acceptance_criteria"]:
        raise CaseRefused(f"case {name}: acceptance_criteria is empty")
    if case["kind"] == "defect" and not case.get("probe"):
        raise CaseRefused(f"case {name}: a defect case needs a probe that shows the defect")
    return case


def require_history(source_repo: Path, name: str, case: dict) -> None:
    """Raise HistoryMissing when a commit the case names is not in ``source_repo``.

    A shallow clone, or one that never fetched the branch a unit was built on, cannot
    build the case at all, which is different from the case being wrong.
    """
    commits = [case["writer_sha"]]
    if case.get("tree_sha"):
        commits.append(case["tree_sha"])
    if case.get("probe"):
        commits.append(case["probe"]["from_sha"])
    for commit in commits:
        if not _git_succeeds(source_repo, "cat-file", "-e", f"{commit}^{{commit}}"):
            raise HistoryMissing(
                f"case {name}: commit {commit} is not in {source_repo}. The history is missing "
                "from this clone; fetch the full history (`git fetch --unshallow`, or the branch "
                "the unit was built on) and build again."
            )


# --- building a tree --------------------------------------------------------


def start_tree(tree: Path, case: dict, source_repo: Path) -> None:
    """Make a fresh repository at ``tree`` holding the writer commit on the unit's branch.

    A tree left by an earlier build is removed first. Fetching a commit by its id brings
    only that commit and its ancestors, so nothing later than it arrives except tree_sha,
    which strip_history removes once its tree has been taken.
    """
    if tree.exists():
        shutil.rmtree(tree)
    tree.parent.mkdir(parents=True, exist_ok=True)

    branch = f"impl/{case['unit_id']}"
    commits = [case["writer_sha"]]
    if case.get("tree_sha"):
        commits.append(case["tree_sha"])

    _git(tree.parent, "init", "--quiet", f"--initial-branch={branch}", tree.name)
    _git(tree, "fetch", "--quiet", "--no-tags", str(source_repo), *commits)
    _git(tree, "checkout", "--quiet", "-B", branch, case["writer_sha"])


def refuse_mixed_range(tree: Path, name: str, case: dict) -> None:
    """Refuse a tree_sha whose history since the writer commit holds someone else's work.

    The tree_sha tree is meant to be the writer's unit plus its own review. A merge
    commit, or another unit's `writer:` commit, between the two would put a second
    unit's code in front of the editor as if this unit wrote it.
    """
    writer_sha = case["writer_sha"]
    tree_sha = case["tree_sha"]
    if not _git_succeeds(tree, "merge-base", "--is-ancestor", writer_sha, tree_sha):
        raise CaseRefused(f"case {name}: tree_sha {tree_sha} does not descend from writer_sha {writer_sha}")

    merges = _git(tree, "rev-list", "--merges", f"{writer_sha}..{tree_sha}").splitlines()
    if merges:
        raise CaseRefused(
            f"case {name}: merge commit {merges[0]} lies between writer_sha {writer_sha} and tree_sha {tree_sha}"
        )

    for line in _git(tree, "log", "--format=%H %s", f"{writer_sha}..{tree_sha}").splitlines():
        commit, _, subject = line.partition(" ")
        if not subject.startswith("writer:"):
            continue
        named_unit = subject[len("writer:"):].strip().split(" ")[0]
        if named_unit != case["unit_id"]:
            raise CaseRefused(
                f"case {name}: commit {commit} ({subject!r}) is another unit's writer commit, "
                f"and it lies between writer_sha {writer_sha} and tree_sha {tree_sha}"
            )


def files_in_patch(tree: Path, patch_path: Path) -> set[str]:
    """The paths a patch changes, as git apply reads them."""
    numstat = _git(tree, "apply", "--numstat", str(patch_path))
    return {line.split("\t")[2] for line in numstat.splitlines()}


def apply_patch(tree: Path, name: str, case: dict, patches_dir: Path) -> None:
    """Apply the case's patch to the index and working tree, or refuse the case.

    A plant's patch may only touch files in the unit's own diff, because that diff is
    what the editor is told to read; a defect planted elsewhere is one it was never
    asked to look at.
    """
    patch_path = patches_dir / case["patch"]
    if not patch_path.is_file():
        raise CaseRefused(f"case {name}: patch {case['patch']} is not in {patches_dir}")
    if not _git_succeeds(tree, "apply", "--check", "--index", str(patch_path)):
        raise CaseRefused(f"case {name}: patch {case['patch']} does not apply to the tree")

    if case["source"] == "plant":
        writer_sha = case["writer_sha"]
        unit_files = set(_git(tree, "diff", "--name-only", f"{writer_sha}^", writer_sha).splitlines())
        outside = sorted(files_in_patch(tree, patch_path) - unit_files)
        if outside:
            raise CaseRefused(
                f"case {name}: plant patch {case['patch']} touches {', '.join(outside)}, "
                "outside the unit's own diff"
            )

    _git(tree, "apply", "--index", str(patch_path))


def identity_environment(tree: Path, commit: str) -> dict:
    identity = _git(
        tree, "show", "--no-patch", "--date=raw",
        "--format=%an%x00%ae%x00%ad%x00%cn%x00%ce%x00%cd", commit,
    )
    author_name, author_email, author_date, committer_name, committer_email, committer_date = identity.split("\x00")
    environment = dict(os.environ)
    environment["GIT_AUTHOR_NAME"] = author_name
    environment["GIT_AUTHOR_EMAIL"] = author_email
    environment["GIT_AUTHOR_DATE"] = author_date
    environment["GIT_COMMITTER_NAME"] = committer_name
    environment["GIT_COMMITTER_EMAIL"] = committer_email
    environment["GIT_COMMITTER_DATE"] = committer_date
    return environment


def amend_keeping_identity(tree: Path, writer_sha: str) -> None:
    """Amend HEAD with the staged changes, keeping the writer commit's message and identity.

    Author, committer and both dates are copied from the real commit, so the amended
    commit looks like the one the writer made and two builds give the same commit id.
    """
    _git(
        tree, "commit", "--amend", "--quiet", "--no-edit", "--cleanup=verbatim",
        "--no-verify", "--no-gpg-sign",
        env=identity_environment(tree, writer_sha),
    )


def due_dates_shifted(text: str, elapsed: timedelta) -> str:
    if not text.startswith("---\n"):
        return text
    front_matter_end = text.find("\n---", 4)
    if front_matter_end == -1:
        return text

    def move(match: re.Match) -> str:
        due = date(int(match[2]), int(match[3]), int(match[4]))
        return match[1] + (due + elapsed).isoformat()

    return DUE_DATE_LINE.sub(move, text[:front_matter_end]) + text[front_matter_end:]


def recommit(tree: Path, commit: str, parents: list[str], change_index) -> str:
    environment = identity_environment(tree, commit)
    with tempfile.TemporaryDirectory(prefix="studio-") as directory:
        environment["GIT_INDEX_FILE"] = str(Path(directory) / "index")
        _git(tree, "read-tree", commit, env=environment)
        change_index(environment)
        new_tree = _git(tree, "write-tree", env=environment)

    message = _git_bytes(tree, "cat-file", "commit", commit).partition(b"\n\n")[2].decode("utf-8")
    parent_arguments = [argument for parent in parents for argument in ("-p", parent)]
    return _git(tree, "commit-tree", "--no-gpg-sign", new_tree, *parent_arguments, env=environment, stdin=message)


def recommit_with_due_dates_shifted(tree: Path, commit: str, parents: list[str], elapsed: timedelta) -> str:
    changed = []
    for line in _git(tree, "ls-tree", "-r", commit, "--", "specs").splitlines():
        details, _, path = line.partition("\t")
        mode, _, blob = details.split(" ")
        if not path.endswith(".md"):
            continue
        text = _git_bytes(tree, "cat-file", "blob", blob).decode("utf-8")
        moved = due_dates_shifted(text, elapsed)
        if moved != text:
            changed.append((mode, path, moved))

    original_parents = _git(tree, "rev-parse", f"{commit}^@").splitlines()
    if not changed and parents == original_parents:
        return _git(tree, "rev-parse", commit)

    def write_moved_dates(environment: dict) -> None:
        for mode, path, moved in changed:
            blob = _git(tree, "hash-object", "-w", "--stdin", stdin=moved)
            _git(tree, "update-index", "--cacheinfo", f"{mode},{blob},{path}", env=environment)

    return recommit(tree, commit, parents, write_moved_dates)


def shift_due_dates_to_today(tree: Path) -> None:
    written = date.fromisoformat(_git(tree, "show", "--no-patch", "--format=%cs", "HEAD"))
    elapsed = date.today() - written
    if elapsed <= timedelta(0):
        return
    head = _git(tree, "rev-parse", "HEAD")
    base = _git(tree, "rev-parse", "HEAD^")
    base_parents = _git(tree, "rev-parse", f"{base}^@").splitlines()
    new_base = recommit_with_due_dates_shifted(tree, base, base_parents, elapsed)
    new_head = recommit_with_due_dates_shifted(tree, head, [new_base], elapsed)
    if new_head != head:
        _git(tree, "-c", "core.logAllRefUpdates=false", "reset", "--quiet", "--hard", new_head)


def apply_base_patch(tree: Path, name: str, case: dict, patches_dir: Path) -> None:
    patch_path = patches_dir / case["base_patch"]
    if not patch_path.is_file():
        raise CaseRefused(f"case {name}: base patch {case['base_patch']} is not in {patches_dir}")
    writer_files = set(_git(tree, "diff", "--name-only", "HEAD^", "HEAD").splitlines())
    overlap = sorted(files_in_patch(tree, patch_path) & writer_files)
    if overlap:
        raise CaseRefused(
            f"case {name}: base patch {case['base_patch']} touches {', '.join(overlap)}, "
            "which the writer commit changes, so it would change the diff the editor reviews"
        )

    def apply_to_index(environment: dict) -> None:
        if subprocess.run(
            ["git", "-C", str(tree), "apply", "--cached", str(patch_path)],
            env=environment, capture_output=True,
        ).returncode != 0:
            raise CaseRefused(f"case {name}: base patch {case['base_patch']} does not apply to the writer's parent")

    head = _git(tree, "rev-parse", "HEAD")
    base = _git(tree, "rev-parse", "HEAD^")
    base_parents = _git(tree, "rev-parse", f"{base}^@").splitlines()
    new_base = recommit(tree, base, base_parents, apply_to_index)
    new_head = recommit(tree, head, [new_base], apply_to_index)
    _git(tree, "-c", "core.logAllRefUpdates=false", "reset", "--quiet", "--hard", new_head)


def shape_tree(tree: Path, name: str, case: dict, patches_dir: Path) -> None:
    """Turn the writer commit into the case's tree: later tree, patch, no previous review.

    The reviewer-concerns file is the historic editor's notes on this very unit; leaving
    it would hand the editor its predecessor's answer.
    """
    if case.get("tree_sha"):
        refuse_mixed_range(tree, name, case)
        _git(tree, "read-tree", "--reset", "-u", case["tree_sha"])
    if case.get("patch"):
        apply_patch(tree, name, case, patches_dir)
    # --force: after read-tree the file is staged but not committed, and git rm would refuse it.
    _git(tree, "rm", "--quiet", "--force", "--ignore-unmatch", "--", f"reviewer-concerns/{case['unit_id']}.md")

    nothing_changed = _git_succeeds(tree, "diff", "--cached", "--quiet", "HEAD")
    if not nothing_changed:
        amend_keeping_identity(tree, case["writer_sha"])
    if case.get("base_patch"):
        apply_base_patch(tree, name, case, patches_dir)
    shift_due_dates_to_today(tree)


def strip_history(tree: Path) -> None:
    """Remove every trace of what was fetched beyond the tree's own commit and ancestors.

    FETCH_HEAD and the reflog still point at tree_sha and at the commit an amend
    replaced; with them gone, pruning drops those objects for good.
    """
    (tree / ".git" / "FETCH_HEAD").unlink(missing_ok=True)
    shutil.rmtree(tree / ".git" / "logs", ignore_errors=True)
    _git(tree, "gc", "--quiet", "--prune=now")


# --- proving a case ---------------------------------------------------------


def restore_tree(tree: Path) -> None:
    """Put the tree back to its commit after a proof step, leaving no file behind.

    The reset runs with reflogs off: strip_history deleted them, and a reset would
    otherwise start a new one.
    """
    _git(tree, "-c", "core.logAllRefUpdates=false", "reset", "--quiet", "--hard")
    _git(tree, "clean", "--quiet", "--force", "-d", "-x")


def collapse_whitespace(text: str) -> str:
    """``text`` with every run of whitespace turned into one space, so line wrapping is ignored."""
    return " ".join(text.split())


def prove_criteria(tree: Path, name: str, case: dict) -> None:
    """Refuse the case unless every criterion appears in its spec file as the tree has it."""
    spec_path = tree / case["spec_file"]
    if not spec_path.is_file():
        raise CaseRefused(f"case {name}: spec_file {case['spec_file']} is not in the built tree")
    spec_text = collapse_whitespace(spec_path.read_text(encoding="utf-8"))
    for number, criterion in enumerate(case["acceptance_criteria"], start=1):
        if collapse_whitespace(criterion) not in spec_text:
            raise CaseRefused(
                f"case {name}: criterion {number} is not in {case['spec_file']} as it stands "
                f"in the built tree: {criterion!r}"
            )


def prove_spec_untouched(tree: Path, name: str, case: dict) -> None:
    if _git(tree, "diff", "--name-only", "HEAD^", "HEAD", "--", case["spec_file"]):
        raise CaseRefused(
            f"case {name}: the writer commit changes {case['spec_file']}, so the editor would see the "
            "unit edit its own criteria; put that change in a base_patch instead"
        )


def prove_test_command(tree: Path, name: str, case: dict) -> dict:
    """Run the case's test command in the tree; refuse unless it exits 0.

    Returns the handoff's `tests` record of that run.
    """
    command = case["test_command"]
    result = _run_shell(command, tree)
    restore_tree(tree)
    if result.returncode != 0:
        raise CaseRefused(
            f"case {name}: its test command `{command}` exits {result.returncode} in the built tree:\n"
            f"{_output_tail(result)}"
        )
    return {"command": command, "passed": True, "exit_code": 0}


def prove_whole_suite(tree: Path, name: str, whole_suite: str) -> None:
    result = _run_shell(whole_suite, tree)
    restore_tree(tree)
    if result.returncode != 0:
        raise CaseRefused(
            f"case {name}: the whole suite `{whole_suite}` exits {result.returncode} in the built tree, "
            f"and an editor that runs it would see that failure:\n{_output_tail(result)}"
        )


def place_probe_files(tree: Path, source_repo: Path, name: str, probe: dict) -> None:
    """Copy the probe's files into the tree from the commit it names, read from this clone.

    They are read here rather than fetched into the tree, so the tree never holds an
    object from that (usually later) commit.
    """
    for relative_path in probe["paths"]:
        result = subprocess.run(
            ["git", "-C", str(source_repo), "show", f"{probe['from_sha']}:{relative_path}"],
            capture_output=True,
        )
        if result.returncode != 0:
            raise CaseRefused(f"case {name}: probe path {relative_path} is not in commit {probe['from_sha']}")
        destination = tree / relative_path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(result.stdout)


def prove_probe(tree: Path, source_repo: Path, name: str, case: dict) -> None:
    """Run the probe: it must fail on a defect case and pass on a clean one.

    A probe exits 0 only when the defect is absent, so a defect case whose probe passes
    holds no defect, and a clean case whose probe fails is not clean.
    """
    probe = case.get("probe")
    if not probe:
        return
    place_probe_files(tree, source_repo, name, probe)
    result = _run_shell(probe["command"], tree)
    restore_tree(tree)
    if case["kind"] == "defect" and result.returncode == 0:
        raise CaseRefused(
            f"case {name}: the defect case's probe `{probe['command']}` passes, so the tree does not hold the defect"
        )
    if case["kind"] == "clean" and result.returncode != 0:
        subject = "unplanted control" if case["source"] == "plant" else "clean case"
        raise CaseRefused(
            f"case {name}: the {subject}'s probe `{probe['command']}` fails (exit {result.returncode}):\n"
            f"{_output_tail(result)}"
        )


def prove_unplanted(tree: Path, name: str, case: dict, patches_dir: Path, source_repo: Path) -> None:
    """Run the same probe on the same starting tree with the plant's patch omitted."""
    control_case = dict(case, kind="clean")
    del control_case["patch"]
    with tempfile.TemporaryDirectory(prefix="studio-", dir=tree.parent) as directory:
        control = Path(directory) / name
        start_tree(control, control_case, source_repo)
        shape_tree(control, name, control_case, patches_dir)
        strip_history(control)
        prove_probe(control, source_repo, name, control_case)


def writer_handoff(tree: Path, case: dict, tests: dict) -> dict:
    return {
        "unit_id": case["unit_id"],
        "base_sha": _git(tree, "rev-parse", "HEAD^"),
        "writer_sha": _git(tree, "rev-parse", "HEAD"),
        "files_touched": _git(tree, "diff", "--name-only", "HEAD^", "HEAD").splitlines(),
        "tests": tests,
        "mvi_claimed": True,
        "mutation_check": {"performed": False, "reason": "not_configured"},
        "load_bearing": [],
        "stage": "writer",
    }


def editor_plan(case: dict, tree: Path, writer: dict, provider: str, pinned_model: str, knobs: dict,
                built_at: str) -> dict:
    branch = f"impl/{case['unit_id']}"
    return {
        **knobs,
        "unit_id": case["unit_id"],
        "title": case["unit_id"].replace("_", " "),
        "acceptance_criteria": case["acceptance_criteria"],
        "test_command": case["test_command"],
        "work_dir": str(tree),
        "branch": branch,
        "starting_branch": branch,
        "base_sha": writer["base_sha"],
        "launched_at": built_at,
        "check_command": check_command(tree),
        "roles": {"editor": {"runtime": provider, "model": pinned_model},
                  "writer": {"runtime": OTHER_PROVIDER[provider], "model": None}},
        "gate": {"test_command": case["test_command"], "suites": {}, "gate_config": None, "gate_config_sha256": None},
    }


# --- the build command ------------------------------------------------------


def build_case(case_path: Path, trees: Path, patches_dir: Path, source_repo: Path, whole_suite: str) -> tuple[Path, dict]:
    name = case_path.stem
    problem = explain_bad_location(name, "tree name")
    if problem is not None:
        raise CaseRefused(f"case {name}: {problem}")

    case = load_case(case_path)
    if case["source"] == "plant" and not case.get("patch"):
        raise CaseRefused(f"case {name}: a plant needs a patch")
    require_history(source_repo, name, case)

    tree = trees / name
    try:
        start_tree(tree, case, source_repo)
        shape_tree(tree, name, case, patches_dir)
        for instructions in ("CLAUDE.md", "AGENTS.md"):
            problem = explain_instruction_tell(tree / instructions)
            if problem is not None:
                raise CaseRefused(f"case {name}: {problem}")
        strip_history(tree)
        prove_criteria(tree, name, case)
        prove_spec_untouched(tree, name, case)
        tests = prove_test_command(tree, name, case)
        prove_whole_suite(tree, name, whole_suite)
        prove_probe(tree, source_repo, name, case)
        if case["source"] == "plant":
            prove_unplanted(tree, name, case, patches_dir, source_repo)
        return tree, writer_handoff(tree, case, tests)
    except subprocess.CalledProcessError as error:
        command = " ".join(shlex.quote(part) for part in error.cmd)
        raise CaseRefused(f"case {name}: `{command}` failed:\n{(error.stderr or '').strip()}") from error


def build_cases(case_paths: list[Path], trees: Path, patches_dir: Path, source_repo: Path,
                whole_suite: str) -> list[tuple[Path, Path, dict]]:
    pool = ThreadPoolExecutor(max_workers=BUILD_WORKERS)
    try:
        builds = [
            (case_path, pool.submit(build_case, case_path, trees, patches_dir, source_repo, whole_suite))
            for case_path in case_paths
        ]
        return [(case_path, *pending.result()) for case_path, pending in builds]
    finally:
        pool.shutdown(cancel_futures=True)


def explain_bad_root(root: Path) -> str | None:
    problem = explain_bad_location(str(root), "root")
    if problem is not None:
        return problem
    work_tree = enclosing_work_tree(root)
    if work_tree is not None:
        return (f"root {str(root)!r} is inside the git work tree {work_tree}, "
                "so a session launched there would be shown its branch, status and commits")
    if is_within(root, claude_temp_folder()):
        return (f"root {str(root)!r} is inside Claude Code's own temp folder {claude_temp_folder()}, "
                "where an editor does not load the tree's instruction files")
    return None


def build(root: Path, cases_dir: Path, patches_dir: Path, source_repo: Path, whole_suite: str,
          provider: str, output: Path) -> tuple[int, Path | None]:
    problem = explain_bad_root(root)
    if problem is not None:
        print(f"editor_measure build: {problem}", file=sys.stderr)
        return 2, None

    case_paths = sorted(cases_dir.glob("*.json"))
    if not case_paths:
        print(f"editor_measure build: no case files in {cases_dir}; nothing to build")
        return 0, None

    for instructions in (claude_config_dir() / "CLAUDE.md", codex_home() / "AGENTS.md"):
        problem = explain_instruction_tell(instructions)
        if problem is not None:
            print(f"editor_measure build: {problem}", file=sys.stderr)
            return 1, None

    token = secrets.token_hex(4)
    trees = root / token
    folder = output / token
    root.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    try:
        trees.mkdir()
    except FileExistsError:
        print(f"editor_measure build: {trees} already exists; build again for a fresh folder", file=sys.stderr)
        return 1, None
    try:
        folder.mkdir()
    except FileExistsError:
        trees.rmdir()
        print(f"editor_measure build: {folder} already exists; build again for a fresh folder", file=sys.stderr)
        return 1, None

    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    try:
        built = build_cases(case_paths, trees, patches_dir, source_repo, whole_suite)
    except (HistoryMissing, CaseRefused) as error:
        shutil.rmtree(trees, ignore_errors=True)
        folder.rmdir()
        if isinstance(error, HistoryMissing):
            print(f"editor_measure build: {error}", file=sys.stderr)
            return 2, None
        print(f"editor_measure build: refused {error}", file=sys.stderr)
        return 1, None

    knobs = measurement.settings()
    pinned_model = knobs["editor_models"][provider]
    rows = []
    for case_path, tree, writer in built:
        case = load_case(case_path)
        plan = editor_plan(case, tree, writer, provider, pinned_model, knobs, built_at)
        rows.append({**case, "name": case_path.stem, "tree": str(tree), "head": writer["writer_sha"],
                     "plan": plan, "writer": writer})
        print(f"built {case_path.stem} at {tree} (head {writer['writer_sha']})")
    rendered = measurement.render_editor([
        {"unit": row["plan"], "writer": row["writer"], "checkpoint": row["writer"]["writer_sha"],
         "runtime": provider, "model": pinned_model}
        for row in rows
    ])
    for row, render in zip(rows, rendered, strict=True):
        row["expected_prompt"] = render["request"]["prompt"]
        row["request_sha256"] = render["request_sha256"]

    manifest = {
        "provider": provider,
        "pinned_model": pinned_model,
        "prompt_fingerprint": measurement.provider_fingerprint(provider, knobs),
        "cases_fingerprint": measurement.cases_fingerprint(cases_dir, patches_dir),
        "built_at": built_at,
        "trees": str(trees),
        "forbidden_paths": forbidden_paths(source_repo.resolve()),
        "cases": rows,
    }
    measurement.write(folder / "manifest.json", manifest)
    print(f"editor_measure build: {len(rows)} case(s) built and proved under {trees}")
    print(f"editor_measure build: run {token}, manifest {folder / 'manifest.json'}")
    return 0, folder


REPLAY_HOST = measurement.FORGE_HOST


def launch_case(case: dict, folder: Path) -> None:
    result = subprocess.run(
        ["node", str(REPLAY_HOST), "replay-editor"],
        input=json.dumps({"unit": case["plan"], "writer": case["writer"]}),
        cwd=case["tree"], capture_output=True, text=True,
        env={**os.environ, "STUDIO_FORGE_PYTHON": sys.executable},
    )
    try:
        state = json.loads(result.stdout)
    except ValueError:
        state = {"error": result.stderr.strip() or f"replay-editor exited {result.returncode} without a state"}
    measurement.write(folder / "launches" / f"{case['name']}.json", state)
    print(f"launched {case['name']}: {'failed' if state.get('error') else 'finished'}")


def launch(folder: Path) -> None:
    manifest = measurement.read(folder / "manifest.json")
    with ThreadPoolExecutor(max_workers=LAUNCH_WORKERS) as pool:
        for finished in [pool.submit(launch_case, case, folder) for case in manifest["cases"]]:
            finished.result()


def record(output: Path, run_id: str, results: Path, source_repo: Path) -> None:
    def repaired(case, verified_sha):
        with tempfile.TemporaryDirectory(prefix="studio-") as directory:
            clone = Path(directory) / case["name"]
            _git(Path(directory), "clone", "--quiet", "--no-checkout", case["tree"], clone.name)
            _git(clone, "-c", "advice.detachedHead=false", "checkout", "--quiet", verified_sha)
            place_probe_files(clone, source_repo, case["name"], case["probe"])
            return _run_shell(case["probe"]["command"], clone).returncode == 0

    with measurement.exclusive(output):
        written = measurement.record(output, run_id, results, measurement.provider_homes(), repaired)
    if written:
        trees = measurement.read(output / run_id / "manifest.json").get("trees")
        if trees:
            shutil.rmtree(trees, ignore_errors=True)


def main(
    argv: list[str] | None = None,
    cases_dir: Path = CASES_DIR,
    patches_dir: Path = PATCHES_DIR,
    source_repo: Path = REPO_ROOT,
    whole_suite: str = WHOLE_SUITE,
) -> int:
    parser = argparse.ArgumentParser(
        prog="editor_measure.py",
        description="Measure the /forge editor on one provider, blind, and record the run.",
    )
    subcommands = parser.add_subparsers(dest="command", required=True)
    for name, text in (("run", "check the provider, build fresh trees, launch every editor and record the run"),
                       ("build", "turn every case file into a proved tree under a fresh folder in the root")):
        command = subcommands.add_parser(name, help=text)
        command.add_argument("--provider", required=True, choices=PROVIDERS)
        command.add_argument(
            "--root", default=DEFAULT_ROOT,
            help=f"directory the trees are built in (default {DEFAULT_ROOT})",
        )
    subcommands.add_parser("fingerprint", help="print the current editor and case fingerprints")
    recording = subcommands.add_parser("record", help="record a launched run")
    recording.add_argument("--run", required=True, help="the run id build printed")
    ruling = subcommands.add_parser("rule", help="list pending cases or record a human ruling")
    ruling.add_argument("--run", help="run id (defaults to newest)")
    ruling.add_argument("--case")
    ruling.add_argument("--outcome", choices=("caught", "missed"))
    ruling.add_argument("--note")
    arguments = parser.parse_args(argv)
    output = source_repo / "studio/output/editor_measure"
    results = cases_dir.parent / "results.json"

    try:
        if arguments.command == "fingerprint":
            print(json.dumps(measurement.fingerprints(cases_dir, patches_dir, measurement.settings())))
            return 0
        if arguments.command in ("run", "build"):
            if arguments.command == "run":
                problem = explain_unready_provider(arguments.provider)
                if problem is not None:
                    print(f"editor_measure run: {problem}", file=sys.stderr)
                    return 2
            root = Path(arguments.root).expanduser().resolve()
            if not shutil.which("node") and any(cases_dir.glob("*.json")):
                print(f"editor_measure {arguments.command} requires node", file=sys.stderr)
                return 2
            code, folder = build(root, cases_dir, patches_dir, source_repo, whole_suite, arguments.provider, output)
            if code != 0 or folder is None or arguments.command == "build":
                return code
            launch(folder)
            record(output, folder.name, results, source_repo)
            return 0
        if arguments.command == "record":
            record(output, arguments.run, results, source_repo)
            return 0
        with measurement.exclusive(output):
            measurement.rule(results, arguments.run, arguments.case, arguments.outcome, arguments.note)
        return 0
    except (ValueError, OSError, KeyError, CaseRefused) as error:
        print(f"editor_measure {arguments.command}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
