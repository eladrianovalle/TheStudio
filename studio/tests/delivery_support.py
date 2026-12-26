import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

STUDIO = Path(__file__).resolve().parents[1]
UNIT_ID = "demo_unit"
CRITERION = "Doubles a number."
SPEC_PATH = ".studio/specs/demo.md"
DELIVERIES = f".studio/deliveries/{UNIT_ID}"
BASE_APP = "def double(number):\n    return number\n"
BUILT_APP = "def double(number):\n    return number * 2\n"
RED_ON_BASE_TEST = "from app import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
GATE_FROM_THE_ENVIRONMENT = 'eval "${FORGE_GATE:-true}"'
ONLY_THE_HOST_PASSES = '[ -n "$STUDIO_FORGE_PYTHON" ]'
STOPPED = "/motora:forge stopped. Fix the cause above, then start the unit again:\n"

ROLE_LOGIC = r'''
import json, os, pathlib, re, subprocess


def respond(prompt, session):
    script = json.loads(pathlib.Path(os.environ["STAND_IN_SCRIPT"]).read_text())
    stage = "writer" if "You are the WRITER" in prompt else "editor"
    with open(os.environ["STAND_IN_LOG"], "a") as log:
        log.write(stage + "\n")
    plan = script.get(stage, {})
    if plan.get("fail"):
        raise SystemExit(3)
    changes = []
    for path, content in plan.get("files", {}).items():
        target = pathlib.Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists() or target.read_text() != content:
            target.write_text(content)
            changes.append(path)
    frames = re.findall(r"frame at \d+ ms: (\S+)", prompt)

    def fill(text):
        return (text.replace("{session}", session).replace("{cwd}", os.getcwd())
                .replace("{frame}", frames[0] if frames else "no frame"))

    handoff = {"unit_id": script["unit_id"], "stage": stage, "files_touched": changes,
               "tests": {"command": "true", "passed": True, "exit_code": 0}}
    if stage == "writer":
        sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        handoff.update(base_sha=sha, writer_sha=sha, mvi_claimed=True,
                       mutation_check={"performed": False, "reason": "not_configured"})
        handoff.update(plan.get("handoff", {}))
    else:
        handoff.update(edits="Reviewed", mvi_verdict=True, reverted=False, committed=False, criteria_verdicts=[
            {"criterion": criterion, "verdict": "pass", "evidence": fill(plan.get("evidence", "Read the code."))}
            for criterion in script["criteria"]])
        handoff.update(plan.get("handoff", {}))
        if "concerns" in plan:
            handoff["unresolved_concerns"] = [
                {**concern, "concern": fill(concern["concern"])} for concern in plan["concerns"]]
        if plan.get("vouch"):
            marker = "Load-only test: "
            offered = [json.JSONDecoder().raw_decode(line[len(marker):])[0]
                       for line in prompt.splitlines() if line.startswith(marker)]
            handoff["load_failure_vouches"] = [
                {**case, "verdict": "vouched", "behavior": "triple() multiplies its argument by three",
                 "wrong_result_rejected": "triple(2) returning 2 fails the equality assert"}
                for case in offered]
    return {"handoff": handoff, "changes": changes}
'''

CLAUDE_STAND_IN = r'''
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
                  "permission_denials": [],
                  "structured_output": role_logic.respond(turn["message"]["content"], session)}))
'''

CODEX_STAND_IN = r'''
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
        reply = json.dumps(role_logic.respond(message["params"]["input"][0]["text"], thread))
        send({"id": 3, "result": {"turn": {"id": "turn"}}})
        send({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn",
              "item": {"type": "agentMessage", "text": reply}}})
        send({"method": "turn/completed", "params": {"threadId": thread, "turn": {"id": "turn", "status": "completed"}}})
'''

NODE_THAT_KILLS_FORGE_AFTER_THE_HOST = '''#!/bin/sh
"{node}" "$@"
code=$?
if [ -n "$KILL_FORGE_AFTER_THE_HOST" ]; then kill -9 $PPID; fi
exit $code
'''

CHECK_KILLED_BEFORE_THE_MARKER_IS_FINISHED = '''
import os, signal, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import impl_loop


def die(*arguments):
    os.kill(os.getpid(), signal.SIGKILL)


impl_loop._finish_marker = die
impl_loop.check_loop(Path(sys.argv[2]))
'''


def run(cwd, *arguments, **options):
    return subprocess.run([str(argument) for argument in arguments], cwd=cwd, capture_output=True, text=True,
                          **options)


def git(repo, *arguments):
    completed = run(repo, "git", *arguments)
    assert completed.returncode == 0, completed.stderr
    return completed.stdout.strip()


def spec_text(criteria):
    listed = "".join(f"- [ ] {criterion}\n" for criterion in criteria)
    return f"---\nstatus: approved\n---\n## Build Plan\n### 1. `{UNIT_ID}` — Double a number\n{listed}"


class Project:
    def __init__(self, root, criteria=(CRITERION,), test_command=GATE_FROM_THE_ENVIRONMENT, extra_config=""):
        self.repo = root / "repo"
        self.repo.mkdir()
        self.criteria = list(criteria)
        self.script_path = root / "stand-in-script.json"
        self.launch_log = root / "stand-in-launches.txt"
        self.launch_log.write_text("")
        git(self.repo, "init", "-b", "main")
        git(self.repo, "config", "user.email", "studio@example.test")
        git(self.repo, "config", "user.name", "Studio")
        self.config_text = (
            f"[gate]\ntest_command = {json.dumps(test_command)}\n" + extra_config +
            '\n[gate.replay.pytest]\nfiles = ["tests/test_*.py"]\n'
            f"argv = {json.dumps([sys.executable, '-m', 'pytest'])}\n"
        )
        self.write(".studio/implementation_loop.toml", self.config_text)
        self.write(SPEC_PATH, spec_text(self.criteria))
        self.write(".gitignore", "__pycache__/\n.studio/output/\n")
        self.write("conftest.py", "")
        self.write("app.py", BASE_APP)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "fixture")
        git(self.repo, "switch", "-qc", f"impl/{UNIT_ID}")
        self.base = self.head()
        self.script(writer={"files": {"app.py": BUILT_APP}})

    def write(self, path, content):
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)

    def script(self, writer=None, editor=None, criteria=None):
        self.script_path.write_text(json.dumps({
            "unit_id": UNIT_ID,
            "criteria": self.criteria if criteria is None else criteria,
            "writer": writer or {},
            "editor": editor or {},
        }))

    def environment(self, **extra):
        dropped = {"STUDIO_ARTIFACT_ROOT", "STUDIO_PROJECT_ROOT", "STUDIO_FORGE_PYTHON", "CODEX_THREAD_ID",
                   "CODEX_SESSION_ID", "CLAUDECODE", "FORGE_GATE", "KILL_FORGE_AFTER_THE_HOST"}
        kept = {name: value for name, value in os.environ.items() if name not in dropped}
        return {**kept, "STAND_IN_SCRIPT": str(self.script_path), "STAND_IN_LOG": str(self.launch_log), **extra}

    def forge(self, *arguments, spec="demo", **environment):
        return run(self.repo, sys.executable, STUDIO / "run_phase.py", "forge", "--spec", spec,
                   "--runtime", "claude", *arguments, env=self.environment(**environment))

    def deliver_without_the_final_check(self, **environment):
        killed = self.forge(KILL_FORGE_AFTER_THE_HOST="1", **environment)
        assert killed.returncode == -9, killed.stdout + killed.stderr
        assert self.loop_record()["checked_at"] is None
        return self.attempt(self.loop_record()["attempt"])

    def check(self, **environment):
        return run(self.repo, sys.executable, STUDIO / "impl_loop.py", "--check", "--work-dir", self.repo,
                   env=self.environment(**environment))

    def head(self, revision="HEAD"):
        return git(self.repo, "rev-parse", revision)

    def subjects(self, revisions=None):
        return git(self.repo, "log", "--format=%s", revisions or f"{self.base}..HEAD").splitlines()

    def loop_record_path(self):
        return self.repo / ".git" / "studio-forge.json"

    def lock_path(self):
        return self.repo / ".git" / "studio-forge.lock"

    def loop_record(self):
        return json.loads(self.loop_record_path().read_text())

    def attempt(self, attempt):
        path = self.repo / ".studio" / "output" / "impl_loop" / UNIT_ID / f"attempt-{attempt}.json"
        return json.loads(path.read_text())

    def record_files(self, revision="HEAD"):
        listed = run(self.repo, "git", "ls-tree", "-r", "--name-only", revision, "--", ".studio/deliveries/")
        return [path for path in listed.stdout.splitlines() if path]

    def record_bytes(self, attempt, revision="HEAD"):
        shown = subprocess.run(["git", "show", f"{revision}:{DELIVERIES}/{attempt}.json"], cwd=self.repo,
                               capture_output=True, check=True)
        return shown.stdout

    def record(self, attempt, revision="HEAD"):
        return json.loads(self.record_bytes(attempt, revision))

    def only_record(self):
        files = self.record_files()
        assert len(files) == 1, files
        return self.record(Path(files[0]).stem)

    def status(self):
        return run(self.repo, "git", "status", "--porcelain", "--untracked-files=all").stdout.splitlines()

    def launches(self):
        return self.launch_log.read_text().split()


def state_of(completed):
    return json.loads(completed.stdout)


def restart_lines(completed):
    assert STOPPED in completed.stderr, completed.stderr
    return completed.stderr.split(STOPPED, 1)[1].strip().splitlines()


def check_report(output):
    reports = [line for line in output.splitlines() if line.startswith('{"clean":')]
    assert len(reports) == 1, output
    return json.loads(reports[0])


def install_stand_ins(tmp_path, monkeypatch):
    node = shutil.which("node")
    if not node:
        pytest.skip("portable Forge requires Node")
    binaries = tmp_path / "bin"
    binaries.mkdir()
    (binaries / "git").symlink_to(shutil.which("git"))
    (binaries / "node").write_text(NODE_THAT_KILLS_FORGE_AFTER_THE_HOST.format(node=node))
    (binaries / "node").chmod(0o755)
    (binaries / "role_logic.py").write_text(ROLE_LOGIC)
    for name, stand_in in (("claude", CLAUDE_STAND_IN), ("codex", CODEX_STAND_IN)):
        executable = binaries / name
        executable.write_text(f"#!{sys.executable}\n" + stand_in)
        executable.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binaries}{os.pathsep}/usr/bin{os.pathsep}/bin")
    return binaries
