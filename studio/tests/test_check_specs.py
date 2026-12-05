from __future__ import annotations

import ast
import json
import shlex
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

import install
import run_phase
import spec_rules

STUDIO_DIR = Path(spec_rules.__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent
SPEC_COMMAND = REPO_ROOT / ".claude" / "commands" / "spec.md"

CLEAN_PLAN = (
    "## Build Plan\n\n"
    "### 1. `{unit_id}` — it becomes usable\n\n"
    "- [ ] It happens.\n"
)

FILLED_RESULTS = (
    "# Thing — Verification Results\n\n"
    "## Pass criterion (written before the build)\n\nIt happens.\n\n"
    "## What happened\n\nIt happened in three runs.\n\n"
    "## What this doesn't prove\n\nThree runs is a small sample.\n\n"
    "## Verdict\n\nCriterion met.\n"
)


def _spec(
    *,
    status: str = "approved",
    unit_id: str = "clean_unit",
    plan: str | None = None,
    verification: bool = False,
    frontmatter: str = "",
) -> str:
    text = f"---\nfeature: Thing\nstatus: {status}\n{frontmatter}---\n\n# Thing\n\n"
    if verification:
        text += "## Verification\n\n- **Pass criterion.** It happens.\n\n"
    text += plan if plan is not None else CLEAN_PLAN.format(unit_id=unit_id)
    return text


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _check_specs(target: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(STUDIO_DIR / "run_phase.py"), "check-specs", "--target", str(target)],
        capture_output=True, text=True,
    )


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True)


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", "-q", str(path)], check=True)
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    _git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path


def _brief(target: Path, capsys) -> str | None:
    run_phase._do_check_updates(types.SimpleNamespace(target=str(target)))
    out = capsys.readouterr().out
    if not out.strip():
        return None
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_spec_rules_ships_and_imports_nothing_from_the_test_suite():
    assert "spec_rules.py" in install.SOURCE_FILES
    tree = ast.parse((STUDIO_DIR / "spec_rules.py").read_text(encoding="utf-8"))
    imported: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imported.append(node.module or "")
    assert not [name for name in imported if name.split(".")[0] in {"pytest", "tests", "conftest"}]
    assert not [name for name in imported if name.startswith("test_")]


@pytest.mark.parametrize("specs_folder", ["specs", ".studio/specs"])
def test_a_spec_that_breaks_a_rule_exits_one_and_is_printed(tmp_path, specs_folder):
    specs_dir = tmp_path / specs_folder
    _write(specs_dir / "good.md", _spec())
    _write(specs_dir / "bad.md", _spec(status="Shipped", unit_id="other_unit"))

    result = _check_specs(tmp_path)

    assert result.returncode == 1
    assert f"{specs_folder}/bad.md has `status: Shipped`" in result.stdout
    assert f"{specs_folder}/good.md" not in result.stdout
    assert result.stdout.rstrip().endswith("1 problem in 1 spec.")


@pytest.mark.parametrize("specs_folder", ["specs", ".studio/specs"])
def test_a_clean_specs_directory_exits_zero(tmp_path, specs_folder):
    _write(tmp_path / specs_folder / "good.md", _spec())
    _write(tmp_path / specs_folder / "other.md", _spec(unit_id="other_unit"))

    result = _check_specs(tmp_path)

    assert result.returncode == 0, result.stdout
    assert "No spec problems" in result.stdout


@pytest.mark.parametrize("make_layout", [lambda root: None, lambda root: (root / ".studio").mkdir()])
def test_a_repository_with_no_specs_exits_zero(tmp_path, make_layout):
    make_layout(tmp_path)

    result = _check_specs(tmp_path)

    assert result.returncode == 0
    assert "No spec problems" in result.stdout


@pytest.mark.parametrize("specs_folder", ["specs", ".studio/specs"])
def test_every_printed_problem_names_a_path_that_opens_from_the_project_root(tmp_path, specs_folder):
    specs_dir = tmp_path / specs_folder
    _write(specs_dir / "status.md", _spec(status="Shipped", unit_id="status_unit"))
    _write(specs_dir / "plan.md", _spec(plan="## Build Plan\n\n### 1. `plan_unit` — no criteria\n"))
    _write(specs_dir / "one.md", _spec(unit_id="shared_unit"))
    _write(specs_dir / "two.md", _spec(unit_id="shared_unit"))

    findings = run_phase._spec_check_findings(tmp_path)
    result = _check_specs(tmp_path)

    assert [spec_file for spec_file, _ in findings] == [
        f"{specs_folder}/one.md", f"{specs_folder}/plan.md", f"{specs_folder}/status.md",
    ]
    for spec_file, problems in findings:
        assert (tmp_path / spec_file).is_file()
        assert result.stdout.count(f"{spec_file}:\n") == 1
        for problem in problems:
            assert spec_file in problem
            assert problem in result.stdout
    assert result.stdout.rstrip().endswith("3 problems in 3 specs.")


def test_symlinked_specs_are_reported_by_their_paths_in_the_specs_directory(tmp_path):
    shared = _write(tmp_path / "shared.md", _spec(status="Shipped"))
    specs_dir = tmp_path / "specs"
    specs_dir.mkdir()
    for name in ("one.md", "two.md"):
        (specs_dir / name).symlink_to(shared)

    result = _check_specs(tmp_path)

    assert result.returncode == 1
    assert "specs/one.md has `status: Shipped`" in result.stdout
    assert "specs/two.md has `status: Shipped`" in result.stdout
    assert result.stdout.rstrip().endswith("2 problems in 2 specs.")


def _approved_with_an_unbuilt_unit(target: Path) -> None:
    _write(target / "specs" / "owed.md", _spec(unit_id="still_owed"))


def test_the_brief_adds_one_sentence_with_the_count_and_the_first_spec(tmp_path, capsys):
    target = _init_repo(tmp_path / "repo with spaces")
    _write(target / "specs" / "a-bad.md", _spec(status="Shipped", unit_id="first_unit"))
    _write(target / "specs" / "b-bad.md", _spec(plan="## Build Plan\n\n### 1. `ghost` — x\n"))

    context = _brief(target, capsys)

    sentences = [block for block in context.split("\n\n") if block.startswith("The spec check")]
    assert len(sentences) == 1
    assert "found 2 problems in 2 specs, the first in specs/a-bad.md," in sentences[0]
    assert "b-bad.md" not in sentences[0]
    command = shlex.split(sentences[0].split("`")[1])
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 1
    assert result.stderr == ""
    assert result.stdout == _check_specs(target).stdout


def test_the_brief_says_nothing_about_specs_check_specs_would_pass(tmp_path, capsys):
    target = _init_repo(tmp_path / "repo")
    _write(target / "specs" / "good.md", _spec(status="draft"))

    assert _brief(target, capsys) is None
    assert _check_specs(target).returncode == 0


@pytest.mark.parametrize("unreadable", ["a directory", "bytes that are not utf-8"])
def test_an_unreadable_spec_keeps_the_update_notice_and_the_unfinished_work(
    tmp_path, capsys, monkeypatch, unreadable,
):
    target = _init_repo(tmp_path / "repo")
    _approved_with_an_unbuilt_unit(target)
    _write(target / "specs" / "bad.md", _spec(status="Shipped", unit_id="bad_unit"))
    if unreadable == "a directory":
        (target / "specs" / "broken.md").mkdir()
    else:
        (target / "specs" / "broken.md").write_bytes(b"---\nstatus: \xff\xfe\n---\n")
    monkeypatch.setattr(
        install, "compute_update_check", lambda _target: types.SimpleNamespace(should_notify=True)
    )

    blocks = _brief(target, capsys).split("\n\n")

    assert blocks[0] == install.UPDATE_ADDITIONAL_CONTEXT
    assert blocks[1].startswith("Unfinished work:")
    assert "`still_owed`" in blocks[1]
    assert blocks[2].startswith("The spec check found")
    assert "specs/bad.md" in blocks[2]


def test_a_spec_check_that_raises_keeps_every_other_sentence(tmp_path, capsys, monkeypatch):
    target = _init_repo(tmp_path / "repo")
    _approved_with_an_unbuilt_unit(target)

    def _explode(_target):
        raise RuntimeError("the spec check fell over")

    monkeypatch.setattr(run_phase, "_spec_check_findings", _explode)

    context = _brief(target, capsys)

    assert context.startswith("Unfinished work:")
    assert "spec check" not in context


def _hollow_results() -> str:
    skeleton = "\n".join(spec_rules.skeleton_block(SPEC_COMMAND.read_text(encoding="utf-8")))
    guidance = spec_rules.section_body(skeleton, "## What this doesn't prove") or ""
    unanswered = "".join(
        f"{line}\n" for line in guidance.splitlines() if line.strip() and "FILL_ME" not in line
    )
    assert unanswered.strip()
    return FILLED_RESULTS.replace("Three runs is a small sample.\n", unanswered)


SHIPPED_FIELDS = "shipped_impact: minor\nshipped_changed: It works.\n"

EVERY_RULE_BUT_THE_SKELETON = {
    "status.md": (_spec(status="Shipped", unit_id="status_unit"), None, "`status: Shipped`"),
    "no-evidence.md": (
        _spec(unit_id="evidence_unit", verification=True,
              frontmatter="verification_due: 2999-01-01\n"),
        None,
        "does not exist",
    ),
    "placeholder.md": (
        _spec(status="shipped", unit_id="placeholder_unit", verification=True,
              frontmatter=SHIPPED_FIELDS),
        FILLED_RESULTS.replace("Criterion met.", "FILL_ME"),
        "FILL_ME placeholders",
    ),
    "lost-heading.md": (
        _spec(status="shipped", unit_id="heading_unit", verification=True,
              frontmatter=SHIPPED_FIELDS),
        FILLED_RESULTS.replace("## Verdict\n\nCriterion met.\n", ""),
        "no longer has '## Verdict'",
    ),
    "no-outcome.md": (_spec(status="shipped", unit_id="outcome_unit"), None,
                      "has no shipped_impact and shipped_changed"),
    "odd-impact.md": (
        _spec(status="shipped", unit_id="impact_unit",
              frontmatter="shipped_impact: huge\nshipped_changed: It works.\n"),
        None,
        "`shipped_impact: huge`",
    ),
    "no-due.md": (_spec(unit_id="due_unit", verification=True), FILLED_RESULTS,
                  "no readable `verification_due`"),
    "past-due.md": (
        _spec(unit_id="past_unit", verification=True, frontmatter="verification_due: 2000-01-01\n"),
        FILLED_RESULTS,
        "that date has passed",
    ),
    "plan.md": (_spec(plan="## Build Plan\n\n### 1. `plan_unit` — no criteria\n"), None,
                "no `- [ ]` acceptance"),
    "shared-a.md": (_spec(unit_id="shared_unit"), None, "planned by more than one spec"),
    "shared-b.md": (_spec(unit_id="shared_unit"), None, None),
}


def _seed_every_rule(target: Path) -> None:
    for name, (spec_text, results_text, _) in EVERY_RULE_BUT_THE_SKELETON.items():
        _write(target / "specs" / name, spec_text)
        if results_text is not None:
            _write(target / "specs" / name.replace(".md", "-eval-results.md"), results_text)
    _write(
        target / "specs" / "hollow.md",
        _spec(status="shipped", unit_id="hollow_unit", verification=True,
              frontmatter=SHIPPED_FIELDS),
    )
    _write(target / "specs" / "hollow-eval-results.md", _hollow_results())


def test_without_the_spec_command_every_rule_but_the_skeleton_check_still_reports(tmp_path):
    _seed_every_rule(tmp_path)
    assert not (tmp_path / ".claude" / "commands" / "spec.md").exists()

    findings = dict(run_phase._spec_check_findings(tmp_path))

    for name, (_, _, expected) in EVERY_RULE_BUT_THE_SKELETON.items():
        if expected is None:
            continue
        assert any(expected in problem for problem in findings.get(f"specs/{name}", [])), (
            f"specs/{name} should report {expected!r}, got {findings.get(f'specs/{name}')}"
        )
    assert "specs/hollow.md" not in findings
    assert _check_specs(tmp_path).returncode == 1


def test_with_the_spec_command_the_skeleton_check_reports_too(tmp_path):
    _seed_every_rule(tmp_path)
    _write(tmp_path / ".claude" / "commands" / "spec.md", SPEC_COMMAND.read_text(encoding="utf-8"))

    findings = dict(run_phase._spec_check_findings(tmp_path))

    hollow = findings["specs/hollow.md"]
    assert len(hollow) == 1
    assert "nothing under '## What this doesn't prove'" in hollow[0]


def test_studios_own_specs_pass_check_specs():
    result = _check_specs(REPO_ROOT)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize(
    ("root_name", "specs_folder"), [("repo", ".studio/specs"), (".studio", "specs")]
)
def test_the_spec_command_is_read_from_the_project_root(tmp_path, root_name, specs_folder):
    target = tmp_path / root_name
    (target / ".claude" / "commands").mkdir(parents=True)
    shutil.copy(SPEC_COMMAND, target / ".claude" / "commands" / "spec.md")
    _write(
        target / specs_folder / "hollow.md",
        _spec(status="shipped", unit_id="hollow_unit", verification=True,
              frontmatter=SHIPPED_FIELDS),
    )
    _write(target / specs_folder / "hollow-eval-results.md", _hollow_results())

    findings = dict(run_phase._spec_check_findings(target))

    problem = findings[f"{specs_folder}/hollow.md"][0]
    assert "was written by you" in problem
    assert f"{specs_folder}/hollow-eval-results.md" in problem
