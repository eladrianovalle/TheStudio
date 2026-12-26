import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

import delivery_record
import impl_loop
import red_on_base
from delivery_support import (
    BUILT_APP, CRITERION, DELIVERIES, ONLY_THE_HOST_PASSES, RED_ON_BASE_TEST, SPEC_PATH, STUDIO, UNIT_ID,
    CHECK_KILLED_BEFORE_THE_MARKER_IS_FINISHED, Project, check_report, git, install_stand_ins, restart_lines, run,
    spec_text, state_of,
)

SUBJECT = f"delivery: {UNIT_ID}"
FLAGGING_EDITOR = {"handoff": {"mvi_verdict": False}}
CONCERN = {"concern": "double() in {cwd}/app.py ignores floats", "why_unresolved": "out_of_unit_scope",
           "suggested_followup": "add a float case"}


@pytest.fixture
def stand_ins(tmp_path, monkeypatch):
    return install_stand_ins(tmp_path, monkeypatch)


@pytest.fixture
def project(tmp_path, stand_ins):
    return Project(tmp_path)


def files_in_commit(project, revision="HEAD"):
    return git(project.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", revision).splitlines()


@pytest.mark.parametrize(("kind", "exit_code"), [("clean", 0), ("flagged", 1), ("gate-changed", 1)])
def test_a_delivery_with_code_adds_one_commit_holding_only_its_record(project, kind, exit_code):
    if kind == "flagged":
        project.script(writer={"files": {"app.py": BUILT_APP}}, editor=FLAGGING_EDITOR)
    if kind == "gate-changed":
        changed_config = project.config_text + '\n[loop]\nrefusals = "allow"\n'
        project.script(writer={"files": {"app.py": BUILT_APP, ".studio/implementation_loop.toml": changed_config}})

    finished = project.forge()

    assert finished.returncode == exit_code, finished.stdout + finished.stderr
    state = state_of(finished)
    assert project.subjects() == [SUBJECT, f"writer: {UNIT_ID}"]
    assert files_in_commit(project) == [f"{DELIVERIES}/{state['attempt']}.json"]
    record = project.only_record()
    assert record["v"] == 1
    assert record["attempt"] == state["attempt"]
    assert record["unit_id"] == UNIT_ID
    assert record["title"] == "Double a number"
    assert record["spec"] == SPEC_PATH
    assert record["branch"] == f"impl/{UNIT_ID}"
    assert record["base_sha"] == project.base
    assert record["delivered_sha"] == project.head("HEAD^")
    assert record["flagged"] is (kind == "flagged")
    assert record["gate_config_changed"] is (kind == "gate-changed")
    assert record["host_exit"] == exit_code
    assert record["final_version"] == "editor"
    assert record["criteria"] == [{"text": CRITERION, "confirmed": True}]
    assert [problem.split(":")[0] for problem in record["check"]["problems"]] == (
        ["gate-config-changed"] if kind == "gate-changed" else [])
    assert record["check"]["clean"] is (kind != "gate-changed")
    assert project.status() == []
    assert not project.lock_path().exists()
    assert project.loop_record_path().exists() is (kind == "gate-changed")


def test_a_delivery_with_no_code_records_a_null_revision_and_leaves_the_writers_files_alone(project):
    project.script(writer={"files": {"app.py": BUILT_APP, "notes.txt": "draft\n"}, "handoff": {"mvi_claimed": False}})

    finished = project.forge()

    assert finished.returncode == 1, finished.stdout + finished.stderr
    state = state_of(finished)
    assert project.subjects() == [SUBJECT]
    assert project.head("HEAD^") == project.base
    assert files_in_commit(project) == [f"{DELIVERIES}/{state['attempt']}.json"]
    record = project.only_record()
    assert record["delivered_sha"] is None
    assert record["base_sha"] == project.base
    assert record["final_version"] == "none"
    assert record["flagged"] is True and record["host_exit"] == 1
    assert record["tests"] == [{"stage": "writer", "tree": None, "command": 'eval "${FORGE_GATE:-true}"',
                                "host_passed": True, "counted_as_passed": False}]
    assert "did not pass the entry gate" in record["notes"][0] and "mvi_claimed=false" in record["notes"][0]
    assert [problem.split(":")[0] for problem in record["check"]["problems"]] == ["no-writer-commit"]
    assert project.status() == [" M app.py", "?? notes.txt"]
    assert (project.repo / "app.py").read_text() == BUILT_APP
    assert (project.repo / "notes.txt").read_text() == "draft\n"
    assert git(project.repo, "diff", "--cached", "--name-only") == ""


def test_an_attempt_that_is_not_delivered_adds_nothing(project):
    project.script(writer={"fail": True})

    finished = project.forge()

    assert finished.returncode == 1, finished.stdout + finished.stderr
    assert "error" in state_of(finished)
    assert project.head() == project.base
    assert project.record_files() == []
    assert not (project.repo / ".studio" / "deliveries").exists()
    assert project.loop_record()["checked_at"] is None


def flagged_delivery_with_concerns(project):
    project.script(
        writer={"files": {"app.py": BUILT_APP, "tests/test_double.py": RED_ON_BASE_TEST}},
        editor={**FLAGGING_EDITOR, "concerns": [CONCERN]},
    )
    finished = project.forge()
    assert finished.returncode == 1, finished.stdout + finished.stderr
    return finished


def test_after_a_flagged_delivery_the_same_forge_line_launches_again_without_a_check_or_cleanup(project):
    first = flagged_delivery_with_concerns(project)

    published = project.head()
    first_attempt = state_of(first)["attempt"]
    assert project.subjects() == [SUBJECT, f"writer: {UNIT_ID}"]
    assert not project.lock_path().exists()
    assert not project.loop_record_path().exists()
    assert not (project.repo / "reviewer-concerns").exists()
    assert project.status() == []
    record = project.record(first_attempt)
    assert record["flagged"] is True and record["check"] == {"clean": True, "problems": []}
    assert record["notes"] == [
        "Editor concern left unresolved (out_of_unit_scope): double() in app.py ignores floats "
        "Suggested follow-up: add a float case"
    ]
    first_replay = check_report(first.stderr)["base_replay"]
    assert (first_replay["verdict"], first_replay["unit_base"]) == ("red", project.base[:7])

    second = project.forge()

    assert second.returncode == 1, second.stdout + second.stderr
    assert "unchecked-loop" not in second.stderr and "dirty-tree" not in second.stderr
    second_state = state_of(second)
    assert second_state["base_sha"] == published
    assert second_state["roles"]["editor"]["status"] == "completed"
    assert project.subjects() == [SUBJECT, f"writer: {UNIT_ID}", SUBJECT, f"writer: {UNIT_ID}"]
    assert project.record(second_state["attempt"])["replaces"] == [first_attempt]
    second_report = check_report(second.stderr)
    assert second_report["problems"] == []
    assert (second_report["base_replay"]["verdict"], second_report["base_replay"]["unit_base"]) == (
        "red", project.base[:7])


def test_the_restart_instructions_work_from_the_published_tip_and_refuse_after_a_decision_commit(project):
    first = flagged_delivery_with_concerns(project)
    first_state = state_of(first)
    published = project.head()
    lines = restart_lines(first)
    guarded = lines[-1]
    assert f"rev-parse HEAD)\" = '{published}'" in guarded
    assert "--check" not in "\n".join(lines)
    preserved = f"impl/{UNIT_ID}-stopped-{first_state['attempt'][:8]}"

    project.write(".studio/frames/title/events/decision.json", "{}\n")
    git(project.repo, "add", ".studio/frames")
    git(project.repo, "commit", "-qm", "frames: decide title")
    after_decision = project.head()
    refused = run(project.repo, "/bin/sh", "-c", guarded, env=project.environment())

    assert "not resumed" in refused.stdout + refused.stderr
    assert project.head() == after_decision
    assert project.launches() == ["writer", "editor"]
    assert git(project.repo, "rev-parse", preserved) == published

    git(project.repo, "reset", "-q", "--hard", published)
    git(project.repo, "branch", "-D", preserved)
    resumed = run(project.repo, "/bin/sh", "-c", guarded, env=project.environment())

    assert resumed.returncode == 1, resumed.stdout + resumed.stderr
    resumed_state = state_of(resumed)
    assert resumed_state["base_sha"] == project.base
    assert resumed_state["attempt"] != first_state["attempt"]
    assert project.subjects() == [SUBJECT, f"writer: {UNIT_ID}"]
    assert git(project.repo, "rev-parse", preserved) == published
    assert project.record(first_state["attempt"], preserved)["attempt"] == first_state["attempt"]


TRIPLE_APP = BUILT_APP + "\n\ndef triple(number):\n    return number * 3\n"
LOAD_ONLY_TEST = "from app import triple\n\n\ndef test_triple():\n    assert triple(2) == 6\n"


def vouches_in(output):
    return [(entry["name"], entry["accepted"], entry.get("reason"))
            for entry in check_report(output)["base_replay"]["vouches"]]


def test_a_vouch_is_accepted_again_after_the_record_is_published_and_the_record_never_changes(project):
    project.script(
        writer={"files": {"app.py": TRIPLE_APP, "tests/test_triple.py": LOAD_ONLY_TEST}},
        editor={"vouch": True},
    )

    delivered = project.forge(FORGE_GATE=ONLY_THE_HOST_PASSES)

    assert delivered.returncode == 1, delivered.stdout + delivered.stderr
    attempt = state_of(delivered)["attempt"]
    assert vouches_in(delivered.stderr) == [("test_triple", True, None)]
    published = project.head()
    record_bytes = project.record_bytes(attempt)
    assert [problem.split(":")[0] for problem in json.loads(record_bytes)["check"]["problems"]] == ["tests-failed"]
    assert [problem.split(":")[0] for problem in project.loop_record()["problems"]] == ["tests-failed"]

    still_red = project.check(FORGE_GATE=ONLY_THE_HOST_PASSES)

    assert still_red.returncode == 1
    report = check_report(still_red.stdout)
    assert [problem["name"] for problem in report["problems"]] == ["tests-failed"]
    assert report["delivery"]["published_now"] is None
    assert report["base_replay"]["verdict"] == "red"
    assert vouches_in(still_red.stdout) == [("test_triple", True, None)]

    project.write("README.md", "later\n")
    project.write(".studio/frames/title/events/decision.json", "{}\n")
    git(project.repo, "add", "README.md", ".studio/frames")
    git(project.repo, "commit", "-qm", f"editor: {UNIT_ID}")
    after_another_commit = project.check()

    assert after_another_commit.returncode == 1
    assert vouches_in(after_another_commit.stdout) == [
        ("test_triple", False, "HEAD moved after the host recorded the editor's handoff")]
    assert "load-failure-not-vouched" in after_another_commit.stderr

    git(project.repo, "reset", "-q", "--hard", published)
    fixed = project.check()

    assert fixed.returncode == 0, fixed.stderr
    assert check_report(fixed.stdout)["clean"] is True
    assert vouches_in(fixed.stdout) == [("test_triple", True, None)]
    assert not project.loop_record_path().exists()
    assert project.head() == published
    assert project.record_bytes(attempt) == record_bytes
    assert project.record_files() == [f"{DELIVERIES}/{attempt}.json"]


def commit_file(repo, path, subject):
    target = repo / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(subject + "\n")
    git(repo, "add", "-f", path)
    git(repo, "commit", "-qm", subject)
    return git(repo, "rev-parse", "HEAD")


def test_only_commits_confined_to_the_two_record_folders_are_stepped_over(project):
    repo = project.repo
    writer = commit_file(repo, "feature.py", f"writer: {UNIT_ID}")
    delivery = commit_file(repo, f"{DELIVERIES}/one.json", SUBJECT)
    event = commit_file(repo, ".studio/frames/title/events/one.json", "frames: ready title")

    assert red_on_base.is_record_only_commit(repo, delivery) is True
    assert red_on_base.is_record_only_commit(repo, event) is True
    assert red_on_base.is_record_only_commit(repo, writer) is False
    assert red_on_base.only_record_commits_since(repo, writer) is True
    assert red_on_base.only_record_commits_since(repo, event) is True
    assert red_on_base.find_pin(repo, project.base, UNIT_ID) == (writer, None)
    assert red_on_base.find_unit_base(repo, event, UNIT_ID) == project.base

    mixed = repo / ".studio/deliveries/demo_unit/two.json"
    mixed.write_text("{}\n")
    (repo / "feature.py").write_text("changed\n")
    git(repo, "add", "-f", str(mixed), "feature.py")
    git(repo, "commit", "-qm", SUBJECT)
    mixed_commit = git(repo, "rev-parse", "HEAD")

    assert red_on_base.is_record_only_commit(repo, mixed_commit) is False
    assert red_on_base.only_record_commits_since(repo, writer) is False
    assert red_on_base.only_record_commits_since(repo, "0" * 40) is False
    pin, reason = red_on_base.find_pin(repo, project.base, UNIT_ID)
    assert pin is None and reason.startswith("history-ambiguous: ")
    assert red_on_base.find_unit_base(repo, mixed_commit, UNIT_ID) == mixed_commit

    git(repo, "reset", "-q", "--hard", writer)
    git(repo, "switch", "-qc", "side", project.base)
    commit_file(repo, f"{DELIVERIES}/side.json", SUBJECT)
    git(repo, "switch", "-q", f"impl/{UNIT_ID}")
    assert red_on_base.only_record_commits_since(repo, git(repo, "rev-parse", "side")) is False
    git(repo, "merge", "-q", "--no-ff", "-m", "merge side", "side")
    assert red_on_base.is_record_only_commit(repo, git(repo, "rev-parse", "HEAD")) is False
    assert red_on_base.only_record_commits_since(repo, writer) is False


def assert_recovered(project, checked, attempt, launches):
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert project.record_files() == [f"{DELIVERIES}/{attempt}.json"]
    assert project.subjects().count(SUBJECT) == 1
    assert project.launches() == launches
    assert not project.loop_record_path().exists()
    assert not project.lock_path().exists()


def test_a_forge_killed_after_the_result_is_saved_publishes_at_the_check_command(project):
    attempt = project.deliver_without_the_final_check()
    launches = project.launches()
    assert project.record_files() == [] and project.subjects() == [f"writer: {UNIT_ID}"]

    checked = project.check()

    assert_recovered(project, checked, attempt["attempt"], launches)
    assert check_report(checked.stdout)["delivery"]["published_now"] == project.head()
    assert project.head("HEAD^") == attempt["final_sha"]


def test_a_forge_killed_during_the_check_publishes_once_at_the_check_command(project):
    killed = project.forge(FORGE_GATE=f"{ONLY_THE_HOST_PASSES} || kill -9 $PPID")

    assert killed.returncode == -9, killed.stdout + killed.stderr
    attempt = state_of(killed)["attempt"]
    launches = project.launches()
    assert project.record_files() == []
    assert project.loop_record()["attempt"] == attempt and project.loop_record()["checked_at"] is None
    held = project.check()
    assert held.returncode == 2 and str(project.lock_path()) in held.stderr
    assert project.record_files() == []
    project.lock_path().unlink()

    checked = project.check()

    assert_recovered(project, checked, attempt, launches)


def test_a_check_killed_after_the_record_commits_adds_nothing_the_second_time(project, tmp_path):
    attempt = project.deliver_without_the_final_check()
    launches = project.launches()
    script = tmp_path / "killed_check.py"
    script.write_text(CHECK_KILLED_BEFORE_THE_MARKER_IS_FINISHED)

    killed = run(project.repo, sys.executable, script, STUDIO, project.repo, env=project.environment())

    assert killed.returncode == -9, killed.stdout + killed.stderr
    assert project.record_files() == [f"{DELIVERIES}/{attempt['attempt']}.json"]
    assert project.loop_record()["checked_at"] is None
    published = project.head()
    record_bytes = project.record_bytes(attempt["attempt"])
    project.lock_path().unlink()

    checked = project.check()

    assert_recovered(project, checked, attempt["attempt"], launches)
    assert "already committed" in checked.stderr
    assert check_report(checked.stdout)["delivery"]["published_now"] is None
    assert project.head() == published
    assert project.record_bytes(attempt["attempt"]) == record_bytes


def test_a_published_record_that_was_not_clean_stamps_the_marker_it_finishes(project, tmp_path):
    attempt = project.deliver_without_the_final_check(FORGE_GATE=ONLY_THE_HOST_PASSES)
    script = tmp_path / "killed_check.py"
    script.write_text(CHECK_KILLED_BEFORE_THE_MARKER_IS_FINISHED)
    killed = run(project.repo, sys.executable, script, STUDIO, project.repo,
                 env=project.environment(FORGE_GATE=ONLY_THE_HOST_PASSES))
    assert killed.returncode == -9, killed.stdout + killed.stderr
    project.lock_path().unlink()

    checked = project.check()

    assert checked.returncode == 1
    assert project.record_files() == [f"{DELIVERIES}/{attempt['attempt']}.json"]
    stamped = project.loop_record()
    assert stamped["checked_at"] is not None
    assert stamped["problems"] == project.record(attempt["attempt"])["check"]["problems"]
    assert [problem.split(":")[0] for problem in stamped["problems"]] == ["tests-failed"]


def test_two_launches_in_the_same_second_each_publish_their_own_attempt(project):
    first = project.deliver_without_the_final_check()
    first_second = project.loop_record()["started_at"]
    assert project.check().returncode == 0

    second = project.deliver_without_the_final_check()
    marker = project.loop_record()
    marker["started_at"] = first_second
    project.loop_record_path().write_text(json.dumps(marker))
    launches = project.launches()
    checked = project.check()

    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert first["attempt"] != second["attempt"]
    assert sorted(project.record_files()) == sorted(
        f"{DELIVERIES}/{attempt['attempt']}.json" for attempt in (first, second))
    assert project.record(first["attempt"])["delivered_sha"] == first["final_sha"]
    assert project.record(second["attempt"])["delivered_sha"] == second["final_sha"]
    assert project.record(second["attempt"])["replaces"] == [first["attempt"]]
    assert files_in_commit(project) == [f"{DELIVERIES}/{second['attempt']}.json"]
    assert project.launches() == launches


@pytest.mark.parametrize(("left_behind", "gate_effect"), [
    ("app.py", "echo late >> app.py"),
    ("stray.txt", "echo stray > stray.txt"),
    (".studio/frames/stray.txt", "{ mkdir -p .studio/frames && echo stray > .studio/frames/stray.txt; }"),
])
def test_a_gate_that_passes_but_changes_the_tree_publishes_nothing(project, left_behind, gate_effect):
    finished = project.forge(FORGE_GATE=f"{ONLY_THE_HOST_PASSES} || {gate_effect}")

    assert finished.returncode == 1, finished.stdout + finished.stderr
    report = check_report(finished.stderr)
    assert [problem["name"] for problem in report["problems"]] == ["tested-tree-differs"]
    assert report["problems"][0]["detail"].startswith("After the tests ran, these files differ from ")
    assert report["problems"][0]["detail"].endswith(f"published: {left_behind}")
    assert [run["exit_code"] for run in report["tests"]] == [0]
    assert report["delivery"]["published_now"] is None
    assert project.record_files() == []
    assert project.subjects() == [f"writer: {UNIT_ID}"]
    assert project.loop_record()["problems"][0].startswith("tested-tree-differs: ")
    assert (project.repo / left_behind).exists()


def test_a_tip_or_tree_that_differs_from_the_delivery_is_named_and_publishing_waits_until_it_matches(project):
    attempt = project.deliver_without_the_final_check()
    attempt_file = project.repo / ".studio/output/impl_loop" / UNIT_ID / f"attempt-{attempt['attempt']}.json"
    saved_attempt = attempt_file.read_bytes()
    delivered = attempt["final_sha"]

    def refused(problem, named):
        checked = project.check()
        assert checked.returncode == 1, checked.stdout + checked.stderr
        report = check_report(checked.stdout)
        assert [entry["name"] for entry in report["problems"]] == [problem]
        assert named in report["problems"][0]["detail"]
        assert report["clean"] is False and report["tests"] == []
        assert project.record_files() == []
        marker = project.loop_record()
        assert marker["checked_at"] is not None
        assert marker["problems"] == [f"{problem}: {report['problems'][0]['detail']}"]
        assert attempt_file.read_bytes() == saved_attempt

    git(project.repo, "switch", "-qc", "elsewhere")
    refused("delivery-not-published", f"is on elsewhere, not on impl/{UNIT_ID}")
    git(project.repo, "switch", "-q", f"impl/{UNIT_ID}")

    git(project.repo, "revert", "--no-edit", "HEAD")
    reverted = project.head()
    refused("delivery-not-published", f"is at {reverted[:12]}, not at {delivered[:12]}")
    assert project.head() == reverted
    git(project.repo, "reset", "-q", "--hard", delivered)

    (project.repo / "app.py").write_text(BUILT_APP + "EDITED = True\n")
    refused("tested-tree-differs", "Before any test ran, these files differ")
    assert project.loop_record()["problems"][0].endswith("published: app.py")
    assert (project.repo / "app.py").read_text() == BUILT_APP + "EDITED = True\n"
    git(project.repo, "checkout", "--", "app.py")

    (project.repo / "stray.txt").write_text("left\n")
    refused("tested-tree-differs", "published: stray.txt")
    assert (project.repo / "stray.txt").read_text() == "left\n"
    (project.repo / "stray.txt").unlink()

    published = project.check()

    assert published.returncode == 0, published.stdout + published.stderr
    assert project.record_files() == [f"{DELIVERIES}/{attempt['attempt']}.json"]
    assert project.head("HEAD^") == delivered
    assert project.record(attempt["attempt"])["delivered_sha"] == delivered
    assert project.record(attempt["attempt"])["check"] == {"clean": True, "problems": []}
    assert attempt_file.read_bytes() == saved_attempt


LITERAL_PATH_CRITERION = "Writes the save to /Users/someone/game/save.json."
GATE_WITH_AN_ABSOLUTE_PATH = f"/bin/sh -c '{ONLY_THE_HOST_PASSES}'"
EVIDENCE_WITH_PRIVATE_DETAILS = (
    "Ran {cwd}/app.py in session {session}; compared /Users/someone/notes.txt, ~/scratch/log.txt and "
    "file:///Users/someone/old.txt with https://example.test/docs/save"
)


def session_ids(state):
    return [state["roles"][role]["session_id"] for role in ("writer", "editor")]


def test_a_committed_criterion_is_kept_byte_for_byte_and_everything_else_is_scrubbed(tmp_path, stand_ins):
    project = Project(tmp_path, criteria=[LITERAL_PATH_CRITERION], test_command=GATE_WITH_AN_ABSOLUTE_PATH)
    project.script(
        writer={"files": {"app.py": BUILT_APP}},
        editor={
            "files": {"app.py": BUILT_APP + "\n\nSAVE_VERSION = 2\n"},
            "evidence": EVIDENCE_WITH_PRIVATE_DETAILS,
            "concerns": [{"concern": "{cwd}/app.py leaves /var/log/game.log behind in session {session}",
                          "why_unresolved": "out_of_unit_scope"}],
        },
    )

    finished = project.forge()

    assert finished.returncode == 1, finished.stdout + finished.stderr
    state = state_of(finished)
    record = project.record(state["attempt"])
    assert record["spec"] == SPEC_PATH
    assert record["criteria"] == [{"text": LITERAL_PATH_CRITERION, "confirmed": True}]
    assert record["grades"] == [{
        "criterion": LITERAL_PATH_CRITERION,
        "verdict": "pass",
        "evidence": "Ran app.py in session <session>; compared <path>, <path> and <path> with "
                    "https://example.test/docs/save",
        "describes": "delivered",
    }]
    assert record["notes"] == [
        "Editor concern left unresolved (out_of_unit_scope): app.py leaves <path> behind in session <session>"]
    editor_commit, writer_commit = project.head("HEAD^"), project.head("HEAD^^")
    assert project.subjects() == [SUBJECT, f"editor: {UNIT_ID}", f"writer: {UNIT_ID}"]
    scrubbed_gate = f"<path> -c '{ONLY_THE_HOST_PASSES}'"
    assert record["tests"] == [
        {"stage": "writer", "tree": writer_commit, "command": scrubbed_gate, "host_passed": True,
         "counted_as_passed": True},
        {"stage": "editor", "tree": editor_commit, "command": scrubbed_gate, "host_passed": True,
         "counted_as_passed": True},
    ]
    assert record["final_version"] == "editor" and record["delivered_sha"] == editor_commit
    assert record["check"] == {"clean": False, "problems": [
        f"tests-failed: the default test command `{scrubbed_gate}` exited 1."]}
    without_criteria = json.dumps({**record, "criteria": [], "grades": [
        {**grade, "criterion": ""} for grade in record["grades"]]})
    for private in ("/Users", "/bin/sh", "/var/log", "~/", "file://", str(project.repo), str(tmp_path),
                    *session_ids(state)):
        assert private not in without_criteria
    assert all(session_ids(state))


def test_a_discarded_edit_names_no_tree_and_its_grades_confirm_nothing(project):
    project.script(
        writer={"files": {"app.py": BUILT_APP}},
        editor={"files": {"app.py": BUILT_APP + "\n\nRISKY = True\n"}, "handoff": {"reverted": True}},
    )

    finished = project.forge()

    assert finished.returncode == 1, finished.stdout + finished.stderr
    record = project.record(state_of(finished)["attempt"])
    writer_commit = project.head("HEAD^")
    assert project.subjects() == [SUBJECT, f"writer: {UNIT_ID}"]
    assert [(test["stage"], test["tree"], test["host_passed"], test["counted_as_passed"])
            for test in record["tests"]] == [
        ("writer", writer_commit, True, True),
        ("discarded_edit", None, True, False),
        ("restored", writer_commit, True, True),
    ]
    assert record["grades"] == [
        {"criterion": CRITERION, "verdict": "pass", "evidence": "Read the code.", "describes": "discarded_edit"}]
    assert record["criteria"] == [{"text": CRITERION, "confirmed": False}]
    assert record["final_version"] == "writer" and record["delivered_sha"] == writer_commit
    assert record["flagged"] is True
    assert (project.repo / "app.py").read_text() == BUILT_APP


def test_a_stuck_writers_record_names_the_commit_its_test_ran_on(project):
    project.script(writer={
        "files": {"app.py": BUILT_APP},
        "handoff": {"stuck": "the schema in /Users/someone/schema.json is missing", "mvi_claimed": False},
    })

    finished = project.forge()

    assert finished.returncode == 1, finished.stdout + finished.stderr
    record = project.record(state_of(finished)["attempt"])
    stuck_commit = project.head("HEAD^")
    assert project.subjects() == [SUBJECT, f"writer(stuck): {UNIT_ID}"]
    assert record["delivered_sha"] == stuck_commit
    assert record["tests"] == [{"stage": "writer", "tree": stuck_commit, "command": 'eval "${FORGE_GATE:-true}"',
                                "host_passed": True, "counted_as_passed": False}]
    assert record["notes"] == ["The writer stopped: the schema in <path> is missing"]
    assert record["criteria"] == [{"text": CRITERION, "confirmed": False}]
    assert record["grades"] == [] and record["final_version"] == "none"
    assert [problem.split(":")[0] for problem in record["check"]["problems"]] == ["no-writer-commit"]


OBSERVED_CRITERION = "The title shows the logo (observe: `title`)"
OBSERVE_STAND_IN = '''
import json, os, pathlib
folder = pathlib.Path(os.environ["STUDIO_CAPTURE_DIR"])
frames = []
for index, elapsed in enumerate((0, 1500)):
    image = f"frame-00{index}.png"
    (folder / image).write_text(f"logo at {elapsed}")
    frames.append({"elapsed_ms": elapsed, "image": image})
(folder / "console.log").write_text("booted\\n")
(folder / "capture.json").write_text(json.dumps(
    {"version": 1, "frames": frames, "console_log": "console.log", "end_state": {"scene": "title"}}))
'''


def test_a_criterion_confirmed_by_a_captured_frame_reads_confirmed_without_a_path_to_the_frame(tmp_path, stand_ins):
    observe = tmp_path / "observe.py"
    observe.write_text(OBSERVE_STAND_IN)
    observe_command = f"{sys.executable} {observe}"
    project = Project(tmp_path, criteria=[OBSERVED_CRITERION],
                      extra_config=f"observe_command = {json.dumps(observe_command)}\n")
    project.script(writer={"files": {"app.py": BUILT_APP}},
                   editor={"evidence": "The logo is drawn in {frame} from the first frame on."})

    finished = project.forge()

    assert finished.returncode == 0, finished.stdout + finished.stderr
    state = state_of(finished)
    cited = state["result"]["criteriaVerdicts"][0]["evidence"]
    frame = state["captures"][0]["frames"][0]["path"]
    assert frame in cited and Path(frame).is_file() and "studio-captures" in frame
    record_bytes = project.record_bytes(state["attempt"])
    record = json.loads(record_bytes)
    assert record["criteria"] == [{"text": OBSERVED_CRITERION, "confirmed": True}]
    assert record["grades"] == [{"criterion": OBSERVED_CRITERION, "verdict": "pass",
                                 "evidence": "The logo is drawn in <path> from the first frame on.",
                                 "describes": "delivered"}]
    for private in (b"studio-captures", b"frame-00", str(tmp_path).encode()):
        assert private not in record_bytes
    assert project.status() == []


def test_a_record_names_only_this_repositorys_committed_spec_and_replaces_only_reviewable_records(
        project, tmp_path):
    first = project.forge()
    second = project.forge()
    assert (first.returncode, second.returncode) == (0, 0), second.stdout + second.stderr
    first_attempt, second_attempt = state_of(first)["attempt"], state_of(second)["attempt"]
    assert project.record(first_attempt)["spec"] == SPEC_PATH
    assert project.record(first_attempt)["replaces"] == []
    assert project.record(second_attempt)["replaces"] == [first_attempt]

    elsewhere = tmp_path / "another-repository"
    (elsewhere / "specs").mkdir(parents=True)
    git(elsewhere, "init", "-qb", "main")
    foreign_criterion = "Reads /Users/elsewhere/data.json."
    (elsewhere / "specs/demo.md").write_text(spec_text([foreign_criterion]))
    project.script(writer={"files": {"app.py": BUILT_APP}}, criteria=[foreign_criterion])
    foreign = project.forge(spec=str(elsewhere / "specs/demo.md"))

    assert foreign.returncode == 0, foreign.stdout + foreign.stderr
    foreign_record = project.record(state_of(foreign)["attempt"])
    assert foreign_record["spec"] is None and foreign_record["replaces"] == []
    assert foreign_record["delivered_sha"] == project.head("HEAD^")
    assert foreign_record["criteria"] == [{"text": "Reads <path>", "confirmed": True}]
    assert foreign_record["grades"][0]["criterion"] == "Reads <path>"

    project.script(writer={"files": {"app.py": BUILT_APP}})
    fourth = project.forge()

    assert fourth.returncode == 0, fourth.stdout + fourth.stderr
    fourth_attempt = state_of(fourth)["attempt"]
    assert project.record(fourth_attempt)["spec"] == SPEC_PATH
    assert project.record(fourth_attempt)["replaces"] == [second_attempt]

    git(project.repo, "update-index", "--assume-unchanged", SPEC_PATH)
    edited_criterion = "Doubles a number and logs it."
    project.write(SPEC_PATH, spec_text([edited_criterion]))
    project.script(writer={"files": {"app.py": BUILT_APP}}, criteria=[edited_criterion])
    assert project.status() == []
    uncommitted = project.forge()

    assert uncommitted.returncode == 0, uncommitted.stdout + uncommitted.stderr
    uncommitted_record = project.record(state_of(uncommitted)["attempt"])
    assert uncommitted_record["spec"] is None and uncommitted_record["replaces"] == []
    assert uncommitted_record["criteria"] == [{"text": edited_criterion, "confirmed": True}]

    on_the_branch = {path: project.record_bytes(Path(path).stem) for path in project.record_files()}
    assert len(on_the_branch) == 5
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", str(project.repo), str(clone))
    git(clone, "config", "user.email", "studio@example.test")
    git(clone, "config", "user.name", "Studio")
    git(clone, "switch", "-q", "main")
    git(clone, "merge", "-q", "--squash", f"origin/impl/{UNIT_ID}")
    git(clone, "commit", "-qm", "Double a number")
    assert git(clone, "log", "--format=%s", "-2").splitlines() == ["Double a number", "fixture"]
    merged = {
        path: subprocess.run(["git", "show", f"HEAD:{path}"], cwd=clone, capture_output=True, check=True).stdout
        for path in git(clone, "ls-tree", "-r", "--name-only", "HEAD", "--", ".studio/deliveries/").splitlines()
    }
    assert merged == on_the_branch
    assert delivery_record.records_to_replace(delivery_record.unit_records(clone, UNIT_ID)) == [fourth_attempt]


def test_a_title_only_run_records_no_spec(project):
    finished = run(project.repo, sys.executable, STUDIO / "run_phase.py", "forge", "--runtime", "claude",
                   "--unit", UNIT_ID, "Build", "the", "doubler", env=project.environment())

    assert finished.returncode == 0, finished.stdout + finished.stderr
    record = project.record(state_of(finished)["attempt"])
    assert record["spec"] is None and record["replaces"] == []
    assert record["title"] == "Build the doubler"
    assert record["criteria"] == []
    assert record["grades"][0]["criterion"] == CRITERION


def test_an_uncommitted_prose_edit_with_the_same_criteria_records_no_spec(project):
    git(project.repo, "update-index", "--assume-unchanged", SPEC_PATH)
    project.write(SPEC_PATH, spec_text([CRITERION]) + "\n## Notes\nUncommitted change.\n")

    finished = project.forge()

    assert finished.returncode == 0, finished.stdout + finished.stderr
    record = project.only_record()
    assert record["spec"] is None and record["replaces"] == []
    assert record["criteria"] == [{"text": CRITERION, "confirmed": True}]


@pytest.fixture
def scrub(tmp_path):
    repo = tmp_path / "work tree"
    repo.mkdir()
    git(repo, "init", "-q")
    roles = {"writer": {"session_id": "writer-session", "first_try": {"session_id": "first-try-session"}},
             "editor": {"session_id": None, "assessment": {"session_id": "assessment-session"}}}
    return repo, delivery_record.scrubber(repo, {"roles": roles})


@pytest.mark.parametrize(("text", "scrubbed"), [
    ("{repo}/src/a b.py:12 failed", "src/a b.py:12 failed"),
    ("--work-dir {repo} ran", "--work-dir . ran"),
    ("read {repo}/.git/studio-captures/x/frame-000.png twice", "read <path> twice"),
    ('"/usr/bin/python3" -m pytest', '"<path>" -m pytest'),
    ("--config=/etc/app.toml, then (/opt/tool/run)", "--config=<path>, then (<path>)"),
    ("cc -I/usr/include main.c", "cc -I<path> main.c"),
    ("see ~/notes/today.md", "see <path>"),
    (r"opened C:\Users\me\save.json", "opened <path>"),
    ("file:///Users/me/a.txt", "<path>"),
    ("https://example.test/a/b stays", "https://example.test/a/b stays"),
    ("studio/tests/test_x.py and ./run.sh and 1/2", "studio/tests/test_x.py and ./run.sh and 1/2"),
    (r're.compile(r"\s+\d")', r're.compile(r"\s+\d")'),
    ("run /motora:forge again", "run /motora:forge again"),
    ('opened "/etc/My Files/index"', 'opened "<path>"'),
    ('opened "--config=/etc/My Files/index"', 'opened "--config=<path>"'),
    (r"opened /etc/My\ Files/index", "opened <path>"),
    (r"opened \\server\share\index", "opened <path>"),
    ('opened "//server/share/index"', 'opened "<path>"'),
    ("opened /tmp:report", "opened <path>"),
    ("writer-session, first-try-session, assessment-session", "<session>, <session>, <session>"),
    ("thread 0D0A7A5E-1111-4222-8333-444455556666 ended", "thread <id> ended"),
])
def test_scrubbing_removes_absolute_paths_and_session_ids_and_keeps_the_rest(scrub, text, scrubbed):
    repo, scrubber = scrub

    assert scrubber(text.replace("{repo}", str(repo))) == scrubbed


def test_the_final_check_waits_for_a_brief_hold_on_the_lock_and_a_plain_check_does_not(project):
    project.lock_path().write_text("motora frames save")

    with pytest.raises(impl_loop.CheckError, match="holds .*studio-forge.lock"):
        impl_loop.check_loop(project.repo)
    assert project.lock_path().exists()

    release = threading.Timer(0.4, project.lock_path().unlink)
    release.start()
    try:
        with pytest.raises(impl_loop.CheckError, match="Nothing to check"):
            impl_loop.check_loop(project.repo, impl_loop.FINAL_CHECK_LOCK_WAIT_SECONDS)
    finally:
        release.join()
    assert not project.lock_path().exists()


def test_a_record_that_replaces_something_that_is_not_an_attempt_id_still_replaces_the_rest():
    first = {"attempt": "one", "spec": "specs/wall.md", "delivered_sha": "a" * 40, "replaces": []}
    second = {"attempt": "two", "spec": "specs/wall.md", "delivered_sha": "b" * 40, "replaces": [["one"], {}, "one"]}

    assert delivery_record.records_to_replace([first, second]) == ["two"]
