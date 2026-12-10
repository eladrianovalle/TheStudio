import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import findings
import install
import run_phase
from integrations.slack_digest import INTEGRATIONS_FILENAME, load_integrations_config
from conftest import record_fixture_roles, make_prepare_args, make_finalize_args


def test_prepare_and_finalize_creates_index_and_log(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id

    assert run_dir.exists()
    assert (run_dir / "instructions.md").exists()

    (run_dir / "advocate_1.md").write_text("Advocate output", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text("Contrarian output", encoding="utf-8")
    (run_dir / "summary.md").write_text("Summary output\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    meta = run_phase.load_json(run_dir / "run.json")
    assert meta["iterations_run"] == 1
    assert "hours" not in meta and "cost" not in meta

    index_contents = (studio_root / "output/index.md").read_text(encoding="utf-8")
    assert run_id in index_contents

    log_contents = (studio_root / "knowledge/run_log.md").read_text(encoding="utf-8")
    assert run_id in log_contents
    assert "Hours:" not in log_contents and "Cost:" not in log_contents


def test_finalize_requires_required_artifacts(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="design"))
    run_dir = studio_root / "output" / "design" / run_id

    (run_dir / "summary.md").write_text("Summary only\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")

    with pytest.raises(FileNotFoundError):
        run_phase.finalize_run(
            make_finalize_args(
                phase="design",
                run_id=run_id,
                verdict="REJECTED",
            )
        )


def _prepare_studio_run(studio_root):
    run_id = run_phase.prepare_run(
        make_prepare_args(phase="studio", roles=["+marketing", "+engineering", "-design"])
    )
    run_dir = studio_root / "output" / "studio" / run_id
    invited = json.loads((run_dir / "run.json").read_text())["studio_roles"]["invited"]
    assert {"marketing", "engineering"} <= set(invited)
    (run_dir / "summary.md").write_text("# Summary\n\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    return run_id, run_dir


def test_finalize_refuses_a_studio_run_with_no_integrator_file(studio_root):
    run_id, run_dir = _prepare_studio_run(studio_root)
    (run_dir / "advocate--marketing--01.md").write_text("# Advocate\n", encoding="utf-8")
    (run_dir / "contrarian--marketing--01.md").write_text("VERDICT: APPROVED\n", encoding="utf-8")
    status_before = json.loads((run_dir / "run.json").read_text())["status"]

    with pytest.raises(FileNotFoundError) as refusal:
        run_phase.finalize_run(make_finalize_args(phase="studio", run_id=run_id))

    assert "Missing integrator roadmap (integrator.md)." in str(refusal.value)
    assert "No Studio role produced" not in str(refusal.value)
    assert json.loads((run_dir / "run.json").read_text())["status"] == status_before


def test_finalize_refuses_a_studio_run_where_no_role_completed_both_stances(studio_root):
    run_id, run_dir = _prepare_studio_run(studio_root)
    (run_dir / "integrator.md").write_text("# Integrator\n", encoding="utf-8")
    (run_dir / "advocate--marketing--01.md").write_text("# Advocate\n", encoding="utf-8")
    (run_dir / "contrarian--engineering--01.md").write_text("VERDICT: APPROVED\n", encoding="utf-8")
    status_before = json.loads((run_dir / "run.json").read_text())["status"]

    with pytest.raises(FileNotFoundError) as refusal:
        run_phase.finalize_run(make_finalize_args(phase="studio", run_id=run_id))

    assert "No Studio role produced both advocate and contrarian artifacts." in str(refusal.value)
    assert "integrator.md" not in str(refusal.value)
    assert json.loads((run_dir / "run.json").read_text())["status"] == status_before


def test_parse_cli_args_normalizes_prepare_roles_tokens():
    args = run_phase.parse_cli_args(
        [
            "prepare",
            "--phase",
            "studio",
            "--text",
            "Role selection check",
            "--roles",
            "+product",
            "+engineering",
            "+qa",
            "-marketing",
            "--max-iterations",
            "3",
        ]
    )

    assert args.command == "prepare"
    assert args.roles == ["+product", "+engineering", "+qa", "-marketing"]


def test_resolve_studio_roles_returns_none_for_non_studio(studio_root):
    args = make_prepare_args(phase="market")
    role_meta, role_details = run_phase._resolve_studio_roles(args)
    assert role_meta is None
    assert role_details is None


def test_resolve_studio_roles_returns_roles_for_studio(studio_root):
    args = make_prepare_args(phase="studio")
    role_meta, role_details = run_phase._resolve_studio_roles(args)
    assert role_meta is not None
    assert "invited" in role_meta
    assert len(role_meta["invited"]) > 0
    assert role_details is not None
    assert len(role_details) == len(role_meta["invited"])


def test_resolve_scopes_disabled_with_no_scopes_flag(studio_root):
    args = make_prepare_args(no_scopes=True)
    config, alloc, meta = run_phase._resolve_scopes(args)
    assert config is None
    assert alloc is None
    assert meta is None


def test_build_run_meta_structure(studio_root):
    now = run_phase.utc_now()
    meta = run_phase._build_run_meta(
        phase="tech", text="Build API", now=now,
        run_id="run_tech_20260307_120000",
        args=make_prepare_args(phase="tech"),
        studio_role_meta=None, scopes_meta=None,
    )
    assert meta["run_id"] == "run_tech_20260307_120000"
    assert meta["phase"] == "tech"
    assert meta["input"] == "Build API"
    assert meta["status"] == "PENDING"
    assert "storage" in meta


def test_instruction_doc_uses_generic_title(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "Studio Instructions" in instructions
    assert "Cascade" not in instructions


def test_instruction_doc_has_think_first_checkpoint(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "Think-First Checkpoint" in instructions
    assert "what you understand the objective to be" in instructions
    assert "correct analysis of the wrong problem" in instructions


def test_instruction_doc_has_contrarian_editor_mandate(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "Contrarian Mandate" in instructions
    assert "Default to deletion" in instructions


def test_design_phase_has_slop_blacklist_and_goodwill_reservoir(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="design"))
    run_dir = studio_root / "output" / "design" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "AI-slop blacklist" in instructions
    assert "Goodwill Reservoir" in instructions
    assert "embarrassment self-gate" in instructions


@pytest.mark.parametrize("phase", ["market", "design"])
def test_codeless_phases_get_no_code_index_instruction(studio_root, phase):
    run_id = run_phase.prepare_run(make_prepare_args(phase=phase))
    run_dir = studio_root / "output" / phase / run_id
    instructions = (run_dir / "instructions.md").read_text().lower()
    assert "contrarian mandate" in instructions
    for phrase in ("code index", "symbol search", "file:line", "grep"):
        assert phrase not in instructions, (
            f"{phase} instructions must not carry a code-index instruction ({phrase!r})"
        )


def test_market_phase_omits_design_critique_guide(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="market"))
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "AI-slop blacklist" not in instructions
    assert "Goodwill Reservoir" not in instructions
    assert "embarrassment self-gate" not in instructions


def test_tech_phase_omits_design_critique_guide(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="tech"))
    run_dir = studio_root / "output" / "tech" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "AI-slop blacklist" not in instructions
    assert "Goodwill Reservoir" not in instructions
    assert "embarrassment self-gate" not in instructions


def test_instruction_doc_folds_the_preflight_into_the_first_advocate(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "Open-Questions Pre-Flight" not in instructions
    assert "Step 0" not in instructions
    assert "The first advocate opens with its open questions." in instructions
    assert "`decisions.md` in the run directory or the repository already answers" in instructions


def test_question_mode_omits_editor_mandate_and_preflight(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(mode="questions"))
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()
    assert "Contrarian Mandate" not in instructions
    assert "Default to deletion" not in instructions
    assert "Open-Questions Pre-Flight" not in instructions


def test_output_root_defaults_to_origin_repo_when_running_outside_studio(tmp_path, monkeypatch):
    studio_root = tmp_path / "studio_src" / "studio"
    studio_root.mkdir(parents=True)
    project_root = tmp_path / "game_repo"
    project_root.mkdir()

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(project_root)

    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    output_root = run_phase.get_output_root()
    knowledge_path = run_phase.get_knowledge_log_path()

    assert output_root == project_root / ".studio" / "output"
    assert knowledge_path == project_root / ".studio" / "knowledge" / "run_log.md"


def test_artifact_root_cli_override(tmp_path, monkeypatch):
    studio_root = tmp_path / "studio"
    studio_root.mkdir()
    explicit_root = tmp_path / "explicit_target"
    explicit_root.mkdir()

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(tmp_path / "should_be_ignored"))
    monkeypatch.chdir(studio_root)
    monkeypatch.setattr(run_phase, "_artifact_root_override", explicit_root)

    output_root = run_phase.get_output_root()
    assert output_root == explicit_root / ".studio" / "output"


def _make_source_repo(tmp_path, monkeypatch):
    repo_root = tmp_path / "TheGameStudio"
    studio_root = repo_root / "studio"
    studio_root.mkdir(parents=True)
    (repo_root / ".studio").mkdir()

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    monkeypatch.setattr(run_phase, "_artifact_root_warned", False)
    return repo_root, studio_root


def test_artifact_root_is_studio_dir_when_run_from_source_repo_root(tmp_path, monkeypatch):
    repo_root, studio_root = _make_source_repo(tmp_path, monkeypatch)
    monkeypatch.chdir(repo_root)

    assert Path.cwd().resolve() != studio_root.resolve()

    assert run_phase.get_artifact_root() == studio_root.resolve()
    assert run_phase.get_output_root() == studio_root.resolve() / "output"


def test_source_repo_resolves_integrations_config_inside_studio(tmp_path, monkeypatch):
    repo_root, studio_root = _make_source_repo(tmp_path, monkeypatch)
    monkeypatch.chdir(repo_root)

    resolved = run_phase.get_artifact_root() / ".studio" / INTEGRATIONS_FILENAME

    assert resolved == studio_root.resolve() / ".studio" / INTEGRATIONS_FILENAME
    assert resolved != repo_root.resolve() / ".studio" / INTEGRATIONS_FILENAME


def test_no_integrations_config_means_no_webhook_post(tmp_path, monkeypatch):
    repo_root, studio_root = _make_source_repo(tmp_path, monkeypatch)
    monkeypatch.chdir(repo_root)
    assert not (studio_root / ".studio" / INTEGRATIONS_FILENAME).exists()

    config = load_integrations_config(run_phase.get_artifact_root())

    assert config == {}
    assert not any(config.get(target, {}).get("enabled") for target in ("slack", "n8n"))


def test_artifact_root_is_studio_dir_when_run_from_studio_dir(tmp_path, monkeypatch):
    _repo_root, studio_root = _make_source_repo(tmp_path, monkeypatch)
    monkeypatch.chdir(studio_root)

    assert Path.cwd().resolve() == studio_root.resolve()
    assert run_phase.get_artifact_root() == studio_root.resolve()


def test_artifact_root_is_consuming_repo_for_installed_snapshot(tmp_path, monkeypatch):
    repo_root = tmp_path / "my_game"
    studio_root = repo_root / ".studio" / "source"
    studio_root.mkdir(parents=True)
    (repo_root / ".studio" / "VERSION").write_text("1.0.0\n", encoding="utf-8")

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    monkeypatch.setattr(run_phase, "_artifact_root_warned", False)

    monkeypatch.chdir(repo_root)
    assert run_phase.get_artifact_root() == repo_root.resolve()

    monkeypatch.chdir(repo_root / ".studio")
    assert run_phase.get_artifact_root() == repo_root.resolve()


def test_artifact_root_is_cwd_for_scaffolded_repo_with_bare_studio_dir(tmp_path, monkeypatch):
    studio_root = tmp_path / "studio_src" / "studio"
    studio_root.mkdir(parents=True)
    game_repo = tmp_path / "my_game"
    (game_repo / ".studio").mkdir(parents=True)

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    monkeypatch.setattr(run_phase, "_artifact_root_warned", False)
    monkeypatch.chdir(game_repo)

    assert run_phase.get_artifact_root() == game_repo.resolve()


def test_artifact_root_flag_and_env_still_win_in_source_repo(tmp_path, monkeypatch):
    repo_root, _studio_root = _make_source_repo(tmp_path, monkeypatch)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(repo_root)

    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(elsewhere))
    assert run_phase.get_artifact_root() == elsewhere.resolve()

    monkeypatch.setattr(run_phase, "_artifact_root_override", elsewhere)
    assert run_phase.get_artifact_root() == elsewhere.resolve()


def test_source_repo_prepare_writes_no_bridge_doc(tmp_path, monkeypatch):
    from conftest import _seed_studio_root

    repo_root, studio_root = _make_source_repo(tmp_path, monkeypatch)
    _seed_studio_root(studio_root)
    (studio_root / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").write_text("template", encoding="utf-8")
    monkeypatch.chdir(repo_root)

    run_id = run_phase.prepare_run(make_prepare_args(phase="tech", text="Source repo run"))

    assert (studio_root / "output" / "tech" / run_id / "instructions.md").exists()
    assert not (repo_root / "docs" / "studio-bridge.md").exists()
    assert not (repo_root / ".studio" / "output").exists()


def test_cross_repo_prepare_creates_artifacts_in_caller_repo(tmp_path, monkeypatch):
    from conftest import _seed_studio_root

    studio_root = tmp_path / "studio_src" / "studio"
    studio_root.mkdir(parents=True)
    _seed_studio_root(studio_root)

    game_repo = tmp_path / "my_game"
    game_repo.mkdir()

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(game_repo)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    run_id = run_phase.prepare_run(make_prepare_args(phase="market", text="Test cross-repo"))

    run_dir = game_repo / ".studio" / "output" / "market" / run_id
    assert run_dir.exists(), f"Expected run dir at {run_dir}"
    assert (run_dir / "instructions.md").exists()
    assert (run_dir / "run.json").exists()

    studio_output = studio_root / "output" / "market" / run_id
    assert not studio_output.exists(), "Artifacts should NOT be in Studio repo"

    index_path = game_repo / ".studio" / "output" / "index.md"
    assert index_path.exists()
    assert run_id in index_path.read_text()


def test_the_real_template_carries_the_string_the_scaffold_substitutes_on():
    template = (
        Path(__file__).resolve().parents[1] / "docs" / "STUDIO_BRIDGE_TEMPLATE.md"
    ).read_text(encoding="utf-8")
    assert 'export STUDIO_ROOT="/path/to/studio"' in template, (
        "the shipped bridge template no longer carries the literal that "
        "run_phase._ensure_bridge_doc substitutes on, so a new repo's bridge doc would "
        "keep the placeholder path"
    )


def test_cross_repo_scaffold_creates_bridge_doc(tmp_path, monkeypatch):
    from conftest import _seed_studio_root

    studio_root = tmp_path / "studio_src" / "studio"
    studio_root.mkdir(parents=True)
    _seed_studio_root(studio_root)

    template_dir = studio_root / "docs"
    template_dir.mkdir(exist_ok=True)
    (template_dir / "STUDIO_BRIDGE_TEMPLATE.md").write_text(
        "# Studio Bridge\nexport STUDIO_ROOT=\"/path/to/studio\"\n", encoding="utf-8"
    )

    game_repo = tmp_path / "my_game2"
    game_repo.mkdir()

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(game_repo)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    run_phase.prepare_run(make_prepare_args(phase="market", text="Scaffold test"))

    assert (game_repo / ".studio").is_dir()
    assert (game_repo / ".studio" / "output").is_dir()
    assert (game_repo / ".studio" / "knowledge").is_dir()

    bridge = game_repo / "docs" / "studio-bridge.md"
    assert bridge.exists()
    content = bridge.read_text()
    assert str(studio_root.resolve()) in content


def test_cross_repo_scaffold_skips_existing_bridge(tmp_path, monkeypatch):
    from conftest import _seed_studio_root

    studio_root = tmp_path / "studio_src" / "studio"
    studio_root.mkdir(parents=True)
    _seed_studio_root(studio_root)
    (studio_root / "docs").mkdir(exist_ok=True)
    (studio_root / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").write_text("template", encoding="utf-8")

    game_repo = tmp_path / "my_game3"
    game_repo.mkdir()

    (game_repo / "docs").mkdir()
    (game_repo / "docs" / "studio-bridge.md").write_text("CUSTOM BRIDGE", encoding="utf-8")

    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.chdir(game_repo)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    run_phase.prepare_run(make_prepare_args(phase="market", text="Existing bridge test"))

    bridge = game_repo / "docs" / "studio-bridge.md"
    assert bridge.read_text() == "CUSTOM BRIDGE"


def test_instructions_finalize_snippet_uses_absolute_path(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="market", text="Absolute path test"))
    run_dir = studio_root / "output" / "market" / run_id
    instructions = (run_dir / "instructions.md").read_text()

    assert "/run_phase.py" in instructions
    assert "finalize --phase market" in instructions


def test_finalize_updates_status_to_completed(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id

    meta_before = run_phase.load_json(run_dir / "run.json")
    assert meta_before["status"] == "PENDING"

    (run_dir / "advocate_1.md").write_text("Advocate output", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text("Contrarian output", encoding="utf-8")
    (run_dir / "summary.md").write_text("Summary output\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    meta_after = run_phase.load_json(run_dir / "run.json")
    assert meta_after["status"] == "COMPLETED"
    assert meta_after["verdict"] == "APPROVED"
    assert meta_after["iterations_run"] == 1


def test_finalize_updates_status_to_rejected(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args(phase="design"))
    run_dir = studio_root / "output" / "design" / run_id

    (run_dir / "advocate_1.md").write_text("Advocate output", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text("Contrarian output", encoding="utf-8")
    (run_dir / "summary.md").write_text("Summary output\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)

    run_phase.finalize_run(
        make_finalize_args(phase="design", run_id=run_id, verdict="REJECTED")
    )

    meta_after = run_phase.load_json(run_dir / "run.json")
    assert meta_after["status"] == "COMPLETED"
    assert meta_after["verdict"] == "REJECTED"


def test_prepare_with_scopes_integration(studio_root):
    scopes_dir = studio_root / ".studio"
    scopes_dir.mkdir(parents=True, exist_ok=True)
    (scopes_dir / "scopes.toml").write_text(
        '[scopes.high_level]\n'
        'focus = "Architecture and strategic decisions"\n'
        'max_iterations = 3\n'
        '\n'
        '[scopes.implementation]\n'
        'focus = "Detailed design and API contracts"\n'
        'max_iterations = 2\n',
        encoding="utf-8",
    )

    run_id = run_phase.prepare_run(
        make_prepare_args(no_scopes=False, max_iterations=5)
    )
    run_dir = studio_root / "output" / "market" / run_id

    instructions = (run_dir / "instructions.md").read_text(encoding="utf-8")
    assert "high_level" in instructions.lower() or "High Level" in instructions


class _DP:
    def __init__(self, priority, answer=None):
        self.priority = priority
        self.answer = answer


def test_aggregate_stats_empty():
    agg = run_phase.aggregate_stats([])
    assert agg["total_runs"] == 0
    assert agg["approval_rate"] is None
    assert "ratings" not in agg


def test_aggregate_stats_full():
    runs = [
        {
            "run_id": "run_market_1", "phase": "market", "status": "COMPLETED",
            "verdict": "APPROVED",
            "_decisions": [_DP("P0", answer="yes"), _DP("P2")],
        },
        {
            "run_id": "run_market_2", "phase": "market", "status": "COMPLETED",
            "verdict": "REJECTED",
            "_decisions": [_DP("P1")],
        },
        {
            "run_id": "run_tech_1", "phase": "tech", "status": "PENDING",
            "verdict": "UNKNOWN",
            "_decisions": [],
        },
    ]
    agg = run_phase.aggregate_stats(runs)

    assert agg["total_runs"] == 3
    assert agg["by_phase"] == {"market": 2, "tech": 1}
    assert agg["by_status"] == {"COMPLETED": 2, "PENDING": 1}
    assert agg["verdicts"] == {"APPROVED": 1, "REJECTED": 1, "UNKNOWN": 1}
    assert agg["approval_rate"] == 0.5

    assert agg["decisions"]["total"] == 3
    assert agg["decisions"]["by_priority"] == {"P0": 1, "P1": 1, "P2": 1}
    assert agg["decisions"]["answered"] == 1
    assert agg["decisions"]["answer_rate"] == 1 / 3


def test_parse_usage_log():
    text = (
        "2026-01-01T00:00:00 | prepare | market | deliverables | roles= | scoped=false\n"
        "2026-01-02T00:00:00 | prepare | studio | deliverables | roles=product,design | scoped=true\n"
        "2026-01-03T00:00:00 | prepare | market | questions | roles= | scoped=false\n"
        "garbage line that should be skipped\n"
    )
    usage = run_phase._parse_usage_log(text)
    assert usage["total"] == 3
    assert usage["by_phase"] == {"market": 2, "studio": 1}
    assert usage["by_mode"] == {"deliverables": 2, "questions": 1}
    assert usage["scoped"] == {"true": 1, "false": 2}


def test_format_stats_smoke():
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "market", "status": "COMPLETED",
         "verdict": "APPROVED", "_decisions": []},
    ])
    out = run_phase.format_stats(agg)
    assert "Studio Cross-Run Stats" in out
    assert "Total runs: 1" in out


def _spec(status="shipped", *, slug="a-feature", impact="minor", changed="it changed a thing"):
    return (
        "---\n"
        f"feature: A Feature\n"
        f"slug: {slug}\n"
        f"status: {status}\n"
        f"shipped_impact: {impact}\n"
        f"shipped_changed: {changed}\n"
        "---\n\n"
        "# A Feature\n\nProse that says status: shipped without meaning it.\n"
    )


def test_summarize_shipped_specs_empty():
    from stats import summarize_shipped_specs
    summary = summarize_shipped_specs([])
    assert summary["records"] == 0
    assert summary["impact"] == {"none": 0, "minor": 0, "major": 0}
    assert summary["recent_changed"] == []


def test_summarize_shipped_specs_tallies_impact_and_keeps_change_lines():
    from stats import summarize_shipped_specs
    summary = summarize_shipped_specs([
        {"slug": "one", "impact": "major", "changed": "cut lobby scope in half"},
        {"slug": "two", "impact": "minor", "changed": "docs stopped lying"},
        {"slug": "three", "impact": "major", "changed": ""},
        {"slug": "four", "impact": "huge", "changed": "unrecognized bucket"},
    ])
    assert summary["records"] == 4
    assert summary["impact"] == {"none": 0, "minor": 1, "major": 2}
    assert [item["slug"] for item in summary["recent_changed"]] == ["one", "two", "four"]


def test_summarize_shipped_specs_keeps_only_the_last_eight_change_lines():
    from stats import summarize_shipped_specs
    summary = summarize_shipped_specs([
        {"slug": f"spec-{i}", "impact": "minor", "changed": f"change {i}"}
        for i in range(12)
    ])
    assert summary["records"] == 12
    assert [item["slug"] for item in summary["recent_changed"]] == [
        f"spec-{i}" for i in range(4, 12)
    ]


def test_format_stats_renders_the_shipped_specs_block():
    from stats import summarize_shipped_specs
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "tech", "status": "COMPLETED",
         "verdict": "APPROVED", "_decisions": []},
    ])
    shipped = summarize_shipped_specs([
        {"slug": "doc-parity-tests", "impact": "minor",
         "changed": "a new CLI command can no longer ship undocumented"},
    ])
    out = run_phase.format_stats(agg, shipped_specs=shipped)
    assert "Shipped features (from specs/):" in out
    assert "1 spec(s) at status: shipped" in out
    assert "Impact:  none=0 minor=1 major=0" in out
    assert "[doc-parity-tests] a new CLI command can no longer ship undocumented" in out


def test_format_stats_truncates_a_long_change_line():
    from stats import summarize_shipped_specs
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "tech", "status": "COMPLETED",
         "verdict": "APPROVED", "_decisions": []},
    ])
    shipped = summarize_shipped_specs([
        {"slug": "long", "impact": "major", "changed": "x" * 200},
    ])
    out = run_phase.format_stats(agg, shipped_specs=shipped)
    rendered = next(line for line in out.splitlines() if "[long]" in line)
    assert rendered.strip() == f"[long] {'x' * 77}..."


def test_format_stats_shipped_specs_empty_state_is_one_line():
    from stats import summarize_shipped_specs
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "tech", "status": "COMPLETED",
         "verdict": "APPROVED", "_decisions": []},
    ])
    out = run_phase.format_stats(agg, shipped_specs=summarize_shipped_specs([]))
    empty_state = [line for line in out.splitlines() if "No shipped features recorded yet" in line]
    assert empty_state == [
        "  No shipped features recorded yet — a spec gains a line here when its "
        "frontmatter says status: shipped."
    ]


def test_format_stats_shows_shipped_specs_with_no_runs_at_all():
    from stats import summarize_shipped_specs
    shipped = summarize_shipped_specs([
        {"slug": "first-thing", "impact": "major", "changed": "the very first landing"},
    ])
    out = run_phase.format_stats(run_phase.aggregate_stats([]), shipped_specs=shipped)
    assert "No local runs found yet" in out
    assert "Shipped features (from specs/):" in out
    assert "[first-thing] the very first landing" in out


def test_get_specs_dir_climbs_out_of_studio_in_the_source_repo(tmp_path, monkeypatch):
    studio_root = tmp_path / "TheGameStudio" / "studio"
    studio_root.mkdir(parents=True)
    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(studio_root))
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    assert run_phase.get_specs_dir() == studio_root.parent / "specs"


def test_get_specs_dir_is_studio_local_in_a_consuming_repo(tmp_path, monkeypatch):
    repo, snapshot = _installed(tmp_path, monkeypatch)
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(repo))

    assert run_phase.get_specs_dir() == repo / ".studio" / "specs"
    assert snapshot not in run_phase.get_specs_dir().parents


def test_shipped_spec_records_reads_only_shipped_specs(tmp_path, monkeypatch):
    studio_root = tmp_path / "TheGameStudio" / "studio"
    studio_root.mkdir(parents=True)
    specs = studio_root.parent / "specs"
    specs.mkdir()
    (specs / "shipped-one.md").write_text(
        _spec(slug="shipped-one", impact="major", changed="cut the volunteer path"),
        encoding="utf-8",
    )
    (specs / "still-approved.md").write_text(_spec("approved", slug="still-approved"), encoding="utf-8")
    (specs / "shipped-one-eval-results.md").write_text(_spec(slug="eval"), encoding="utf-8")
    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(studio_root))
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    records = run_phase._shipped_spec_records()

    assert records == [
        {"slug": "shipped-one", "impact": "major", "changed": "cut the volunteer path"}
    ]


def test_shipped_spec_records_is_empty_without_a_specs_dir(tmp_path, monkeypatch):
    studio_root = tmp_path / "TheGameStudio" / "studio"
    studio_root.mkdir(parents=True)
    monkeypatch.setenv("STUDIO_ROOT", str(studio_root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(studio_root))
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)

    assert run_phase._shipped_spec_records() == []


def _session(
    *,
    p0_surfaced=0,
    p0_assumed=0,
    iterations=1,
    rejections=0,
    mean_before=None,
    mean_after=None,
    answered_by_user=0,
    answered_by_assumption=0,
    finalized_iso="2026-01-01",
):
    return {
        "finalized_iso": finalized_iso,
        "convergence": {"iterations": iterations, "rejections": rejections},
        "decisions": {
            "surfaced": {"P0": p0_surfaced, "P1": 0, "P2": 0},
            "answered_by_user": answered_by_user,
            "answered_by_assumption": answered_by_assumption,
            "p0_assumed": p0_assumed,
        },
        "clarity": {"mean_before": mean_before, "mean_after": mean_after},
    }


def _legacy_session(*, total_tokens=0, shrink_ratio=0.0, **kwargs):
    record = _session(**kwargs)
    record["cost"] = {"total_tokens": total_tokens, "tokens_per_settled_decision": 999}
    record["editor"] = {"shrink_ratio": shrink_ratio}
    return record


def test_summarize_session_health_empty():
    from stats import summarize_session_health
    h = summarize_session_health([])
    assert h["records"] == 0
    assert h["assumed_p0_rate"] is None
    assert h["convergence"]["median_iterations"] is None
    assert h["convergence"]["rejection_rate"] is None
    assert h["clarity_gain"] is None
    assert h["trend"] is None


def test_summarize_session_health_reports_only_computed_signals():
    from stats import summarize_session_health
    h = summarize_session_health([_session(p0_surfaced=1, p0_assumed=1)])
    assert set(h) == {
        "records", "assumed_p0_rate", "convergence", "clarity_gain", "trend",
    }


def test_summarize_session_health_normal_set():
    from stats import summarize_session_health
    records = [
        _session(p0_surfaced=2, p0_assumed=1, iterations=3, rejections=2,
                 mean_before=0.4, mean_after=0.7,
                 answered_by_user=2, answered_by_assumption=1),
        _session(p0_surfaced=2, p0_assumed=0, iterations=1, rejections=0,
                 mean_before=0.5, mean_after=0.5,
                 answered_by_user=1, answered_by_assumption=0),
    ]
    h = summarize_session_health(records)
    assert h["records"] == 2
    assert h["assumed_p0_rate"] == 0.25
    assert h["convergence"]["median_iterations"] == 2
    assert h["convergence"]["rejection_rate"] == 0.5
    assert h["clarity_gain"] == pytest.approx(0.15)
    assert h["trend"] is None


def test_summarize_session_health_reads_records_written_before_the_cut():
    from stats import summarize_session_health
    old = _legacy_session(
        p0_surfaced=2, p0_assumed=1, iterations=3, rejections=2,
        mean_before=0.4, mean_after=0.7, total_tokens=6000,
        answered_by_user=2, answered_by_assumption=1, shrink_ratio=0.3,
    )
    new = _session(
        p0_surfaced=2, p0_assumed=0, iterations=1, rejections=0,
        mean_before=0.5, mean_after=0.5,
        answered_by_user=1, answered_by_assumption=0,
    )
    assert "cost" in old and "editor" in old

    mixed = summarize_session_health([old, new])
    assert mixed["records"] == 2
    assert mixed["assumed_p0_rate"] == 0.25
    assert mixed["convergence"]["median_iterations"] == 2
    assert mixed["convergence"]["rejection_rate"] == 0.5
    assert mixed["clarity_gain"] == pytest.approx(0.15)

    stripped = {k: v for k, v in old.items() if k not in ("cost", "editor")}
    assert summarize_session_health([old]) == summarize_session_health([stripped])


def test_summarize_session_health_tolerates_missing_fields():
    from stats import summarize_session_health
    records = [
        {"convergence": {"iterations": 2}},
        {"decisions": {}, "clarity": {}},
        _session(mean_before=0.2, mean_after=0.6),
    ]
    h = summarize_session_health(records)
    assert h["records"] == 3
    assert h["assumed_p0_rate"] is None
    assert h["clarity_gain"] == pytest.approx(0.4)


def test_summarize_session_health_assumed_p0_divide_by_zero():
    from stats import summarize_session_health
    h = summarize_session_health([_session(p0_surfaced=0, p0_assumed=0)])
    assert h["assumed_p0_rate"] is None
    h2 = summarize_session_health([_session(p0_surfaced=4, p0_assumed=3)])
    assert h2["assumed_p0_rate"] == 0.75


def test_summarize_session_health_trend_split():
    from stats import summarize_session_health
    earlier = [_session(p0_surfaced=1, p0_assumed=1, iterations=4) for _ in range(3)]
    recent = [_session(p0_surfaced=1, p0_assumed=0, iterations=1) for _ in range(3)]
    h = summarize_session_health(earlier + recent)
    assert h["trend"] is not None
    assert h["trend"]["earlier"]["records"] == 3
    assert h["trend"]["recent"]["records"] == 3
    assert h["trend"]["earlier"]["assumed_p0_rate"] == 1.0
    assert h["trend"]["recent"]["assumed_p0_rate"] == 0.0
    assert h["trend"]["earlier"]["convergence"]["median_iterations"] == 4
    assert h["trend"]["recent"]["convergence"]["median_iterations"] == 1


def _session_health_lines(out):
    block = out.split("Session health (auto-measured at finalize):")[1]
    lines = []
    for line in block.splitlines()[1:]:
        if not line.startswith("  "):
            break
        lines.append(line.strip())
    return lines


def test_format_stats_renders_session_health():
    from stats import summarize_session_health
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "market", "status": "COMPLETED",
         "verdict": "APPROVED", "_rating": None, "_decisions": []},
    ])
    health = summarize_session_health([
        _session(p0_surfaced=2, p0_assumed=1, mean_before=0.3, mean_after=0.6,
                 answered_by_user=2),
    ])
    out = run_phase.format_stats(agg, session_health=health)
    assert "Session health" in out
    assert "Assumed-P0 rate: 50%" in out

    lines = _session_health_lines(out)
    assert len(lines) == 4
    assert lines[0] == "1 finalized session(s) on record"
    assert [line.split(":")[0] for line in lines[1:]] == [
        "Assumed-P0 rate", "Convergence", "Clarity gain",
    ]


def test_format_stats_session_health_trend_needs_six_records():
    from stats import summarize_session_health
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "market", "status": "COMPLETED",
         "verdict": "APPROVED", "_rating": None, "_decisions": []},
    ])
    records = [_session(p0_surfaced=1, p0_assumed=1, iterations=3) for _ in range(3)]
    records += [_session(p0_surfaced=1, p0_assumed=0, iterations=1) for _ in range(3)]

    five = run_phase.format_stats(agg, session_health=summarize_session_health(records[:5]))
    assert "Trend" not in five
    assert len(_session_health_lines(five)) == 4

    six = run_phase.format_stats(agg, session_health=summarize_session_health(records))
    lines = _session_health_lines(six)
    assert len(lines) == 7
    assert lines[4].startswith("Trend (recent 3 vs earlier 3)")
    assert "Assumed-P0 rate: 100% -> 0%" in lines[5]
    assert "Median iterations: 3 -> 1" in lines[6]


def test_format_stats_omits_session_health_when_empty():
    from stats import summarize_session_health
    agg = run_phase.aggregate_stats([
        {"run_id": "r1", "phase": "market", "status": "COMPLETED",
         "verdict": "APPROVED", "metrics": {}, "_rating": None, "_decisions": []},
    ])
    out = run_phase.format_stats(agg, session_health=summarize_session_health([]))
    assert "Session health" not in out


class _FakeStdin:
    def __init__(self, tty):
        self._tty = tty

    def isatty(self):
        return self._tty


def test_finalize_asks_for_nothing_even_at_a_terminal(studio_root, monkeypatch, capsys):
    monkeypatch.setattr(run_phase.sys, "stdin", _FakeStdin(True))
    monkeypatch.setattr("builtins.input", lambda *a: pytest.fail("finalize asked for input"))

    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    (run_dir / "advocate_1.md").write_text("a", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text("c", encoding="utf-8")
    (run_dir / "summary.md").write_text("s\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    out = capsys.readouterr().out
    assert f"Finalized {run_id}" in out, "finalize never ran, so it proves nothing"
    assert "Rate this run" not in out
    assert "rate --run-dir" not in out
    assert not (run_dir / "rating.json").exists()


class TestIsSameObjective:
    def test_same_input_returns_true(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"input": "Build a farming sim"})
        assert run_phase._is_same_objective(run_dir, "Build a farming sim") is True

    def test_different_input_returns_false(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"input": "Build a farming sim"})
        assert run_phase._is_same_objective(run_dir, "Add multiplayer lobby") is False

    def test_case_insensitive(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"input": "Build a Farming Sim"})
        assert run_phase._is_same_objective(run_dir, "build a farming sim") is True

    def test_whitespace_normalized(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"input": "Build  a   farming   sim"})
        assert run_phase._is_same_objective(run_dir, "Build a farming sim") is True

    def test_missing_run_json_returns_false(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        assert run_phase._is_same_objective(run_dir, "anything") is False

    def test_missing_input_key_returns_false(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"phase": "market"})
        assert run_phase._is_same_objective(run_dir, "anything") is False

    def test_empty_input_returns_false(self, tmp_path):
        run_dir = tmp_path / "run_market_001"
        run_dir.mkdir()
        run_phase.write_json(run_dir / "run.json", {"input": ""})
        assert run_phase._is_same_objective(run_dir, "") is False


class TestFreshRunClarityReset:
    def test_fresh_run_clears_stale_clarity(self, studio_root):
        import time

        run_phase.prepare_run(make_prepare_args(text="Objective A"))

        clarity_path = studio_root / ".studio" / "clarity.json"
        clarity_path.parent.mkdir(parents=True, exist_ok=True)
        clarity_path.write_text('{"run_id": "old", "topics": [], "context": {"scope_label": "broad", "scope_description": "Objective A"}, "created_iso": "2026-01-01T00:00:00"}', encoding="utf-8")
        assert clarity_path.is_file()

        time.sleep(1.1)

        run_phase.prepare_run(make_prepare_args(text="Objective B"))
        assert not clarity_path.is_file(), "clarity.json should be cleared for a fresh run"

    def test_same_objective_preserves_clarity(self, studio_root):
        import time

        clarity_path = studio_root / ".studio" / "clarity.json"
        clarity_path.parent.mkdir(parents=True, exist_ok=True)

        run_phase.prepare_run(make_prepare_args(text="Same objective"))

        clarity_path.write_text('{"run_id": "existing", "topics": [{"topic": "core_loop", "display_name": "Core Loop", "score": 0.8, "answered_count": 3, "total_count": 5, "challenged_count": 0}], "context": {"scope_label": "broad", "scope_description": "Same objective"}, "created_iso": "2026-01-01T00:00:00"}', encoding="utf-8")

        time.sleep(1.1)

        run_phase.prepare_run(make_prepare_args(text="Same objective"))
        assert clarity_path.is_file(), "clarity.json should be preserved for same-objective rerun"

    def test_cross_phase_objective_change_clears_clarity(self, studio_root):
        import time

        clarity_path = studio_root / ".studio" / "clarity.json"
        clarity_path.parent.mkdir(parents=True, exist_ok=True)
        run_phase.prepare_run(make_prepare_args(phase="design", text="A maze game"))
        clarity_path.write_text('{"run_id": "maze", "topics": [], "context": {"scope_label": "broad", "scope_description": "A maze game"}, "created_iso": "2026-01-01T00:00:00"}', encoding="utf-8")

        time.sleep(1.1)

        run_phase.prepare_run(make_prepare_args(phase="tech", text="Build multiplayer lobby"))
        assert not clarity_path.is_file(), "cross-phase stale clarity should be cleared"

    def test_corrupt_clarity_self_heals(self, studio_root):
        import time

        clarity_path = studio_root / ".studio" / "clarity.json"
        clarity_path.parent.mkdir(parents=True, exist_ok=True)
        run_phase.prepare_run(make_prepare_args(phase="tech", text="Objective A"))
        clarity_path.write_text('{"run_id": "x", "topics": [], "cont', encoding="utf-8")

        time.sleep(1.1)

        run_phase.prepare_run(make_prepare_args(phase="tech", text="Objective B"))
        assert not clarity_path.is_file(), "corrupt clarity should be cleared, not crash"

    def test_global_same_objective_does_not_inject_cross_objective_rerun(self, studio_root):
        import time

        run_id_a = run_phase.prepare_run(make_prepare_args(phase="tech", text="Build lobby A"))
        run_dir_a = studio_root / "output" / "tech" / run_id_a
        (run_dir_a / "contrarian_1.md").write_text(
            "VERDICT: REJECTED\n1. This is terrible\n", encoding="utf-8"
        )

        clarity_path = studio_root / ".studio" / "clarity.json"
        clarity_path.parent.mkdir(parents=True, exist_ok=True)
        clarity_path.write_text('{"run_id": "b", "topics": [], "context": {"scope_label": "broad", "scope_description": "Build lobby B"}, "created_iso": "2026-01-01T00:00:00"}', encoding="utf-8")

        time.sleep(1.1)

        run_id_b = run_phase.prepare_run(make_prepare_args(phase="tech", text="Build lobby B"))
        run_dir_b = studio_root / "output" / "tech" / run_id_b
        instructions = (run_dir_b / "instructions.md").read_text()
        assert "This is terrible" not in instructions

    def test_fresh_run_skips_rerun_context(self, studio_root):
        run_id_1 = run_phase.prepare_run(make_prepare_args(text="Old objective"))
        run_dir_1 = studio_root / "output" / "market" / run_id_1
        (run_dir_1 / "contrarian_1.md").write_text(
            "VERDICT: REJECTED\n1. This is terrible\n", encoding="utf-8"
        )

        import time
        time.sleep(1.1)

        run_id_2 = run_phase.prepare_run(make_prepare_args(text="New objective"))
        run_dir_2 = studio_root / "output" / "market" / run_id_2
        instructions = (run_dir_2 / "instructions.md").read_text()

        assert "This is terrible" not in instructions
        assert "Prior Run" not in instructions


def _installed(tmp_path, monkeypatch, *, version=True):
    repo = tmp_path / "repo"
    snapshot = repo / ".studio" / "source"
    snapshot.mkdir(parents=True)
    if version:
        (repo / ".studio" / "VERSION").write_text("{}", encoding="utf-8")
    monkeypatch.setenv("STUDIO_ROOT", str(snapshot))
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    return repo, snapshot


def test_artifact_root_from_inside_snapshot_returns_repo_root(tmp_path, monkeypatch):
    repo, snapshot = _installed(tmp_path, monkeypatch)
    monkeypatch.chdir(snapshot)
    assert run_phase.get_artifact_root() == repo


def test_artifact_root_walks_up_to_installed_root(tmp_path, monkeypatch):
    repo, _ = _installed(tmp_path, monkeypatch)
    subdir = repo / "packages" / "app"
    subdir.mkdir(parents=True)
    monkeypatch.chdir(subdir)
    assert run_phase.get_artifact_root() == repo


def test_scopes_config_read_from_artifact_root(tmp_path, monkeypatch):
    repo, _ = _installed(tmp_path, monkeypatch)
    (repo / ".studio" / "scopes.toml").write_text(
        '[scopes.alignment]\nfocus = "x"\nmax_iterations = 99\n', encoding="utf-8"
    )
    monkeypatch.chdir(repo)
    _, _, meta = run_phase._resolve_scopes(
        argparse.Namespace(scopes=None, no_scopes=False, max_iterations=6)
    )
    assert meta is not None
    assert meta["config_path"] == (repo / ".studio" / "scopes.toml").as_posix()


def test_bridge_doc_created_even_when_studio_dir_exists(tmp_path):
    studio_root = tmp_path / "studio"
    (studio_root / "docs").mkdir(parents=True)
    (studio_root / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").write_text("# Bridge\n", encoding="utf-8")
    repo = tmp_path / "repo"
    (repo / ".studio").mkdir(parents=True)
    run_phase._scaffold_external_repo(repo, studio_root)
    assert (repo / "docs" / "studio-bridge.md").is_file()


def test_phase_from_run_id():
    assert run_phase._phase_from_run_id("run_market_20260101_120000") == "market"
    assert run_phase._phase_from_run_id("run_studio_20260101_120000") == "studio"
    with pytest.raises(ValueError):
        run_phase._phase_from_run_id("not_a_valid_id")


def test_prepare_json_output(studio_root, capsys):
    run_phase.prepare_run(make_prepare_args(text="json test", json=True))
    lines = [ln for ln in capsys.readouterr().out.strip().splitlines() if ln.strip()]
    payload = json.loads(lines[-1])
    assert payload["phase"] == "market"
    assert payload["run_id"].startswith("run_market_")
    assert payload["run_dir"] and payload["instructions"]


def test_finalize_derives_phase_when_omitted(studio_root):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    (run_dir / "advocate_1.md").write_text("a", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text("c", encoding="utf-8")
    (run_dir / "summary.md").write_text("s\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)
    run_phase.finalize_run(make_finalize_args(phase=None, run_id=run_id))
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert meta["status"] == "COMPLETED"


def test_extract_decisions_json_emits_count(studio_root, capsys):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    capsys.readouterr()
    run_phase.extract_decisions(
        argparse.Namespace(run_dir=run_dir, scope=None, show_all=False, json=True)
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"count": 0, "decisions": []}


def test_setup_defaults_step_count_ignores_retired_steps(tmp_path, capsys):
    import setup

    (tmp_path / ".studio").mkdir()
    setup.apply_defaults(tmp_path)
    setup_path = tmp_path / ".studio" / setup.SETUP_FILE
    state = json.loads(setup_path.read_text(encoding="utf-8"))
    state["completed_steps"]["scopes"] = 1
    setup_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    capsys.readouterr()
    run_phase._do_setup(
        argparse.Namespace(
            target=tmp_path, status=False, defaults=True, answers=None,
            role_pack=None, roles=None,
        )
    )
    out = capsys.readouterr().out
    assert f"({len(setup.SETUP_STEPS)} steps)" in out
    assert "Pending:" not in out


def test_setup_answers_takes_inline_json(tmp_path, capsys):
    args = run_phase.build_parser().parse_args([
        "setup", "--target", str(tmp_path),
        "--answers", '{"cleanup": {"ttl_days": 7, "size_limit_mb": 100}}',
    ])

    capsys.readouterr()
    run_phase._do_setup(args)

    settings = (tmp_path / ".studio" / "config" / "studio_settings.toml").read_text(
        encoding="utf-8"
    )
    assert "7" in settings and "100" in settings
    assert "Applied configuration from inline JSON." in capsys.readouterr().out


def test_setup_answers_still_takes_a_file(tmp_path, capsys):
    answers_file = tmp_path / "answers.json"
    answers_file.write_text(
        json.dumps({"cleanup": {"ttl_days": 7, "size_limit_mb": 100}}), encoding="utf-8"
    )
    args = run_phase.build_parser().parse_args([
        "setup", "--target", str(tmp_path), "--answers", str(answers_file),
    ])

    capsys.readouterr()
    run_phase._do_setup(args)

    settings = (tmp_path / ".studio" / "config" / "studio_settings.toml").read_text(
        encoding="utf-8"
    )
    assert "7" in settings and "100" in settings
    assert f"Applied configuration from {answers_file}." in capsys.readouterr().out


def test_setup_answers_names_the_flag_when_the_json_is_bad(tmp_path):
    args = run_phase.build_parser().parse_args([
        "setup", "--target", str(tmp_path), "--answers", '{"cleanup": }',
    ])

    with pytest.raises(ValueError) as err:
        run_phase._do_setup(args)

    assert "--answers" in str(err.value)
    assert "inline JSON" in str(err.value)


def test_setup_answers_names_the_flag_when_the_file_is_missing(tmp_path):
    missing = tmp_path / "anwsers.json"
    args = run_phase.build_parser().parse_args([
        "setup", "--target", str(tmp_path), "--answers", str(missing),
    ])

    with pytest.raises(ValueError) as err:
        run_phase._do_setup(args)

    assert "--answers" in str(err.value)
    assert str(missing) in str(err.value)


def test_setup_answers_names_the_flag_when_the_file_is_not_utf8(tmp_path):
    not_text = tmp_path / "answers.json"
    not_text.write_bytes(b'{"cleanup": "\xff\xfe"}')
    args = run_phase.build_parser().parse_args([
        "setup", "--target", str(tmp_path), "--answers", str(not_text),
    ])

    with pytest.raises(ValueError) as err:
        run_phase._do_setup(args)

    assert "--answers" in str(err.value)
    assert str(not_text) in str(err.value)
    assert "could not be read" in str(err.value)


CONTRARIAN_WITH_FINDINGS = """\
The plan leans on an unbacked assumption.

> **FINDING [confidence: medium]:** The retry loop never backs off between attempts.
> **Quote:** `worker.py:88` — "for attempt in range(retries): call()"
> **Impact:** A flapping dependency turns into a tight hammering loop.

And a second problem:

> **FINDING [confidence: high]:** The lobby has no cap on players.
> **Quote:** `lobby.py:12` — "while True: accept()"
> **Impact:** One popular match can exhaust the server's sockets.
"""


def _run_with_contrarian_text(studio_root, contrarian_text: str):
    run_id = run_phase.prepare_run(make_prepare_args())
    run_dir = studio_root / "output" / "market" / run_id
    (run_dir / "advocate_1.md").write_text("Advocate output", encoding="utf-8")
    (run_dir / "contrarian_1.md").write_text(contrarian_text, encoding="utf-8")
    (run_dir / "summary.md").write_text("Summary output\n\n## Hand-off\nReview the plan.\n", encoding="utf-8")
    record_fixture_roles(run_dir)
    return run_id, run_dir


def test_finalize_writes_findings_json_from_contrarian_output(studio_root):
    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    payload = json.loads((run_dir / "findings.json").read_text(encoding="utf-8"))
    assert payload["schema_version"] == findings.FINDINGS_SCHEMA_VERSION
    records = payload["findings"]
    assert len(records) == 2
    assert records[0]["confidence"] == "medium"
    assert records[0]["flaw"] == "The retry loop never backs off between attempts."
    assert records[0]["source_file"] == "contrarian_1.md"
    assert records[1]["confidence"] == "high"
    assert records[1]["flaw"] == "The lobby has no cap on players."


def test_finalize_writes_no_findings_json_when_there_are_no_findings(studio_root):
    run_id, run_dir = _run_with_contrarian_text(
        studio_root, "Contrarian output with plain prose and no finding blocks.\n"
    )

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    assert not (run_dir / "findings.json").exists()


def test_finalize_names_the_verification_step_for_medium_findings(studio_root, capsys):
    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    out = capsys.readouterr().out
    assert "medium-confidence finding(s) have had no second opinion" in out
    assert f"/studio:finding-verifier {run_dir}" in out


def test_finalize_stays_quiet_when_no_finding_needs_a_second_opinion(studio_root, capsys):
    run_id, _ = _run_with_contrarian_text(
        studio_root,
        "> **FINDING [confidence: high]:** The lobby has no cap on players.\n"
        "> **Quote:** \"players join freely\"\n"
        "> **Impact:** unbounded growth\n",
    )

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    assert "second opinion" not in capsys.readouterr().out


def test_finalize_does_not_renag_about_findings_already_verified(studio_root, capsys):
    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)
    run_phase.finalize_run(make_finalize_args(run_id=run_id))
    capsys.readouterr()

    findings_path = run_dir / "findings.json"
    payload = json.loads(findings_path.read_text(encoding="utf-8"))
    for record in payload["findings"]:
        record["verdict"] = "confirmed"
        record["verified_confidence"] = "high"
    findings_path.write_text(json.dumps(payload), encoding="utf-8")

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    assert "second opinion" not in capsys.readouterr().out


def test_finalize_survives_a_findings_json_that_is_not_a_list_of_findings(studio_root, capsys):
    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)
    findings_path = run_dir / "findings.json"

    for content in ({"confidence": "medium"}, ["medium", None]):
        findings_path.write_text(json.dumps(content), encoding="utf-8")
        run_phase.finalize_run(make_finalize_args(run_id=run_id))

    assert "second opinion" not in capsys.readouterr().out


def test_finalize_leaves_an_existing_findings_json_alone(studio_root):
    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)
    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    findings_path = run_dir / "findings.json"
    payload = json.loads(findings_path.read_text(encoding="utf-8"))
    payload["findings"][0]["confidence"] = "high"
    payload["findings"][0]["verdict"] = "confirmed"
    payload["findings"][0]["verified_confidence"] = "high"
    findings_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    before = findings_path.read_bytes()

    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    assert findings_path.read_bytes() == before
    survivor = json.loads(findings_path.read_text(encoding="utf-8"))["findings"][0]
    assert survivor["confidence"] == "high"
    assert survivor["verdict"] == "confirmed"
    assert survivor["verified_confidence"] == "high"


def test_verifier_can_load_the_findings_finalize_wrote(studio_root):
    import verifier
    from findings import extract_findings_from_run

    run_id, run_dir = _run_with_contrarian_text(studio_root, CONTRARIAN_WITH_FINDINGS)
    run_phase.finalize_run(make_finalize_args(run_id=run_id))

    loaded = verifier.load_findings_json(run_dir)
    expected = extract_findings_from_run(run_dir)
    assert loaded == expected
    assert [f.flaw for f in loaded] == [f.flaw for f in expected]


class TestInitInstallsCommittedMain:
    @staticmethod
    def _git(*args: str) -> None:
        subprocess.run(args, check=True, capture_output=True)

    @classmethod
    def _source_repo(cls, root: Path) -> Path:
        studio = root / "studio"
        studio.mkdir(parents=True)
        run = cls._git
        run("git", "-c", "init.defaultBranch=main", "init", "-q", str(root))
        run("git", "-C", str(root), "config", "user.email", "t@t")
        run("git", "-C", str(root), "config", "user.name", "t")
        (studio / "marker.txt").write_text("main version\n", encoding="utf-8")
        (studio / "run_phase.py").write_text("# stand-in entrypoint\n", encoding="utf-8")
        run("git", "-C", str(root), "add", "-A")
        run("git", "-C", str(root), "commit", "-qm", "init")
        return studio

    def test_a_parked_feature_branch_does_not_reach_a_new_install(self, tmp_path, monkeypatch, capsys):
        root = tmp_path / "src"
        studio = self._source_repo(root)
        run = self._git
        run("git", "-C", str(root), "checkout", "-q", "-b", "half-finished")
        (studio / "marker.txt").write_text("work in progress\n", encoding="utf-8")
        run("git", "-C", str(root), "commit", "-qam", "wip")
        (studio / "marker.txt").write_text("not even committed\n", encoding="utf-8")

        captured = {}

        def fake_install(target, studio_dir=None, source_path_override=None,
                         install_hook=True, install_finish_check=True):
            captured["marker"] = (studio_dir / "marker.txt").read_text(encoding="utf-8")
            captured["override"] = source_path_override
            return target / ".studio"

        monkeypatch.setattr(install, "install_studio", fake_install)
        monkeypatch.setattr(install, "_get_studio_root", lambda: studio)

        target = tmp_path / "consumer"
        target.mkdir()
        run_phase._do_init(SimpleNamespace(target=str(target), no_hook=True, no_finish_check=True))

        assert captured["marker"] == "main version\n", (
            "init copied the parked branch's tree; a new install must take committed main"
        )
        assert captured["override"] == studio, (
            "VERSION must record the durable source, not the throwaway worktree that is "
            "gone the moment the install finishes"
        )

    def test_a_source_that_is_not_in_the_default_branch_installs_the_live_tree(
        self, tmp_path, monkeypatch, capsys
    ):
        host = tmp_path / "host"
        studio = host / "TheStudio" / "studio"
        studio.mkdir(parents=True)
        run = self._git
        run("git", "-c", "init.defaultBranch=main", "init", "-q", str(host))
        run("git", "-C", str(host), "config", "user.email", "t@t")
        run("git", "-C", str(host), "config", "user.name", "t")
        (host / "README.md").write_text("someone else's repo\n", encoding="utf-8")
        run("git", "-C", str(host), "add", "README.md")
        run("git", "-C", str(host), "commit", "-qm", "init")
        (studio / "marker.txt").write_text("live version\n", encoding="utf-8")
        (studio / "run_phase.py").write_text("# stand-in entrypoint\n", encoding="utf-8")
        shutil.copy(install.__file__, studio / "install.py")

        captured = {}

        def fake_install(target, studio_dir=None, source_path_override=None,
                         install_hook=True, install_finish_check=True):
            captured["files"] = sorted(str(p) for p in install._collect_source_files(studio_dir))
            captured["marker"] = (studio_dir / "marker.txt").read_text(encoding="utf-8")
            return target / ".studio"

        monkeypatch.setattr(install, "install_studio", fake_install)
        monkeypatch.setattr(install, "_get_studio_root", lambda: studio)

        target = tmp_path / "consumer"
        target.mkdir()
        run_phase._do_init(SimpleNamespace(target=str(target), no_hook=True, no_finish_check=True))

        assert captured["marker"] == "live version\n"
        assert captured["files"] == ["install.py", "run_phase.py"], (
            "the install was handed a path the default branch does not have, so it "
            "would have copied nothing and still written VERSION"
        )
        assert "Note:" in capsys.readouterr().out, (
            "installing something other than the committed default branch must say so"
        )

    def test_a_source_with_no_claude_dir_does_not_promise_slash_commands(
        self, tmp_path, monkeypatch, capsys
    ):
        host = tmp_path / "host"
        source = host / ".studio" / "source"
        source.mkdir(parents=True)
        run = self._git
        run("git", "-c", "init.defaultBranch=main", "init", "-q", str(host))
        run("git", "-C", str(host), "config", "user.email", "t@t")
        run("git", "-C", str(host), "config", "user.name", "t")
        (host / "README.md").write_text("the host project\n", encoding="utf-8")
        run("git", "-C", str(host), "add", "README.md")
        run("git", "-C", str(host), "commit", "-qm", "init")
        (source / "run_phase.py").write_text("# stand-in entrypoint\n", encoding="utf-8")

        monkeypatch.setattr(
            install, "install_studio",
            lambda target, studio_dir=None, source_path_override=None,
                   install_hook=True, install_finish_check=True: (
                target / ".studio"
            ),
        )
        monkeypatch.setattr(install, "_get_studio_root", lambda: source)

        target = tmp_path / "consumer"
        target.mkdir()
        run_phase._do_init(SimpleNamespace(target=str(target), no_hook=True, no_finish_check=True))

        out = capsys.readouterr().out
        assert "Slash commands:" not in out, "the banner named a command dir nothing landed in"
        assert "/studio-setup" not in out, "told the user to run a command that is not installed"
        assert "no slash command was installed" in out

        monkeypatch.setattr(install, "_get_studio_root", lambda: host / "studio")
        (host / "studio" / "commands").mkdir(parents=True)
        (host / "studio" / "commands" / "run-phase.md").write_text("cmd\n", encoding="utf-8")
        (host / "studio" / "run_phase.py").write_text("# stand-in\n", encoding="utf-8")
        run_phase._do_init(SimpleNamespace(target=str(target), no_hook=True, no_finish_check=True))
        assert "Slash commands:" in capsys.readouterr().out

    def test_the_no_commands_warning_names_the_tree_it_was_checked_against(
        self, tmp_path, monkeypatch, capsys
    ):
        root = tmp_path / "src"
        studio = self._source_repo(root)
        (root / ".claude" / "commands").mkdir(parents=True)
        (root / ".claude" / "commands" / "run-phase.md").write_text("cmd\n", encoding="utf-8")

        monkeypatch.setattr(
            install, "install_studio",
            lambda target, studio_dir=None, source_path_override=None,
                   install_hook=True, install_finish_check=True: (
                target / ".studio"
            ),
        )
        monkeypatch.setattr(install, "_get_studio_root", lambda: studio)

        target = tmp_path / "consumer"
        target.mkdir()
        run_phase._do_init(SimpleNamespace(target=str(target), no_hook=True, no_finish_check=True))

        out = capsys.readouterr().out
        assert "no slash command was installed" in out
        assert "no '.claude/commands/' in its committed default branch" in out, (
            "the warning said the checkout has none beside it, which is false — it "
            "does; only the committed tree this install read does not"
        )

    def test_a_rerun_from_the_installed_snapshot_leaves_the_snapshot_alone(self, tmp_path):
        from install import install_studio

        target = tmp_path / "consumer"
        target.mkdir()
        install_studio(target, Path(__file__).resolve().parents[1], install_hook=False)
        source = target / ".studio" / "source"

        edited = source / "findings.py"
        edited.write_text(
            edited.read_text(encoding="utf-8") + "\n# local edit\n", encoding="utf-8"
        )
        before = self._tree(source)

        result = subprocess.run(
            [sys.executable, str(source / "run_phase.py"),
             "init", "--target", str(target), "--no-hook"],
            capture_output=True, text=True, cwd=str(target),
        )

        assert result.returncode == 0, result.stderr
        assert "# local edit" in edited.read_text(encoding="utf-8"), (
            "re-running init from the snapshot overwrote a local edit; update refuses to "
            "clobber these without --force and init must not do it silently"
        )
        assert self._tree(source) == before, "init from the snapshot rewrote the snapshot"
        assert "WARNING" in result.stdout, (
            "an install that copies nothing must say so, not print a plain success"
        )

    @staticmethod
    def _tree(root: Path) -> dict:
        return {
            str(f.relative_to(root)): f.read_bytes()
            for f in sorted(root.rglob("*"))
            if f.is_file() and "__pycache__" not in f.parts
        }
