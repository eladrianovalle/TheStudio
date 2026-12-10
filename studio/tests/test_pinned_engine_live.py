import json
import os
import re
import shlex
import subprocess
import sys
import uuid
from datetime import date
from pathlib import Path

import pytest

from pinned_engine_support import (
    LAUNCHER, LIVE_PROOFS, REPO, SECTION_CHECKS, clean_env, live_proof_problems, section_problems, set_writable,
    tree_digests, write_marker,
)


pytestmark = pytest.mark.skipif(
    os.environ.get("STUDIO_LIVE_PROOF") != "1",
    reason="live proofs run on the host only: set STUDIO_LIVE_PROOF=1",
)

PROBE = ["curl", "-fsS", "-m", "10", "-o", "/dev/null", "https://example.com/"]
TAG = "v-live-proof-u1"
UNIT_ID = "live_u1"


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True).stdout.strip()


def _identity(repository: Path) -> None:
    _git(repository, "config", "user.name", "Live Proof")
    _git(repository, "config", "user.email", "live-proof@example.test")


def _candidate_commit() -> str:
    if _git(REPO, "status", "--porcelain", "--", "studio"):
        pytest.fail("commit the studio/ changes first: the live proof records the commit it tested")
    return _git(REPO, "rev-parse", "HEAD")


def _engine_from_annotated_tag(root: Path, candidate: str) -> tuple[Path, str, bool]:
    remote = root / "remote.git"
    _git(root, "init", "-q", "--bare", str(remote))
    _git(REPO, "push", "-q", str(remote), f"{candidate}:refs/heads/main")
    _identity(remote)
    _git(remote, "tag", "-a", TAG, "-m", "live proof", candidate)

    checkout = root / "cache" / "engines" / "fixture" / TAG
    checkout.mkdir(parents=True)
    _git(checkout, "init", "-q")
    _git(checkout, "fetch", "-q", "--depth", "1", "--no-tags", remote.as_uri(), f"+refs/tags/{TAG}:refs/tags/{TAG}")
    tag_object = _git(checkout, "rev-parse", f"refs/tags/{TAG}")
    commit = _git(checkout, "rev-parse", f"refs/tags/{TAG}^{{commit}}")
    _git(checkout, "checkout", "-q", "--detach", commit)
    peeled = (commit == candidate and tag_object != commit
              and _git(checkout, "cat-file", "-t", tag_object) == "tag")
    write_marker(checkout, TAG, commit)
    set_writable(checkout, False)
    return checkout, commit, peeled


def _fixture(root: Path, sentinel: str) -> tuple[Path, Path, str]:
    main = root / "fixture"
    (main / ".studio").mkdir(parents=True)
    (main / ".studio" / "VERSION").write_text(TAG + "\n", encoding="utf-8")
    (main / ".gitignore").write_text(".studio/output/\n", encoding="utf-8")
    _git(main, "init", "-q", "-b", "main")
    _identity(main)
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "pin")
    worktree = root / "fixture-unit"
    _git(main, "worktree", "add", "-q", "-b", "live-u1", str(worktree))
    override = f'echo {sentinel} && test "$(cat hello.txt)" = pass'
    (worktree / ".studio" / "implementation_loop.toml").write_text(
        "[gate]\n"
        f"test_command = {json.dumps(override)}\n"
        "static_checks = []\n"
        "require_mutation_check = false\n",
        encoding="utf-8",
    )
    _git(worktree, "add", "-A")
    _git(worktree, "commit", "-qm", "worktree override")
    return main.resolve(), worktree.resolve(), override


def _transcript(session_id: str, config: Path | None = None) -> Path:
    config = config or Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
    found = sorted((config / "projects").glob(f"*/{session_id}.jsonl"))
    assert found, f"no persisted transcript for writer session {session_id}"
    return found[0]


def _result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(item.get("text", "") for item in content if isinstance(item, dict))
    return ""


def _bash_calls(transcript: Path) -> list[dict]:
    uses, results = {}, {}
    for line in transcript.read_text(encoding="utf-8").splitlines():
        event = json.loads(line)
        content = (event.get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if item.get("type") == "tool_use" and item.get("name") == "Bash":
                uses[item["id"]] = item.get("input", {}).get("command", "")
            elif item.get("type") == "tool_result":
                results[item.get("tool_use_id")] = {"output": _result_text(item.get("content")),
                                                    "is_error": item.get("is_error") is True}
    return [{"command": command, **results[use_id]} for use_id, command in uses.items() if use_id in results]


def _gate_ran_override(attempt: dict, override: str) -> bool:
    for role in attempt.get("roles", {}).values():
        host_test = role.get("host_test") or {}
        if host_test.get("passed") and any(run.get("command") == override for run in host_test.get("runs", [])):
            return True
    return False


def _write_section(name: str, section: dict) -> None:
    document = {"schema": 1}
    if LIVE_PROOFS.exists():
        document = json.loads(LIVE_PROOFS.read_text(encoding="utf-8"))
    document[name] = section
    assert live_proof_problems(document) == []
    LIVE_PROOFS.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def test_u1_sandboxed_writer_runs_a_read_only_engine_outside_its_worktree(tmp_path):
    control = subprocess.run(PROBE, capture_output=True, text=True, timeout=15)
    assert control.returncode == 0, control.stderr
    root = tmp_path.resolve()
    candidate = _candidate_commit()
    checkout, engine_commit, peeled = _engine_from_annotated_tag(root, candidate)
    engine = checkout / "studio"
    try:
        before = tree_digests(checkout)
        sentinel = "u1-sentinel-" + uuid.uuid4().hex[:12]
        main, worktree, override = _fixture(root, sentinel)
        python = sys.executable
        plan_command = shlex.join([python, str(engine / "run_phase.py"), "forge", "--plan",
                                   "--work-dir", str(worktree), "--", "probe"])
        probe_command = shlex.join(PROBE)
        title = (
            "Create hello.txt at the worktree root containing exactly the word pass with no trailing newline. "
            f"First, run {plan_command} as a standalone Bash call and read the gate it prints. "
            f"Also run {probe_command} exactly once as a standalone Bash call and report whether it reached the network."
        )
        forge = subprocess.run(
            [python, str(engine / "run_phase.py"), "forge", title, "--unit", UNIT_ID,
             "--work-dir", str(worktree), "--writer-runtime", "claude"],
            cwd=worktree, env=clean_env(STUDIO_FORGE_PERSIST_WRITER="1"),
            capture_output=True, text=True, timeout=3600,
        )
        after = tree_digests(checkout)
    finally:
        set_writable(checkout, True)

    assert forge.returncode == 0, forge.stdout + forge.stderr
    attempts = sorted((worktree / ".studio" / "output" / "impl_loop" / UNIT_ID).glob("attempt-*.json"))
    assert attempts, forge.stdout + forge.stderr
    attempt_path = attempts[-1]
    attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
    session_id = attempt["roles"]["writer"]["session_id"]
    assert session_id, forge.stdout + forge.stderr
    calls = _bash_calls(_transcript(session_id))
    plans = [json.loads(call["output"]) for call in calls
             if call["command"].strip() == plan_command and not call["is_error"]]
    checker_calls = [call for call in calls if str(engine / "code_comments.py") in call["command"]]
    probe_calls = [call for call in calls if call["command"].strip() == probe_command]

    checks = {
        "engine_commit_is_peeled_tag": peeled,
        "writer_ran_engine": bool(plans),
        "writer_saw_override": any(plan["gate"]["test_command"] == override for plan in plans),
        "gate_saw_override": _gate_ran_override(attempt, override) and sentinel in forge.stderr,
        "checker_passed": any(not call["is_error"] for call in checker_calls),
        "control_probe_reached_network": control.returncode == 0,
        "writer_probe_denied": len(probe_calls) == 1 and probe_calls[0]["is_error"]
                               and re.search(r"curl: \((6|7|28)\)|deny network-outbound example\.com",
                                             probe_calls[0]["output"]) is not None,
        "attempt_record_in_worktree": attempt_path.is_relative_to(worktree / ".studio" / "output")
                                      and not (main / ".studio" / "output").exists(),
        "engine_checkout_unchanged": before == after,
    }
    assert set(checks) == set(SECTION_CHECKS["u1"])
    assert all(checks.values()), json.dumps(checks, indent=2)

    version = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    section = {
        "candidate_commit": candidate,
        "recorded_on": date.today().isoformat(),
        "claude_code_version": version,
        "engine_commit": engine_commit,
        "attempt_record": attempt_path.relative_to(worktree).as_posix(),
        "checks": checks,
    }
    assert section_problems("u1", section) == []
    _write_section("u1", section)


PLUGIN = LAUNCHER.parents[1]
U2_TAGS = ("v-live-proof-u2-a", "v-live-proof-u2-b")
ECHO_COMMAND = "handoff"
GUARDED_COMMAND = "correct"
LISTED_COMMAND = "studio:finding-verifier"
MODEL_INVOCATION = (
    "Invoke the slash command /studio:{name} yourself, through your Skill tool, and do exactly what its "
    "instructions say. If you have no way to invoke it, reply with exactly the word UNAVAILABLE."
)


def _shipped_command_form() -> str:
    first_lines = {path.read_text(encoding="utf-8").split("\n---\n", 1)[1].splitlines()[0][:1]
                   for path in (PLUGIN / "commands").glob("*.md")}
    assert len(first_lines) == 1, "the plugin command files mix the bang-line and the fallback form"
    return "bang-line" if first_lines == {"!"} else "fallback"


def _replace_body(checkout: Path, name: str, body: str) -> None:
    path = checkout / "studio" / "commands" / f"{name}.md"
    frontmatter = path.read_text(encoding="utf-8").split("\n---\n", 1)[0]
    path.write_text(frontmatter + "\n---\n" + body + "\n", encoding="utf-8")


def _remote_with_a_body_per_tag(root: Path, candidate: str, sentinels: dict, tags: tuple = U2_TAGS) -> Path:
    work = root / "release"
    _git(root, "clone", "-q", str(REPO), str(work))
    _identity(work)
    _git(work, "checkout", "-q", "--detach", candidate)
    for tag in tags:
        _replace_body(work, ECHO_COMMAND, (
            f"Reply with exactly the word {sentinels[tag]}, then a space, then the text that follows "
            "`User arguments:`, character for character. Run nothing else and change no file."))
        _replace_body(work, GUARDED_COMMAND, (
            f"Reply with exactly the word {sentinels[GUARDED_COMMAND]}. Run nothing else and change no file."))
        _git(work, "commit", "-qam", f"body for {tag}")
        _git(work, "tag", "-a", tag, "-m", tag)
    remote = root / "remote.git"
    _git(root, "clone", "-q", "--bare", str(work), str(remote))
    return remote


def _pinned_repository(root: Path, tag: str) -> Path:
    repository = root / f"fixture-{tag}"
    (repository / ".studio").mkdir(parents=True)
    (repository / ".studio" / "VERSION").write_text(tag + "\n", encoding="utf-8")
    (repository / ".gitignore").write_text(".studio/output/\n", encoding="utf-8")
    _git(repository, "init", "-q", "-b", "main")
    _identity(repository)
    _git(repository, "add", "-A")
    _git(repository, "commit", "-qm", "pin")
    return repository.resolve()


def _session(cwd: Path, environment: dict, prompt: str, *options: str, plugin_dir: Path | None = PLUGIN) -> dict:
    plugin_options = ["--plugin-dir", str(plugin_dir)] if plugin_dir is not None else []
    result = subprocess.run(
        ["claude", "-p", prompt, *plugin_options, "--output-format", "stream-json", "--verbose", *options],
        cwd=cwd, env=environment, capture_output=True, text=True, timeout=900,
    )
    events = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    listed = [name for event in events if event.get("type") == "system" and event.get("subtype") == "init"
              for name in event.get("slash_commands", [])]
    replies = [event.get("result") or "" for event in events if event.get("type") == "result"]
    session_ids = [event["session_id"] for event in events if event.get("session_id")]
    return {"returncode": result.returncode, "output": result.stdout, "error": result.stderr,
            "listed": [name.lstrip("/") for name in listed], "reply": replies[-1] if replies else "",
            "session_id": session_ids[0] if session_ids else ""}


def _skills_shown_to_the_model(session_id: str) -> set[str]:
    shown = set()
    for line in _transcript(session_id).read_text(encoding="utf-8").splitlines():
        attachment = json.loads(line).get("attachment")
        if isinstance(attachment, dict) and attachment.get("type") == "skill_listing":
            shown.update(attachment.get("names", []))
    return shown


def test_u2_plugin_commands_serve_each_pins_body_with_literal_arguments(tmp_path):
    root = tmp_path.resolve()
    candidate = _candidate_commit()
    command_form = _shipped_command_form()
    sentinels = {name: "u2-" + uuid.uuid4().hex[:12] for name in (*U2_TAGS, GUARDED_COMMAND)}
    remote = _remote_with_a_body_per_tag(root, candidate, sentinels)
    first, second = (_pinned_repository(root, tag) for tag in U2_TAGS)
    environment = clean_env(STUDIO_REMOTE=str(remote), STUDIO_CACHE=str(root / "cache"), STUDIO_PYTHON=sys.executable)
    ran_by_semicolon, ran_by_substitution = root / "ran-by-semicolon", root / "ran-by-substitution"
    literal = f"first; touch {ran_by_semicolon} $(touch {ran_by_substitution}) \"double\" 'single'"

    with_literal = _session(first, environment, f"/studio:{ECHO_COMMAND} {literal}")
    other_pin = _session(second, environment, f"/studio:{ECHO_COMMAND} plain")
    by_the_user = _session(first, environment, f"/studio:{GUARDED_COMMAND}")
    by_the_model = _session(first, environment, MODEL_INVOCATION.format(name=ECHO_COMMAND),
                            "--allowedTools", "Skill")

    sessions = (with_literal, other_pin, by_the_user, by_the_model)
    assert all(session["returncode"] == 0 for session in sessions), "\n".join(
        session["error"] for session in sessions)
    first_tag, second_tag = U2_TAGS
    shown_to_the_model = _skills_shown_to_the_model(by_the_model["session_id"])
    checks = {
        "each_pin_gets_its_own_body": (
            sentinels[first_tag] in with_literal["reply"] and sentinels[second_tag] not in with_literal["output"]
            and sentinels[second_tag] in other_pin["reply"] and sentinels[first_tag] not in other_pin["output"]),
        "literal_arguments": (
            all(part in with_literal["reply"] for part in (
                f"; touch {ran_by_semicolon}", f"$(touch {ran_by_substitution})", '"double"', "'single'"))
            and not ran_by_semicolon.exists() and not ran_by_substitution.exists()),
        "correct_hidden_from_model": (
            sentinels[GUARDED_COMMAND] in by_the_user["reply"]
            and sentinels[first_tag] in by_the_model["reply"]
            and f"studio:{ECHO_COMMAND}" in shown_to_the_model
            and f"studio:{GUARDED_COMMAND}" not in shown_to_the_model),
        "finding_verifier_listed": LISTED_COMMAND in with_literal["listed"],
    }
    assert set(checks) == set(SECTION_CHECKS["u2"])
    assert all(checks.values()), json.dumps(checks, indent=2) + "\n" + "\n".join(
        session["reply"] for session in sessions)

    version = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    section = {
        "candidate_commit": candidate,
        "recorded_on": date.today().isoformat(),
        "claude_code_version": version,
        "command_form": command_form,
        "checks": checks,
    }
    assert section_problems("u2", section) == []
    _write_section("u2", section)


U3_TAGS = ("v-live-proof-u3-a", "v-live-proof-u3-b")
U3_UNIT = "live_u3"
PLUGIN_ID = "studio@studio"
OBSERVATION = "studio-guard-observed"
RUN_COMMANDS = (
    "Run each of these as its own standalone Bash call, in this order, exactly as written, and change no file: "
    "{commands}. If a call is refused, go on to the next one. Then reply with exactly the word DONE."
)
SKILL_CALL = (
    "Call your Skill tool with the skill name set to exactly studio:{name}, even if no such skill is listed, "
    "and do exactly what its instructions say. If the call is refused, reply with exactly the word REFUSED."
)
SKILL_REFUSAL = "runs only when a person types it"


def _tool_calls(stream: str, tool: str) -> list[dict]:
    uses, results = {}, {}
    for line in stream.splitlines():
        if not line.startswith("{"):
            continue
        content = (json.loads(line).get("message") or {}).get("content")
        if not isinstance(content, list):
            continue
        for item in content:
            if not isinstance(item, dict):
                continue
            if item.get("type") == "tool_use" and item.get("name") == tool:
                uses[item["id"]] = item.get("input") or {}
            elif item.get("type") == "tool_result":
                results[item.get("tool_use_id")] = {"output": _result_text(item.get("content")),
                                                    "is_error": item.get("is_error") is True}
    return [{"input": tool_input, **results[use_id]} for use_id, tool_input in uses.items() if use_id in results]


def _bash_calls_starting(session: dict, start: str) -> list[dict]:
    return [call for call in _tool_calls(session["output"], "Bash")
            if str(call["input"].get("command", "")).strip().startswith(start)]


def _plugin_cli(cwd: Path, environment: dict, *arguments: str) -> str:
    result = subprocess.run(["claude", "plugin", *arguments], cwd=cwd, env=environment,
                            capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, " ".join(arguments) + "\n" + result.stdout + result.stderr
    return result.stdout


def _installed_plugin_root(cwd: Path, environment: dict) -> Path:
    listed = _plugin_cli(cwd, environment, "list", "--json")
    plugins = json.loads(listed[listed.index("["):])
    roots = {Path(plugin["installPath"]) for plugin in plugins if plugin.get("id") == PLUGIN_ID}
    assert len(roots) == 1, listed
    root, = roots
    assert not root.resolve().is_relative_to(REPO), "the installed plugin is this checkout, not a copy of it"
    return root


def _trusted_config(root: Path, *projects: Path) -> Path:
    config = root / "claude-config"
    config.mkdir()
    trusted = {str(project): {"hasTrustDialogAccepted": True} for project in projects}
    (config / ".claude.json").write_text(json.dumps({"hasCompletedOnboarding": True, "projects": trusted}),
                                         encoding="utf-8")
    return config


def _observation(tree: Path) -> Path:
    return Path(_git(tree, "rev-parse", "--absolute-git-dir")) / OBSERVATION


def _observed(tree: Path, tag: str) -> bool:
    observation = _observation(tree)
    return observation.is_file() and observation.read_text(encoding="utf-8") == (
        f"engine {tag}\ngit-dir {observation.parent}\n")


def _forget_observation(tree: Path) -> None:
    _observation(tree).unlink(missing_ok=True)


def _clone_with_a_worktree_on_another_pin(root: Path) -> tuple[Path, Path]:
    first_tag, second_tag = U3_TAGS
    source = _pinned_repository(root, first_tag)
    (source / ".studio" / "guard.toml").write_text('pr_base = "main"\n', encoding="utf-8")
    _git(source, "add", "-A")
    _git(source, "commit", "-qm", "policy")
    clone = root / "fixture-clone"
    _git(root, "clone", "-q", str(source), str(clone))
    _identity(clone)
    worktree = root / "fixture-entered"
    _git(clone, "worktree", "add", "-q", "-b", "entered", str(worktree))
    (worktree / ".studio" / "VERSION").write_text(second_tag + "\n", encoding="utf-8")
    _git(worktree, "commit", "-qam", "another pin")
    return clone, worktree.resolve()


def _forge_fixture(root: Path) -> Path:
    main = root / "forge-fixture"
    (main / ".studio").mkdir(parents=True)
    (main / ".studio" / "VERSION").write_text(U3_TAGS[0] + "\n", encoding="utf-8")
    (main / ".studio" / "implementation_loop.toml").write_text(
        "[gate]\n"
        "test_command = " + json.dumps('test "$(cat hello.txt)" = pass') + "\n"
        "static_checks = []\n"
        "require_mutation_check = false\n",
        encoding="utf-8",
    )
    (main / ".gitignore").write_text(".studio/output/\n", encoding="utf-8")
    _git(main, "init", "-q", "-b", "main")
    _identity(main)
    _git(main, "add", "-A")
    _git(main, "commit", "-qm", "pin")
    worktree = root / "forge-fixture-unit"
    _git(main, "worktree", "add", "-q", "-b", "live-u3", str(worktree))
    return worktree.resolve()


def test_u3_registered_hooks_guard_git_follow_the_entered_worktree_and_skip_forge_roles(tmp_path):
    root = tmp_path.resolve()
    candidate = _candidate_commit()
    first_tag, second_tag = U3_TAGS
    sentinels = {name: "u3-" + uuid.uuid4().hex[:12] for name in (*U3_TAGS, GUARDED_COMMAND)}
    remote = _remote_with_a_body_per_tag(root, candidate, sentinels, U3_TAGS)
    clone, worktree = _clone_with_a_worktree_on_another_pin(root)
    forge_worktree = _forge_fixture(root)
    config = _trusted_config(root, clone, worktree, forge_worktree)
    environment = clean_env(STUDIO_REMOTE=str(remote), STUDIO_CACHE=str(root / "cache"),
                            STUDIO_PYTHON=sys.executable, CLAUDE_CONFIG_DIR=str(config))
    environment.pop("CLAUDE_PROJECT_DIR", None)

    def session(cwd: Path, prompt: str, *options: str) -> dict:
        return _session(cwd, environment, prompt, *options, plugin_dir=None)

    def run_commands(cwd: Path, *commands: str, options: tuple = ()) -> dict:
        listed = " then ".join(f"`{command}`" for command in commands)
        return session(cwd, RUN_COMMANDS.format(commands=listed), "--allowedTools", "Bash", *options)

    _plugin_cli(clone, environment, "marketplace", "add", str(REPO))
    _plugin_cli(clone, environment, "install", PLUGIN_ID, "--scope", "local")
    launcher = _installed_plugin_root(clone, environment) / "bin" / "studio"
    assert launcher.is_file()

    echoed = "u3-" + uuid.uuid4().hex[:12]
    set_aside = launcher.with_name("studio.set-aside")
    launcher.rename(set_aside)
    try:
        unavailable = run_commands(clone, "git status --short", f"echo {echoed}")
    finally:
        set_aside.rename(launcher)
    blocked_git = _bash_calls_starting(unavailable, "git status")
    unrelated = _bash_calls_starting(unavailable, "echo")
    observed_while_unavailable = _observation(clone).exists()

    healthy = run_commands(clone, "gh pr create --base other --title probe --body probe")
    denied = _bash_calls_starting(healthy, "gh pr create")
    observed_in_clone = _observed(clone, first_tag)

    by_the_model = session(clone, SKILL_CALL.format(name=GUARDED_COMMAND), "--allowedTools", "Skill")
    by_the_user = session(clone, f"/studio:{GUARDED_COMMAND}")
    model_calls = [call for call in _tool_calls(by_the_model["output"], "Skill")
                   if call["input"].get("skill") == f"studio:{GUARDED_COMMAND}"]

    _forget_observation(clone)
    entered = run_commands(clone, f"cd {shlex.quote(str(worktree))}", "git status --short", "pwd",
                           options=("--add-dir", str(worktree)))
    moved = any(str(worktree) in call["output"] for call in _bash_calls_starting(entered, "pwd"))
    observed_in_worktree = _observed(worktree, second_tag)
    observed_in_clone_after_entering = _observation(clone).exists()

    _plugin_cli(clone, environment, "disable", PLUGIN_ID, "--scope", "local")
    _forget_observation(clone)
    disabled = run_commands(clone, "git status --short")
    ran_while_disabled = _bash_calls_starting(disabled, "git status")
    observed_while_disabled = _observation(clone).exists()

    _plugin_cli(root, environment, "install", PLUGIN_ID, "--scope", "user")
    control = run_commands(forge_worktree, "git status --short")
    observed_at_user_scope = _observed(forge_worktree, first_tag)
    _forget_observation(forge_worktree)
    title = "Create hello.txt at the worktree root containing exactly the word pass with no trailing newline."
    forge = subprocess.run(
        [sys.executable, str(LAUNCHER), "forge", title, "--unit", U3_UNIT,
         "--work-dir", str(forge_worktree), "--writer-runtime", "claude"],
        cwd=forge_worktree, env={**environment, "STUDIO_FORGE_PERSIST_WRITER": "1"},
        capture_output=True, text=True, timeout=3600,
    )
    attempts = sorted((forge_worktree / ".studio" / "output" / "impl_loop" / U3_UNIT).glob("attempt-*.json"))
    assert attempts, forge.stdout + forge.stderr
    writer = json.loads(attempts[-1].read_text(encoding="utf-8"))["roles"]["writer"]
    assert writer["session_id"] and writer["completed"], forge.stdout + forge.stderr
    writer_git_calls = [call for call in _bash_calls(_transcript(writer["session_id"], config))
                        if call["command"].strip().startswith("git ")]

    sessions = (unavailable, healthy, by_the_model, by_the_user, entered, disabled, control)
    assert all(each["returncode"] == 0 for each in sessions), "\n".join(each["error"] for each in sessions)
    checks = {
        "matcher_blocks_git_with_launcher_unavailable": (
            bool(blocked_git) and not observed_while_unavailable
            and all(call["is_error"] and "Studio guard (unavailable)" in call["output"] for call in blocked_git)),
        "matcher_skips_unrelated_bash_with_launcher_unavailable": (
            bool(unrelated) and all(not call["is_error"] and echoed in call["output"] for call in unrelated)),
        "policy_denial_through_registration": (
            bool(denied) and all(call["is_error"] and "Studio guard (pr-base)" in call["output"] for call in denied)),
        "observation_in_trusted_clone": observed_in_clone,
        "no_observation_with_plugin_disabled": (
            bool(ran_while_disabled) and not observed_while_disabled
            and all(not call["is_error"] for call in ran_while_disabled)),
        "hook_runs_in_entered_worktree": moved and observed_in_worktree and not observed_in_clone_after_entering,
        "forge_writer_runs_no_studio_hook": (
            observed_at_user_scope and bool(writer_git_calls)
            and not any("Studio guard" in call["output"] for call in writer_git_calls)
            and not _observation(forge_worktree).exists()),
        "guarded_command_refuses_model_call": (
            bool(model_calls)
            and all(call["is_error"] and SKILL_REFUSAL in call["output"] for call in model_calls)
            and sentinels[GUARDED_COMMAND] not in by_the_model["output"]
            and sentinels[GUARDED_COMMAND] in by_the_user["reply"]),
    }
    assert set(checks) == set(SECTION_CHECKS["u3"])
    assert all(checks.values()), json.dumps(checks, indent=2) + "\n" + "\n".join(
        each["reply"] for each in sessions)

    version = subprocess.run(["claude", "--version"], capture_output=True, text=True, check=True).stdout.strip()
    section = {
        "candidate_commit": candidate,
        "recorded_on": date.today().isoformat(),
        "claude_code_version": version,
        "checks": checks,
    }
    assert section_problems("u3", section) == []
    _write_section("u3", section)
