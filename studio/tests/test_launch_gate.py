import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest

import run_phase_roles
from test_debate import RUN_PHASE, attempts, cli, prepare, role

PROVIDER = r'''
import json, os, sys, time, uuid
from pathlib import Path
name = Path(sys.argv[0]).name

def reply(prompt):
    with Path("calls.jsonl").open("a") as stream:
        stream.write(json.dumps([name, prompt]) + "\n")
    if "PARALLEL" in prompt:
        marker = Path("parallel-" + str(os.getpid()))
        marker.touch()
        deadline = time.monotonic() + 10
        while len(list(Path.cwd().glob("parallel-*"))) < 2:
            if time.monotonic() >= deadline:
                raise RuntimeError("The parallel peer did not start")
            time.sleep(0.01)
    body = "Role output from " + name + ".\n"
    if "Advocate output for this review:" not in prompt:
        for line in prompt.splitlines():
            if line.startswith("RAISE "):
                priority, question = line[len("RAISE "):].split(" ", 1)
                body += "> **DECISION [" + priority + "]:** " + question + "\n> **Unblocks:** The next agent\n\n"
    return body + "VERDICT: APPROVED\n"

def send(data):
    print(json.dumps(data), flush=True)

if name == "claude":
    init, turn = map(json.loads, sys.stdin.readlines())
    sid = turn["session_id"]
    if os.environ.get("RATE_LIMIT"):
        send({"type": "assistant", "session_id": sid, "parent_tool_use_id": None, "error": "rate_limit"})
        sys.exit(1)
    send({"type": "result", "session_id": sid, "subtype": "success", "is_error": False,
          "structured_output": {"markdown": reply(turn["message"]["content"])}})
else:
    thread = str(uuid.uuid4())
    for line in sys.stdin:
        msg = json.loads(line)
        if msg.get("id") == 1:
            send({"id": 1, "result": {}})
        if msg.get("id") == 2:
            send({"id": 2, "result": {"thread": {"id": thread}, "model": "test-model"}})
        if msg.get("id") == 3:
            body = reply(msg["params"]["input"][0]["text"])
            send({"id": 3, "result": {"turn": {"id": "turn"}}})
            send({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn",
                  "item": {"type": "agentMessage", "text": json.dumps({"markdown": body})}}})
            send({"method": "turn/completed", "params": {"threadId": thread, "turn": {"id": "turn", "status": "completed"}}})
'''

RETIRED_PHRASES = (
    "Log P2s only",
    "do not pause",
    "State your assumption and continue",
    "state your assumption and proceed",
    "MUST surface at least 1 decision point",
)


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


def provider_calls(project):
    calls_path = project / "calls.jsonl"
    if not calls_path.is_file():
        return []
    return calls_path.read_text().splitlines()


def run_files(directory):
    files = {}
    for path in directory.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix == ".lock":
            assert path.read_bytes() == b""
            continue
        files[path.relative_to(directory).as_posix()] = path.read_bytes()
    return files


def mark_attempt(directory, artifact, event, attempt=None, outcome=None):
    records = directory / ".roles"
    records.mkdir(exist_ok=True)
    entry = {"artifact": artifact, "attempt": attempt or uuid4().hex, "event": event}
    if event == "ended":
        entry.update(outcome=outcome, usage=None)
    with (records / "attempts.jsonl").open("a", encoding="utf-8") as ledger:
        ledger.write(json.dumps(entry) + "\n")
    return entry["attempt"]


def record_answers(directory, answers):
    answers_file = directory.parent / f"answers-{uuid4().hex}.json"
    answers_file.write_text(json.dumps(answers))
    cli("record-decisions", "--run-dir", directory, "--decisions-file", answers_file)


def assert_refused_without_trace(project, directory, filename, prompt="Write the role output."):
    calls_before = provider_calls(project)
    files_before = run_files(directory)
    result = role(directory, filename, prompt, check=False)
    assert result.returncode == 1
    assert provider_calls(project) == calls_before
    assert run_files(directory) == files_before
    assert not (directory / filename).exists()
    return result.stderr


RUN_KINDS = {
    "single-discipline": ("tech", [], "advocate_1.md", "contrarian_1.md"),
    "scoped studio": ("studio", [], "advocate--product--S1-01.md", "contrarian--product--S1-01.md"),
    "flat studio": ("studio", ["--no-scopes"], "advocate--product--01.md", "contrarian--product--01.md"),
}

QUESTIONS = [f"Question {number}?" for number in range(9)]


@pytest.mark.parametrize("kind", list(RUN_KINDS))
def test_one_unanswered_p1_holds_the_next_launch_until_the_owner_answers(project, kind):
    phase, flags, advocate, contrarian = RUN_KINDS[kind]
    directory = prepare("claude", phase, *flags)
    role(directory, advocate, "RAISE P1 Ship on mobile?")

    refusal = assert_refused_without_trace(project, directory, contrarian)

    assert "This run has 1 unanswered owner question(s) (P0/P1)" in refusal
    assert "Ship on mobile?" in refusal
    assert "record-decisions" in refusal
    assert "Fix:" in refusal
    command_name = "run-studio-phase" if phase == "studio" else "run-phase"
    assert f"See studio/commands/{command_name}.md (`motora prompt {command_name}` prints it)" in refusal
    record_answers(directory, [{"priority": "P1", "question": "Ship on mobile?", "answer": "No"}])
    role(directory, contrarian)
    assert (directory / contrarian).is_file()


@pytest.mark.parametrize("kind", list(RUN_KINDS))
def test_eight_of_nine_answers_still_hold_the_next_launch(project, kind):
    phase, flags, advocate, contrarian = RUN_KINDS[kind]
    directory = prepare("claude", phase, *flags)
    role(directory, advocate, "\n".join(f"RAISE P1 {question}" for question in QUESTIONS))
    record_answers(directory, [
        {"priority": "P1", "question": question, "answer": "Yes", "answered_by": "user"}
        for question in QUESTIONS[:8]
    ])

    refusal = assert_refused_without_trace(project, directory, contrarian)

    assert "This run has 1 unanswered owner question(s) (P0/P1)" in refusal
    assert "Question 8?" in refusal
    record_answers(directory, [{"priority": "P1", "question": "Question 8?", "answer": "Yes"}])
    role(directory, contrarian)


@pytest.mark.parametrize("kind", list(RUN_KINDS))
def test_an_assumption_is_not_an_answer(project, kind):
    phase, flags, advocate, contrarian = RUN_KINDS[kind]
    directory = prepare("claude", phase, *flags)
    role(directory, advocate, "RAISE P0 Turn-based or real-time?")
    record_answers(directory, [{"priority": "P0", "question": "Turn-based or real-time?",
                                "answer": "Turn-based", "answered_by": "assumption"}])

    refusal = assert_refused_without_trace(project, directory, contrarian)

    assert "This run has 1 unanswered owner question(s) (P0/P1)" in refusal
    record_answers(directory, [{"priority": "P0", "question": "Turn-based or real-time?",
                                "answer": "Turn-based", "answered_by": "user"}])
    role(directory, contrarian)


def test_unscoped_run_does_not_start_its_next_agent_while_a_p1_is_unanswered(project):
    directory = prepare("claude", "design", "--no-scopes")
    (directory / "grounding.md").write_text("The game has a lobby and no tutorial.\n")
    role(directory, "advocate_1.md", "RAISE P1 Who is the player?")

    refusal = assert_refused_without_trace(project, directory, "contrarian_1.md")

    assert "This run has 1 unanswered owner question(s) (P0/P1)" in refusal
    assert "Fix:" in refusal
    assert "See studio/commands/run-phase.md" in refusal


def test_an_alignment_round_launches_its_advocates_together_and_holds_everything_after_them(project):
    directory = prepare("claude", "studio")
    meta = json.loads((directory / "run.json").read_text())
    assert meta["scopes"]["scopes"][0]["debate_mode"] == "all_roles"
    mark_attempt(directory, "advocate--marketing--S1-01.md", "started")

    role(directory, "advocate--product--S1-01.md")

    for later in ("contrarian--product--S1-01.md", "integrator-advocate_1.md",
                  "advocate--product--S1-02.md", "advocate--product--S2-01.md"):
        refusal = assert_refused_without_trace(project, directory, later)
        assert "Waiting on running role(s): advocate--marketing--S1-01.md." in refusal

    role(directory, "advocate--marketing--S1-01.md")
    mark_attempt(directory, "contrarian--marketing--S1-01.md", "started")
    role(directory, "contrarian--product--S1-01.md")

    for later in ("integrator-advocate_1.md", "advocate--product--S1-02.md",
                  "advocate--product--S2-01.md"):
        refusal = assert_refused_without_trace(project, directory, later)
        assert "Waiting on running role(s): contrarian--marketing--S1-01.md." in refusal


@pytest.mark.parametrize("scoped", [True, False], ids=["scoped", "flat"])
def test_a_two_role_full_run_in_its_documented_order_is_never_refused(project, scoped):
    flags = [] if scoped else ["--no-scopes"]
    directory = prepare("claude", "studio", *flags)
    roles = ("product", "marketing")
    if scoped:
        for stance in ("advocate", "contrarian"):
            with ThreadPoolExecutor(max_workers=2) as workers:
                launches = [workers.submit(role, directory, f"{stance}--{name}--S1-01.md", "PARALLEL")
                            for name in roles]
                for launch in launches:
                    launch.result()
            for marker in project.glob("parallel-*"):
                marker.unlink()
    suffix = "S2-01" if scoped else "01"
    for name in roles:
        for stance in ("advocate", "contrarian"):
            role(directory, f"{stance}--{name}--{suffix}.md")
    if scoped:
        role(directory, "polish--consolidated--S3-01.md")
    parts = []
    for stance in ("advocate", "contrarian"):
        name = f"integrator-{stance}_1.md"
        role(directory, name)
        parts.append((directory / name).read_text())
    (directory / "integrator.md").write_text("\n".join(parts) + "\n### Integrated Plan\nShip it.")
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")

    cli("finalize", "--run-id", directory.name, "--handoff", "note")

    assert json.loads((directory / "run.json").read_text())["status"] == "COMPLETED"


def test_a_run_without_debate_mode_refuses_a_second_parallel_launch(project):
    directory = prepare("claude", "studio")
    meta = json.loads((directory / "run.json").read_text())
    for scope in meta["scopes"]["scopes"]:
        del scope["debate_mode"]
    (directory / "run.json").write_text(json.dumps(meta))
    mark_attempt(directory, "advocate--marketing--S1-01.md", "started")

    refusal = assert_refused_without_trace(project, directory, "advocate--product--S1-01.md")

    assert "Waiting on running role(s): advocate--marketing--S1-01.md." in refusal


def test_a_role_with_no_ended_entry_blocks_others_until_it_publishes(project, monkeypatch):
    directory = prepare("claude", "studio", "--no-scopes")
    stalled = "advocate--marketing--01.md"
    mark_attempt(directory, stalled, "started")

    refusal = assert_refused_without_trace(project, directory, "advocate--product--01.md")
    assert f"Waiting on running role(s): {stalled}." in refusal

    monkeypatch.setenv("RATE_LIMIT", "1")
    assert role(directory, stalled, check=False).returncode == 1
    monkeypatch.delenv("RATE_LIMIT")
    refusal = assert_refused_without_trace(project, directory, "advocate--product--01.md")
    assert f"Waiting on running role(s): {stalled}." in refusal

    role(directory, stalled)
    role(directory, "advocate--product--01.md")


def test_a_saved_but_unpublished_record_holds_others_and_republishes_without_a_call(project):
    directory = prepare("claude", "studio", "--no-scopes")
    saved = "advocate--marketing--01.md"
    role(directory, saved)
    (directory / saved).unlink()
    refusal = assert_refused_without_trace(project, directory, "advocate--product--01.md")
    assert f"Waiting on running role(s): {saved}." in refusal
    record_answers(directory, [{"priority": "P0", "question": "Held elsewhere?", "answer": "guess",
                                "answered_by": "assumption"}])
    calls_before = provider_calls(project)
    ledger_before = attempts(directory)

    role(directory, saved, prompt="")

    assert (directory / saved).is_file()
    assert provider_calls(project) == calls_before
    assert attempts(directory) == ledger_before


def test_a_failed_attempt_does_not_hide_one_still_in_flight(project):
    directory = prepare("claude", "studio", "--no-scopes")
    artifact = "advocate--marketing--01.md"
    first = mark_attempt(directory, artifact, "started")
    second = mark_attempt(directory, artifact, "started")
    mark_attempt(directory, artifact, "ended", attempt=first, outcome="failed")
    meta_before = (directory / "run.json").read_bytes()

    refusal = assert_refused_without_trace(project, directory, "advocate--product--01.md")
    assert f"Waiting on running role(s): {artifact}." in refusal
    held = cli("held-decisions", "--run-dir", directory, check=False)
    assert held.returncode == 1
    assert json.loads(held.stdout)["running"] == [artifact]
    assert f"Waiting on running role(s): {artifact}." in held.stderr
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")
    finalized = cli("finalize", "--run-id", directory.name, "--handoff", "note", "--status", "completed", check=False)
    assert finalized.returncode == 1
    assert f"Waiting on running role(s): {artifact}." in finalized.stderr
    assert "Fix:" in finalized.stderr
    assert "See studio/commands/run-studio-phase.md" in finalized.stderr
    assert (directory / "run.json").read_bytes() == meta_before

    mark_attempt(directory, artifact, "ended", attempt=second, outcome="ok")
    (directory / artifact).write_text("> **DECISION [P1]:** Which platform first?\n> **Unblocks:** Scope\n")

    refusal = assert_refused_without_trace(project, directory, "advocate--product--01.md")
    assert "Waiting on running role(s)" not in refusal
    assert "This run has 1 unanswered owner question(s) (P0/P1)" in refusal
    assert "Which platform first?" in refusal
    held = cli("held-decisions", "--run-dir", directory, check=False)
    report = json.loads(held.stdout)
    assert held.returncode == 1
    assert report["running"] == []
    assert [entry["question"] for entry in report["held"]] == ["Which platform first?"]
    finalized = cli("finalize", "--run-id", directory.name, "--handoff", "note", "--status", "completed", check=False)
    assert finalized.returncode == 1
    assert "Which platform first?" in finalized.stderr
    assert (directory / "run.json").read_bytes() == meta_before


def test_a_question_published_during_the_ledger_read_holds_the_gate(tmp_path, monkeypatch):
    artifact = "advocate--marketing--01.md"
    attempt = mark_attempt(tmp_path, artifact, "started")
    read_attempts = run_phase_roles._attempt_outcomes

    def read_during_publication(records):
        outcomes = read_attempts(records)
        mark_attempt(tmp_path, artifact, "ended", attempt=attempt, outcome="ok")
        (tmp_path / artifact).write_text("> **DECISION [P1]:** Which platform first?\n> **Unblocks:** Scope\n")
        return outcomes

    monkeypatch.setattr(run_phase_roles, "_attempt_outcomes", read_during_publication)

    report = run_phase_roles.gate_report(tmp_path, "advocate--product--01.md")

    assert report["running"] == []
    assert [entry["question"] for entry in report["held"]] == ["Which platform first?"]


def start_under_held_launch_lock(directory, *args, prompt=None):
    records = directory / ".roles"
    records.mkdir(exist_ok=True)
    lock = run_phase_roles._exclusive_lock(records / "launch.lock")
    lock.__enter__()
    process = subprocess.Popen([sys.executable, RUN_PHASE, *args], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if prompt is not None:
        process.stdin.write(prompt)
    process.stdin.close()
    time.sleep(1)
    return lock, process


def finish(lock, process):
    lock.__exit__(None, None, None)
    process.wait(timeout=20)
    return process.returncode, process.stderr.read()


def test_finalize_waits_for_a_launch_in_progress_and_then_refuses_naming_it(project):
    directory = prepare("claude", "studio", "--no-scopes")
    (directory / "summary.md").write_text("Summary\n\n## Hand-off\nReview the plan.\n")
    meta_before = (directory / "run.json").read_bytes()
    launching = "advocate--marketing--01.md"

    lock, process = start_under_held_launch_lock(directory, "finalize", "--run-id", directory.name, "--handoff", "note",
                                                 "--status", "completed")
    mark_attempt(directory, launching, "started")
    returncode, stderr = finish(lock, process)

    assert returncode == 1
    assert f"Waiting on running role(s): {launching}." in stderr
    assert (directory / "run.json").read_bytes() == meta_before


def test_a_launch_waiting_on_the_lock_refuses_once_the_run_is_finalized(project):
    directory = prepare("claude", "studio", "--no-scopes")
    meta_path = directory / "run.json"

    lock, process = start_under_held_launch_lock(directory, "debate-role", "--run-dir", str(directory),
                                                 "--output", "advocate--product--01.md",
                                                 prompt="Write the role output.")
    meta = json.loads(meta_path.read_text())
    meta["status"] = "COMPLETED"
    meta_path.write_text(json.dumps(meta))
    returncode, stderr = finish(lock, process)

    assert returncode == 1
    assert "Prepare a new run to add roles after finalization." in stderr
    assert provider_calls(project) == []
    assert not (directory / ".roles" / "attempts.jsonl").exists()
    assert not (directory / "advocate--product--01.md").exists()


def test_a_question_mode_run_is_never_refused_by_the_gate(project):
    directory = prepare("claude", "studio", "--no-scopes", "--mode", "questions")
    role(directory, "advocate--product--01.md", "RAISE P0 Who is the player?")
    mark_attempt(directory, "advocate--marketing--01.md", "started")

    role(directory, "contrarian--product--01.md")

    held = cli("held-decisions", "--run-dir", directory)
    assert json.loads(held.stdout)["held"] == []
    (directory / "summary.md").write_text("Question set\n\n## Hand-off\nReview the plan.\n")
    (directory / "integrator.md").write_text("Consolidated questions")
    cli("finalize", "--run-id", directory.name, "--handoff", "note")


@pytest.mark.parametrize(("phase", "flags"), [
    ("market", ["--no-scopes"]),
    ("design", ["--no-scopes"]),
    ("tech", []),
    ("studio", []),
    ("studio", ["--no-scopes"]),
])
def test_instructions_carry_the_gate_protocol_and_none_of_the_retired_prose(project, phase, flags):
    directory = prepare("claude", phase, *flags)
    instructions = (directory / "instructions.md").read_text()

    for phrase in RETIRED_PHRASES:
        assert phrase not in instructions
    assert "Step 0" not in instructions
    assert "Pre-Flight" not in instructions
    assert "The first advocate opens with its open questions." in instructions
    assert "`decisions.md` in the run directory or the repository already answers" in instructions


@pytest.mark.parametrize("scope_index", [0, 1, 2])
@pytest.mark.parametrize("stance", ["advocate", "contrarian"])
def test_scope_prompts_carry_the_gate_protocol_and_none_of_the_retired_prose(scope_index, stance):
    from scopes import ScopeConfig, generate_scope_prompt

    prompt = generate_scope_prompt(
        scope=ScopeConfig("alignment", "Direction", 2, debate_mode="all_roles"),
        scope_index=scope_index,
        role_title="Product",
        stance=stance,
        run_dir="/tmp/run",
        advocate_focus="Value",
        contrarian_focus="Risk",
        deliverables=["Plan"],
        user_text="A farming sim",
        decisions_md_exists=False,
    )

    for phrase in RETIRED_PHRASES:
        assert phrase not in prompt
    assert "Do not raise a question that `decisions.md` in the run directory or the repository already answers." in prompt
    assert ("**Open questions first:**" in prompt) == (stance == "advocate" and scope_index == 0)
