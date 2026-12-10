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


def _transcript(session_id: str) -> Path:
    config = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude"))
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


def _remote_with_a_body_per_tag(root: Path, candidate: str, sentinels: dict) -> Path:
    work = root / "release"
    _git(root, "clone", "-q", str(REPO), str(work))
    _identity(work)
    _git(work, "checkout", "-q", "--detach", candidate)
    for tag in U2_TAGS:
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


def _session(cwd: Path, environment: dict, prompt: str, *options: str) -> dict:
    result = subprocess.run(
        ["claude", "-p", prompt, "--plugin-dir", str(PLUGIN), "--output-format", "stream-json", "--verbose",
         *options],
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
