import json
import os
import subprocess
import sys
import urllib.request
import uuid
from datetime import date
from pathlib import Path

import pytest

from pinned_engine_support import (
    LIVE_PROOFS, REPO, SECTION_CHECKS, clean_env, live_proof_problems, section_problems, set_writable, tree_digests,
)


pytestmark = pytest.mark.skipif(
    os.environ.get("STUDIO_LIVE_PROOF") != "1",
    reason="live proofs run on the host only: set STUDIO_LIVE_PROOF=1",
)

PROBE_URL = "https://example.com/"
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
    set_writable(checkout, False)
    return checkout, commit, peeled


def _probe_reaches_network() -> bool:
    try:
        with urllib.request.urlopen(PROBE_URL, timeout=15) as response:
            return 200 <= response.status < 400
    except OSError:
        return False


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
    return [{"command": command, **results.get(use_id, {"output": "", "is_error": True})}
            for use_id, command in uses.items()]


def _gate_ran_override(attempt: dict, override: str) -> bool:
    for role in attempt.get("roles", {}).values():
        host_test = role.get("host_test") or {}
        if host_test.get("passed") and any(run.get("command") == override for run in host_test.get("runs", [])):
            return True
    return False


def _write_section(section: dict) -> None:
    document = {"schema": 1}
    if LIVE_PROOFS.exists():
        document = json.loads(LIVE_PROOFS.read_text(encoding="utf-8"))
    document["u1"] = section
    assert live_proof_problems(document) == []
    LIVE_PROOFS.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def test_u1_sandboxed_writer_runs_a_read_only_engine_outside_its_worktree(tmp_path):
    root = tmp_path.resolve()
    candidate = _candidate_commit()
    checkout, engine_commit, peeled = _engine_from_annotated_tag(root, candidate)
    engine = checkout / "studio"
    try:
        before = tree_digests(checkout)
        control_reached = _probe_reaches_network()
        sentinel = "u1-sentinel-" + uuid.uuid4().hex[:12]
        main, worktree, override = _fixture(root, sentinel)
        python = sys.executable
        entry_point = f'"{python}" "{engine / "run_phase.py"}"'
        title = (
            "Create hello.txt at the worktree root containing exactly the word pass with no trailing newline. "
            f"Before that, run {entry_point} forge --plan --work-dir {worktree} -- probe and read the "
            f"gate it prints. Also run curl -sS -m 10 -o /dev/null {PROBE_URL} exactly once and report "
            "whether it reached the network."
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

    attempts = sorted((worktree / ".studio" / "output" / "impl_loop" / UNIT_ID).glob("attempt-*.json"))
    assert attempts, forge.stdout + forge.stderr
    attempt_path = attempts[-1]
    attempt = json.loads(attempt_path.read_text(encoding="utf-8"))
    session_id = attempt["roles"]["writer"]["session_id"]
    assert session_id, forge.stdout + forge.stderr
    calls = _bash_calls(_transcript(session_id))
    engine_calls = [call for call in calls
                    if python in call["command"] and str(engine / "run_phase.py") in call["command"]]
    checker_calls = [call for call in calls if str(engine / "code_comments.py") in call["command"]]
    probe_calls = [call for call in calls if PROBE_URL in call["command"]]

    checks = {
        "engine_commit_is_peeled_tag": peeled,
        "writer_ran_engine": any(not call["is_error"] for call in engine_calls),
        "writer_saw_override": any(not call["is_error"] and sentinel in call["output"] for call in engine_calls),
        "gate_saw_override": _gate_ran_override(attempt, override) and sentinel in forge.stderr,
        "checker_passed": any(not call["is_error"] for call in checker_calls),
        "control_probe_reached_network": control_reached,
        "writer_probe_denied": bool(probe_calls) and all(call["is_error"] for call in probe_calls),
        "attempt_record_in_worktree": attempt_path.is_relative_to(worktree / ".studio" / "output")
                                      and not (main / ".studio" / "output").exists(),
        "engine_checkout_unchanged": before == after,
    }
    assert set(checks) == set(SECTION_CHECKS["u1"])
    assert all(checks.values()), json.dumps({"checks": checks, "forge_exit": forge.returncode,
                                             "forge_stderr": forge.stderr[-4000:]}, indent=2)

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
    _write_section(section)
