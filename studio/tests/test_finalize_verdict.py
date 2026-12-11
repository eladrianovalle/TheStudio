from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _seed_studio_root, record_fixture_roles

RUN_PHASE = str(Path(__file__).resolve().parents[1] / "run_phase.py")


@pytest.fixture
def root(tmp_path):
    studio_root = tmp_path / "studio"
    studio_root.mkdir()
    _seed_studio_root(studio_root)
    return studio_root


def run_cli(root: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["STUDIO_ROOT"] = str(root)
    env["STUDIO_ARTIFACT_ROOT"] = str(root)
    env.pop("STUDIO_DEBUG", None)
    return subprocess.run(
        [sys.executable, RUN_PHASE, *args],
        capture_output=True, text=True, env=env, cwd=str(root),
    )


def prepare(root: Path, phase: str, *extra: str) -> Path:
    result = run_cli(root, "prepare", "--phase", phase, "--text", "A cozy farming sim", "--json", *extra)
    assert result.returncode == 0, result.stderr
    return Path(json.loads(result.stdout.splitlines()[-1])["run_dir"])


def tech_run(root: Path, *contrarian_texts: str) -> Path:
    run_dir = prepare(root, "tech")
    for number, text in enumerate(contrarian_texts, start=1):
        (run_dir / f"advocate_{number}.md").write_text(f"# Advocate {number}\nProposal")
        (run_dir / f"contrarian_{number}.md").write_text(text)
    (run_dir / "summary.md").write_text("# Summary\nDone\n\n## Hand-off\nReview the plan.\n")
    record_fixture_roles(run_dir)
    return run_dir


def studio_run(root: Path, integrator_text: str) -> Path:
    run_dir = prepare(root, "studio", "--role-pack", "studio_core", "--no-scopes")
    (run_dir / "advocate--marketing--01.md").write_text("# Advocate\nPlan")
    (run_dir / "contrarian--marketing--01.md").write_text("# Contrarian\nVERDICT: REJECTED\n")
    (run_dir / "integrator.md").write_text("Fused plan\n\n" + integrator_text)
    (run_dir / "integrator-advocate_1.md").write_text("Fused plan")
    (run_dir / "integrator-contrarian_1.md").write_text(integrator_text)
    (run_dir / "summary.md").write_text("# Summary\nDone\n\n## Hand-off\nReview the plan.\n")
    record_fixture_roles(run_dir)
    return run_dir


def finalize(root: Path, run_dir: Path, *extra: str) -> subprocess.CompletedProcess:
    return run_cli(root, "finalize", "--run-id", run_dir.name, "--handoff", "note", *extra)


def recorded_verdict(run_dir: Path) -> str:
    return json.loads((run_dir / "run.json").read_text()).get("verdict", "")


def test_finalizing_without_a_verdict_records_the_last_contrarian_files_verdict(root):
    run_dir = tech_run(root, "VERDICT: REJECTED\n", "Fixed.\n\nVERDICT: APPROVED\n")

    result = finalize(root, run_dir, "--status", "completed")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "APPROVED"


def test_the_last_contrarian_file_is_chosen_by_iteration_number_not_by_name(root):
    texts = ["VERDICT: REJECTED\n"] * 9 + ["VERDICT: APPROVED\n"]
    run_dir = tech_run(root, *texts)

    result = finalize(root, run_dir, "--status", "completed")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "APPROVED"


def test_a_rejecting_last_contrarian_is_recorded_as_rejected(root):
    run_dir = tech_run(root, "VERDICT: REJECTED\n")

    result = finalize(root, run_dir, "--status", "completed")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "REJECTED"


def test_a_studio_run_records_the_verdict_integrator_md_ends_with(root):
    run_dir = studio_run(root, "### Integrator Contrarian\n\nSound.\n\nVERDICT: APPROVED\n")

    result = finalize(root, run_dir, "--status", "completed")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "APPROVED"


def test_a_matching_verdict_flag_is_accepted(root):
    run_dir = tech_run(root, "VERDICT: REJECTED\n")

    result = finalize(root, run_dir, "--status", "completed", "--verdict", "rejected")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "REJECTED"


def test_a_contrarian_that_quotes_an_earlier_verdict_is_read_by_its_own_line(root):
    text = "Last round said:\n\n> VERDICT: REJECTED\n\n```\nVERDICT: REJECTED\n```\n\nVERDICT: APPROVED\n"
    run_dir = tech_run(root, text)

    result = finalize(root, run_dir, "--status", "completed", "--verdict", "REJECTED")

    assert result.returncode != 0
    assert recorded_verdict(run_dir) == ""


def snapshot(root: Path, run_dir: Path) -> dict[str, str | None]:
    files = {
        "run": run_dir / "run.json",
        "index": root / "output" / "index.md",
        "log": root / "knowledge" / "run_log.md",
    }
    return {name: path.read_text() if path.exists() else None for name, path in files.items()}


def test_a_different_verdict_flag_is_refused_and_changes_nothing(root):
    run_dir = tech_run(root, "VERDICT: REJECTED\n", "VERDICT: APPROVED\n")
    first = finalize(root, run_dir, "--status", "completed")
    assert first.returncode == 0, first.stderr
    before = snapshot(root, run_dir)
    assert before["index"] is not None and before["log"] is not None

    result = finalize(root, run_dir, "--status", "completed", "--verdict", "REJECTED")

    assert result.returncode != 0
    assert result.stderr.splitlines() == [
        "Error: --verdict REJECTED does not match the debate's verdict, APPROVED. Nothing was written.",
        "  Fix: drop --verdict to record APPROVED, or finalize with --status stopped.",
        "  See studio/commands/run-phase.md (`studio prompt run-phase` prints it)",
    ]
    assert snapshot(root, run_dir) == before


def test_a_different_verdict_flag_on_a_studio_run_is_refused_and_writes_nothing(root):
    run_dir = studio_run(root, "VERDICT: REJECTED\n")
    before = snapshot(root, run_dir)

    result = finalize(root, run_dir, "--status", "completed", "--verdict", "APPROVED")

    assert result.returncode != 0
    assert snapshot(root, run_dir) == before


def test_a_stopped_run_finalizes_with_any_verdict(root):
    run_dir = tech_run(root, "VERDICT: APPROVED\n")

    result = finalize(root, run_dir, "--status", "stopped", "--verdict", "REJECTED")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "REJECTED"


@pytest.mark.parametrize(
    "contrarian_text",
    ["No verdict line here.\n", "VERDICT: REJECTED\n\nVERDICT: APPROVED\n"],
)
def test_a_debate_without_one_verdict_line_finalizes_with_the_flag_as_before(root, contrarian_text):
    run_dir = tech_run(root, contrarian_text)

    result = finalize(root, run_dir, "--status", "completed", "--verdict", "N/A")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == "N/A"


def test_a_debate_without_a_verdict_line_and_no_flag_records_no_verdict(root):
    run_dir = tech_run(root, "No verdict line here.\n")

    result = finalize(root, run_dir, "--status", "completed")

    assert result.returncode == 0, result.stderr
    assert recorded_verdict(run_dir) == ""


@pytest.mark.parametrize("phase", ["tech", "studio"])
def test_the_generated_instructions_do_not_pass_a_verdict_on_the_completed_path(root, phase):
    run_dir = prepare(root, phase)
    instructions = (run_dir / "instructions.md").read_text()

    assert "finalize --phase" in instructions
    assert "--verdict" not in instructions
