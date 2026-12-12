import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

RUN_PHASE = str(Path(__file__).resolve().parents[1] / "run_phase.py")


PROVIDER = r'''
import json, os, sys, time, uuid
from pathlib import Path
name = Path(sys.argv[0]).name

def reply(prompt):
    with Path("calls.jsonl").open("a") as stream:
        stream.write(json.dumps([name, prompt]) + "\n")
    if "concurrent provider" in prompt:
        marker = Path("provider-" + str(os.getpid()))
        marker.touch()
        deadline = time.monotonic() + 10
        while len(list(Path.cwd().glob("provider-*"))) < 2:
            if time.monotonic() >= deadline:
                raise RuntimeError("Second provider did not start")
            time.sleep(0.01)
        return marker.name
    if "Advocate output for this review:" in prompt:
        assert "From the advocate:" in prompt
        return "Revise.\nVERDICT: REJECTED" if "reject this pass" in prompt else "Reviewed.\nVERDICT: APPROVED"
    return "From the advocate: " + name

def send(data):
    print(json.dumps(data), flush=True)

if name == "claude":
    args = sys.argv
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert "Bash" not in args[args.index("--tools") + 1]
    init, turn = map(json.loads, sys.stdin.readlines())
    sid = turn["session_id"]
    if os.environ.get("RATE_LIMIT"):
        send({"type": "assistant", "session_id": sid, "parent_tool_use_id": None, "error": "rate_limit"})
        if os.environ.get("REPORT_USAGE"):
            send({"type": "result", "session_id": sid, "subtype": "error_during_execution", "is_error": True,
                  "usage": {"input_tokens": 17, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 5,
                            "output_tokens": 11}})
        sys.exit(1)
    send({"type": "result", "session_id": sid, "subtype": "success", "is_error": False,
          **({"usage": {"input_tokens": 7, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 5,
                        "output_tokens": 11}} if os.environ.get("REPORT_USAGE") else {}),
          "structured_output": {"markdown": reply(turn["message"]["content"])}})
else:
    thread = str(uuid.uuid4())
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("id") == 1:
            send({"id": 1, "result": {}})
        if msg.get("id") == 2:
            assert msg["params"]["sandbox"] == "read-only"
            assert "config" not in msg["params"]
            send({"id": 2, "result": {"thread": {"id": thread}, "model": "test-model"}})
        if msg.get("id") == 3:
            body = reply(msg["params"]["input"][0]["text"])
            def usage(turn, input_tokens, cached, output):
                send({"method": "thread/tokenUsage/updated", "params": {"threadId": thread, "turnId": turn,
                      "tokenUsage": {"total": {"inputTokens": input_tokens, "cachedInputTokens": cached,
                                               "outputTokens": output},
                                     "last": {"inputTokens": 1, "cachedInputTokens": 0, "outputTokens": 1}}}})
            if os.environ.get("REPORT_USAGE"):
                usage("turn", 9, 6, 2)
                usage("turn", 21, 8, 13)
            send({"id": 3, "result": {"turn": {"id": "turn"}}})
            if os.environ.get("REPORT_USAGE"):
                usage("unrelated", 99, 88, 77)
            send({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn",
                  "item": {"type": "agentMessage", "text": json.dumps({"markdown": body})}}})
            send({"method": "turn/completed", "params": {"threadId": thread, "turn": {"id": "turn", "status": "completed"}}})
'''


@pytest.fixture
def project(pinned_project, monkeypatch):
    binaries = pinned_project / "bin"
    binaries.mkdir()
    for runtime in ("codex", "claude"):
        path = binaries / runtime
        path.write_text(f"#!{sys.executable}\n" + PROVIDER)
        path.chmod(0o755)
    monkeypatch.setenv("PATH", str(binaries) + os.pathsep + os.environ["PATH"])
    return pinned_project


def cli(*args, prompt=None, check=True, timeout=20):
    return subprocess.run([sys.executable, RUN_PHASE, *args],
                          input=prompt, capture_output=True, text=True, check=check, timeout=timeout)


def prepare(author, phase, *args):
    result = cli("prepare", "--phase", phase, "--text", "Test independent review", "--runtime", author,
                 "--skip-cleanup", "--json", *args)
    return Path(json.loads(result.stdout.splitlines()[-1])["run_dir"])


def role(directory, filename, prompt="Write the role output.", check=True):
    return cli("debate-role", "--run-dir", directory, "--output", filename, prompt=prompt, check=check)


def attempts(directory):
    ledger = directory / ".roles/attempts.jsonl"
    return [json.loads(line) for line in ledger.read_text().splitlines()]


@pytest.mark.parametrize(("runtime", "report", "fail", "expected"), [
    ("claude", True, False, (14, 5, 11)),
    ("codex", True, False, (21, 8, 13)),
    ("claude", True, True, (24, 5, 11)),
    ("claude", False, True, None),
    ("claude", False, False, None),
    ("codex", False, False, None),
])
def test_role_attempt_usage(project, monkeypatch, runtime, report, fail, expected):
    if report:
        monkeypatch.setenv("REPORT_USAGE", "1")
    if fail:
        monkeypatch.setenv("RATE_LIMIT", "1")
    directory = prepare(runtime, "tech")
    name = "advocate_1.md"
    result = role(directory, name, check=False)
    assert (result.returncode != 0) == fail
    assert (directory / name).exists() == (not fail)
    started, ended = attempts(directory)
    identity = {"artifact": name, "attempt": started["attempt"]}
    assert started["attempt"]
    assert started == {**identity, "event": "started"}
    usage = dict(zip(("input_tokens", "cached_input_tokens", "output_tokens"), expected)) if expected else None
    assert ended == {**identity, "event": "ended", "outcome": "failed" if fail else "ok", "usage": usage}


def test_concurrent_role_attempts(project):
    directory = prepare("claude", "tech")
    name = "advocate_1.md"
    with ThreadPoolExecutor(max_workers=2) as workers:
        calls = [workers.submit(role, directory, name, "concurrent provider") for _ in range(2)]
        for call in calls:
            call.result()
    events = attempts(directory)
    assert [entry["event"] for entry in events] == ["started", "started", "ended", "ended"]
    started = {entry["attempt"] for entry in events[:2]}
    assert len(started) == 2
    assert {entry["attempt"] for entry in events[2:]} == started
    assert all(entry["artifact"] == name for entry in events)
    assert all(entry["outcome"] == "ok" for entry in events[2:])
    assert list(directory.glob("advocate*.md")) == [directory / name]
    record = json.loads((directory / ".roles" / (name + ".json")).read_text())
    assert (directory / name).read_text() == record["body"]
    assert (project / record["body"].strip()).is_file()
    role(directory, name)
    assert attempts(directory) == events


@pytest.mark.parametrize(("author", "reviewer"), [("claude", "codex"), ("codex", "claude")])
def test_installed_spec_debate_rejection_revision_and_finalize(project, author, reviewer):
    directory = prepare(author, "tech")
    assert "debate-role" in (directory / "instructions.md").read_text()
    role(directory, "advocate_1.md")
    role(directory, "contrarian_1.md", "reject this pass")
    rejection = (directory / "contrarian_1.md").read_text()
    assert "VERDICT: REJECTED" in rejection
    role(directory, "advocate_2.md", "Revise in response to " + rejection)
    role(directory, "contrarian_2.md")
    role(directory, "contrarian_2.md")
    calls = [json.loads(line) for line in (project / "calls.jsonl").read_text().splitlines()]
    assert [name for name, _ in calls] == [author, reviewer, author, reviewer]
    assert (directory / "advocate_2.md").read_text() in calls[-1][1]
    pull_request = "https://github.com/example/game/pull/42"
    handoff = f"{pull_request}\nReview this draft PR."
    (directory / "summary.md").write_text(f"Revised proposal accepted.\n\n## Hand-off\n{handoff}\n")
    result = cli("finalize", "--run-id", directory.name, "--handoff", "note", "--verdict", "APPROVED")
    meta = json.loads((directory / "run.json").read_text())
    assert meta["iterations_run"] == 2
    assert meta["handoff"] == {"kind": "note", "text": handoff}
    assert result.stdout.count(pull_request) == 1
    assert result.stdout.count("Review this draft PR.") == 1
    assert "/spec" not in result.stdout


def test_limited_reviewer_can_resume_and_a_changed_artifact_cannot_finalize(project, monkeypatch):
    directory = prepare("codex", "market")
    assert "Missing provider record" in role(directory, "contrarian_1.md", check=False).stderr
    role(directory, "advocate_1.md")
    monkeypatch.setenv("RATE_LIMIT", "1")
    result = role(directory, "contrarian_1.md", check=False)
    assert result.returncode and "rate_limit" in result.stderr
    assert not (directory / "contrarian_1.md").exists()
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")
    (directory / "contrarian_1.md").write_text("Local review")
    assert "Missing provider record" in cli("finalize", "--run-id", directory.name, "--handoff", "note", check=False).stderr
    (directory / "contrarian_1.md").unlink()
    monkeypatch.delenv("RATE_LIMIT")
    role(directory, "contrarian_1.md")
    (directory / "advocate_1.md").write_text("A new proposal")
    assert "differs from its provider record" in cli("finalize", "--run-id", directory.name, "--handoff", "note", check=False).stderr
    assert json.loads((directory / "run.json").read_text())["status"] == "PENDING"


@pytest.mark.parametrize("scoped", [True, False])
def test_studio_integrator_and_polish_use_the_reviewer(project, scoped):
    flags = [] if scoped else ["--no-scopes"]
    directory = prepare("claude", "studio", *flags)
    invited = json.loads((directory / "run.json").read_text())["studio_roles"]["invited"][0]
    for suffix in (["S1-01", "S2-01"] if scoped else ["01"]):
        for stance in ("advocate", "contrarian"):
            role(directory, f"{stance}--{invited}--{suffix}.md")
    if scoped:
        name = "polish--consolidated--S3-01.md"
        role(directory, name)
        assert json.loads((directory / ".roles" / (name + ".json")).read_text())["runtime"] == "codex"
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")
    integrator = directory / "integrator.md"
    integrator.write_text("Local synthesis")
    assert "integrator-advocate_1.md" in cli("finalize", "--run-id", directory.name, "--handoff", "note", check=False).stderr
    parts = []
    for stance in ("advocate", "contrarian"):
        name = f"integrator-{stance}_1.md"
        role(directory, name)
        parts.append((directory / name).read_text())
    integrator.write_text("\n".join(parts) + "\n### Integrated Plan\nUse the reviewed proposal.")
    cli("finalize", "--run-id", directory.name, "--handoff", "note")

def test_question_mode_reviews_and_pre_routing_runs(project):
    directory = prepare("claude", "studio", "--no-scopes", "--mode", "questions")
    meta = json.loads((directory / "run.json").read_text())
    invited = meta["studio_roles"]["invited"][0]
    for stance in ("advocate", "contrarian"):
        role(directory, f"{stance}--{invited}--01.md")
    (directory / "summary.md").write_text("Question set\n\n## Hand-off\nReview the plan.\n")
    (directory / "integrator.md").write_text("Consolidated questions")
    cli("finalize", "--run-id", directory.name, "--handoff", "note")
    assert "after finalization" in role(directory, f"advocate--{invited}--02.md", check=False).stderr
    del meta["advocate_runtime"]
    (directory / "run.json").write_text(json.dumps(meta))
    shutil.rmtree(directory / ".roles")
    cli("finalize", "--run-id", directory.name, "--handoff", "note")


def test_copied_execution_records_cannot_cover_a_new_iteration(project):
    directory = prepare("codex", "tech")
    for stance in ("advocate", "contrarian"):
        first = stance + "_1.md"
        second = stance + "_2.md"
        role(directory, first)
        shutil.copyfile(directory / first, directory / second)
        records = directory / ".roles"
        shutil.copyfile(records / (first + ".json"), records / (second + ".json"))
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")
    result = cli("finalize", "--run-id", directory.name, "--handoff", "note", check=False)
    assert result.returncode and "execution record for advocate_2.md" in result.stderr

@pytest.mark.skipif(os.environ.get("STUDIO_LIVE_DEBATE") != "1", reason="requires both signed-in CLIs")
@pytest.mark.parametrize("author", ["claude", "codex"])
def test_live_debate(pinned_project, author):
    directory = prepare(author, "tech", "--no-scopes")
    for stance, prompt in (("advocate", "Propose a formula to convert seconds to milliseconds. Give one example."),
                          ("contrarian", "Check the supplied formula and example and give your verdict.")):
        cli("debate-role", "--run-dir", directory, "--output", stance + "_1.md", prompt=prompt, timeout=240)
    (directory / "summary.md").write_text("Both role sessions completed the conversion exercise.\n\n## Hand-off\nReview the plan.\n")
    cli("finalize", "--run-id", directory.name, "--handoff", "note")
    records = [json.loads((directory / ".roles" / (stance + "_1.md.json")).read_text())
               for stance in ("advocate", "contrarian")]
    assert [r["runtime"] for r in records] == [author, "claude" if author == "codex" else "codex"]
    assert records[0]["session_id"] != records[1]["session_id"]
