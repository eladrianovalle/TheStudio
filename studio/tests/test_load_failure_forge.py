import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

STUDIO = Path(__file__).resolve().parents[1]
UNIT_ID = "demo_unit"
APP_WITH_DOUBLE = "VALUE = 1\n\n\ndef double(number):\n    return number * 2\n"
LOADING_TEST = "from app import double\n\n\ndef test_double():\n    assert double(2) == 4\n"

ROLE_LOGIC = r'''
import json, os, pathlib, subprocess

APP_WITH_DOUBLE = __APP__
LOADING_TEST = __TEST__
MARKER = "Load-only test: "


def git(*arguments):
    return subprocess.check_output(["git", *arguments], text=True).strip()


def offered_cases(prompt):
    cases = []
    for line in prompt.splitlines():
        if line.startswith(MARKER):
            cases.append(json.JSONDecoder().raw_decode(line[len(MARKER):])[0])
    return cases


def respond(prompt):
    tests = {"command": "true", "passed": True, "exit_code": 0}
    handoff = {"unit_id": "demo_unit", "files_touched": [], "tests": tests}
    if "You are the WRITER" in prompt:
        pathlib.Path("app.py").write_text(APP_WITH_DOUBLE)
        pathlib.Path("tests").mkdir(exist_ok=True)
        pathlib.Path("tests/test_double.py").write_text(LOADING_TEST)
        paths = ["app.py", "tests/test_double.py"]
        sha = git("rev-parse", "HEAD")
        handoff.update(stage="writer", base_sha=sha, writer_sha=sha, mvi_claimed=True, files_touched=paths,
                       mutation_check={"performed": False, "reason": "not_configured"})
        return {"handoff": handoff, "changes": list(paths)}
    with open(os.environ["EDITOR_PROMPT_LOG"], "w") as log:
        log.write(prompt)
    handoff.update(stage="editor", edits="Reviewed", mvi_verdict=True, reverted=False, committed=False,
                   criteria_verdicts=[{"criterion": "Doubles a number.", "verdict": "pass", "evidence": "Ran it."}])
    mode = os.environ["EDITOR_VOUCH_MODE"]
    cases = offered_cases(prompt)
    if mode == "vouched":
        handoff["load_failure_vouches"] = [
            {**case, "verdict": "vouched", "behavior": "double() doubles its argument",
             "wrong_result_rejected": "double(2) returning 2 fails `assert double(2) == 4`"}
            for case in cases
        ]
    if mode == "declined":
        handoff["load_failure_vouches"] = [{**case, "verdict": "not_vouched"} for case in cases]
    return {"handoff": handoff, "changes": []}
'''

CLAUDE_STUB = r'''
import json, pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import role_logic

arguments = sys.argv[1:]
_, turn = map(json.loads, sys.stdin.readlines())
session = turn["session_id"]
model = arguments[arguments.index("--model") + 1] if "--model" in arguments else "claude-default"
print(json.dumps({"session_id": session, "type": "assistant", "parent_tool_use_id": None,
                  "message": {"role": "assistant", "model": model, "content": []}}))
print(json.dumps({"session_id": session, "type": "result", "subtype": "success", "is_error": False,
                  "permission_denials": [], "structured_output": role_logic.respond(turn["message"]["content"])}))
'''

CODEX_STUB = r'''
import json, pathlib, sys, uuid
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import role_logic


def send(message):
    print(json.dumps(message), flush=True)


thread = str(uuid.uuid4())
for line in sys.stdin:
    message = json.loads(line)
    if message.get("id") == 1:
        send({"id": 1, "result": {}})
    if message.get("id") == 2:
        send({"id": 2, "result": {"thread": {"id": thread}, "model": message["params"]["model"]}})
    if message.get("id") == 3:
        reply = json.dumps(role_logic.respond(message["params"]["input"][0]["text"]))
        send({"id": 3, "result": {"turn": {"id": "turn"}}})
        send({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn",
              "item": {"type": "agentMessage", "text": reply}}})
        send({"method": "turn/completed", "params": {"threadId": thread, "turn": {"id": "turn", "status": "completed"}}})
'''


def run(cwd, *arguments, **options):
    return subprocess.run(arguments, cwd=cwd, capture_output=True, text=True, **options)


@pytest.fixture
def project(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    run(repo, "git", "init", "-b", "main", check=True)
    run(repo, "git", "config", "user.email", "studio@example.test", check=True)
    run(repo, "git", "config", "user.name", "Studio", check=True)
    config = repo / ".studio"
    (config / "specs").mkdir(parents=True)
    (config / "implementation_loop.toml").write_text(
        '[gate]\ntest_command = "true"\n\n[gate.replay.pytest]\nfiles = ["tests/test_*.py"]\n'
        f"argv = {json.dumps([sys.executable, '-m', 'pytest'])}\n"
    )
    (config / "specs" / "demo.md").write_text(
        "---\nstatus: approved\n---\n## Build Plan\n"
        f"### 1. `{UNIT_ID}` — Double a number\n- [ ] Doubles a number.\n"
    )
    (repo / ".gitignore").write_text("__pycache__/\n.studio/output/\n")
    (repo / "conftest.py").write_text("")
    (repo / "app.py").write_text("VALUE = 1\n")
    run(repo, "git", "add", ".", check=True)
    run(repo, "git", "commit", "-qm", "fixture", check=True)
    return repo


@pytest.fixture
def stub_clis(tmp_path, monkeypatch):
    if not shutil.which("node"):
        pytest.skip("portable Forge requires Node")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    for name in ("git", "node"):
        (binaries / name).symlink_to(shutil.which(name))
    logic = ROLE_LOGIC.replace("__APP__", repr(APP_WITH_DOUBLE)).replace("__TEST__", repr(LOADING_TEST))
    (binaries / "role_logic.py").write_text(logic)
    for name, stub in (("claude", CLAUDE_STUB), ("codex", CODEX_STUB)):
        executable = binaries / name
        executable.write_text(f"#!{sys.executable}\n" + stub)
        executable.chmod(0o755)
    prompt_log = tmp_path / "editor-prompt.txt"
    monkeypatch.setenv("PATH", str(binaries))
    monkeypatch.setenv("EDITOR_PROMPT_LOG", str(prompt_log))
    return prompt_log


def forge(repo, writer_runtime, entry=STUDIO / "run_phase.py"):
    dropped = {"STUDIO_ARTIFACT_ROOT", "CODEX_THREAD_ID", "CODEX_SESSION_ID", "CLAUDECODE"}
    environment = {name: value for name, value in os.environ.items() if name not in dropped}
    return run(repo, sys.executable, str(entry), "forge", "--spec", "demo",
               "--runtime", writer_runtime, env=environment)


def loop_record(repo):
    return repo / ".git" / "studio-forge.json"


def editor_handoff(repo):
    path = repo / ".studio" / "output" / "impl_loop" / UNIT_ID / f"impl--{UNIT_ID}--editor.json"
    return json.loads(path.read_text())


@pytest.mark.parametrize("writer_runtime", ["claude", "codex"])
def test_a_forge_run_shows_the_editor_the_replayed_text_and_its_vouch_clears_the_unit(
        project, stub_clis, monkeypatch, writer_runtime, unsuspended_engine):
    monkeypatch.setenv("EDITOR_VOUCH_MODE", "vouched")

    finished = forge(project, writer_runtime, unsuspended_engine)

    assert finished.returncode == 0, finished.stdout + finished.stderr
    prompt = stub_clis.read_text()
    blob = run(project, "git", "rev-parse", "HEAD:tests/test_double.py").stdout.strip()
    case = {"file": "tests/test_double.py", "pinned_blob": blob, "runner": "pytest",
            "classname": "tests.test_double", "name": "test_double"}
    assert f"Load-only test: {json.dumps(case, separators=(',', ':'))} could not load on base (collection): " in prompt
    assert (
        f"----- pinned text of tests/test_double.py at blob {blob} -----\n{LOADING_TEST}\n"
        "----- end of pinned text -----"
    ) in prompt
    assert editor_handoff(project)["load_failure_vouches"] == [{
        **case, "verdict": "vouched", "behavior": "double() doubles its argument",
        "wrong_result_rejected": "double(2) returning 2 fails `assert double(2) == 4`",
    }]
    assert not loop_record(project).exists()
    assert not (project / ".git" / "studio-forge.lock").exists()


@pytest.mark.parametrize("mode", ["declined", "silent"])
def test_a_forge_run_whose_editor_does_not_vouch_is_held_by_the_final_check(project, stub_clis, monkeypatch, mode):
    monkeypatch.setenv("EDITOR_VOUCH_MODE", mode)

    finished = forge(project, "claude")

    assert finished.returncode == 1, finished.stdout + finished.stderr
    assert "load-failure-not-vouched: these new tests could not load on " in finished.stderr
    assert "  tests/test_double.py: tests.test_double::test_double (" in finished.stderr
    record = json.loads(loop_record(project).read_text())
    assert [problem.split(":", 1)[0] for problem in record["problems"]] == ["load-failure-not-vouched"]
    attestation = record["editor_attestation"]
    state = json.loads(finished.stdout)
    assert attestation["attempt"] == state["attempt"]
    assert attestation["unit_id"] == UNIT_ID
    assert attestation["disposition"] == "unchanged"
    assert run(project, "git", "log", "-1", "--format=%s").stdout.strip() == f"delivery: {UNIT_ID}"
    assert attestation["delivered_sha"] == run(project, "git", "rev-parse", "HEAD^").stdout.strip()
    assert [entry["name"] for entry in attestation["offered"]] == ["test_double"]
