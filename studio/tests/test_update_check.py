import json
import subprocess
import sys
import types
from datetime import date
from pathlib import Path

import run_phase
from run_phase import _do_check_updates


def _git(repo, *args):
    subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True, capture_output=True, text=True,
    )


def _make_source(tmp_path, name="src", push=True):
    remote = tmp_path / f"{name}.git"
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "--bare", "-q", str(remote)],
        check=True,
    )
    repo = tmp_path / name
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "-q", str(repo)],
        check=True,
    )
    _git(repo, "config", "user.email", "t@t")
    _git(repo, "config", "user.name", "t")
    _git(repo, "remote", "add", "origin", str(remote))
    (repo / "run_phase.py").write_text("# studio\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")
    if push:
        _git(repo, "push", "-q", "-u", "origin", "main")
    return repo, remote


def test_handler_exit_zero_on_garbage_target(tmp_path, capsys):
    garbage = tmp_path / "does-not-exist"

    _do_check_updates(types.SimpleNamespace(target=str(garbage)))
    assert capsys.readouterr().out == ""

    proc = subprocess.run(
        [sys.executable, str(_STUDIO_DIR / "run_phase.py"),
         "check-updates", "--target", str(garbage)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


_STUDIO_DIR = Path(run_phase.__file__).resolve().parent


def _init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", "init", "-q", str(path)], check=True
    )
    _git(path, "config", "user.email", "t@t")
    _git(path, "config", "user.name", "t")
    _git(path, "commit", "-q", "--allow-empty", "-m", "init")
    return path


def _spec_text(build_plan, *, status="approved", slug="a-feature", verification_due=""):
    return (
        "---\n"
        "feature: A Feature\n"
        f"slug: {slug}\n"
        f"status: {status}\n"
        f"verification_due: {verification_due}\n"
        "---\n\n"
        "# A Feature\n\nSome prose.\n\n"
        f"{build_plan}"
    )


_TWO_OWED = (
    "## Build Plan\n\n"
    "### 1. `already_built` — the one that is done\n\n"
    "- [ ] It is done.\n\n"
    "### 2. `still_owed` — the one nobody built\n\n"
    "- [ ] It gets built.\n\n"
    "### 3. `also_owed` — the one after that\n\n"
    "- [ ] It gets built after.\n"
)


def _seed_spec(target, build_plan, *, status="approved", name="a-feature.md",
               verification_due=""):
    specs = target / "specs"
    specs.mkdir(exist_ok=True)
    (specs / name).write_text(
        _spec_text(build_plan, status=status, slug=name[:-3],
                   verification_due=verification_due),
        encoding="utf-8",
    )
    return specs / name


def _seed_spec_with_evidence(target, build_plan):
    _seed_spec(
        target,
        "## Verification\n\n- **Pass criterion.** It gets used.\n\n" + build_plan,
        verification_due="2999-01-01",
    )
    (target / "specs" / "a-feature-eval-results.md").write_text(
        "# A Feature — Verification Results\n\n"
        "## Pass criterion (written before the build)\n\nIt gets used.\n\n"
        "## What happened\n\nFILL_ME\n\n"
        "## What this doesn't prove\n\nFILL_ME\n\n"
        "## Verdict\n\nFILL_ME\n",
        encoding="utf-8",
    )


def _brief(tmp_path, build_plan=_TWO_OWED, *built, name="brief"):
    target = _init_repo(tmp_path / name)
    _seed_spec(target, build_plan)
    for unit_id in built:
        _git(target, "commit", "-q", "--allow-empty", "-m", f"writer: {unit_id}")
    return target


def _context(capsys):
    out = capsys.readouterr().out
    if not out.strip():
        return None
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


def test_brief_names_one_obligation_its_spec_and_the_forge_command(tmp_path, capsys):
    target = _brief(tmp_path, _TWO_OWED, "already_built")

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)

    assert "this repository owes 2 obligations" in context
    assert "`also_owed`" in context
    assert "specs/a-feature.md" in context
    assert "the one after that" in context
    assert "/motora:forge --spec specs/a-feature.md --unit also_owed" in context
    assert "open a PR adding `- **Dropped:** YYYY-MM-DD — <reason>`" in context
    assert "all branches including unmerged ones" in context
    assert "still_owed" not in context
    assert "already_built" not in context


def test_two_specs_sharing_a_slug_each_keep_their_own_path(tmp_path, capsys):
    target = _init_repo(tmp_path / "shared-slug")
    specs = target / "specs"
    specs.mkdir()
    for name, unit_id in (("a-feature.md", "first_owed"), ("b-feature.md", "second_owed")):
        (specs / name).write_text(
            _spec_text(f"## Build Plan\n\n### 1. `{unit_id}` — what {unit_id} is for\n",
                       slug="shared"),
            encoding="utf-8",
        )

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)

    assert "`first_owed`" in context
    assert "specs/a-feature.md" in context
    assert "specs/b-feature.md" not in context
    assert "this repository owes 2 obligations" in context


def test_no_news_prints_nothing_and_exits_zero(tmp_path, capsys):
    target = _init_repo(tmp_path / "quiet")
    _seed_spec(
        target,
        _TWO_OWED + "\n## Verification\n\nEvidence is promised by the date above.\n",
        verification_due="2099-01-01",
    )
    (target / "specs" / "a-feature-eval-results.md").write_text("FILL_ME\n", encoding="utf-8")
    for unit_id in ("already_built", "still_owed", "also_owed"):
        _git(target, "commit", "-q", "--allow-empty", "-m", f"writer: {unit_id}")

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    assert capsys.readouterr().out == ""

    proc = subprocess.run(
        [sys.executable, str(_STUDIO_DIR / "run_phase.py"),
         "check-updates", "--target", str(target)],
        capture_output=True, text=True,
    )
    assert proc.returncode == 0
    assert proc.stdout == ""


def test_a_broken_ledger_prints_nothing_and_does_not_raise(tmp_path, monkeypatch, capsys):
    target = _init_repo(tmp_path / "brief")
    _seed_spec_with_evidence(target, _TWO_OWED)
    _git(target, "commit", "-q", "--allow-empty", "-m", "writer: already_built")

    def _explode(_target):
        raise RuntimeError("a spec this repo cannot parse")

    monkeypatch.setattr(run_phase, "_unfinished_context", _explode)
    _do_check_updates(types.SimpleNamespace(target=str(target)))

    assert capsys.readouterr().out == ""


def test_dropping_a_unit_moves_the_brief_on_and_then_to_the_frontmatter(tmp_path, capsys):
    target = _brief(tmp_path, _TWO_OWED, "already_built")
    spec_path = target / "specs" / "a-feature.md"

    spec_path.write_text(
        _spec_text(
            "## Build Plan\n\n"
            "### 1. `already_built` — the one that is done\n\n"
            "### 2. `still_owed` — the one nobody built\n\n"
            "### 3. `also_owed` — the one after that\n"
            "- **Dropped:** 2026-09-18 — not wanted after all.\n"
        ),
        encoding="utf-8",
    )
    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)
    assert "this repository owes 1 obligation" in context
    assert "/motora:forge --spec specs/a-feature.md --unit still_owed" in context
    assert "also_owed" not in context

    spec_path.write_text(
        _spec_text(
            "## Build Plan\n\n"
            "### 1. `already_built` — the one that is done\n\n"
            "### 2. `still_owed` — the one nobody built\n"
            "- **Dropped:** 2026-09-18 — superseded.\n\n"
            "### 3. `also_owed` — the one after that\n"
            "- **Dropped:** 2026-09-18 — not wanted after all.\n"
        ),
        encoding="utf-8",
    )
    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)
    assert "this repository owes 1 obligation" in context
    assert "Tell the user they can discharge it with: /motora:sprint-review" in context
    assert "status: shipped" not in context
    assert "an edit to the spec" not in context
    assert "/motora:forge" not in context

    spec_path.write_text(
        _spec_text(
            "## Build Plan\n\n"
            "### 1. `already_built` — the one that is done\n",
            status="shipped",
        ).replace(
            "status: shipped\n",
            "status: shipped\nshipped_impact: minor\nshipped_changed: The feature works.\n",
        ),
        encoding="utf-8",
    )
    _do_check_updates(types.SimpleNamespace(target=str(target)))
    assert capsys.readouterr().out == ""


def test_specs_are_read_from_the_target_not_the_working_directory(tmp_path):
    target = _brief(tmp_path, _TWO_OWED, "already_built")
    elsewhere = _init_repo(tmp_path / "unrelated")
    _seed_spec(elsewhere, "## Build Plan\n\n### 1. `someone_elses_unit` — not ours\n")
    subdir = elsewhere / "deep" / "down"
    subdir.mkdir(parents=True)

    proc = subprocess.run(
        [sys.executable, str(_STUDIO_DIR / "run_phase.py"),
         "check-updates", "--target", str(target)],
        capture_output=True, text=True, cwd=str(subdir),
    )

    assert proc.returncode == 0
    context = json.loads(proc.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "/motora:forge --spec specs/a-feature.md --unit also_owed" in context
    assert "someone_elses_unit" not in context


def test_a_target_with_no_git_says_nothing(tmp_path, capsys):
    target = tmp_path / "no-git"
    target.mkdir()
    _seed_spec_with_evidence(target, _TWO_OWED)

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    assert capsys.readouterr().out == ""


def test_an_unreadable_spec_is_skipped_rather_than_fatal(tmp_path, capsys):
    target = _brief(tmp_path, _TWO_OWED, "already_built", "still_owed", "also_owed")
    (target / "specs" / "broken.md").mkdir()
    _seed_spec(target, "## Build Plan\n\n### 1. `readable_unit` — still readable\n",
               name="b-feature.md")

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)

    assert context.startswith("Unfinished work:")
    assert "this repository owes 2 obligations" in context


def test_one_unparseable_spec_takes_only_its_own_obligations_down(tmp_path, monkeypatch):
    target = _brief(tmp_path, _TWO_OWED, "already_built", "still_owed", "also_owed")
    _seed_spec(target, "## Build Plan\n\n### 1. `readable_unit` — still readable\n",
               name="b-feature.md")
    real_parse = run_phase.parse_build_plan

    def _explode_on_one(spec_text, slug, spec_file):
        if slug == "a-feature":
            raise RuntimeError("a spec this repo cannot parse")
        return real_parse(spec_text, slug, spec_file)

    monkeypatch.setattr(run_phase, "parse_build_plan", _explode_on_one)
    queue = run_phase._collect_obligations(target, today=date(2026, 9, 25))

    assert [(owed.kind, owed.subject) for owed in queue] == [("unbuilt_unit", "readable_unit")]


def test_an_installed_repo_reads_its_studio_specs_directory(tmp_path, capsys):
    target = _init_repo(tmp_path / "installed")
    installed_specs = target / ".studio" / "specs"
    installed_specs.mkdir(parents=True)
    (installed_specs / "a-feature.md").write_text(
        _spec_text("## Build Plan\n\n### 1. `the_installed_unit` — owed here\n"),
        encoding="utf-8",
    )
    _seed_spec(target, "## Build Plan\n\n### 1. `not_a_studio_spec` — somebody else's\n")

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)

    assert "/motora:forge --spec .studio/specs/a-feature.md --unit the_installed_unit" in context
    assert ".studio/specs/a-feature.md" in context
    assert "not_a_studio_spec" not in context


def test_a_specs_dir_outside_the_project_still_hands_over_a_path_that_opens(tmp_path, capsys):
    target = _init_repo(tmp_path / "symlinked")
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "a-feature.md").write_text(
        _spec_text("## Build Plan\n\n### 1. `still_owed` — the one nobody built\n"),
        encoding="utf-8",
    )
    (target / "specs").symlink_to(outside, target_is_directory=True)

    _do_check_updates(types.SimpleNamespace(target=str(target)))
    context = _context(capsys)

    handed_over = (target / "specs" / "a-feature.md").as_posix()
    assert f"/motora:forge --spec {handed_over} --unit still_owed" in context
    assert Path(handed_over).is_file()
