from __future__ import annotations

import json
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

import engine_facts
from pinned_engine_support import LAUNCHER, clean_env, copy_engine, init_repository

STUDIO = Path(__file__).resolve().parents[1]
RUN_PHASE = STUDIO / "run_phase.py"
GUIDE = STUDIO / "packs" / "game" / "ENGINE_FACTS.md"
SHEET = ".studio/engine-facts.toml"
RELEASE_TAG = "v1.0.0"
RECENT = (date.today() - timedelta(days=1)).isoformat()
SOURCE = "https://example.com/three/migration-guide"
OLD_THING_LINE = 14
LOOP_JS = "const filler = 0;\n" * (OLD_THING_LINE - 1) + "const thing = new THREE.OldThing();\n"
CLEAN_LINE = "check-engine-facts: no fact matches, and no recorded version drifted in this change."
THREE_AT_187 = {"three": {"declared": "^0.187.0", "locked": "0.187.0"}}
THREE_AT_188 = {"three": {"declared": "^0.188.0", "locked": "0.188.0"}}


def fact(fact_id: str = "three-old-thing", **changes) -> dict:
    table = {
        "id": fact_id,
        "package": "three",
        "verified": RECENT,
        "verified_version": "0.187.0",
        "pattern": r"THREE\.OldThing\b",
        "paths": ["src/*"],
        "exclude": ["src/vendor/*"],
        "replacement": "Use NewThing from 'three'.",
        "source": SOURCE,
    }
    table.update(changes)
    return {key: value for key, value in table.items() if value is not None}


def sheet_text(packages: dict, facts: list, **settings) -> str:
    lines = [f"{key} = {json.dumps(value)}" for key, value in settings.items()]
    for name, versions in packages.items():
        lines.append(f"[packages.{name}]")
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in versions.items())
    for table in facts:
        lines.append("[[facts]]")
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in table.items())
    return "\n".join(lines) + "\n"


def manifest_text(dependencies: dict) -> str:
    return json.dumps({"name": "game", "dependencies": dependencies})


def lockfile_text(locked: dict, lockfile_version: int = 3, consumers: tuple = ("",)) -> str:
    packages = {consumer: {"name": consumer or "game"} for consumer in consumers}
    for key, version in locked.items():
        packages[key] = {"version": version}
    return json.dumps({"name": "game", "lockfileVersion": lockfile_version, "packages": packages})


def write(repo: Path, relative_path: str, text: str) -> None:
    path = repo / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def git(repo: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=repo, capture_output=True, text=True, check=True).stdout


def commit(repo: Path, message: str) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", message)


def set_versions(repo: Path, declared: str, locked: str) -> None:
    write(repo, "package.json", manifest_text({"three": declared}))
    write(repo, "package-lock.json", lockfile_text({"node_modules/three": locked}))


def game(root: Path, sheet: str | None, files: dict | None = None) -> Path:
    root.mkdir()
    set_versions(root, "^0.187.0", "0.187.0")
    if sheet is not None:
        write(root, SHEET, sheet)
    for relative_path, text in (files or {}).items():
        write(root, relative_path, text)
    init_repository(root)
    commit(root, "a game")
    return root


def check(repo: Path, *arguments: str, run_phase: Path = RUN_PHASE) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(run_phase), "check-engine-facts", *arguments],
        cwd=repo,
        capture_output=True,
        text=True,
        env=clean_env(),
    )


def fix_line(verified: str = RECENT, version: str = "0.187.0") -> str:
    return f"Fix: Use NewThing from 'three'. Source: {SOURCE} (verified {verified} against three {version})"


def assert_not_assessed(result: subprocess.CompletedProcess, path: str, cause: str) -> None:
    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == ""
    assert result.stderr.startswith(f"check-engine-facts: not assessed: {path}: ")
    assert cause in result.stderr


@pytest.fixture(autouse=True)
def isolated_git(tmp_path, monkeypatch):
    empty_config = tmp_path / "empty.gitconfig"
    empty_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def test_a_superseded_api_fails_with_its_replacement_and_the_guide(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]), {"src/loop.js": LOOP_JS})
    copy_engine(repo)
    result = check(repo, run_phase=repo / "studio" / "run_phase.py")
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        "src/loop.js:14: three-old-thing matches THREE.OldThing",
        f"Fix: Use NewThing from 'three'. Source: {SOURCE} (verified {RECENT} against three 0.187.0)",
        "See studio/packs/game/ENGINE_FACTS.md",
    ]


@pytest.mark.parametrize("tracked", [True, False])
def test_a_match_fails_whether_git_tracks_the_file_or_not(tmp_path, tracked):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, "src/deep/loop.js", LOOP_JS)
    if tracked:
        commit(repo, "the loop")
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"src/deep/loop.js:{OLD_THING_LINE}: three-old-thing matches THREE.OldThing",
        fix_line(),
        f"See {GUIDE}",
    ]


@pytest.mark.parametrize("path", ["src/vendor/three.js", "tools/loop.js", "src/generated.js"])
def test_an_excluded_an_out_of_scope_and_an_ignored_file_pass(tmp_path, path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]), {".gitignore": "src/generated.js\n"})
    write(repo, path, LOOP_JS)
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [CLEAN_LINE]


def test_every_match_of_every_fact_is_printed_in_file_order(tmp_path):
    facts = [fact(), fact("three-older-thing", pattern="OlderThing", replacement="Use NewerThing.")]
    files = {"src/a.js": "OlderThing\nTHREE.OldThing\nTHREE.OldThing\n", "src/b.js": "THREE.OldThingy\nOlderThing\n"}
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, facts), files)
    result = check(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0::3] == [
        "src/a.js:1: three-older-thing matches OlderThing",
        "src/a.js:2: three-old-thing matches THREE.OldThing",
        "src/a.js:3: three-old-thing matches THREE.OldThing",
        "src/b.js:2: three-older-thing matches OlderThing",
    ]


def test_a_pattern_is_searched_over_the_whole_file_and_a_fact_without_exclude_is_valid(tmp_path):
    spanning = fact(pattern=r"OldThing\(\s*\)", exclude=None)
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [spanning]), {"src/vendor/a.js": "x\nOldThing(\n)\n"})
    result = check(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == "src/vendor/a.js:2: three-old-thing matches OldThing("


def two_fact_game(root: Path) -> Path:
    return game(root, sheet_text(THREE_AT_187, [fact(), fact("three-other-thing", pattern="OtherThing")]))


def test_an_unrecorded_bump_fails_naming_the_versions_and_each_fact_to_re_verify(tmp_path):
    repo = two_fact_game(tmp_path / "game")
    set_versions(repo, "^0.188.0", "0.188.0")
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    moved_lock = "this change moved three from 0.187.0 to 0.188.0 in package-lock.json"
    assert result.stdout.splitlines() == [
        f"{SHEET}: [packages.three] declared says ^0.187.0, and this change moved three "
        "from ^0.187.0 to ^0.188.0 in package.json",
        f"{SHEET}: [packages.three] locked says 0.187.0, and {moved_lock}",
        f"{SHEET}: three-old-thing was verified against three 0.187.0, and {moved_lock}; re-verify three-old-thing",
        f"{SHEET}: three-other-thing was verified against three 0.187.0, and {moved_lock}; "
        "re-verify three-other-thing",
        engine_facts.DRIFT_FIX,
        f"See {GUIDE}",
    ]


def test_a_fully_re_verified_bump_passes(tmp_path):
    repo = two_fact_game(tmp_path / "game")
    set_versions(repo, "^0.188.0", "0.188.0")
    facts = [fact(verified_version="0.188.0"), fact("three-other-thing", pattern="OtherThing", verified_version="0.188.0")]
    write(repo, SHEET, sheet_text(THREE_AT_188, facts))
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [CLEAN_LINE]


def test_re_verifying_one_of_two_sibling_facts_fails_naming_the_other(tmp_path):
    repo = two_fact_game(tmp_path / "game")
    set_versions(repo, "^0.188.0", "0.188.0")
    facts = [fact(verified_version="0.188.0"), fact("three-other-thing", pattern="OtherThing")]
    write(repo, SHEET, sheet_text(THREE_AT_188, facts))
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"{SHEET}: three-other-thing was verified against three 0.187.0, and this change moved three "
        "from 0.187.0 to 0.188.0 in package-lock.json; re-verify three-other-thing",
        engine_facts.DRIFT_FIX,
        f"See {GUIDE}",
    ]


def test_base_decides_whether_a_committed_bump_is_this_change(tmp_path):
    repo = two_fact_game(tmp_path / "game")
    start = git(repo, "rev-parse", "HEAD").strip()
    set_versions(repo, "^0.188.0", "0.188.0")
    commit(repo, "bump three")
    since_start = check(repo, "--base", start)
    since_head = check(repo)
    assert since_start.returncode == 1
    assert "this change moved three from 0.187.0 to 0.188.0" in since_start.stdout
    assert since_head.returncode == 0, since_head.stdout + since_head.stderr
    assert "moved" not in since_head.stdout
    assert since_head.stdout.count("the base already had this drift") == 4


def test_a_lockfile_that_is_new_in_this_change_counts_as_a_move(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    git(repo, "rm", "-q", "--cached", "package-lock.json")
    git(repo, "commit", "-qm", "no lockfile yet")
    write(repo, "package-lock.json", lockfile_text({"node_modules/three": "0.188.0"}))
    result = check(repo)
    assert result.returncode == 1
    assert (
        f"{SHEET}: three-old-thing was verified against three 0.187.0, and this change moved three "
        "from nothing at the base to 0.188.0 in package-lock.json; re-verify three-old-thing"
    ) in result.stdout.splitlines()


def test_a_sheet_edit_that_makes_a_claim_false_fails_without_saying_the_package_moved(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, SHEET, sheet_text(THREE_AT_187, [fact(verified_version="0.190.0")]))
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"{SHEET}: three-old-thing was verified against three 0.190.0, but package-lock.json locks three at 0.187.0",
        engine_facts.DRIFT_FIX,
        f"See {GUIDE}",
    ]
    assert "moved" not in result.stdout


def test_a_package_claim_written_false_names_the_claim_and_what_the_files_hold(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, []))
    write(repo, SHEET, sheet_text({"three": {"declared": "^0.190.0", "locked": "0.190.0"}}, []))
    result = check(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[:2] == [
        f"{SHEET}: [packages.three] declared says ^0.190.0, but package.json declares three as ^0.187.0",
        f"{SHEET}: [packages.three] locked says 0.190.0, but package-lock.json locks three at 0.187.0",
    ]


def test_a_sheet_that_is_new_in_this_change_must_be_true(tmp_path):
    repo = game(tmp_path / "game", None)
    write(repo, SHEET, sheet_text(THREE_AT_188, []))
    result = check(repo)
    assert result.returncode == 1
    assert "moved" not in result.stdout


TWO_PACKAGES = {**THREE_AT_187, "cannon-es": {"declared": "^0.20.0", "locked": "0.20.0"}}


def inherited_drift_game(root: Path) -> Path:
    cannon_fact = fact(
        "cannon-old-step", package="cannon-es", verified_version="0.20.0", pattern="oldStep",
        replacement="Use World.step.",
    )
    repo = game(root, sheet_text(TWO_PACKAGES, [fact(), cannon_fact]))
    write(repo, "package.json", manifest_text({"three": "^0.188.0", "cannon-es": "^0.20.0"}))
    write(repo, "package-lock.json", lockfile_text({"node_modules/three": "0.188.0", "node_modules/cannon-es": "0.20.0"}))
    commit(repo, "a bump nobody recorded")
    return repo


INHERITED_WARNINGS = [
    f"warning: {SHEET}: [packages.three] declared says ^0.187.0, but package.json declares three as ^0.188.0; "
    "the base already had this drift",
    f"warning: {SHEET}: [packages.three] locked says 0.187.0, but package-lock.json locks three at 0.188.0; "
    "the base already had this drift",
    f"warning: {SHEET}: three-old-thing was verified against three 0.187.0, but package-lock.json locks three "
    "at 0.188.0; the base already had this drift",
    CLEAN_LINE,
]


def test_drift_present_at_base_warns_and_passes(tmp_path):
    repo = inherited_drift_game(tmp_path / "game")
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == INHERITED_WARNINGS


def test_inherited_drift_still_only_warns_when_the_change_edits_another_packages_fact(tmp_path):
    repo = inherited_drift_game(tmp_path / "game")
    cannon_fact = fact(
        "cannon-old-step", package="cannon-es", verified_version="0.20.0", pattern="oldStep",
        replacement="Use World.fixedStep.",
    )
    write(repo, SHEET, sheet_text(TWO_PACKAGES, [fact(), cannon_fact]))
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == INHERITED_WARNINGS


def test_reassigning_a_fact_to_another_package_writes_a_new_claim(tmp_path):
    files = {
        "package.json": manifest_text({"three": "^0.187.0", "cannon-es": "^0.20.0"}),
        "package-lock.json": lockfile_text({"node_modules/three": "0.187.0", "node_modules/cannon-es": "0.20.0"}),
    }
    repo = game(tmp_path / "game", sheet_text(TWO_PACKAGES, [fact()]), files)
    write(repo, SHEET, sheet_text(TWO_PACKAGES, [fact(package="cannon-es")]))
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stdout.splitlines()[0] == (
        f"{SHEET}: three-old-thing was verified against cannon-es 0.187.0, "
        "but package-lock.json locks cannon-es at 0.20.0"
    )


def test_pointing_the_sheet_at_another_manifest_is_a_claim_this_change_wrote(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, "packages/web/package.json", manifest_text({"three": "^0.187.0"}))
    locked = {"node_modules/three": "0.187.0", "packages/web/node_modules/three": "0.188.0"}
    write(repo, "package-lock.json", lockfile_text(locked, consumers=("", "packages/web")))
    commit(repo, "a workspace on a newer three")
    write(repo, SHEET, sheet_text(THREE_AT_187, [fact()], manifest="packages/web/package.json"))
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"{SHEET}: [packages.three] locked says 0.187.0, but package-lock.json locks three at 0.188.0" in (
        result.stdout.splitlines()
    )


def days_ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def test_a_fact_older_than_max_age_days_warns_and_passes(tmp_path):
    old = days_ago(engine_facts.DEFAULT_MAX_AGE_DAYS + 1)
    facts = [fact(verified=old), fact("three-fresh", verified=days_ago(engine_facts.DEFAULT_MAX_AGE_DAYS))]
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, facts))
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [
        f"warning: {SHEET}: three-old-thing was verified {old}, more than 90 days ago",
        CLEAN_LINE,
    ]


def test_max_age_days_is_read_from_the_sheet(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact(verified=days_ago(8))], max_age_days=7))
    result = check(repo)
    assert result.returncode == 0
    assert result.stdout.splitlines()[0] == (
        f"warning: {SHEET}: three-old-thing was verified {days_ago(8)}, more than 7 days ago"
    )


def workspace_game(root: Path, locked: dict, lockfile_version: int, consumers: tuple, recorded: str) -> Path:
    packages = {"three": {"declared": "^0.188.0", "locked": recorded}}
    repo = game(root, sheet_text(packages, [fact(verified_version=recorded)], manifest="packages/web/package.json"))
    write(repo, "packages/web/package.json", manifest_text({"three": "^0.188.0"}))
    write(repo, "package-lock.json", lockfile_text(locked, lockfile_version, consumers))
    commit(repo, "a workspace")
    return repo


@pytest.mark.parametrize("lockfile_version", [2, 3])
@pytest.mark.parametrize(
    "locked, resolved",
    [
        ({"node_modules/three": "0.187.0", "packages/web/node_modules/three": "0.188.0"}, "0.188.0"),
        ({"node_modules/three": "0.187.0", "packages/node_modules/three": "0.186.0"}, "0.186.0"),
        ({"node_modules/three": "0.187.0", "packages/other/node_modules/three": "0.188.0"}, "0.187.0"),
    ],
    ids=["nested", "nested-in-a-parent", "hoisted"],
)
def test_the_locked_version_is_the_nearest_one_above_the_manifest(tmp_path, lockfile_version, locked, resolved):
    consumers = ("", "packages/web")
    repo = workspace_game(tmp_path / "game", locked, lockfile_version, consumers, recorded=resolved)
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [CLEAN_LINE]
    write(repo, "package-lock.json", lockfile_text({**locked, "packages/web/node_modules/three": "0.199.0"},
                                                    lockfile_version, consumers))
    moved = check(repo)
    assert moved.returncode == 1
    assert f"this change moved three from {resolved} to 0.199.0 in package-lock.json" in moved.stdout


@pytest.mark.parametrize("lockfile_version", [2, 3])
def test_a_root_manifest_reads_the_root_entry(tmp_path, lockfile_version):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, "package-lock.json", lockfile_text({"node_modules/three": "0.187.0"}, lockfile_version))
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [CLEAN_LINE]


def test_a_nearer_link_resolves_to_its_target_and_shadows_the_ancestor():
    packages = {
        "packages/web/node_modules/three": {"resolved": "packages/three", "link": True},
        "packages/three": {"name": "three", "version": "0.188.0"},
        "node_modules/three": {"version": "0.187.0"},
    }
    assert engine_facts.locked_version(packages, "packages/web/package.json", "three") == "0.188.0"
    assert engine_facts.locked_version(packages, "packages/web/package.json", "cannon-es") is None


@pytest.mark.parametrize(
    "nearest",
    [
        {"resolved": "packages/three", "link": True},
        {"link": True},
        {"resolved": "https://example.com/three.tgz"},
    ],
    ids=["link-to-a-missing-target", "link-without-a-target", "no-version"],
)
def test_a_nearer_entry_without_a_version_does_not_fall_through_to_the_ancestor(nearest):
    packages = {
        "packages/web/node_modules/three": nearest,
        "node_modules/three": {"version": "0.187.0"},
    }
    assert engine_facts.locked_version(packages, "packages/web/package.json", "three") is None


def test_a_link_shadowing_an_ancestor_that_matches_the_sheet_still_fails_the_check(tmp_path):
    repo = workspace_game(tmp_path / "game", {"node_modules/three": "0.187.0"}, 3, ("", "packages/web"),
                          recorded="0.187.0")
    lockfile = json.loads((repo / "package-lock.json").read_text(encoding="utf-8"))
    lockfile["packages"]["packages/web/node_modules/three"] = {"resolved": "packages/three", "link": True}
    lockfile["packages"]["packages/three"] = {"name": "three", "version": "0.188.0"}
    write(repo, "package-lock.json", json.dumps(lockfile))
    result = check(repo)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "this change moved three from 0.187.0 to 0.188.0 in package-lock.json" in result.stdout


def test_a_manifest_missing_from_the_lockfile_is_not_assessed_even_with_a_same_named_root_dependency(tmp_path):
    repo = workspace_game(tmp_path / "game", {"node_modules/three": "0.188.0"}, 3, ("",), recorded="0.188.0")
    result = check(repo)
    assert_not_assessed(result, "package-lock.json", "has no entry for the manifest packages/web/package.json")


def test_a_version_1_lockfile_is_not_assessed(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    version_1 = {"name": "game", "lockfileVersion": 1, "dependencies": {"three": {"version": "0.187.0"}}}
    write(repo, "package-lock.json", json.dumps(version_1))
    result = check(repo)
    assert_not_assessed(result, "package-lock.json", "lockfileVersion is 1; only npm lockfileVersion 2 or 3 is read")


def test_a_missing_lockfile_is_not_assessed(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    (repo / "package-lock.json").unlink()
    result = check(repo)
    assert_not_assessed(result, "package-lock.json", "no npm lockfile at the repository root")


@pytest.mark.parametrize("other", ["pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb"])
def test_another_package_managers_lockfile_is_not_assessed(tmp_path, other):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    (repo / "package-lock.json").unlink()
    write(repo, other, "lockfileVersion: '9.0'\n")
    result = check(repo)
    assert_not_assessed(result, other, "not an npm lockfile; only a root package-lock.json")


@pytest.mark.parametrize(
    "content, cause",
    [
        ("{not json", "not valid JSON"),
        ("[]", "not a JSON object"),
        (json.dumps({"lockfileVersion": True, "packages": {"": {}}}), "lockfileVersion is true"),
        (json.dumps({"packages": {"": {}}}), "lockfileVersion is null"),
        (json.dumps({"lockfileVersion": 3}), 'has no "packages" table'),
        (lockfile_text({}), "locks no version of three for the manifest package.json"),
    ],
)
def test_a_lockfile_that_cannot_be_read_is_not_assessed(tmp_path, content, cause):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, "package-lock.json", content)
    assert_not_assessed(check(repo), "package-lock.json", cause)


@pytest.mark.parametrize(
    "content, cause",
    [
        (None, "the manifest the sheet names does not exist"),
        ("{not json", "not valid JSON"),
        (manifest_text({"cannon-es": "^0.20.0"}), "does not declare three, which the sheet records"),
    ],
)
def test_a_manifest_that_cannot_back_the_sheet_is_not_assessed(tmp_path, content, cause):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    if content is None:
        (repo / "package.json").unlink()
    else:
        write(repo, "package.json", content)
    assert_not_assessed(check(repo), "package.json", cause)


def test_a_dev_dependency_is_a_declared_version(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    write(repo, "package.json", json.dumps({"name": "game", "devDependencies": {"three": "^0.187.0"}}))
    result = check(repo)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.splitlines() == [CLEAN_LINE]


def test_a_missing_sheet_is_not_assessed(tmp_path):
    repo = game(tmp_path / "game", None)
    assert_not_assessed(check(repo), SHEET, "this repository has no fact sheet")


TOMORROW = (date.today() + timedelta(days=1)).isoformat()


@pytest.mark.parametrize(
    "sheet, cause",
    [
        ("[packages\n", "not valid TOML"),
        (sheet_text(THREE_AT_187, [fact()], sheet="other.toml"), "has a key it does not take: sheet"),
        (sheet_text(THREE_AT_187, [fact()], max_age_days=-1), "max_age_days must be a whole number of days"),
        (sheet_text(THREE_AT_187, [fact()], max_age_days=True), "max_age_days must be a whole number of days"),
        (sheet_text(THREE_AT_187, [fact()], manifest=""), "manifest must be a path to a package.json"),
        (sheet_text(THREE_AT_187, [fact()], manifest="../package.json"), "must be a path inside the repository"),
        (sheet_text(THREE_AT_187, [fact()], manifest="/package.json"), "must be a path inside the repository"),
        ('packages = "three"\n', "[packages] must be a table"),
        ('[packages]\nthree = "0.187.0"\n', "[packages.three] must be a table"),
        (sheet_text({"three": {"declared": "^0.187.0"}}, []), "[packages.three] needs a non-empty locked"),
        (sheet_text({"three": {"declared": "", "locked": "0.187.0"}}, []), "[packages.three] needs a non-empty declared"),
        (
            sheet_text({"three": {"declared": "^0.187.0", "locked": "0.187.0", "pinned": "yes"}}, []),
            "[packages.three] has a key it does not take: pinned",
        ),
        ('facts = "none"\n', "facts must be written as [[facts]] tables"),
        ("facts = [1]\n", "fact #1 must be a table"),
        (sheet_text(THREE_AT_187, [fact(id=None)]), "fact #1 needs a non-empty id"),
        (sheet_text(THREE_AT_187, [fact(severity="high")]), "fact three-old-thing has a key it does not take: severity"),
        (sheet_text(THREE_AT_187, [fact(package=None)]), "fact three-old-thing needs a non-empty package"),
        (sheet_text(THREE_AT_187, [fact(verified_version=None)]), "needs a non-empty verified_version"),
        (sheet_text(THREE_AT_187, [fact(pattern=None)]), "fact three-old-thing needs a non-empty pattern"),
        (sheet_text(THREE_AT_187, [fact(replacement=None)]), "fact three-old-thing needs a non-empty replacement"),
        (sheet_text(THREE_AT_187, [fact(source=None)]), "fact three-old-thing needs a non-empty source"),
        (sheet_text(THREE_AT_187, [fact(package="cannon-es")]), "names package cannon-es, which has no [packages] table"),
        (sheet_text(THREE_AT_187, [fact(verified=None)]), "needs a verified date written as YYYY-MM-DD"),
        (sheet_text(THREE_AT_187, [fact(verified="last week")]), "needs a verified date written as YYYY-MM-DD"),
        (sheet_text(THREE_AT_187, [fact(verified=20261210)]), "needs a verified date written as YYYY-MM-DD"),
        (sheet_text(THREE_AT_187, [fact(verified=TOMORROW)]), f"has a verified date in the future: {TOMORROW}"),
        (sheet_text(THREE_AT_187, [fact(paths=None)]), "fact three-old-thing needs a non-empty paths list"),
        (sheet_text(THREE_AT_187, [fact(paths=[])]), "fact three-old-thing needs a non-empty paths list"),
        (sheet_text(THREE_AT_187, [fact(paths="src/*")]), "fact three-old-thing needs a non-empty paths list"),
        (sheet_text(THREE_AT_187, [fact(exclude="src/vendor/*")]), "exclude must be a list of globs"),
        (sheet_text(THREE_AT_187, [fact(exclude=[3])]), "exclude must be a list of globs"),
        (sheet_text(THREE_AT_187, [fact(pattern="THREE.(OldThing")]), "has a pattern that does not compile"),
        (sheet_text(THREE_AT_187, [fact(pattern="a{99999999999999999999}")]), "has a pattern that does not compile"),
        (sheet_text(THREE_AT_187, [fact(), fact()]), "fact id three-old-thing appears twice"),
    ],
)
def test_an_invalid_sheet_is_not_assessed(tmp_path, sheet, cause):
    repo = game(tmp_path / "game", sheet, {"src/loop.js": LOOP_JS})
    assert_not_assessed(check(repo), SHEET, cause)


def test_a_verified_date_may_be_a_toml_date_and_a_fact_verified_today_is_valid(tmp_path):
    today = date.today().isoformat()
    sheet = sheet_text(THREE_AT_187, [fact()]).replace(f'verified = "{RECENT}"', f"verified = {today}")
    repo = game(tmp_path / "game", sheet, {"src/loop.js": LOOP_JS})
    result = check(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[1] == fix_line(verified=today)


def test_a_toml_date_with_a_time_is_not_a_verified_date(tmp_path):
    sheet = sheet_text(THREE_AT_187, [fact()]).replace(f'verified = "{RECENT}"', f"verified = {RECENT}T00:00:00")
    repo = game(tmp_path / "game", sheet)
    assert_not_assessed(check(repo), SHEET, "needs a verified date written as YYYY-MM-DD")


def test_a_sheet_that_was_invalid_at_base_is_read_as_new(tmp_path):
    repo = game(tmp_path / "game", "[packages\n")
    write(repo, SHEET, sheet_text(THREE_AT_188, []))
    result = check(repo)
    assert result.returncode == 1
    assert "moved" not in result.stdout


def test_a_bad_base_is_not_assessed(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    assert_not_assessed(check(repo, "--base", "no-such-rev"), "--base no-such-rev", "not a commit in this repository")


def test_a_directory_outside_git_is_not_assessed(tmp_path):
    outside = tmp_path / "plain"
    outside.mkdir()
    result = check(outside)
    assert_not_assessed(result, str(outside), "not inside a git work tree")


def test_the_check_runs_from_the_git_top_level_wherever_it_is_started(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]), {"src/deep/loop.js": LOOP_JS})
    result = check(repo / "src" / "deep")
    assert result.returncode == 1
    assert result.stdout.splitlines()[0] == f"src/deep/loop.js:{OLD_THING_LINE}: three-old-thing matches THREE.OldThing"


def test_a_symlink_and_a_file_that_is_not_text_do_not_break_the_scan(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]), {"elsewhere/loop.js": LOOP_JS})
    (repo / "src").mkdir()
    (repo / "src" / "linked.js").symlink_to(repo / "elsewhere" / "loop.js")
    (repo / "src" / "blob.bin").write_bytes(b"\xff\xfe\x00THREE.OldThing\n")
    result = check(repo)
    assert result.returncode == 1
    assert result.stdout.splitlines()[0::3] == ["src/blob.bin:1: three-old-thing matches THREE.OldThing"]


@pytest.fixture(scope="module")
def release_remote(tmp_path_factory):
    root = tmp_path_factory.mktemp("release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    commit(source, "release")
    git(source, "tag", RELEASE_TAG)
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return remote


def test_motora_runs_the_check_from_the_pinned_engine_in_a_consuming_repository(release_remote, tmp_path):
    files = {"src/loop.js": LOOP_JS, ".studio/VERSION": RELEASE_TAG + "\n"}
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]), files)
    environment = clean_env(STUDIO_CACHE=str((tmp_path / "cache").resolve()), STUDIO_REMOTE=str(release_remote))

    def motora(*arguments: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, str(LAUNCHER), *arguments], cwd=repo, env=environment, capture_output=True, text=True
        )

    engine_dir = Path(motora("where", "--engine-dir").stdout.strip())
    result = motora("check-engine-facts")
    assert result.returncode == 1, result.stdout + result.stderr
    assert engine_dir.is_dir()
    assert repo not in engine_dir.parents
    assert STUDIO != engine_dir
    assert result.stdout.splitlines() == [
        "src/loop.js:14: three-old-thing matches THREE.OldThing",
        fix_line(),
        f"See {engine_dir / 'packs' / 'game' / 'ENGINE_FACTS.md'}",
    ]
    assert git(repo, "status", "--porcelain", "--untracked-files=all") == ""


PACK_DOC_SENTENCE = (
    f"This repository uses Studio's game pack. Read {STUDIO / 'packs' / 'game' / 'ASSET_PIPELINE.md'} "
    "before building or changing an asset."
)
TWO_PACKAGES_AT_187 = {**THREE_AT_187, "rapier": {"declared": "^1.0.0", "locked": "1.0.0"}}


def brief_blocks(repo: Path) -> tuple[int, list[str]]:
    result = subprocess.run(
        [sys.executable, str(RUN_PHASE), "check-updates", "--target", str(repo)],
        capture_output=True,
        text=True,
        env=clean_env(),
    )
    assert result.stderr == ""
    if not result.stdout.strip():
        return result.returncode, []
    return result.returncode, json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"].split("\n\n")


def declare_game_pack(repo: Path) -> None:
    write(
        repo,
        ".studio/implementation_loop.toml",
        '[gate]\ntest_command = "true"\n[packs.game.art]\nasset_command = "true"\nroutes = ["code-built"]\n',
    )


def break_the_sheet_syntax(repo: Path) -> None:
    write(repo, SHEET, "[packages.three\n")


def break_a_fact_pattern(repo: Path) -> None:
    write(repo, SHEET, sheet_text(THREE_AT_187, [fact(pattern="[[")]))


def delete_the_lockfile(repo: Path) -> None:
    (repo / "package-lock.json").unlink()


def write_a_version_1_lockfile(repo: Path) -> None:
    write(repo, "package-lock.json", lockfile_text({"node_modules/three": "0.188.0"}, 1))


def test_the_session_brief_adds_nothing_without_a_sheet(tmp_path):
    repo = game(tmp_path / "game", None)
    assert engine_facts.session_note(repo) == ""
    assert brief_blocks(repo) == (0, [])


def test_the_session_brief_adds_nothing_while_every_claim_holds(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    assert engine_facts.session_note(repo) == ""
    assert brief_blocks(repo) == (0, [])


def test_the_session_brief_names_the_package_behind_its_lockfile_and_only_the_facts_to_re_verify(tmp_path):
    facts = [
        fact("three-old-thing"),
        fact("three-current-thing", verified_version="0.188.0"),
        fact("three-other-thing"),
        fact("rapier-thing", package="rapier", verified_version="1.0.0"),
    ]
    repo = game(tmp_path / "game", sheet_text(TWO_PACKAGES_AT_187, facts))
    write(repo, "package.json", manifest_text({"three": "^0.188.0", "rapier": "^1.0.0"}))
    write(
        repo,
        "package-lock.json",
        lockfile_text({"node_modules/three": "0.188.0", "node_modules/rapier": "1.0.0"}),
    )
    returncode, blocks = brief_blocks(repo)
    assert returncode == 0
    assert blocks == [
        f"Engine facts: {SHEET} is behind the versions this repository installs. "
        "three: package-lock.json locks 0.188.0 and package.json declares ^0.188.0; "
        "facts to re-verify: three-old-thing, three-other-thing. "
        f"Read {GUIDE} before changing code that uses these packages."
    ]
    assert git(repo, "status", "--porcelain", "--untracked-files=all").split() == [
        "M", "package-lock.json", "M", "package.json",
    ]


def test_the_session_brief_names_a_package_whose_recorded_versions_alone_are_wrong(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact(verified_version="0.188.0")]))
    set_versions(repo, "^0.188.0", "0.188.0")
    assert engine_facts.session_note(repo) == (
        f"Engine facts: {SHEET} is behind the versions this repository installs. "
        "three: package-lock.json locks 0.188.0 and package.json declares ^0.188.0; "
        "only its [packages.three] table is out of date. "
        f"Read {GUIDE} before changing code that uses these packages."
    )


def test_the_session_brief_follows_the_pack_note_in_its_own_block(tmp_path):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    declare_game_pack(repo)
    set_versions(repo, "^0.187.0", "0.188.0")
    returncode, blocks = brief_blocks(repo)
    assert returncode == 0
    assert blocks[0] == PACK_DOC_SENTENCE
    assert blocks[1].startswith(f"Engine facts: {SHEET} is behind")
    assert "facts to re-verify: three-old-thing." in blocks[1]
    assert len(blocks) == 2


@pytest.mark.parametrize(
    "break_the_game",
    [break_the_sheet_syntax, break_a_fact_pattern, delete_the_lockfile, write_a_version_1_lockfile],
)
def test_the_session_brief_exits_0_and_keeps_its_other_lines_when_the_facts_cannot_be_read(tmp_path, break_the_game):
    repo = game(tmp_path / "game", sheet_text(THREE_AT_187, [fact()]))
    declare_game_pack(repo)
    break_the_game(repo)
    assert brief_blocks(repo) == (0, [PACK_DOC_SENTENCE])
