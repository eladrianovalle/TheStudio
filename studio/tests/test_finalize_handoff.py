from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from conftest import _seed_studio_root, record_fixture_roles
from test_finalize_verdict import prepare, run_cli, snapshot

HELD_QUESTION = "> **DECISION [P1]:** Which platform ships first?\n> **Unblocks:** Scope\n\nVERDICT: APPROVED\n"


@pytest.fixture
def root(tmp_path):
    studio_root = tmp_path / "studio"
    studio_root.mkdir()
    _seed_studio_root(studio_root)
    return studio_root


def summary_with_handoff(section: str) -> str:
    return "# Summary\n\nThe debate converged.\n\n## Hand-off\n" + section + "\n\n## Appendix\nNotes.\n"


def debated_run(root: Path, phase: str, contrarian_text: str = "VERDICT: APPROVED\n") -> Path:
    run_dir = prepare(root, phase)
    (run_dir / "advocate_1.md").write_text("# Advocate 1\nProposal")
    (run_dir / "contrarian_1.md").write_text(contrarian_text)
    (run_dir / "summary.md").write_text(summary_with_handoff("Review the plan."))
    record_fixture_roles(run_dir)
    return run_dir


def finalize(root: Path, run_dir: Path, *extra: str):
    return run_cli(root, "finalize", "--run-id", run_dir.name, *extra)


def recorded(run_dir: Path) -> dict:
    return json.loads((run_dir / "run.json").read_text())


def mark_running(run_dir: Path, artifact: str) -> None:
    records = run_dir / ".roles"
    records.mkdir(exist_ok=True)
    entry = {"artifact": artifact, "attempt": uuid4().hex, "event": "started"}
    with (records / "attempts.jsonl").open("a", encoding="utf-8") as ledger:
        ledger.write(json.dumps(entry) + "\n")


@pytest.mark.parametrize("status", ["completed", "stopped", "abandoned", "PENDING", "shelved for now"])
def test_finalize_without_handoff_is_refused_for_any_status_and_writes_nothing(root, status):
    run_dir = debated_run(root, "tech")
    before = snapshot(root, run_dir)

    result = finalize(root, run_dir, "--status", status)

    assert result.returncode != 0
    assert "--handoff" in result.stderr
    assert snapshot(root, run_dir) == before


@pytest.mark.parametrize(
    "summary",
    [
        "# Summary\nDone\n",
        "# Summary\nDone\n\n## Hand-off\n\n   \n",
        "# Summary\nDone\n\n## Hand-off\n\n## Appendix\nNotes.\n",
    ],
    ids=["missing", "blank-at-end", "blank-before-next-heading"],
)
@pytest.mark.parametrize(("status", "kind"), [("completed", "note"), ("stopped", "none"), ("completed", "spec")])
def test_a_missing_or_blank_handoff_section_is_refused_and_writes_nothing(root, summary, status, kind):
    run_dir = debated_run(root, "tech")
    (run_dir / "summary.md").write_text(summary)
    before = snapshot(root, run_dir)

    result = finalize(root, run_dir, "--status", status, "--handoff", kind)

    assert result.returncode != 0
    assert "## Hand-off" in result.stderr
    assert snapshot(root, run_dir) == before


def held_run(root: Path, hold: str) -> Path:
    if hold == "question":
        return debated_run(root, "tech", HELD_QUESTION)
    run_dir = debated_run(root, "tech")
    mark_running(run_dir, "advocate_2.md")
    return run_dir


@pytest.mark.parametrize("hold", ["question", "running"])
@pytest.mark.parametrize(
    "flags",
    [
        ("--status", "completed", "--handoff", "note"),
        ("--status", "abandoned", "--handoff", "none"),
        ("--status", "PENDING", "--handoff", "none"),
        ("--status", "parked until spring", "--handoff", "none"),
        ("--status", "stopped", "--handoff", "spec"),
        ("--status", "stopped", "--handoff", "note"),
    ],
)
def test_a_held_run_refuses_everything_but_stopping_with_no_handoff(root, hold, flags):
    run_dir = held_run(root, hold)
    before = snapshot(root, run_dir)

    result = finalize(root, run_dir, *flags)

    assert result.returncode == 1
    assert "--status stopped --handoff none" in result.stderr
    assert snapshot(root, run_dir) == before


@pytest.mark.parametrize("hold", ["question", "running"])
def test_a_held_run_can_stop_with_no_handoff(root, hold):
    run_dir = held_run(root, hold)
    (run_dir / "summary.md").write_text(summary_with_handoff("Stopped: the objective was too broad."))

    result = finalize(root, run_dir, "--status", "stopped", "--handoff", "none")

    assert result.returncode == 0, result.stderr
    meta = recorded(run_dir)
    assert meta["status"] == "STOPPED"
    assert meta["handoff"] == {"kind": "none", "text": "Stopped: the objective was too broad."}
    assert "the reason is recorded" in result.stdout.lower()


def test_success_stores_the_handoff_kind_and_section_text(root):
    run_dir = debated_run(root, "tech")
    (run_dir / "summary.md").write_text(summary_with_handoff("Line one.\n\nLine two."))

    result = finalize(root, run_dir, "--status", "completed", "--handoff", "note")

    assert result.returncode == 0, result.stderr
    assert recorded(run_dir)["handoff"] == {"kind": "note", "text": "Line one.\n\nLine two."}


@pytest.mark.parametrize("advocate_count", [0, 1, 3])
def test_a_stopped_run_records_the_iterations_its_artifacts_show(root, advocate_count):
    run_dir = prepare(root, "tech")
    for number in range(1, advocate_count + 1):
        (run_dir / f"advocate_{number}.md").write_text(f"# Advocate {number}\nProposal")
    (run_dir / "summary.md").write_text(summary_with_handoff("Stopped mid-run."))

    result = finalize(root, run_dir, "--status", "stopped", "--handoff", "none")

    assert result.returncode == 0, result.stderr
    assert recorded(run_dir)["iterations_run"] == advocate_count


def test_a_stopped_studio_run_records_its_highest_iteration(root):
    run_dir = prepare(root, "studio", "--role-pack", "studio_core", "--no-scopes")
    (run_dir / "advocate--marketing--01.md").write_text("# Advocate\nPlan")
    (run_dir / "contrarian--marketing--01.md").write_text("VERDICT: REJECTED\n")
    (run_dir / "advocate--marketing--02.md").write_text("# Advocate\nRevised plan")
    (run_dir / "summary.md").write_text(summary_with_handoff("Stopped after the revision."))

    result = finalize(root, run_dir, "--status", "stopped", "--handoff", "none")

    assert result.returncode == 0, result.stderr
    assert recorded(run_dir)["iterations_run"] == 2


def test_a_design_run_handed_to_spec_prints_one_spec_invocation_and_the_summary_path(root):
    run_dir = debated_run(root, "design")
    section = 'Build the "harvest festival" loop\nIt keeps the cozy pace and adds a weekly goal.'
    (run_dir / "summary.md").write_text(summary_with_handoff(section))

    result = finalize(root, run_dir, "--status", "completed", "--handoff", "spec")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count("/spec ") == 1
    assert result.stdout.count('/spec "Build the \\"harvest festival\\" loop"') == 1
    summary_path = str((run_dir / "summary.md").resolve())
    assert result.stdout.count(summary_path) == 1
    assert recorded(run_dir)["handoff"] == {"kind": "spec", "text": section}


def test_a_spec_run_handed_off_as_a_note_prints_it_once_and_no_spec_invocation(root):
    run_dir = debated_run(root, "tech")
    pull_request = "https://github.com/example/game/pull/42"
    (run_dir / "summary.md").write_text(summary_with_handoff(f"{pull_request}\nReview this draft PR."))

    result = finalize(root, run_dir, "--status", "completed", "--handoff", "note")

    assert result.returncode == 0, result.stderr
    assert result.stdout.count(pull_request) == 1
    assert result.stdout.count("Review this draft PR.") == 1
    assert "/spec" not in result.stdout


@pytest.mark.parametrize("phase", ["tech", "studio"])
def test_the_generated_instructions_ask_for_a_handoff_section_and_flag(root, phase):
    run_dir = prepare(root, phase)
    instructions = (run_dir / "instructions.md").read_text()
    summary_step = instructions.split("## Summary & Packaging", 1)[1]

    assert "## Hand-off" in summary_step
    assert "finalize --phase" in summary_step
    assert "--handoff" in summary_step
    assert "--status stopped --handoff none" in summary_step


def test_api_md_documents_the_handoff_flag_and_held_decisions():
    api = (Path(__file__).resolve().parents[1] / "docs" / "API.md").read_text()
    finalize_section = api.split("### 1.2 `finalize` arguments", 1)[1].split("\n### ", 1)[0]

    assert "`--handoff {spec,note,none}`" in finalize_section
    assert "`held-decisions`" in finalize_section
    assert "| `held-decisions` |" in api
