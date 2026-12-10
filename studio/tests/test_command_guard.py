import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from impl_loop import LOOP_RECORD_NAME, check_command, check_loop, open_loop_record
from install import (
    _command_guard_command,
    install_studio,
    update_studio,
)

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX sh and git")

STUDIO_DIR = Path(__file__).resolve().parent.parent
GUARD_SCRIPT = STUDIO_DIR / "command_guard.py"
RUN_PHASE = STUDIO_DIR / "run_phase.py"
RULE_PREFIX = "Studio guard (worktree-artifacts): "


def git(directory: Path, *arguments: str) -> str:
    completed = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *arguments],
        cwd=directory,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout


def write(path: Path, text: str = "artifact\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def run_guard(
    command: str, cwd: Path, env: dict | None = None, permission_mode: str | None = "default"
) -> subprocess.CompletedProcess:
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "cwd": str(cwd),
    }
    if permission_mode is not None:
        payload["permission_mode"] = permission_mode
    return subprocess.run(
        [sys.executable, str(GUARD_SCRIPT)],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        env=env,
    )


def decision_of(completed: subprocess.CompletedProcess) -> dict | None:
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    if completed.stdout.strip() == "":
        return None
    return json.loads(completed.stdout)["hookSpecificOutput"]


def denial_reason(command: str, cwd: Path) -> str:
    decision = decision_of(run_guard(command, cwd))
    assert decision is not None, f"nothing was printed for {command!r}"
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    return decision["permissionDecisionReason"]


def assert_silent(command: str, cwd: Path) -> None:
    completed = run_guard(command, cwd)
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout == ""


@pytest.fixture
def repository(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    write(main / "README.md", "readme\n")
    write(main / ".gitignore", ".studio/output/\n")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "initial")
    worktree = tmp_path / "feature"
    git(main, "worktree", "add", "-q", "-b", "feature", str(worktree))
    elsewhere = tmp_path / "elsewhere" / "deeper"
    elsewhere.mkdir(parents=True)
    return {"main": main, "worktree": worktree, "elsewhere": elsewhere}


@pytest.fixture
def target_dir(tmp_path):
    project = tmp_path / "my_game"
    project.mkdir()
    return project


def settings_of(target: Path) -> dict:
    return json.loads((target / ".claude" / "settings.local.json").read_text(encoding="utf-8"))


def guard_groups(target: Path) -> list:
    groups = settings_of(target).get("hooks", {}).get("PreToolUse", [])
    return [
        group
        for group in groups
        if any("Studio guard (failed):" in handler.get("command", "") for handler in group["hooks"])
    ]


def installed_guard(target: Path) -> Path:
    return target / ".studio" / "source" / "command_guard.py"


def test_install_copies_the_guard_outside_the_manifest_and_writes_one_group(target_dir):
    install_studio(target_dir, STUDIO_DIR)

    assert installed_guard(target_dir).read_bytes() == GUARD_SCRIPT.read_bytes()
    manifest = (target_dir / ".studio" / "MANIFEST.json").read_text(encoding="utf-8")
    assert "command_guard" not in manifest
    groups = guard_groups(target_dir)
    assert len(groups) == 1
    assert groups[0]["matcher"] == "Bash"
    handlers = groups[0]["hooks"]
    assert [handler["if"] for handler in handlers] == ["Bash(git *)", "Bash(gh *)"]
    for handler in handlers:
        assert handler["type"] == "command"
        assert handler["timeout"] == 10
        assert handler["onFailure"] == "block"
        assert str(installed_guard(target_dir)) in handler["command"]
        assert sys.executable in handler["command"]


def test_a_second_install_and_an_update_change_nothing(target_dir):
    settings_path = target_dir / ".claude" / "settings.local.json"
    install_studio(target_dir, STUDIO_DIR)
    first = settings_path.read_bytes()

    install_studio(target_dir, STUDIO_DIR)
    assert settings_path.read_bytes() == first

    update_studio(target_dir, STUDIO_DIR)
    assert settings_path.read_bytes() == first


def test_other_hooks_and_keys_are_left_as_they_were(target_dir):
    settings_path = target_dir / ".claude" / "settings.local.json"
    user_group = {"matcher": "Bash", "hooks": [{"type": "command", "command": "python tools/command_guard.py"}]}
    user_edit_group = {"matcher": "Edit", "hooks": [{"type": "command", "command": "lint.sh"}]}
    write(
        settings_path,
        json.dumps(
            {
                "permissions": {"allow": ["Bash(ls)"]},
                "hooks": {
                    "PreToolUse": [user_group],
                    "PostToolUse": [user_edit_group],
                },
            }
        ),
    )
    install_studio(target_dir, STUDIO_DIR)
    settings = settings_of(target_dir)
    settings["hooks"]["PreToolUse"].append(user_edit_group)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")
    before = settings_path.read_bytes()

    install_studio(target_dir, STUDIO_DIR)

    assert settings_path.read_bytes() == before
    settings = settings_of(target_dir)
    assert settings["permissions"] == {"allow": ["Bash(ls)"]}
    assert settings["hooks"]["PostToolUse"] == [user_edit_group]
    pre_tool_use = settings["hooks"]["PreToolUse"]
    assert pre_tool_use[0] == user_group
    assert pre_tool_use[2] == user_edit_group
    assert len(pre_tool_use) == 3
    assert len(guard_groups(target_dir)) == 1


def test_nothing_is_written_when_the_source_has_no_script(target_dir, tmp_path):
    source = install_studio(tmp_path / "upstream", STUDIO_DIR) / "source"
    (source / "command_guard.py").unlink()
    project_script = write(target_dir / "studio" / "command_guard.py", "unrelated")

    install_studio(target_dir, source, install_hook=False, install_finish_check=False)
    update_studio(target_dir, source, install_hook=False, install_finish_check=False)

    assert project_script.read_text() == "unrelated"
    assert not installed_guard(target_dir).exists()
    assert not (target_dir / ".claude" / "settings.local.json").exists()


def test_updating_an_otherwise_current_install_restores_a_deleted_script(target_dir):
    install_studio(target_dir, STUDIO_DIR)
    installed_guard(target_dir).unlink()

    result = update_studio(target_dir, STUDIO_DIR)

    assert result["updated"] == 0
    assert installed_guard(target_dir).read_bytes() == GUARD_SCRIPT.read_bytes()
    assert len(guard_groups(target_dir)) == 1


def test_install_guard_registers_the_script_of_a_studio_source_checkout(target_dir):
    write(installed_guard(target_dir), "old snapshot")
    source_script = write(target_dir / "studio" / "command_guard.py", GUARD_SCRIPT.read_text())

    completed = subprocess.run(
        [sys.executable, str(RUN_PHASE), "install-guard", "--target", str(target_dir)],
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert str(source_script) in completed.stdout
    groups = guard_groups(target_dir)
    assert len(groups) == 1
    for handler in groups[0]["hooks"]:
        assert str(source_script) in handler["command"]
        assert "install-guard --target" in handler["command"]


def test_install_guard_exits_1_where_it_finds_no_script(target_dir):
    completed = subprocess.run(
        [sys.executable, str(RUN_PHASE), "install-guard", "--target", str(target_dir)],
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 1
    assert "command_guard.py" in completed.stderr
    assert not (target_dir / ".claude" / "settings.local.json").exists()


def registered_command(target: Path) -> str:
    return guard_groups(target)[0]["hooks"][0]["command"]


def run_registered(command: str, stdin: str) -> subprocess.CompletedProcess:
    return subprocess.run(["sh", "-c", command], input=stdin, capture_output=True, text=True)


GIT_STATUS_PAYLOAD = json.dumps({"tool_input": {"command": "git status"}, "cwd": "/"})


def assert_missing_refusal(completed: subprocess.CompletedProcess, missing_path: str, target: Path):
    assert completed.returncode == 2
    assert completed.stderr.startswith("Studio guard (missing): ")
    assert missing_path in completed.stderr
    assert "update --target" in completed.stderr
    assert str(target / ".claude" / "settings.local.json") in completed.stderr
    assert "command_guard.py" in completed.stderr


def test_the_registered_command_refuses_when_the_script_is_missing(target_dir):
    install_studio(target_dir, STUDIO_DIR)
    command = registered_command(target_dir)
    installed_guard(target_dir).unlink()

    completed = run_registered(command, GIT_STATUS_PAYLOAD)

    assert_missing_refusal(completed, str(installed_guard(target_dir)), target_dir)


def test_the_registered_command_refuses_when_the_interpreter_is_missing(target_dir, monkeypatch):
    install_studio(target_dir, STUDIO_DIR)
    missing_interpreter = str(target_dir / "no-such-python" / "python3")
    monkeypatch.setattr(sys, "executable", missing_interpreter)
    command = _command_guard_command(target_dir, installed_guard(target_dir))

    completed = run_registered(command, GIT_STATUS_PAYLOAD)

    assert_missing_refusal(completed, missing_interpreter, target_dir)


def test_the_registered_command_passes_a_command_no_rule_names(target_dir):
    install_studio(target_dir, STUDIO_DIR)

    completed = run_registered(registered_command(target_dir), GIT_STATUS_PAYLOAD)

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert completed.stderr == ""


def assert_failed_refusal(completed: subprocess.CompletedProcess, target: Path) -> None:
    assert completed.returncode == 2
    assert "Studio guard (failed): " in completed.stderr
    assert "update --target" in completed.stderr
    assert str(target / ".claude" / "settings.local.json") in completed.stderr


def broken_guard(target: Path, text: str) -> str:
    script = write(target / "broken" / "command_guard.py", text)
    return _command_guard_command(target, script)


def test_the_registered_command_refuses_when_the_script_raises(target_dir):
    command = broken_guard(target_dir, "raise RuntimeError('the guard broke')\n")

    completed = run_registered(command, GIT_STATUS_PAYLOAD)

    assert_failed_refusal(completed, target_dir)
    assert "the guard broke" in completed.stderr


def test_the_registered_command_refuses_when_the_script_has_a_syntax_error(target_dir):
    command = broken_guard(target_dir, "def main(:\n")

    completed = run_registered(command, GIT_STATUS_PAYLOAD)

    assert_failed_refusal(completed, target_dir)
    assert "SyntaxError" in completed.stderr


def test_the_registered_command_refuses_when_the_script_is_killed_by_its_deadline(target_dir):
    original = GUARD_SCRIPT.read_text(encoding="utf-8")
    assert "signal.alarm(8)" in original
    assert "def main() -> None:\n" in original
    hanging = original.replace("signal.alarm(8)", "signal.alarm(1)").replace(
        "def main() -> None:\n", "def main() -> None:\n    import time\n    time.sleep(30)\n"
    )
    command = broken_guard(target_dir, hanging)

    started = time.monotonic()
    completed = run_registered(command, GIT_STATUS_PAYLOAD)

    assert time.monotonic() - started < 10
    assert_failed_refusal(completed, target_dir)


@pytest.mark.parametrize(
    "stdin, error",
    [
        ("not json", "Expecting value"),
        ("", "Expecting value"),
        ("[]", "the hook input is not a JSON object"),
        ("null", "the hook input is not a JSON object"),
        (json.dumps({"cwd": "/"}), "the hook input has no tool_input.command string"),
        (json.dumps({"tool_input": None}), "the hook input has no tool_input.command string"),
        (
            json.dumps({"tool_input": {"command": ["git", "status"]}, "cwd": "/"}),
            "the hook input has no tool_input.command string",
        ),
        (json.dumps({"tool_input": {"command": "git status"}, "cwd": 7}), "the hook input's cwd is not a string"),
        (
            json.dumps({"tool_input": {"command": "git status"}, "cwd": "/", "permission_mode": 5}),
            "the hook input's permission_mode is not a string",
        ),
    ],
    ids=[
        "not-json",
        "empty",
        "list",
        "null",
        "no-tool-input",
        "null-tool-input",
        "command-not-a-string",
        "cwd-not-a-string",
        "permission-mode-not-a-string",
    ],
)
def test_the_registered_command_refuses_input_that_is_not_the_expected_json(target_dir, stdin, error):
    install_studio(target_dir, STUDIO_DIR)

    completed = run_registered(registered_command(target_dir), stdin)

    assert_failed_refusal(completed, target_dir)
    assert error in completed.stderr


@pytest.mark.parametrize(
    "directory", [".studio/output/run_1", "studio/output/run_2", "reviewer-concerns"]
)
@pytest.mark.parametrize("force", ["", "--force ", "-f ", "--force --force "])
def test_removal_is_denied_while_an_artifact_has_no_copy_in_the_main_checkout(
    repository, directory, force
):
    worktree = repository["worktree"]
    write(worktree / directory / "notes.md")

    reason = denial_reason(f"git worktree remove {force}{worktree}", repository["main"])

    assert reason.startswith(RULE_PREFIX)
    assert f"{directory}/notes.md" in reason
    assert str(worktree) in reason


def test_the_denial_names_five_files_and_counts_the_rest(repository):
    worktree = repository["worktree"]
    for number in range(7):
        write(worktree / "reviewer-concerns" / f"unit_{number}.md")

    reason = denial_reason(f"git worktree remove {worktree}", repository["main"])

    named = [number for number in range(7) if f"reviewer-concerns/unit_{number}.md" in reason]
    assert len(named) == 5
    assert "and 2 more" in reason


def test_only_the_files_with_no_copy_are_named(repository):
    worktree, main = repository["worktree"], repository["main"]
    write(worktree / "reviewer-concerns" / "copied.md")
    write(main / "reviewer-concerns" / "copied.md")
    write(worktree / "reviewer-concerns" / "only_here.md")

    reason = denial_reason(f"git worktree remove {worktree}", main)

    assert "reviewer-concerns/only_here.md" in reason
    assert "copied.md" not in reason


@pytest.mark.parametrize("destination", ["directory", "symlink"])
def test_the_copy_must_be_a_file_that_survives_removal(repository, destination):
    worktree, main = repository["worktree"], repository["main"]
    relative = "reviewer-concerns/unit.md"
    original = write(worktree / relative)
    copy = main / relative
    copy.parent.mkdir()
    if destination == "directory":
        copy.mkdir()
    else:
        copy.symlink_to(original)

    assert relative in denial_reason(f"git worktree remove {worktree}", main)


def test_running_the_copy_line_from_the_denial_lets_the_removal_through(repository):
    worktree, main = repository["worktree"], repository["main"]
    write(worktree / ".studio" / "output" / "run_1" / "summary.md")
    write(worktree / "reviewer-concerns" / "unit.md")
    reason = denial_reason(f"git worktree remove {worktree}", main)
    copy_line = reason.split("Copy them first with `", 1)[1].split("`, then remove", 1)[0]

    subprocess.run(["sh", "-c", copy_line], check=True)

    assert (main / ".studio" / "output" / "run_1" / "summary.md").is_file()
    assert (main / "reviewer-concerns" / "unit.md").is_file()
    assert_silent(f"git worktree remove {worktree}", main)


def copy_line_of(reason: str) -> str:
    return reason.split("Copy them first with `", 1)[1].split("`, then remove", 1)[0]


def test_a_file_the_main_checkout_holds_with_other_contents_is_not_a_copy(repository):
    worktree, main = repository["worktree"], repository["main"]
    relative = ".studio/output/tech/same-run/advocate_1.md"
    write(worktree / relative, "the worktree's advocate\n")
    write(main / relative, "the main checkout's advocate\n")

    reason = denial_reason(f"git worktree remove --force {worktree}", main)

    assert reason.startswith(RULE_PREFIX)
    assert relative in reason


def test_running_the_copy_line_keeps_both_versions_of_a_file_the_main_checkout_holds_differently(repository):
    worktree, main = repository["worktree"], repository["main"]
    relative = ".studio/output/tech/same-run/advocate_1.md"
    write(worktree / relative, "the worktree's advocate\n")
    write(main / relative, "the main checkout's advocate\n")
    write(worktree / "reviewer-concerns" / "unit.md")
    reason = denial_reason(f"git worktree remove {worktree}", main)

    subprocess.run(["sh", "-c", copy_line_of(reason)])

    assert (main / relative).read_text() == "the main checkout's advocate\n"
    main_artifacts = [path.read_text() for path in (main / ".studio" / "output").rglob("*") if path.is_file()]
    assert "the worktree's advocate\n" in main_artifacts
    assert (main / "reviewer-concerns" / "unit.md").is_file()
    assert_silent(f"git worktree remove {worktree}", main)


def test_running_the_copy_line_keeps_a_differing_file_when_an_earlier_kept_copy_already_has_its_name(repository):
    worktree, main = repository["worktree"], repository["main"]
    relative = ".studio/output/tech/same-run/advocate_1.md"
    write(worktree / relative, "this run's advocate\n")
    write(main / relative, "the main checkout's advocate\n")
    earlier_kept = main / ".studio/output/tech/same-run" / f"advocate_1.{worktree.name}.md"
    write(earlier_kept, "an earlier run's advocate\n")
    reason = denial_reason(f"git worktree remove {worktree}", main)

    subprocess.run(["sh", "-c", copy_line_of(reason)])

    assert earlier_kept.read_text() == "an earlier run's advocate\n"
    main_artifacts = [path.read_text() for path in (main / ".studio" / "output").rglob("*") if path.is_file()]
    assert "this run's advocate\n" in main_artifacts
    assert_silent(f"git worktree remove {worktree}", main)


def test_running_the_copy_line_keeps_a_differing_file_when_a_dangling_link_has_the_kept_name(repository):
    worktree, main = repository["worktree"], repository["main"]
    relative = ".studio/output/tech/same-run/advocate_1.md"
    write(worktree / relative, "this run's advocate\n")
    write(main / relative, "the main checkout's advocate\n")
    dangling = main / ".studio/output/tech/same-run" / f"advocate_1.{worktree.name}.md"
    dangling.symlink_to(main / "nothing-here.md")
    reason = denial_reason(f"git worktree remove {worktree}", main)

    subprocess.run(["sh", "-c", copy_line_of(reason)])

    assert dangling.is_symlink()
    main_artifacts = [path.read_text() for path in (main / ".studio" / "output").rglob("*") if path.is_file()]
    assert "this run's advocate\n" in main_artifacts
    assert_silent(f"git worktree remove {worktree}", main)


def test_running_the_copy_line_copies_every_directory_when_one_already_holds_an_identical_file(repository):
    worktree, main = repository["worktree"], repository["main"]
    write(worktree / ".studio" / "output" / "run_1" / "copied.md")
    write(main / ".studio" / "output" / "run_1" / "copied.md")
    write(worktree / ".studio" / "output" / "run_1" / "summary.md")
    write(worktree / "reviewer-concerns" / "unit.md")
    reason = denial_reason(f"git worktree remove {worktree}", main)

    subprocess.run(["sh", "-c", copy_line_of(reason)])

    assert (main / ".studio" / "output" / "run_1" / "summary.md").is_file()
    assert (main / "reviewer-concerns" / "unit.md").is_file()
    assert_silent(f"git worktree remove {worktree}", main)


def test_nothing_is_printed_when_every_artifact_has_a_copy(repository):
    worktree, main = repository["worktree"], repository["main"]
    for relative in (".studio/output/run_1/summary.md", "reviewer-concerns/unit.md"):
        write(worktree / relative)
        write(main / relative)

    assert_silent(f"git worktree remove --force {worktree}", main)


def test_nothing_is_printed_when_the_only_files_there_are_tracked(repository):
    worktree, main = repository["worktree"], repository["main"]
    write(worktree / "studio" / "output" / "committed.md")
    write(worktree / "reviewer-concerns" / "committed.md")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-q", "-m", "commit the output")

    assert_silent(f"git worktree remove {worktree}", main)


def test_nothing_is_printed_for_a_worktree_with_no_artifacts(repository):
    worktree = repository["worktree"]
    write(worktree / "scratch.txt")

    assert_silent(f"git worktree remove {worktree}", repository["main"])


@pytest.fixture
def worktree_with_artifact(repository):
    write(repository["worktree"] / "reviewer-concerns" / "unit.md")
    return repository


@pytest.mark.parametrize(
    "command",
    [
        "git -C {main} worktree remove ../feature",
        "git -C {main} worktree remove --force {worktree}",
        "cd {main} && git worktree remove ../feature",
        "cd {main}\ngit worktree remove ../feature",
        "cd {main}; git status\ngit worktree remove --force ../feature",
        "GIT_TRACE=0 git -C {main} worktree remove ../feature",
        "(cd {main} && git worktree remove ../feature)",
        "git status | cat\ngit -C {main} worktree remove ../feature 2>&1",
        "echo it's done\ngit -C {main} worktree remove ../feature",
        "echo \"start with <<EOF\"\ngit -C {main} worktree remove ../feature",
        "echo 'a ; b' && git -C {main} worktree remove ../feature",
        "git -C {main} worktree remove --force feature",
        "cd {main} && git worktree remove feature",
        "git \\\nworktree remove --force {worktree}",
        "cd {main} && \\\n  git \\\n  worktree remove --force ../feature",
        "git -C {main} worktree remove --force \\\n../feature",
        "git -C {main} worktree remove \\\n  --force \\\n  ../feature",
        "git -C {main} work\\\ntree remove ../feature",
        "git 2>/dev/null worktree remove --force {worktree}",
        "git -C {main} 2>>/tmp/log worktree remove ../feature",
        "cd {main} && (cd {elsewhere}) && git worktree remove --force ../feature",
        "cd {main}; (cd /; git status); git worktree remove ../feature",
        "cd {main} && echo $(cd / && pwd) && git worktree remove ../feature",
        "cd {main} && (cd /) && (git worktree remove --force ../feature)",
        "cd {main} && (cd /)&&(git worktree remove --force ../feature)",
        "cd {main} && cd / | git worktree remove ../feature",
        "cd {main} && true | cd / ; git worktree remove ../feature",
        "cd {main}; cd / && true & git worktree remove --force ../feature; wait",
        "cd {main}; (cd /) & git worktree remove --force ../feature",
        "true |(cd {main} && git worktree remove --force ../feature)",
        "true | (cd {main} && git worktree remove --force ../feature)",
        "cd {main} && {{ cd / ; }} | cat ; git worktree remove ../feature",
        "git -C {main} 2\\\n>/dev/null worktree remove --force ../feature",
        "cd {main} && for w in {worktree}; do git worktree remove \"$w\" && echo \"removed $(basename $w)\"; done; git worktree list",
        "for w in feature; do git -C {main} worktree remove --force ../$w && echo \"removed $w\"; done",
        "if true; then git -C {main} worktree remove ../feature; fi",
        "env GIT_TRACE=0 git -C {main} worktree remove ../feature",
        "command git -C {main} worktree remove ../feature",
        "! git -C {main} worktree remove ../feature",
        "time git -C {main} worktree remove ../feature",
    ],
)
def test_the_refusal_follows_the_directory_the_command_runs_in(worktree_with_artifact, command):
    main, worktree = worktree_with_artifact["main"], worktree_with_artifact["worktree"]
    text = command.format(
        main=main, worktree=worktree, elsewhere=worktree_with_artifact["elsewhere"]
    )

    reason = denial_reason(text, worktree_with_artifact["elsewhere"])

    assert reason.startswith(RULE_PREFIX)
    assert "reviewer-concerns/unit.md" in reason


@pytest.mark.parametrize(
    "command",
    [
        "git --git-dir={main}/.git worktree remove feature",
        "git --git-dir {main}/.git worktree remove feature",
        "GIT_DIR={main}/.git git worktree remove feature",
    ],
)
def test_the_refusal_follows_the_repository_git_would_use(worktree_with_artifact, command):
    text = command.format(main=worktree_with_artifact["main"])

    reason = denial_reason(text, worktree_with_artifact["elsewhere"])

    assert reason.startswith(RULE_PREFIX)
    assert "reviewer-concerns/unit.md" in reason


def test_a_removal_through_a_variable_is_allowed_when_no_worktree_holds_artifacts(repository):
    main, worktree = repository["main"], repository["worktree"]

    assert_silent(f"for w in {worktree}; do git -C {main} worktree remove \"$w\"; done", main)


def test_a_removal_after_too_many_directory_changes_to_follow_is_refused(worktree_with_artifact):
    hops = "; ".join(f"cd hop{number}" for number in range(8))
    text = f"{hops}; git worktree remove --force ../feature"

    reason = denial_reason(text, worktree_with_artifact["main"])

    assert reason.startswith(RULE_PREFIX)
    assert "on its own" in reason


def test_a_command_with_many_directory_changes_and_no_removal_is_allowed(worktree_with_artifact):
    hops = "; ".join(f"cd hop{number}" for number in range(40))

    assert_silent(f"{hops}; git status", worktree_with_artifact["main"])


@pytest.mark.parametrize(
    "command",
    [
        "git worktree remove --force 2 2>/dev/null",
        "git worktree remove --force \\2>/dev/null",
        "git worktree remove --force '2'>/dev/null",
    ],
)
def test_a_number_that_is_not_a_descriptor_is_still_the_worktree_name(repository, command):
    numbered = repository["main"].parent / "2"
    git(repository["main"], "worktree", "add", "-q", "-b", "numbered", str(numbered))
    write(numbered / "reviewer-concerns" / "unit.md")

    reason = denial_reason(command, repository["main"])

    assert f"{numbered} holds run artifacts" in reason


def test_a_worktree_name_two_worktrees_end_with_is_read_as_a_path(repository):
    main = repository["main"]
    git(main, "worktree", "add", "-q", "-b", "nested", str(main / "nested" / "feature"))
    write(repository["worktree"] / "reviewer-concerns" / "unit.md")

    assert_silent("git worktree remove feature", main / "nested")


@pytest.mark.parametrize(
    "command",
    [
        "git commit -F - <<'EOF'\nClean up\n\ngit worktree remove {worktree}\nEOF",
        "git commit -F - <<'EOF'\nSay \"git worktree remove {worktree}\n\nEOF",
        "git commit -m \"$(cat <<'EOF'\nClean up\n\ngit worktree remove {worktree}\nEOF\n)\"",
        "git commit -m \"$(cat <<'EOF'\nSay \"git worktree remove {worktree}\nEOF\n)\"",
        "git commit -F - <<-EOF\n\tgit worktree remove {worktree}\n\tEOF",
        "echo git worktree remove {worktree}",
        "echo \"git worktree remove {worktree}\"",
        "git log --grep \"git worktree remove {worktree}\"",
        "git log --grep='git worktree remove {worktree}'",
        "git commit -F - <<'END-NOTE'\ngit worktree remove {worktree}\nEND-NOTE",
        "git commit -F - <<\"END.NOTE\"\ngit worktree remove {worktree}\nEND.NOTE",
        "git status # ; git worktree remove {worktree}",
    ],
)
def test_a_mention_of_the_removal_is_not_a_removal(worktree_with_artifact, command):
    text = command.format(worktree=worktree_with_artifact["worktree"])

    assert_silent(text, worktree_with_artifact["main"])


@pytest.fixture
def git_spy(tmp_path):
    bin_directory = tmp_path / "spy-bin"
    log = tmp_path / "git-calls.log"
    spy = write(bin_directory / "git", f"#!/bin/sh\necho \"$@\" >> '{log}'\nexit 1\n")
    spy.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_directory}{os.pathsep}{os.environ['PATH']}"}
    return {"env": env, "log": log}


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        "git log -m --grep='git worktree remove x'",
        "git worktree list",
        "git worktree add ../x",
        "gh pr view 12",
        "ls -la",
        "echo git worktree remove x",
        "echo 'see ; git worktree remove x'",
        "echo \"a && git worktree remove x\"",
        "ls # ; git worktree remove x",
    ],
)
def test_a_command_naming_no_guarded_verb_prints_nothing_and_starts_no_git(
    git_spy, tmp_path, command
):
    completed = run_guard(command, tmp_path, env=git_spy["env"])

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert not git_spy["log"].exists()


def test_the_git_spy_does_see_a_guarded_verb(git_spy, tmp_path):
    completed = run_guard(f"git worktree remove {tmp_path}/x", tmp_path, env=git_spy["env"])

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == ""
    assert git_spy["log"].exists()


FORGE_BRANCH = "impl/the_unit"
SWITCHING_COMMANDS = [
    "git switch other",
    "git checkout other",
    "git checkout -b brand-new",
    "git checkout -bbrand-new",
    "git checkout -Bbrand-new",
    "git checkout --detach",
    "git checkout -",
    "git --attr-source HEAD switch other",
    "git --namespace other switch other",
    "git --config-env core.editor=HOME switch other",
]
RESTORING_COMMANDS = [
    "git checkout tracked.txt",
    "git checkout other tracked.txt",
    "git checkout other -- tracked.txt",
    "git checkout --patch other",
    "git checkout -- tracked.txt",
    "git checkout .",
    "git restore tracked.txt",
]
PUSH_COMMANDS = ["git push", "gh pr create --fill"]


@pytest.fixture
def forge_tree(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    write(main / "tracked.txt", "tracked\n")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "initial")
    git(main, "branch", "other")
    tree = tmp_path / "forge"
    git(main, "worktree", "add", "-q", "-b", FORGE_BRANCH, str(tree))
    base_sha = git(tree, "rev-parse", "HEAD").strip()
    open_loop_record(
        tree,
        unit_id="the_unit",
        branch=FORGE_BRANCH,
        base_sha=base_sha,
        test_command="true",
        pack_check=None,
        suites={},
        gate_config=None,
    )
    record_path = Path(git(tree, "rev-parse", "--absolute-git-dir").strip()) / LOOP_RECORD_NAME
    assert record_path.is_file()
    return {"tree": tree, "record": record_path}


def expire(record_path: Path) -> None:
    record = json.loads(record_path.read_text(encoding="utf-8"))
    started = datetime.now(timezone.utc) - timedelta(hours=5)
    record["started_at"] = started.isoformat(timespec="seconds")
    record_path.write_text(json.dumps(record), encoding="utf-8")


def stamp(tree: Path) -> None:
    assert check_loop(tree) == 1


def recorded_check_command(record_path: Path) -> str:
    return check_command(Path(json.loads(record_path.read_text(encoding="utf-8"))["tree"]))


def guard_decision(command: str, cwd: Path, permission_mode: str | None = "default") -> dict | None:
    return decision_of(run_guard(command, cwd, permission_mode=permission_mode))


@pytest.mark.parametrize("command", SWITCHING_COMMANDS)
def test_a_live_record_denies_every_branch_switch(forge_tree, command):
    reason = denial_reason(command, forge_tree["tree"])

    assert reason.startswith("Studio guard (forge-branch-lock): ")
    assert "the_unit" in reason
    assert git(forge_tree["tree"], "branch", "--show-current").strip() == FORGE_BRANCH


@pytest.mark.parametrize("command", RESTORING_COMMANDS)
def test_a_live_record_lets_file_restores_through(forge_tree, command):
    assert_silent(command, forge_tree["tree"])


def test_the_branch_lock_follows_git_dash_c_and_cd(forge_tree, tmp_path):
    tree = forge_tree["tree"]

    assert denial_reason(f"git -C {tree} switch other", tmp_path).startswith("Studio guard (forge-branch-lock): ")
    assert denial_reason(f"cd {tree} && git checkout other", tmp_path).startswith(
        "Studio guard (forge-branch-lock): "
    )


@pytest.mark.parametrize(
    "command",
    [
        "git --git-dir={git_dir} --work-tree={tree} switch other",
        "git --git-dir {git_dir} --work-tree {tree} switch other",
        "git --git-dir={git_dir} switch other",
        "git --git-dir {git_dir} checkout other",
        "git --work-tree={tree} switch other",
        "git --work-tree {tree} checkout other",
        "git -C {parent} --git-dir={relative_git_dir} switch other",
        "git --git-dir={relative_git_dir} -C {parent} switch other",
        "git -C / -C {parent}/main/sub --work-tree ../../forge switch other",
        "GIT_DIR={git_dir} git switch other",
        "env GIT_DIR={git_dir} git switch other",
        "GIT_WORK_TREE={tree} git switch other",
        "GIT_DIR={relative_git_dir} git -C {parent} switch other",
    ],
)
def test_the_branch_lock_follows_the_repository_and_work_tree_git_would_use(forge_tree, command):
    tree = forge_tree["tree"]
    main = tree.parent / "main"
    (main / "sub").mkdir()
    git_dir = forge_tree["record"].parent
    text = command.format(
        tree=tree,
        git_dir=git_dir,
        parent=tree.parent,
        relative_git_dir=os.path.relpath(git_dir, tree.parent),
    )

    reason = denial_reason(text, main)
    completed = subprocess.run(["sh", "-c", text], cwd=main, capture_output=True, text=True)

    assert reason.startswith("Studio guard (forge-branch-lock): ")
    assert completed.returncode == 0, completed.stderr


def test_a_git_dir_alone_checks_out_into_the_directory_it_runs_in(forge_tree):
    tree = forge_tree["tree"]
    main = tree.parent / "main"

    assert denial_reason(f"git --git-dir={main}/.git switch other", tree).startswith(
        "Studio guard (forge-branch-lock): "
    )


def test_a_work_tree_elsewhere_still_switches_the_branch_of_the_repository_it_runs_in(forge_tree):
    tree = forge_tree["tree"]
    main = tree.parent / "main"

    for command in [f"git --work-tree={main} switch other", f"git --work-tree {main} checkout other"]:
        assert denial_reason(command, tree).startswith("Studio guard (forge-branch-lock): ")


def test_a_switch_of_another_repository_and_work_tree_is_allowed_from_the_forge_tree(forge_tree):
    tree = forge_tree["tree"]
    main = tree.parent / "main"

    assert_silent(f"git --git-dir={main}/.git --work-tree={main} switch other", tree)
    assert_silent(f"git --git-dir {main}/.git --work-tree {main} switch other", tree)


def test_git_options_win_over_git_variables_set_before_the_command(forge_tree):
    tree = forge_tree["tree"]
    main = tree.parent / "main"
    git_dir = forge_tree["record"].parent

    assert_silent(f"GIT_DIR={git_dir} git --git-dir={main}/.git switch other", main)
    assert_silent(f"GIT_WORK_TREE={tree} git --work-tree={main} switch other", main)


def test_the_commit_rule_follows_the_repository_git_would_use(forge_tree):
    tree = forge_tree["tree"]
    git(tree, "switch", "-q", "other")

    reason = denial_reason(f"git --git-dir={forge_tree['record'].parent} commit -m 'work'", tree.parent / "main")

    assert reason.startswith("Studio guard (forge-commit-branch): ")


def test_the_push_rule_follows_the_repository_git_would_use(forge_tree):
    tree = forge_tree["tree"]

    reason = denial_reason(f"GIT_DIR={forge_tree['record'].parent} git push", tree.parent / "main")

    assert reason.startswith("Studio guard (forge-check-before-push): ")


def test_a_straight_cd_chain_out_of_the_forge_tree_is_judged_where_it_lands(forge_tree, tmp_path):
    tree = forge_tree["tree"]
    sibling = tmp_path / "sibling"
    git(tree.parent / "main", "worktree", "add", "-q", "-b", "sibling", str(sibling))

    assert_silent(f"cd {sibling} && git switch -c safe2", tree)
    assert_silent(f"cd {sibling} && git push", tree)
    assert denial_reason(f"cd {sibling} && cd - && git switch other", tree).startswith(
        "Studio guard (forge-branch-lock): "
    )
    assert denial_reason(f"cd {sibling}; git switch other", tree).startswith("Studio guard (forge-branch-lock): ")


def test_the_branch_lock_denies_checkout_that_would_create_a_tracking_branch(forge_tree):
    tree = forge_tree["tree"]
    git(tree, "remote", "add", "origin", ".")
    git(tree, "update-ref", "refs/remotes/origin/upstream-only", "HEAD")

    assert denial_reason("git checkout upstream-only", tree).startswith("Studio guard (forge-branch-lock): ")
    assert_silent("git checkout --no-guess upstream-only", tree)


def checkout_of_a_remote_only_branch(forge_tree, same_named_file: str) -> str:
    tree = forge_tree["tree"]
    git(tree, "remote", "add", "origin", ".")
    git(tree, "update-ref", "refs/remotes/origin/remote-only", "HEAD")
    (tree / "sub").mkdir()
    write(tree.parent / same_named_file)
    return f"git --git-dir={forge_tree['record'].parent} --work-tree={tree} checkout remote-only"


@pytest.mark.parametrize(
    ("same_named_file", "run_in"),
    [("main/remote-only", "main"), ("forge/remote-only", "forge/sub")],
)
def test_a_tracking_branch_checkout_is_denied_when_the_same_named_file_is_not_where_git_looks(
    forge_tree, same_named_file, run_in
):
    command = checkout_of_a_remote_only_branch(forge_tree, same_named_file)
    cwd = forge_tree["tree"].parent / run_in

    reason = denial_reason(command, cwd)
    subprocess.run(["sh", "-c", command], cwd=cwd, capture_output=True)

    assert reason.startswith("Studio guard (forge-branch-lock): ")
    assert git(forge_tree["tree"], "branch", "--show-current").strip() == "remote-only"


@pytest.mark.parametrize(
    ("same_named_file", "run_in"),
    [("forge/remote-only", "main"), ("forge/sub/remote-only", "forge/sub")],
)
def test_a_tracking_branch_checkout_git_refuses_for_a_same_named_file_passes(forge_tree, same_named_file, run_in):
    command = checkout_of_a_remote_only_branch(forge_tree, same_named_file)
    cwd = forge_tree["tree"].parent / run_in

    assert_silent(command, cwd)
    completed = subprocess.run(["sh", "-c", command], cwd=cwd, capture_output=True)

    assert completed.returncode != 0
    assert git(forge_tree["tree"], "branch", "--show-current").strip() == FORGE_BRANCH


@pytest.fixture
def repository_beside_the_forge_tree(forge_tree):
    other_repository = forge_tree["tree"].parent / "other-repository"
    other_repository.mkdir()
    git(other_repository, "init", "-q", "-b", "main")
    write(other_repository / "first.txt")
    git(other_repository, "add", "-A")
    git(other_repository, "commit", "-q", "-m", "first")
    git(other_repository, "switch", "-q", "-c", "other")
    write(other_repository / "written-by-other.txt")
    git(other_repository, "add", "-A")
    git(other_repository, "commit", "-q", "-m", "other")
    git(other_repository, "switch", "-q", "main")
    (forge_tree["tree"].parent / "elsewhere").mkdir()
    return other_repository


@pytest.mark.parametrize(
    ("configured_work_tree", "command", "run_in"),
    [
        ("{tree}", "git --git-dir={repository}/.git switch other", "elsewhere"),
        ("../../forge", "git --git-dir={repository}/.git switch other", "elsewhere"),
        ("{tree}", "git switch other", "other-repository"),
    ],
)
def test_the_branch_lock_follows_a_work_tree_the_repository_configures(
    forge_tree, repository_beside_the_forge_tree, configured_work_tree, command, run_in
):
    tree, repository = forge_tree["tree"], repository_beside_the_forge_tree
    git(repository, "config", "core.worktree", configured_work_tree.format(tree=tree))
    text = command.format(repository=repository)
    cwd = tree.parent / run_in

    reason = denial_reason(text, cwd)
    subprocess.run(["sh", "-c", text], cwd=cwd, capture_output=True)

    assert reason.startswith("Studio guard (forge-branch-lock): ")
    assert (tree / "written-by-other.txt").is_file()


def test_a_switch_from_the_forge_tree_into_a_configured_work_tree_elsewhere_passes(
    forge_tree, repository_beside_the_forge_tree
):
    tree, repository = forge_tree["tree"], repository_beside_the_forge_tree
    elsewhere = tree.parent / "elsewhere"
    git(repository, "config", "core.worktree", str(elsewhere))
    command = f"git --git-dir={repository}/.git switch other"

    assert_silent(command, tree)
    subprocess.run(["sh", "-c", command], cwd=tree, capture_output=True)

    assert (elsewhere / "written-by-other.txt").is_file()
    assert not (tree / "written-by-other.txt").exists()


def test_the_branch_lock_follows_a_work_tree_one_linked_worktree_configures(
    forge_tree, repository_beside_the_forge_tree
):
    tree, repository = forge_tree["tree"], repository_beside_the_forge_tree
    linked = tree.parent / "linked"
    git(repository, "worktree", "add", "-q", "-b", "linked", str(linked))
    git(repository, "config", "extensions.worktreeConfig", "true")
    git(linked, "config", "--worktree", "core.worktree", str(tree))

    reason = denial_reason("git switch other", linked)
    subprocess.run(["sh", "-c", "git switch other"], cwd=linked, capture_output=True)

    assert reason.startswith("Studio guard (forge-branch-lock): ")
    assert (tree / "written-by-other.txt").is_file()


@pytest.mark.parametrize("age", ["expired", "stamped"])
def test_an_expired_or_stamped_record_denies_no_switch(forge_tree, age):
    if age == "expired":
        expire(forge_tree["record"])
    else:
        stamp(forge_tree["tree"])

    for command in SWITCHING_COMMANDS:
        assert_silent(command, forge_tree["tree"])


def test_a_live_record_denies_a_commit_once_the_tree_left_its_branch(forge_tree):
    tree = forge_tree["tree"]
    git(tree, "switch", "-q", "other")

    reason = denial_reason("git commit -m 'work'", tree)

    assert reason.startswith("Studio guard (forge-commit-branch): ")
    assert FORGE_BRANCH in reason
    assert "is now on other" in reason


def test_a_live_record_lets_a_commit_on_its_own_branch_through(forge_tree):
    assert_silent("git commit -m 'work'", forge_tree["tree"])


@pytest.mark.parametrize("age", ["expired", "stamped"])
def test_an_expired_or_stamped_record_lets_a_commit_off_its_branch_through(forge_tree, age):
    tree = forge_tree["tree"]
    if age == "expired":
        expire(forge_tree["record"])
    else:
        stamp(tree)
    git(tree, "switch", "-q", "other")

    assert_silent("git commit -m 'work'", tree)


@pytest.mark.parametrize("command", PUSH_COMMANDS)
def test_a_live_never_checked_record_denies_the_push_without_printing_the_check(forge_tree, command):
    reason = denial_reason(command, forge_tree["tree"])

    assert reason.startswith("Studio guard (forge-check-before-push): ")
    assert "this unit's check" in reason
    assert "--check" not in reason
    assert recorded_check_command(forge_tree["record"]) not in reason


@pytest.mark.parametrize("command", PUSH_COMMANDS)
def test_an_expired_never_checked_record_denies_the_push_and_prints_the_exact_check(forge_tree, command):
    expire(forge_tree["record"])

    reason = denial_reason(command, forge_tree["tree"])

    assert reason.startswith("Studio guard (forge-check-before-push): ")
    assert "Run `" + recorded_check_command(forge_tree["record"]) + "` first" in reason


@pytest.mark.parametrize("command", PUSH_COMMANDS)
@pytest.mark.parametrize(
    "permission_mode, expected",
    [
        ("default", "ask"),
        ("plan", "ask"),
        ("acceptEdits", "ask"),
        ("auto", "ask"),
        ("bypassPermissions", "deny"),
        ("dontAsk", "deny"),
        (None, "deny"),
    ],
)
def test_a_stamped_record_asks_only_where_someone_can_answer(forge_tree, command, permission_mode, expected):
    stamp(forge_tree["tree"])

    decision = guard_decision(command, forge_tree["tree"], permission_mode)

    assert decision is not None
    assert decision["permissionDecision"] == expected
    reason = decision["permissionDecisionReason"]
    assert reason.startswith("Studio guard (forge-check-before-push): The check on the_unit found: ")
    assert "no-writer-commit" in reason


@pytest.mark.parametrize("age", ["live", "expired", "stamped"])
def test_a_push_from_another_branch_that_does_not_name_the_record_branch_prints_nothing(forge_tree, age):
    tree = forge_tree["tree"]
    if age == "expired":
        expire(forge_tree["record"])
    if age == "stamped":
        stamp(tree)
    git(tree, "switch", "-q", "other")

    for command in [
        "git push",
        "git push origin other",
        f"git push {FORGE_BRANCH} other",
        f"git push --push-option {FORGE_BRANCH} origin other",
        "gh pr create --fill",
        f"gh pr create --title {FORGE_BRANCH}",
        f"gh pr create --base={FORGE_BRANCH}",
        f"gh pr create --body '--head={FORGE_BRANCH}'",
    ]:
        assert_silent(command, tree)


@pytest.mark.parametrize(
    "command",
    [
        f"git push origin {FORGE_BRANCH}",
        f"git push -u origin {FORGE_BRANCH}:{FORGE_BRANCH}",
        f"git push origin +refs/heads/{FORGE_BRANCH}",
        f"gh pr create --head {FORGE_BRANCH}",
        f"gh pr create --head={FORGE_BRANCH}",
        f"gh pr create -H owner:{FORGE_BRANCH}",
    ],
)
def test_a_push_naming_the_record_branch_from_another_branch_is_denied(forge_tree, command):
    tree = forge_tree["tree"]
    git(tree, "switch", "-q", "other")

    assert denial_reason(command, tree).startswith("Studio guard (forge-check-before-push): ")


def test_no_record_means_no_decision(forge_tree):
    forge_tree["record"].unlink()

    for command in PUSH_COMMANDS + SWITCHING_COMMANDS:
        assert_silent(command, forge_tree["tree"])


def test_a_later_denial_takes_precedence_over_a_push_prompt(forge_tree):
    tree = forge_tree["tree"]
    stamp(tree)
    write(tree / "reviewer-concerns" / "unit.md")
    main = tree.parent / "main"

    reason = denial_reason(f"git push; git -C {main} worktree remove {tree}", tree)

    assert reason.startswith(RULE_PREFIX)


def test_a_subshell_cd_does_not_hide_the_forge_tree_from_a_pr(forge_tree, tmp_path):
    tree = forge_tree["tree"]

    assert denial_reason(f"(cd {tmp_path}) && gh pr create --fill", tree).startswith(
        "Studio guard (forge-check-before-push): "
    )
    assert_silent(f"cd {tmp_path} && gh pr create --fill", tree)


def without_problems(record: dict) -> dict:
    return {name: value for name, value in record.items() if name != "problems"}


@pytest.mark.parametrize("command", PUSH_COMMANDS)
@pytest.mark.parametrize(
    "rewrite",
    [
        lambda record: "{not json",
        lambda record: "",
        lambda record: "[]",
        lambda record: json.dumps({**record, "checked_at": 5}),
        lambda record: json.dumps(without_problems(record)),
        lambda record: json.dumps({**record, "started_at": "2026-12-01T09:00:00"}),
    ],
    ids=["not-json", "empty-file", "list", "checked-at-a-number", "no-problems", "started-at-no-time-zone"],
)
def test_an_unreadable_record_asks_before_a_push_and_names_the_file(forge_tree, rewrite, command):
    tree = forge_tree["tree"]
    record = json.loads(forge_tree["record"].read_text(encoding="utf-8"))
    forge_tree["record"].write_text(rewrite(record), encoding="utf-8")

    decision = guard_decision(command, tree)
    assert decision is not None
    assert decision["permissionDecision"] == "ask"
    assert str(forge_tree["record"]) in decision["permissionDecisionReason"]
    assert guard_decision("git push", tree, "bypassPermissions")["permissionDecision"] == "deny"


def test_an_unreadable_record_leaves_both_lock_rules_silent(forge_tree):
    tree = forge_tree["tree"]
    forge_tree["record"].write_text(json.dumps({"unit_id": "the_unit"}), encoding="utf-8")

    for command in SWITCHING_COMMANDS:
        assert_silent(command, tree)
    git(tree, "switch", "-q", "other")
    assert_silent("git commit -m 'work'", tree)


def test_the_lock_messages_tell_the_agent_what_to_do_and_never_print_the_check(forge_tree):
    tree = forge_tree["tree"]
    check = recorded_check_command(forge_tree["record"])
    branch_lock = denial_reason("git switch other", tree)
    push = denial_reason("git push", tree)
    git(tree, "switch", "-q", "other")
    commit_branch = denial_reason("git commit -m 'work'", tree)

    assert "restore files with `git restore <path>`, and never switch" in branch_lock
    assert "Stop and tell the user" in commit_branch
    assert "this unit's check" in push
    for message in (branch_lock, commit_branch, push):
        assert check not in message
        assert "--check" not in message
        assert "impl_loop.py" not in message


@pytest.fixture
def policy_repository(tmp_path):
    main = tmp_path / "policy-main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    write(main / ".gitignore", ".studio/\n")
    write(main / "studio" / "command_guard.py", GUARD_SCRIPT.read_text(encoding="utf-8"))
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "initial")
    worktree = tmp_path / "policy-worktree"
    git(main, "worktree", "add", "-q", "-b", "feature", str(worktree))
    other = tmp_path / "other-repository"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    return {
        "main": main,
        "worktree": worktree,
        "other": other,
        "script": main / "studio" / "command_guard.py",
        "policy": main / "studio" / ".studio" / "guard.toml",
    }


BOTH_RULES_ON = 'ask_before_merge = true\npr_base = "main"\n'
NO_PARSER_RUNNER = (
    "import runpy, sys; sys.modules['tomllib'] = None; sys.modules['tomli'] = None; "
    "runpy.run_path(sys.argv[1], run_name='__main__')"
)


def policy_guard(
    repository: dict,
    command: str,
    cwd: Path,
    permission_mode: str | None = "default",
    without_toml_parser: bool = False,
) -> dict | None:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}
    if permission_mode is not None:
        payload["permission_mode"] = permission_mode
    if without_toml_parser:
        arguments = [sys.executable, "-c", NO_PARSER_RUNNER, str(repository["script"])]
    else:
        arguments = [sys.executable, str(repository["script"])]
    completed = subprocess.run(arguments, input=json.dumps(payload), capture_output=True, text=True)
    return decision_of(completed)


@pytest.mark.parametrize(
    "command", ["gh pr merge 12 --squash", "gh pr create --base other", "gh pr edit 12 --base other"]
)
def test_with_no_policy_file_merge_and_any_base_print_nothing(policy_repository, command):
    assert policy_guard(policy_repository, command, policy_repository["main"]) is None


@pytest.mark.parametrize(
    "permission_mode, expected",
    [
        ("default", "ask"),
        ("plan", "ask"),
        ("acceptEdits", "ask"),
        ("auto", "ask"),
        ("bypassPermissions", "deny"),
        ("dontAsk", "deny"),
        (None, "deny"),
    ],
)
def test_ask_before_merge_asks_only_where_someone_can_answer(policy_repository, permission_mode, expected):
    write(policy_repository["policy"], "ask_before_merge = true\n")

    decision = policy_guard(
        policy_repository, "gh pr merge 12 --squash", policy_repository["main"], permission_mode
    )

    assert decision is not None
    assert decision["permissionDecision"] == expected
    assert decision["permissionDecisionReason"] == (
        "Studio guard (ask-before-merge): This repository asks a person to approve every merge. "
        "Merge `gh pr merge 12 --squash`?"
    )


@pytest.mark.parametrize(
    "command",
    [
        "gh --repo eladrianovalle/TheStudio pr merge 12 --squash",
        "gh pr --repo eladrianovalle/TheStudio merge 12 --squash",
        "gh -R eladrianovalle/TheStudio pr merge 12 --squash",
        "gh pr --repo=eladrianovalle/TheStudio merge 12 --squash",
        "gh pr -Releadrianovalle/TheStudio merge 12 --squash",
    ],
)
def test_ask_before_merge_asks_when_the_repository_is_named_before_the_verb(policy_repository, command):
    write(policy_repository["policy"], "ask_before_merge = true\n")

    decision = policy_guard(policy_repository, command, policy_repository["main"])

    assert decision is not None
    assert decision["permissionDecision"] == "ask"
    assert decision["permissionDecisionReason"].startswith("Studio guard (ask-before-merge): ")


def test_ask_before_merge_set_false_prints_nothing(policy_repository):
    write(policy_repository["policy"], "ask_before_merge = false\n")

    assert policy_guard(policy_repository, "gh pr merge 12", policy_repository["main"]) is None


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --base develop --fill",
        "gh pr create --base=develop --fill",
        "gh pr create -B develop --fill",
        "gh pr create -Bdevelop --fill",
        "gh pr create --title 'x' -B develop",
        "gh pr edit 12 --base develop",
        "gh pr edit 12 --base=develop",
        "gh pr edit 12 -B develop",
        "gh pr edit 12 --base main -Bdevelop",
        "gh pr create --base main --base develop",
        "gh pr create -fBdevelop",
        "gh pr create -fB develop",
        "gh pr create -dfB=develop",
        "gh pr edit 12 -B main -fBdevelop",
        "gh --repo eladrianovalle/TheStudio pr create --base develop",
        "gh pr -R eladrianovalle/TheStudio create -fBdevelop",
    ],
)
def test_pr_base_denies_a_pull_request_aimed_at_another_branch(policy_repository, command):
    write(policy_repository["policy"], 'pr_base = "main"\n')

    decision = policy_guard(policy_repository, command, policy_repository["main"])

    assert decision is not None
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"] == (
        "Studio guard (pr-base): Pull requests in this repository target main; this one targets develop. "
        "A fix to an open pull request is a commit on that pull request's branch, not a second pull "
        "request aimed at it."
    )


@pytest.mark.parametrize(
    "command",
    [
        "gh pr create --fill",
        "gh pr create --base main --fill",
        "gh pr create --base=main",
        "gh pr create -B main",
        "gh pr create --title '--base develop'",
        "gh pr create --attach '--base=develop'",
        "gh pr edit 12 --title 'new title'",
        "gh pr edit 12 --base main",
        "gh pr edit 12 --base=main",
        "gh pr edit 12 -B main",
        "gh pr edit 12 --base develop -Bmain",
        "gh pr edit 12 --add-label '--base=develop'",
        "gh pr create -fBmain",
        "gh pr create -ft-Bdevelop",
        "gh --repo eladrianovalle/TheStudio pr create --base main",
        "gh pr merge 12",
    ],
)
def test_pr_base_lets_main_or_no_base_through(policy_repository, command):
    write(policy_repository["policy"], 'pr_base = "main"\n')

    assert policy_guard(policy_repository, command, policy_repository["main"]) is None


def test_a_worktree_with_no_studio_directory_gets_the_main_checkouts_policy(policy_repository):
    write(policy_repository["policy"], BOTH_RULES_ON)
    worktree = policy_repository["worktree"]
    assert not (worktree / "studio" / ".studio").exists()

    assert policy_guard(policy_repository, "gh pr merge 12", worktree)["permissionDecision"] == "ask"
    create = policy_guard(policy_repository, "gh pr create --base develop", worktree)
    assert create["permissionDecision"] == "deny"


def test_an_installed_guard_reads_the_policy_beside_its_source_directory(policy_repository):
    main = policy_repository["main"]
    installed = {
        "script": write(main / ".studio" / "source" / "command_guard.py", GUARD_SCRIPT.read_text(encoding="utf-8")),
    }
    write(main / ".studio" / "guard.toml", BOTH_RULES_ON)

    assert policy_guard(installed, "gh pr merge 12", main)["permissionDecision"] == "ask"
    assert policy_guard(installed, "gh pr create -B develop", main)["permissionDecision"] == "deny"


@pytest.mark.parametrize(
    "command",
    ["gh pr create --base develop", "gh pr edit 3 -B develop", "gh pr merge 3"],
)
def test_a_command_in_another_repository_gets_no_policy(policy_repository, command):
    write(policy_repository["policy"], BOTH_RULES_ON)
    other = policy_repository["other"]

    assert policy_guard(policy_repository, command, other) is None
    assert policy_guard(policy_repository, f"cd {other} && {command}", policy_repository["main"]) is None


@pytest.mark.parametrize(
    "command, rule", [("gh pr merge 12", "ask-before-merge"), ("gh pr create --fill", "pr-base")]
)
@pytest.mark.parametrize(
    "policy_text",
    [
        "ask_before_merge = \n",
        "pr_base = 3\n",
        'ask_before_merge = "yes"\n',
        'visible_paths = "src/*"\n',
        "visible_paths = [1]\n",
    ],
)
def test_a_policy_file_that_cannot_be_parsed_denies_both_commands_and_names_it(
    policy_repository, policy_text, command, rule
):
    write(policy_repository["policy"], policy_text)
    policy = str(policy_repository["policy"])

    decision = policy_guard(policy_repository, command, policy_repository["main"])
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"].startswith(f"Studio guard ({rule}): {policy} ")


@pytest.mark.parametrize("command", ["gh pr merge 12", "gh pr create --fill"])
def test_a_policy_file_with_no_toml_parser_denies_both_commands_and_names_it(policy_repository, command):
    write(policy_repository["policy"], BOTH_RULES_ON)
    policy = str(policy_repository["policy"])

    decision = policy_guard(policy_repository, command, policy_repository["main"], without_toml_parser=True)
    assert decision["permissionDecision"] == "deny"
    reason = decision["permissionDecisionReason"]
    assert policy in reason
    assert "neither tomllib nor tomli can be imported" in reason


@pytest.mark.parametrize("command", ["gh pr merge 12", "gh pr create --base develop"])
def test_no_toml_parser_and_no_policy_file_prints_nothing(policy_repository, command):
    decision = policy_guard(policy_repository, command, policy_repository["main"], without_toml_parser=True)
    assert decision is None


def test_studios_own_repository_commits_its_policy_with_both_rules_on():
    policy_file = STUDIO_DIR / ".studio" / "guard.toml"

    assert policy_file.read_text(encoding="utf-8") == BOTH_RULES_ON
    ignored = subprocess.run(
        ["git", "-C", str(STUDIO_DIR), "check-ignore", "-q", str(policy_file)], capture_output=True
    )
    assert ignored.returncode == 1
    assert denial_reason("gh pr create --base develop", STUDIO_DIR).startswith("Studio guard (pr-base): ")
    merge = decision_of(run_guard("gh pr merge 12", STUDIO_DIR))
    assert merge["permissionDecision"] == "ask"


PR_REFERENCE_MESSAGE = (
    "Studio guard (no-pr-references): This title or body names another pull request (`{reference}`). "
    "A pull request stands on what is in the branch it merges into, and a mention of another one goes stale "
    "as soon as that one merges or closes. Fix: take the mention out, or keep it only if this change cannot "
    "be understood without it. See CLAUDE.md. Send it anyway?"
)


@pytest.fixture
def plain_repository(tmp_path):
    git(tmp_path, "init", "-q")
    return tmp_path


@pytest.mark.parametrize(
    "command, reference",
    [
        ('gh pr create --title "Add the check" --body "Builds on PR #12."', "PR #12"),
        ('gh pr create -t "Fix (PR#12 follow-up)" -b "Adds the check."', "PR#12"),
        ("gh pr edit 5 --body 'Same as https://github.com/owner/repo/pull/9'", "/pull/9"),
        ("gh pr create --title T --body \"$(cat <<'EOF'\nSee pull request #40 first.\nEOF\n)\"", "pull request #40"),
    ],
)
def test_a_title_or_body_naming_another_pull_request_asks(plain_repository, command, reference):
    decision = decision_of(run_guard(command, plain_repository))

    assert decision is not None
    assert decision["permissionDecision"] == "ask"
    assert decision["permissionDecisionReason"] == PR_REFERENCE_MESSAGE.format(reference=reference)
    assert "Fix: take the mention out" in decision["permissionDecisionReason"]
    assert "See CLAUDE.md" in decision["permissionDecisionReason"]


def test_a_body_file_naming_another_pull_request_asks(plain_repository):
    write(plain_repository / "body.md", "## What changed\n\nFollows PRs #349 and #363.\n")

    decision = decision_of(run_guard("gh pr create --title T --body-file body.md", plain_repository))

    assert decision is not None
    assert decision["permissionDecisionReason"] == PR_REFERENCE_MESSAGE.format(reference="PRs #349")


def test_a_body_file_under_the_home_directory_is_read(plain_repository, tmp_path):
    home = tmp_path / "home"
    write(home / "body.md", "Follows PR #12.\n")

    decision = decision_of(
        run_guard(
            "gh pr create --title T --body-file ~/body.md",
            plain_repository,
            env={**os.environ, "HOME": str(home)},
        )
    )

    assert decision is not None
    assert decision["permissionDecisionReason"] == PR_REFERENCE_MESSAGE.format(reference="PR #12")


def test_a_body_file_under_an_unknown_user_directory_is_read_as_written(plain_repository):
    write(plain_repository / "~studio_nonexistent_user_366" / "body.md", "Follows PR #12.\n")

    decision = decision_of(
        run_guard("gh pr create --title T --body-file '~studio_nonexistent_user_366/body.md'", plain_repository)
    )

    assert decision is not None
    assert decision["permissionDecisionReason"] == PR_REFERENCE_MESSAGE.format(reference="PR #12")


def test_a_clean_home_body_file_does_not_hide_a_literal_tilde_path(plain_repository, tmp_path):
    home = tmp_path / "home"
    write(home / "body.md", "Adds the check.\n")
    write(plain_repository / "~" / "body.md", "Follows PR #12.\n")

    decision = decision_of(
        run_guard(
            "gh pr create --title T --body-file '~/body.md'",
            plain_repository,
            env={**os.environ, "HOME": str(home)},
        )
    )

    assert decision is not None
    assert decision["permissionDecisionReason"] == PR_REFERENCE_MESSAGE.format(reference="PR #12")


def test_naming_another_pull_request_is_denied_where_nobody_can_answer(plain_repository):
    decision = decision_of(
        run_guard('gh pr create --title T --body "Builds on PR #12."', plain_repository, permission_mode=None)
    )

    assert decision is not None
    assert decision["permissionDecision"] == "deny"


@pytest.mark.parametrize(
    "command",
    [
        'gh pr create --title "Add the check" --body "Closes #207."',
        'gh pr create --title "Add the check" --body-file -',
        'gh pr create --title "Add the check" --body-file missing.md',
        "gh pr create --fill",
        'gh pr merge 12 --body "Follows PR #11."',
    ],
)
def test_a_pull_request_that_names_no_other_pull_request_passes(plain_repository, command):
    assert decision_of(run_guard(command, plain_repository)) is None


SCREENSHOTS_MESSAGE = (
    "Studio guard (before-after-screenshots): This pull request changes {path}, which this repository lists as "
    "something a person sees, and its description embeds {count} of the 2 pictures a reviewer needs. A reviewer "
    "should be able to check a visible change at a glance, without checking out or running anything. Fix: capture "
    "the same view before this change and after it, commit the images to a records/pr-screenshots branch, never to "
    "this pull request's branch, and embed both in the description as "
    "![before](https://github.com/<owner>/<repo>/raw/<commit>/<path>). See CLAUDE.md. Open it anyway?"
)
UNILLUSTRATED_BODY = (
    "## Fix\n\n"
    "The camera feed skips its distance fog in daylight levels, as the main view already does.\n\n"
    "## How to check\n\n"
    "```\n"
    'npm run shot -- --query "level=gym&raise=1" --out shots/feed/gym.png --wait 2000\n'
    "```\n\n"
    "The feed's sky should match the bright grey of the main view.\n"
)
BEFORE_PICTURE = "![before](https://github.com/owner/repo/raw/0123abc/feed/before.png)"
AFTER_PICTURE = "![after](https://github.com/owner/repo/raw/0123abc/feed/after.png)"


@pytest.fixture
def visible_change(policy_repository):
    write(policy_repository["policy"], 'visible_paths = ["src/*", "index.html"]\n')
    worktree = policy_repository["worktree"]
    write(worktree / "src" / "render" / "feed.ts", "export const daylightFogDensity = 0\n")
    git(worktree, "add", "-A")
    git(worktree, "commit", "-q", "-m", "Skip the camera feed's fog by day")
    write(worktree / "body.md", UNILLUSTRATED_BODY)
    return policy_repository


@pytest.mark.parametrize(
    "command, directory",
    [
        ("gh pr create --base main --title 'Show the daylight sky in the camera feed' --body-file body.md", "worktree"),
        ("gh pr create --base main --head feature --title T --body-file ../policy-worktree/body.md", "main"),
        ("gh pr create -B main -H owner:feature -t T -F ../policy-worktree/body.md", "main"),
    ],
)
def test_a_visible_change_whose_description_shows_no_picture_asks(visible_change, command, directory):
    decision = policy_guard(visible_change, command, visible_change[directory])

    assert decision is not None
    assert decision["permissionDecision"] == "ask"
    reason = decision["permissionDecisionReason"]
    assert reason == SCREENSHOTS_MESSAGE.format(path="src/render/feed.ts", count=0)
    assert "Fix: capture the same view before this change and after it" in reason
    assert "See CLAUDE.md" in reason


@pytest.mark.parametrize(
    "pictures",
    [
        f"{BEFORE_PICTURE}\n{AFTER_PICTURE}\n",
        f"| Before | After |\n|---|---|\n| {BEFORE_PICTURE} | {AFTER_PICTURE} |\n",
        '<img src="https://github.com/owner/repo/raw/0123abc/feed/before.png" width="400">\n<IMG SRC="after.png">\n',
    ],
)
def test_a_visible_change_shown_before_and_after_passes(visible_change, pictures):
    write(visible_change["worktree"] / "body.md", UNILLUSTRATED_BODY + "\n## Before and after\n\n" + pictures)

    command = "gh pr create --base main --title T --body-file body.md"
    assert policy_guard(visible_change, command, visible_change["worktree"]) is None


@pytest.mark.parametrize(
    "body, count",
    [
        (AFTER_PICTURE, 1),
        ("[before](https://github.com/owner/repo/raw/0123abc/before.png) and [after](after.png)", 0),
        (f"Embed them like this:\n\n```\n{BEFORE_PICTURE}\n{AFTER_PICTURE}\n```\n", 0),
        (f"~~~md\n{BEFORE_PICTURE}\n~~~\n{AFTER_PICTURE}\n", 1),
        (f"```md\n```example\n{BEFORE_PICTURE}\n{AFTER_PICTURE}\n", 0),
    ],
)
def test_one_picture_or_links_to_pictures_still_ask(visible_change, body, count):
    command = f"gh pr create --base main --title T --body '{body}'"

    decision = policy_guard(visible_change, command, visible_change["worktree"])

    assert decision["permissionDecisionReason"] == SCREENSHOTS_MESSAGE.format(path="src/render/feed.ts", count=count)


def test_pictures_after_a_closed_example_in_a_crlf_body_pass(visible_change):
    body = f"```md\r\nexample\r\n```\r\n{BEFORE_PICTURE}\r\n{AFTER_PICTURE}\r\n"
    command = f"gh pr create --base main --title T --body '{body}'"

    assert policy_guard(visible_change, command, visible_change["worktree"]) is None


def test_one_picture_in_a_body_file_is_counted_once(visible_change):
    write(visible_change["worktree"] / "body.md", UNILLUSTRATED_BODY + "\n" + AFTER_PICTURE + "\n")

    decision = policy_guard(visible_change, "gh pr create --base main --body-file body.md", visible_change["worktree"])

    assert decision["permissionDecisionReason"] == SCREENSHOTS_MESSAGE.format(path="src/render/feed.ts", count=1)


def test_a_visible_change_with_no_description_is_denied_where_nobody_can_answer(visible_change):
    decision = policy_guard(
        visible_change, "gh pr create --base main --fill", visible_change["worktree"], permission_mode=None
    )

    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"].startswith("Studio guard (before-after-screenshots): ")


def test_the_base_is_the_policys_pr_base_when_the_command_names_none(visible_change):
    write(visible_change["policy"], 'pr_base = "main"\nvisible_paths = ["src/*"]\n')

    decision = policy_guard(visible_change, "gh pr create --fill", visible_change["worktree"])

    assert decision["permissionDecision"] == "ask"
    assert decision["permissionDecisionReason"].startswith("Studio guard (before-after-screenshots): ")


@pytest.mark.parametrize("policy_text", ['pr_base = "main"\n', "visible_paths = []\n", 'visible_paths = ["docs/*"]\n'])
def test_a_change_outside_the_visible_paths_passes(visible_change, policy_text):
    write(visible_change["policy"], policy_text)

    assert policy_guard(visible_change, "gh pr create --base main --fill", visible_change["worktree"]) is None


@pytest.mark.parametrize("command", ["gh pr edit 12 --body 'Reworded.'", "gh pr merge 12"])
def test_only_opening_a_pull_request_is_checked_for_pictures(visible_change, command):
    assert policy_guard(visible_change, command, visible_change["worktree"]) is None
