from __future__ import annotations

import json
import subprocess
import sys
import types
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

import pytest

import engine_facts
from pinned_engine_support import REPO, clean_env, copy_engine, git, init_repository
from run_phase import _do_check_updates
from test_launcher import Machine, _commit_all, _pinned
from test_packs import owe_a_unit

STUDIO_DIR = REPO / "studio"
RUN_PHASE = STUDIO_DIR / "run_phase.py"
GUIDE_IN_ENGINE = Path("packs") / "game" / "ENGINE_FACTS.md"
GUIDE = STUDIO_DIR / GUIDE_IN_ENGINE
SHEET = ".studio/engine-facts.toml"
RELEASE_TAG = "v1.0.0"
TODAY = date(2026, 12, 12)
VERIFIED = "2026-12-10"
OLD = "0.187.0"
NEW = "0.188.0"
RANGE = "^0.187.0"
SOURCE = "https://example.com/three/migration-guide"
REPLACEMENT = "Use NewThing from 'three'."
MATCHING_CODE = "import * as THREE from 'three';\nconst thing = new THREE.OldThing();\n"
CLEAN_CODE = "import * as THREE from 'three';\nconst thing = new THREE.NewThing();\n"


class Outcome(NamedTuple):
    code: int
    lines: list
    stderr: str


def old_thing(**overrides) -> dict:
    fact = {
        "id": "three-old-thing",
        "package": "three",
        "verified": VERIFIED,
        "verified_version": OLD,
        "pattern": r"THREE\.OldThing\b",
        "paths": ["src/*"],
        "exclude": ["src/vendor/*"],
        "replacement": REPLACEMENT,
        "source": SOURCE,
    }
    fact.update(overrides)
    return {key: value for key, value in fact.items() if value is not None}


def other_thing(**overrides) -> dict:
    return old_thing(id="three-other-thing", pattern=r"THREE\.OtherThing\b", **overrides)


def sheet_text(packages: dict, facts: list, top: dict | None = None) -> str:
    lines = [f"{key} = {json.dumps(value)}" for key, value in (top or {}).items()]
    for name, (declared, locked) in packages.items():
        lines.extend(
            ["", f"[packages.{json.dumps(name)}]", f"declared = {json.dumps(declared)}", f"locked = {json.dumps(locked)}"]
        )
    for fact in facts:
        lines.extend(["", "[[facts]]"])
        lines.extend(f"{key} = {json.dumps(value)}" for key, value in fact.items())
    return "\n".join(lines) + "\n"


def write_sheet(repository: Path, packages: dict | None = None, facts: list | None = None, top: dict | None = None):
    chosen_packages = {"three": (RANGE, OLD)} if packages is None else packages
    chosen_facts = [old_thing()] if facts is None else facts
    sheet = repository / SHEET
    sheet.parent.mkdir(exist_ok=True)
    sheet.write_text(sheet_text(chosen_packages, chosen_facts, top), encoding="utf-8")


def write_json(path: Path, document: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")


def write_versions(repository: Path, declared: dict, locked: dict, lockfile_version: int = 3) -> None:
    write_json(repository / "package.json", {"name": "game", "dependencies": declared})
    lock_packages = {"": {"name": "game", "dependencies": declared}}
    for name, version in locked.items():
        lock_packages[f"node_modules/{name}"] = {"version": version}
    write_json(
        repository / "package-lock.json",
        {"name": "game", "lockfileVersion": lockfile_version, "packages": lock_packages},
    )


def write_code(repository: Path, relative_path: str, text: str) -> None:
    path = repository / relative_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def commit(repository: Path, message: str) -> str:
    _commit_all(repository, message)
    return git(repository, "rev-parse", "HEAD")


@pytest.fixture
def isolated_git(tmp_path, monkeypatch) -> None:
    empty_config = tmp_path / "empty.gitconfig"
    empty_config.write_text("")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(empty_config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def game(tmp_path, isolated_git) -> Path:
    repository = (tmp_path / "game").resolve()
    repository.mkdir()
    write_versions(repository, {"three": RANGE}, {"three": OLD})
    write_sheet(repository)
    write_code(repository, "src/loop.js", CLEAN_CODE)
    (repository / ".gitignore").write_text("build/\n", encoding="utf-8")
    init_repository(repository)
    commit(repository, "start")
    return repository


@pytest.fixture
def check(capsys):
    def run(repository: Path, base: str = "HEAD", today: date = TODAY) -> Outcome:
        capsys.readouterr()
        code = engine_facts.check_engine_facts(base, cwd=repository, today=today)
        captured = capsys.readouterr()
        return Outcome(code, captured.out.splitlines(), captured.err)

    return run


def fix_line(version: str = OLD, verified: str = VERIFIED) -> str:
    return f"Fix: {REPLACEMENT} Source: {SOURCE} (verified {verified} against three {version})"


def test_a_clean_repository_passes_and_prints_nothing(game, check):
    assert check(game) == Outcome(0, [], "")


def test_a_match_in_a_tracked_file_fails_with_the_fix_and_the_guide(game, check):
    write_code(game, "src/loop.js", MATCHING_CODE)
    commit(game, "use the old thing")

    outcome = check(game)

    assert outcome == Outcome(
        1,
        ["src/loop.js:2: three-old-thing matches THREE.OldThing", fix_line(), f"See {GUIDE}"],
        "",
    )


def test_a_match_in_an_untracked_file_fails(game, check):
    write_code(game, "src/deep/new.js", "\n\n\nTHREE.OldThing\n")

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines == ["src/deep/new.js:4: three-old-thing matches THREE.OldThing", fix_line(), f"See {GUIDE}"]


def test_every_match_is_listed_under_one_fix_line(game, check):
    write_code(game, "src/a.js", "THREE.OldThing\nTHREE.OldThing\n")
    write_code(game, "src/b.js", "x = THREE.OldThing\n")

    outcome = check(game)

    assert outcome.lines == [
        "src/a.js:1: three-old-thing matches THREE.OldThing",
        "src/a.js:2: three-old-thing matches THREE.OldThing",
        "src/b.js:1: three-old-thing matches THREE.OldThing",
        fix_line(),
        f"See {GUIDE}",
    ]


def test_a_pattern_is_searched_over_the_whole_file_and_reports_its_first_line(game, check):
    write_sheet(game, facts=[old_thing(pattern=r"THREE\s*\.\s*OldThing")])
    write_code(game, "src/loop.js", "const a = 1;\nconst b = THREE\n  .OldThing;\n")

    outcome = check(game)

    assert outcome.lines[0] == "src/loop.js:2: three-old-thing matches THREE"


def test_a_zero_width_match_still_fails_at_the_matching_line(game, check):
    write_sheet(game, facts=[old_thing(pattern=r"(?=THREE\.OldThing\b)")])
    write_code(game, "src/loop.js", MATCHING_CODE)

    assert check(game) == Outcome(
        1,
        ["src/loop.js:2: three-old-thing matches <empty match>", fix_line(), f"See {GUIDE}"],
        "",
    )


@pytest.mark.parametrize(
    "relative_path",
    ["src/vendor/three.js", "tools/build.js", "build/src/loop.js", "source/loop.js"],
    ids=["excluded", "outside-paths", "ignored-by-git", "similar-prefix"],
)
def test_a_match_the_fact_does_not_cover_passes(game, check, relative_path):
    write_sheet(game, facts=[old_thing(paths=["src/*", "build/*"])])
    write_code(game, relative_path, MATCHING_CODE)

    assert check(game) == Outcome(0, [], "")


def test_a_fact_without_exclude_covers_every_file_in_its_paths(game, check):
    write_sheet(game, facts=[old_thing(exclude=None)])
    write_code(game, "src/vendor/three.js", "THREE.OldThing\n")

    assert check(game).code == 1


def test_a_tracked_file_deleted_from_the_working_tree_is_skipped(game, check):
    write_code(game, "src/gone.js", MATCHING_CODE)
    commit(game, "add")
    (game / "src" / "gone.js").unlink()

    assert check(game) == Outcome(0, [], "")


def test_the_check_runs_from_the_git_top_level_when_started_below_it(game, check):
    write_code(game, "src/loop.js", MATCHING_CODE)

    outcome = check(game / "src")

    assert outcome.lines[0] == "src/loop.js:2: three-old-thing matches THREE.OldThing"


def bump_lockfile(repository: Path, version: str = NEW) -> None:
    write_versions(repository, {"three": RANGE}, {"three": version})


def test_an_unrecorded_bump_fails_naming_every_fact_of_the_package(game, check):
    write_sheet(game, facts=[old_thing(), other_thing()])
    commit(game, "two facts")
    bump_lockfile(game)

    outcome = check(game)

    assert outcome == Outcome(
        1,
        [
            f"{SHEET}: package-lock.json moved three from {OLD} to {NEW}, and the sheet has not caught up.",
            f'Fix: set [packages.three] locked = "{NEW}"; re-verify against three {NEW}, then update verified '
            f"and verified_version on: three-old-thing, three-other-thing.",
            f"See {GUIDE}",
        ],
        "",
    )


def test_a_fully_re_verified_bump_passes(game, check):
    write_sheet(game, facts=[old_thing(), other_thing()])
    commit(game, "two facts")
    bump_lockfile(game)
    write_sheet(
        game,
        packages={"three": (RANGE, NEW)},
        facts=[old_thing(verified_version=NEW), other_thing(verified_version=NEW)],
    )

    assert check(game) == Outcome(0, [], "")


def test_re_verifying_one_of_two_sibling_facts_fails_naming_the_other(game, check):
    write_sheet(game, facts=[old_thing(), other_thing()])
    commit(game, "two facts")
    bump_lockfile(game)
    write_sheet(game, packages={"three": (RANGE, NEW)}, facts=[old_thing(verified_version=NEW), other_thing()])

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines == [
        f"{SHEET}: package-lock.json moved three from {OLD} to {NEW}, and the sheet has not caught up.",
        f"Fix: re-verify against three {NEW}, then update verified and verified_version on: three-other-thing.",
        f"See {GUIDE}",
    ]


def test_a_committed_bump_fails_against_the_base_it_started_from_and_warns_after(game, check):
    start = git(game, "rev-parse", "HEAD")
    bump_lockfile(game)
    commit(game, "bump")

    against_start = check(game, base=start)
    against_head = check(game)

    assert against_start.code == 1
    assert against_start.lines[0] == (
        f"{SHEET}: package-lock.json moved three from {OLD} to {NEW}, and the sheet has not caught up."
    )
    assert against_head == Outcome(
        0,
        [
            f"warning: {SHEET}: [packages.three] locked says {OLD}, and package-lock.json has locked three at "
            f"{NEW} since before this change.",
            f"warning: {SHEET}: fact three-old-thing was verified against three {OLD}, and package-lock.json "
            f"has locked {NEW} since before this change.",
        ],
        "",
    )


def test_a_moved_declared_string_fails_until_the_sheet_records_it(game, check):
    write_versions(game, {"three": "^0.188.0"}, {"three": OLD})

    outcome = check(game)
    write_sheet(game, packages={"three": ("^0.188.0", OLD)})
    recorded = check(game)

    assert outcome == Outcome(
        1,
        [
            f"{SHEET}: package.json moved three from {RANGE} to ^0.188.0, and [packages.three] declared "
            f"still says {RANGE}.",
            'Fix: set [packages.three] declared = "^0.188.0".',
            f"See {GUIDE}",
        ],
        "",
    )
    assert recorded == Outcome(0, [], "")


def test_a_fact_edited_to_a_version_the_lockfile_does_not_lock_fails_without_saying_the_package_moved(game, check):
    write_sheet(game, facts=[old_thing(verified_version="0.190.0")])

    outcome = check(game)

    assert outcome == Outcome(
        1,
        [
            f"{SHEET}: fact three-old-thing says verified_version 0.190.0, but package-lock.json locks three "
            f"at {OLD}.",
            f"Fix: verify the fact against three {OLD}, then record that version and today's date.",
            f"See {GUIDE}",
        ],
        "",
    )
    assert "moved" not in "\n".join(outcome.lines)


def test_a_locked_claim_edited_to_a_wrong_version_fails_without_saying_the_package_moved(game, check):
    write_sheet(game, packages={"three": (RANGE, "0.190.0")})

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines == [
        f"{SHEET}: [packages.three] locked says 0.190.0, but package-lock.json locks three at {OLD}.",
        f'Fix: set [packages.three] locked = "{OLD}".',
        f"See {GUIDE}",
    ]


def test_a_declared_claim_edited_to_a_wrong_string_fails_naming_the_locked_version(game, check):
    write_sheet(game, packages={"three": ("^0.150.0", OLD)})

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines == [
        f"{SHEET}: [packages.three] declared says ^0.150.0, but package.json declares {RANGE} and "
        f"package-lock.json locks three at {OLD}.",
        f'Fix: set [packages.three] declared = "{RANGE}".',
        f"See {GUIDE}",
    ]


def test_a_sheet_added_by_this_change_with_a_false_claim_fails_as_written(game, check):
    (game / SHEET).unlink()
    commit(game, "no sheet yet")
    write_sheet(game, facts=[old_thing(verified_version="0.150.0")])

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines[0] == (
        f"{SHEET}: fact three-old-thing says verified_version 0.150.0, but package-lock.json locks three at {OLD}."
    )
    assert "moved" not in "\n".join(outcome.lines)


def test_a_lockfile_added_by_this_change_counts_as_a_move(game, check):
    (game / "package-lock.json").unlink()
    commit(game, "no lockfile yet")
    write_versions(game, {"three": RANGE}, {"three": NEW})

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines[0] == (
        f"{SHEET}: package-lock.json moved three from nothing to {NEW}, and the sheet has not caught up."
    )


TWO_PACKAGES_DECLARED = {"three": RANGE, "cannon-es": "^0.20.0"}


def cannon_fact(**overrides) -> dict:
    return old_thing(id="cannon-old-body", package="cannon-es", verified_version="0.20.0",
                     pattern=r"CANNON\.OldBody\b", **overrides)


def drifted_two_package_game(game: Path) -> None:
    write_versions(game, TWO_PACKAGES_DECLARED, {"three": NEW, "cannon-es": "0.20.0"})
    write_sheet(
        game,
        packages={"three": (RANGE, OLD), "cannon-es": ("^0.20.0", "0.20.0")},
        facts=[old_thing(), cannon_fact()],
    )
    commit(game, "drift someone else left")


THREE_DRIFT_WARNINGS = [
    f"warning: {SHEET}: [packages.three] locked says {OLD}, and package-lock.json has locked three at "
    f"{NEW} since before this change.",
    f"warning: {SHEET}: fact three-old-thing was verified against three {OLD}, and package-lock.json "
    f"has locked {NEW} since before this change.",
]


def test_drift_already_present_at_base_warns_and_passes(game, check):
    drifted_two_package_game(game)

    assert check(game) == Outcome(0, THREE_DRIFT_WARNINGS, "")


def test_inherited_drift_still_only_warns_when_the_change_edits_another_packages_fact(game, check):
    drifted_two_package_game(game)
    write_sheet(
        game,
        packages={"three": (RANGE, OLD), "cannon-es": ("^0.20.0", "0.20.0")},
        facts=[old_thing(), cannon_fact(replacement="Use Body from 'cannon-es'.")],
    )

    assert check(game) == Outcome(0, THREE_DRIFT_WARNINGS, "")


def test_reassigning_a_fact_with_an_unchanged_version_can_write_a_false_claim(game, check):
    packages = {"three": (RANGE, OLD), "cannon-es": ("^0.20.0", "0.20.0")}
    write_versions(game, TWO_PACKAGES_DECLARED, {"three": OLD, "cannon-es": "0.20.0"})
    write_sheet(game, packages=packages)
    commit(game, "two packages with clean claims")
    write_sheet(game, packages=packages, facts=[old_thing(package="cannon-es")])

    outcome = check(game)

    assert outcome == Outcome(
        1,
        [
            f"{SHEET}: fact three-old-thing says verified_version {OLD}, but package-lock.json locks cannon-es "
            "at 0.20.0.",
            "Fix: verify the fact against cannon-es 0.20.0, then record that version and today's date.",
            f"See {GUIDE}",
        ],
        "",
    )


def test_bumping_one_package_fails_only_that_packages_claims(game, check):
    drifted_two_package_game(game)
    write_versions(game, TWO_PACKAGES_DECLARED, {"three": NEW, "cannon-es": "0.21.0"})

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines == [
        *THREE_DRIFT_WARNINGS,
        f"{SHEET}: package-lock.json moved cannon-es from 0.20.0 to 0.21.0, and the sheet has not caught up.",
        'Fix: set [packages.cannon-es] locked = "0.21.0"; re-verify against cannon-es 0.21.0, then update '
        "verified and verified_version on: cannon-old-body.",
        f"See {GUIDE}",
    ]


def test_an_inherited_wrong_declared_string_warns(game, check):
    write_sheet(game, packages={"three": ("^0.150.0", OLD)})
    commit(game, "wrong declared left behind")

    assert check(game) == Outcome(
        0,
        [f"warning: {SHEET}: [packages.three] declared says ^0.150.0, and package.json has declared {RANGE} "
         f"since before this change."],
        "",
    )


def test_a_fact_older_than_max_age_days_warns_and_passes(game, check):
    one_day_past = date.fromisoformat(VERIFIED) + timedelta(days=91)
    on_the_limit = date.fromisoformat(VERIFIED) + timedelta(days=90)

    assert check(game, today=on_the_limit) == Outcome(0, [], "")
    assert check(game, today=one_day_past) == Outcome(
        0,
        [f"warning: {SHEET}: fact three-old-thing was verified on {VERIFIED}, more than 90 days ago."],
        "",
    )


def test_max_age_days_in_the_sheet_replaces_the_default(game, check):
    write_sheet(game, top={"max_age_days": 1})

    outcome = check(game, today=date.fromisoformat(VERIFIED) + timedelta(days=2))

    assert outcome == Outcome(
        0,
        [f"warning: {SHEET}: fact three-old-thing was verified on {VERIFIED}, more than 1 days ago."],
        "",
    )


def workspace_lock(lockfile_version: int, nested: str | None, hoisted: str | None) -> dict:
    lock_packages = {
        "": {"name": "root", "dependencies": {"three": "^0.100.0"}},
        "apps/web": {"name": "web", "dependencies": {"three": RANGE}},
    }
    if nested is not None:
        lock_packages["apps/web/node_modules/three"] = {"version": nested}
    if hoisted is not None:
        lock_packages["node_modules/three"] = {"version": hoisted}
    return {"name": "root", "lockfileVersion": lockfile_version, "packages": lock_packages}


def workspace_game(game: Path, lock: dict, locked_claim: str) -> None:
    write_json(game / "apps" / "web" / "package.json", {"name": "web", "dependencies": {"three": RANGE}})
    write_json(game / "package-lock.json", lock)
    write_sheet(
        game,
        packages={"three": (RANGE, locked_claim)},
        facts=[old_thing(verified_version=locked_claim)],
        top={"manifest": "apps/web/package.json"},
    )
    commit(game, "workspace")


def test_switching_manifests_without_a_lockfile_change_writes_false_claims(game, check):
    workspace_game(game, workspace_lock(3, nested=NEW, hoisted=OLD), locked_claim=NEW)
    write_sheet(game)
    commit(game, "verify root versions")
    write_sheet(game, top={"manifest": "apps/web/package.json"})

    assert check(game) == Outcome(
        1,
        [
            f"{SHEET}: [packages.three] locked says {OLD}, but package-lock.json locks three at {NEW}.",
            f'Fix: set [packages.three] locked = "{NEW}".',
            f"{SHEET}: fact three-old-thing says verified_version {OLD}, but package-lock.json locks three at {NEW}.",
            f"Fix: verify the fact against three {NEW}, then record that version and today's date.",
            f"See {GUIDE}",
        ],
        "",
    )


@pytest.mark.parametrize("lockfile_version", [2, 3])
def test_a_nested_version_wins_over_a_hoisted_one(game, check, lockfile_version):
    workspace_game(game, workspace_lock(lockfile_version, nested=NEW, hoisted=OLD), locked_claim=NEW)

    assert check(game) == Outcome(0, [], "")


@pytest.mark.parametrize("lockfile_version", [2, 3])
def test_a_hoisted_version_is_read_when_nothing_is_nested(game, check, lockfile_version):
    workspace_game(game, workspace_lock(lockfile_version, nested=None, hoisted=NEW), locked_claim=NEW)

    assert check(game) == Outcome(0, [], "")


@pytest.mark.parametrize("lockfile_version", [2, 3])
def test_a_root_manifest_reads_its_hoisted_version(game, check, lockfile_version):
    write_versions(game, {"three": RANGE}, {"three": OLD}, lockfile_version=lockfile_version)

    assert check(game) == Outcome(0, [], "")


def test_the_walk_up_stops_at_every_directory_between_the_manifest_and_the_root():
    lock_packages = {
        "apps/node_modules/three": {"version": "2.0.0"},
        "node_modules/three": {"version": "1.0.0"},
        "apps/web/deep/node_modules/three": {"version": "3.0.0"},
    }

    assert engine_facts.locked_version(lock_packages, "apps/web", "three") == "2.0.0"
    assert engine_facts.locked_version(lock_packages, "", "three") == "1.0.0"
    assert engine_facts.locked_version(lock_packages, "apps/web/deep", "three") == "3.0.0"
    assert engine_facts.locked_version(lock_packages, "apps/web", "absent") is None


def test_a_linked_entry_without_a_version_is_passed_over():
    lock_packages = {
        "apps/web/node_modules/three": {"resolved": "packages/three", "link": True},
        "node_modules/three": {"version": "1.0.0"},
    }

    assert engine_facts.locked_version(lock_packages, "apps/web", "three") == "1.0.0"


def test_a_manifest_missing_from_the_lockfile_is_not_assessed_even_with_a_same_named_root_dependency(game, check):
    lock = workspace_lock(3, nested=None, hoisted=OLD)
    del lock["packages"]["apps/web"]
    workspace_game(game, lock, locked_claim=OLD)

    assert check(game) == Outcome(
        2,
        [],
        "not assessed: package-lock.json: has no entry for the manifest apps/web/package.json, so its versions "
        "cannot be read\n",
    )


def lockfile_version_one(game: Path) -> None:
    write_json(
        game / "package-lock.json",
        {"name": "game", "lockfileVersion": 1, "dependencies": {"three": {"version": OLD}}},
    )


def no_lockfile(game: Path) -> None:
    (game / "package-lock.json").unlink()


def only_a_pnpm_lockfile(game: Path) -> None:
    (game / "package-lock.json").unlink()
    (game / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")


def only_a_yarn_lockfile(game: Path) -> None:
    (game / "package-lock.json").unlink()
    (game / "yarn.lock").write_text("# yarn lockfile v1\n", encoding="utf-8")


def lockfile_that_is_not_json(game: Path) -> None:
    (game / "package-lock.json").write_text("lockfileVersion: 3\n", encoding="utf-8")


def lockfile_without_packages(game: Path) -> None:
    write_json(game / "package-lock.json", {"name": "game", "lockfileVersion": 3})


def lockfile_without_the_package(game: Path) -> None:
    write_versions(game, {"three": RANGE}, {})


def no_manifest(game: Path) -> None:
    (game / "package.json").unlink()


def manifest_without_the_package(game: Path) -> None:
    write_json(game / "package.json", {"name": "game", "dependencies": {}})


def no_sheet(game: Path) -> None:
    (game / SHEET).unlink()


def sheet_that_is_not_toml(game: Path) -> None:
    (game / SHEET).write_text("[packages.three\n", encoding="utf-8")


def rewrite_sheet(**arguments):
    def arrange(game: Path) -> None:
        write_sheet(game, **arguments)

    return arrange


@pytest.mark.parametrize(
    ("arrange", "path", "cause"),
    [
        (lockfile_version_one, "package-lock.json", "has lockfileVersion 1; only versions 2 and 3 are read"),
        (no_lockfile, "package-lock.json", "is missing"),
        (only_a_pnpm_lockfile, "pnpm-lock.yaml", "is not an npm lockfile; only a root package-lock.json is read"),
        (only_a_yarn_lockfile, "yarn.lock", "is not an npm lockfile; only a root package-lock.json is read"),
        (lockfile_that_is_not_json, "package-lock.json", "is not an npm lockfile"),
        (lockfile_without_packages, "package-lock.json", "is not an npm lockfile: it has no packages table"),
        (lockfile_without_the_package, "package-lock.json", "has no version for three"),
        (no_manifest, "package.json", "is missing"),
        (manifest_without_the_package, "package.json", "does not declare three"),
        (no_sheet, SHEET, "is missing"),
        (
            rewrite_sheet(top={"sheet": "x"}),
            SHEET,
            "the sheet has the unknown key sheet; its keys are max_age_days, manifest, packages, facts",
        ),
        (
            rewrite_sheet(facts=[old_thing(severity="high")]),
            SHEET,
            "fact three-old-thing has the unknown key severity; its keys are id, package, verified, "
            "verified_version, pattern, replacement, source, paths, exclude",
        ),
        (rewrite_sheet(facts=[old_thing(source=None)]), SHEET, "fact three-old-thing needs source as a non-empty string"),
        (rewrite_sheet(facts=[old_thing(replacement=" ")]), SHEET,
         "fact three-old-thing needs replacement as a non-empty string"),
        (rewrite_sheet(facts=[old_thing(id=None)]), SHEET, "facts entry 1 needs id as a non-empty string"),
        (rewrite_sheet(facts=[old_thing(paths=None)]), SHEET, "fact three-old-thing needs paths as a list of glob strings"),
        (rewrite_sheet(facts=[old_thing(paths="src/*")]), SHEET,
         "fact three-old-thing needs paths as a list of glob strings"),
        (rewrite_sheet(facts=[old_thing(exclude=[1])]), SHEET,
         "fact three-old-thing needs exclude as a list of glob strings"),
        (
            rewrite_sheet(facts=[old_thing(verified="2026-12-13")]),
            SHEET,
            "fact three-old-thing has the verified date 2026-12-13, which is in the future",
        ),
        (
            rewrite_sheet(facts=[old_thing(verified="last week")]),
            SHEET,
            "fact three-old-thing needs verified as a date written YYYY-MM-DD, not last week",
        ),
        (
            rewrite_sheet(facts=[old_thing(verified="20261210")]),
            SHEET,
            "fact three-old-thing needs verified as a date written YYYY-MM-DD, not 20261210",
        ),
        (
            rewrite_sheet(facts=[old_thing(pattern="THREE.(OldThing")]),
            SHEET,
            "fact three-old-thing has a pattern that is not a regular expression: missing ), "
            "unterminated subpattern at position 6",
        ),
        (
            rewrite_sheet(facts=[old_thing(pattern="a{4294967296}")]),
            SHEET,
            "fact three-old-thing has a pattern that is not a regular expression: the repetition number is too large",
        ),
        (
            rewrite_sheet(facts=[old_thing(pattern="(OldThing)?")]),
            SHEET,
            "fact three-old-thing has a pattern that matches empty text, so it would match every file",
        ),
        (
            rewrite_sheet(facts=[old_thing(package="babylon")]),
            SHEET,
            "fact three-old-thing names the package babylon, which has no [packages.babylon] table",
        ),
        (rewrite_sheet(facts=[old_thing(), old_thing()]), SHEET, "two facts share the id three-old-thing"),
        (rewrite_sheet(top={"max_age_days": 0}), SHEET, "max_age_days must be a whole number of days, 1 or more"),
        (rewrite_sheet(top={"max_age_days": True}), SHEET, "max_age_days must be a whole number of days, 1 or more"),
        (rewrite_sheet(top={"max_age_days": "90"}), SHEET, "max_age_days must be a whole number of days, 1 or more"),
        (rewrite_sheet(top={"manifest": "../package.json"}), SHEET,
         "manifest ../package.json is not a path inside the repository"),
        (rewrite_sheet(top={"manifest": "/package.json"}), SHEET,
         "manifest /package.json is not a path inside the repository"),
        (rewrite_sheet(top={"manifest": ""}), SHEET, "the sheet needs manifest as a non-empty string"),
        (rewrite_sheet(top={"packages": 3}, packages={}, facts=[]), SHEET,
         "packages must be a table of [packages.<name>] tables"),
        (rewrite_sheet(top={"facts": 3}, packages={}, facts=[]), SHEET, "facts must be a list of [[facts]] tables"),
        (rewrite_sheet(top={"facts": [3]}, packages={}, facts=[]), SHEET, "facts entry 1 must be a [[facts]] table"),
    ],
)
def test_what_cannot_be_checked_is_not_assessed_with_the_path_and_the_cause(game, check, arrange, path, cause):
    arrange(game)

    assert check(game) == Outcome(2, [], f"not assessed: {path}: {cause}\n")


def test_a_sheet_that_is_not_toml_is_not_assessed(game, check):
    sheet_that_is_not_toml(game)

    outcome = check(game)

    assert (outcome.code, outcome.lines) == (2, [])
    assert outcome.stderr.startswith(f"not assessed: {SHEET}: is not valid TOML: ")


def test_a_sheet_with_invalid_utf8_is_not_assessed(game, check):
    sheet = game / SHEET
    sheet.write_bytes(sheet.read_bytes().replace(SOURCE.encode(), b"\xff"))

    assert check(game) == Outcome(2, [], f"not assessed: {SHEET}: is not valid UTF-8\n")


def test_an_undecodable_base_sheet_counts_as_absent(game, check):
    sheet = game / SHEET
    write_sheet(game, facts=[old_thing(verified_version=NEW)])
    sheet.write_bytes(sheet.read_bytes().replace(SOURCE.encode(), b"\xff"))
    commit(game, "invalid base sheet")
    write_sheet(game, facts=[old_thing(verified_version=NEW)])

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines[0] == (
        f"{SHEET}: fact three-old-thing says verified_version {NEW}, but package-lock.json locks three at {OLD}."
    )
    assert outcome.stderr == ""


@pytest.mark.parametrize(
    ("package_table", "cause"),
    [
        ('declared = "^0.187.0"\n', "[packages.three] needs locked as a non-empty string"),
        ('locked = "0.187.0"\n', "[packages.three] needs declared as a non-empty string"),
        (
            'declared = "^0.187.0"\nlocked = "0.187.0"\nresolved = "x"\n',
            "[packages.three] has the unknown key resolved; its keys are declared, locked",
        ),
    ],
)
def test_a_package_table_needs_exactly_its_two_claims(game, check, package_table, cause):
    (game / SHEET).write_text(f"[packages.three]\n{package_table}", encoding="utf-8")

    assert check(game) == Outcome(2, [], f"not assessed: {SHEET}: {cause}\n")


def test_a_package_entry_that_is_not_a_table_is_not_assessed(game, check):
    (game / SHEET).write_text('[packages]\nthree = "0.187.0"\n', encoding="utf-8")

    assert check(game) == Outcome(2, [], f"not assessed: {SHEET}: [packages.three] must be a table\n")


def test_a_package_with_no_facts_still_has_its_versions_judged(game, check):
    write_sheet(game, facts=[])
    commit(game, "versions only")
    bump_lockfile(game)

    outcome = check(game)

    assert outcome.code == 1
    assert outcome.lines[1] == f'Fix: set [packages.three] locked = "{NEW}".'


def test_a_dev_dependency_is_a_declared_package(game, check):
    write_json(game / "package.json", {"name": "game", "devDependencies": {"three": RANGE}})

    assert check(game) == Outcome(0, [], "")


def test_a_base_that_is_not_a_commit_is_not_assessed(game, check):
    assert check(game, base="no-such-rev") == Outcome(
        2, [], "not assessed: --base no-such-rev: is not a commit in this repository\n"
    )


def test_a_directory_outside_git_is_not_assessed(tmp_path, isolated_git, check, monkeypatch):
    outside = (tmp_path / "plain").resolve()
    outside.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.resolve()))

    assert check(outside) == Outcome(2, [], f"not assessed: {outside}: is not inside a git work tree\n")


def run_cli(repository: Path, *arguments: str, run_phase: Path = RUN_PHASE) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(run_phase), "check-engine-facts", *arguments],
        cwd=repository, env=clean_env(), capture_output=True, text=True,
    )


def verified_today(game: Path) -> str:
    today = date.today().isoformat()
    write_sheet(game, facts=[old_thing(verified=today)])
    commit(game, "verified today")
    return today


def test_the_subcommand_defaults_its_base_to_head_and_takes_another(game):
    verified_today(game)
    start = git(game, "rev-parse", "HEAD")
    bump_lockfile(game)
    commit(game, "bump")

    against_head = run_cli(game)
    against_start = run_cli(game, "--base", start)

    assert (against_head.returncode, against_head.stderr) == (0, "")
    assert against_head.stdout.startswith("warning: ")
    assert (against_start.returncode, against_start.stderr) == (1, "")
    assert against_start.stdout.splitlines()[-1] == f"See {GUIDE}"


def test_the_subcommand_exits_2_when_the_sheet_is_missing(game):
    no_sheet(game)

    result = run_cli(game)

    assert (result.returncode, result.stdout) == (2, "")
    assert result.stderr == f"not assessed: {SHEET}: is missing\n"


def test_a_match_fails_the_subcommand_with_fix_and_see(game):
    today = verified_today(game)
    engine = copy_engine(game)
    write_code(game, "src/loop.js", MATCHING_CODE)

    result = run_cli(game, run_phase=engine / "run_phase.py")

    assert result.returncode == 1, result.stderr
    assert result.stdout.splitlines() == [
        "src/loop.js:2: three-old-thing matches THREE.OldThing",
        f"Fix: {REPLACEMENT} Source: {SOURCE} (verified {today} against three {OLD})",
        "See studio/packs/game/ENGINE_FACTS.md",
    ]


@pytest.fixture(scope="module")
def release_remote(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("engine-facts-release").resolve()
    source = root / "studio-source"
    source.mkdir()
    copy_engine(source)
    init_repository(source)
    _commit_all(source, "release one")
    git(source, "tag", "-a", RELEASE_TAG, "-m", "release one")
    remote = root / "remote.git"
    git(root, "clone", "-q", "--bare", str(source), str(remote))
    return remote


def test_the_pinned_engine_checks_a_consuming_repository(release_remote, tmp_path):
    machine = Machine((tmp_path / "cache").resolve(), release_remote)
    project = _pinned(tmp_path / "game", RELEASE_TAG)
    today = date.today().isoformat()
    write_versions(project, {"three": RANGE}, {"three": OLD})
    write_sheet(project, facts=[old_thing(verified=today)])
    _commit_all(project, "fact sheet")
    write_code(project, "src/loop.js", MATCHING_CODE)
    where = machine.run(project, "where", "--engine-dir")
    assert where.returncode == 0, where.stderr
    pinned_guide = Path(where.stdout.strip()) / GUIDE_IN_ENGINE
    assert pinned_guide != GUIDE

    result = machine.run(project, "check-engine-facts")

    assert result.returncode == 1, result.stderr
    assert result.stdout.splitlines() == [
        "src/loop.js:2: three-old-thing matches THREE.OldThing",
        f"Fix: {REPLACEMENT} Source: {SOURCE} (verified {today} against three {OLD})",
        f"See {pinned_guide}",
    ]
    assert pinned_guide.is_file()


def test_the_guide_says_how_to_run_the_check_and_where_the_sheet_lives():
    guide = GUIDE.read_text(encoding="utf-8")

    assert "motora check-engine-facts" in guide
    assert SHEET in guide
    assert '"motora check-engine-facts"' in guide


IMPL_LOOP = STUDIO_DIR / "impl_loop.py"
MOVED_LINE = f"{SHEET}: package-lock.json moved three from {OLD} to {NEW}, and the sheet has not caught up."
REGISTERED = ["motora check-engine-facts"]


def recorded_fact_check(base: str) -> str:
    return f'"{sys.executable}" "{RUN_PHASE}" check-engine-facts --base {base}'


def run_impl_loop(repository: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(IMPL_LOOP), *arguments],
        cwd=repository, env=clean_env(), capture_output=True, text=True,
    )


def loop_record(repository: Path) -> Path:
    return Path(git(repository, "rev-parse", "--absolute-git-dir")) / "studio-forge.json"


def launch_unit(game: Path, tmp_path: Path, static_checks: list) -> str:
    verified_today(game)
    git(game, "checkout", "-q", "-B", "impl/demo")
    config = tmp_path / "implementation_loop.toml"
    config.write_text(f'[gate]\ntest_command = "true"\nstatic_checks = {json.dumps(static_checks)}\n')
    launched = run_impl_loop(game, str(config), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr
    return git(game, "rev-parse", "HEAD")


def commit_writer(game: Path) -> None:
    write_code(game, "src/built.js", CLEAN_CODE)
    commit(game, "writer: demo")


def final_check(game: Path) -> tuple:
    checked = run_impl_loop(game, "--check")
    return checked, json.loads(checked.stdout)


@pytest.mark.parametrize(
    "static_checks",
    [
        REGISTERED,
        ["ruff check {paths}", f'"{sys.executable}" "{RUN_PHASE}" check-engine-facts', "npm run lint"],
        ["  motora   check-engine-facts  "],
    ],
)
def test_a_launch_records_studios_own_fact_check_against_the_unit_base(game, tmp_path, static_checks):
    base = launch_unit(game, tmp_path, static_checks)

    assert json.loads(loop_record(game).read_text())["fact_check"] == recorded_fact_check(base)


@pytest.mark.parametrize(
    "static_checks",
    [
        [],
        ["ruff check {paths}"],
        ["motora check-engine-facts --base main"],
        ["echo not-check-engine-facts"],
        ["check-engine-facts {paths}"],
    ],
)
def test_a_launch_without_a_fact_check_entry_records_none(game, tmp_path, static_checks):
    launch_unit(game, tmp_path, static_checks)

    record = json.loads(loop_record(game).read_text())

    assert "fact_check" in record
    assert record["fact_check"] is None


def test_a_fact_check_that_cannot_be_quoted_stops_the_launch(monkeypatch):
    import impl_loop

    monkeypatch.setattr(impl_loop.sys, "executable", '/opt/py"thon/bin/python3')

    with pytest.raises(impl_loop.LoopConfigError) as refusal:
        impl_loop.fact_check_command(REGISTERED, "abc123")

    assert "static_checks registers check-engine-facts" in str(refusal.value)
    assert '/opt/py"thon/bin/python3' in str(refusal.value)
    assert impl_loop.fact_check_command(["ruff check {paths}"], "abc123") is None


def test_a_bump_added_after_the_writer_fails_the_final_check(game, tmp_path):
    base = launch_unit(game, tmp_path, REGISTERED)
    commit_writer(game)
    verified = (date.today() - timedelta(days=91)).isoformat()
    write_sheet(game, facts=[old_thing(verified=verified)])
    bump_lockfile(game)
    commit(game, "editor: demo")

    checked, report = final_check(game)

    assert checked.returncode == 1
    assert report["clean"] is False
    assert report["facts"] == {"command": recorded_fact_check(base), "exit_code": 1}
    assert report["problems"] == [
        {"name": "facts-failed", "detail": f"the engine fact check exited 1: {MOVED_LINE}"}
    ]
    assert f"warning: {SHEET}: fact three-old-thing was verified on {verified}" in checked.stderr
    assert f"facts-failed: the engine fact check exited 1: {MOVED_LINE}" in checked.stderr
    assert f"re-verify against three {NEW}" in checked.stderr
    record = json.loads(loop_record(game).read_text())
    assert record["checked_at"] is not None
    assert record["problems"] == [f"facts-failed: the engine fact check exited 1: {MOVED_LINE}"]


def test_a_bump_committed_before_the_unit_only_warns_at_the_final_check(game, tmp_path):
    bump_lockfile(game)
    commit(game, "bump outside the unit")
    base = launch_unit(game, tmp_path, REGISTERED)
    commit_writer(game)

    checked, report = final_check(game)

    assert checked.returncode == 0, checked.stderr
    assert report["clean"] is True
    assert report["facts"] == {"command": recorded_fact_check(base), "exit_code": 0}
    assert (
        f"warning: {SHEET}: [packages.three] locked says {OLD}, and package-lock.json has locked three at "
        f"{NEW} since before this change."
    ) in checked.stderr
    assert not loop_record(game).exists()


def test_a_record_without_the_field_checks_as_before(game, tmp_path):
    launch_unit(game, tmp_path, REGISTERED)
    record = json.loads(loop_record(game).read_text())
    del record["fact_check"]
    loop_record(game).write_text(json.dumps(record))
    commit_writer(game)
    bump_lockfile(game)
    commit(game, "editor: demo")

    checked, report = final_check(game)

    assert checked.returncode == 0, checked.stderr
    assert report["clean"] is True
    assert report["facts"] is None
    assert not loop_record(game).exists()


def test_a_record_whose_fact_check_is_not_text_is_unreadable(game, tmp_path):
    launch_unit(game, tmp_path, REGISTERED)
    record = json.loads(loop_record(game).read_text())
    record["fact_check"] = 3
    loop_record(game).write_text(json.dumps(record))
    commit_writer(game)

    checked = run_impl_loop(game, "--check")

    assert checked.returncode == 2
    assert "its fact_check is neither text nor null" in checked.stderr
    assert loop_record(game).exists()


def test_a_sheet_the_unit_deleted_fails_the_final_check_as_not_assessed(game, tmp_path):
    launch_unit(game, tmp_path, REGISTERED)
    commit_writer(game)
    (game / SHEET).unlink()
    commit(game, "editor: demo")

    checked, report = final_check(game)

    assert checked.returncode == 1
    assert report["facts"]["exit_code"] == 2
    assert report["problems"] == [
        {"name": "facts-failed", "detail": f"the engine fact check exited 2: not assessed: {SHEET}: is missing"}
    ]


def test_the_fact_check_does_not_run_when_a_git_check_fails(game, tmp_path):
    base = launch_unit(game, tmp_path, REGISTERED)
    bump_lockfile(game)
    commit(game, "not the writer")

    checked, report = final_check(game)

    assert checked.returncode == 1
    assert [problem["name"] for problem in report["problems"]] == ["no-writer-commit"]
    assert report["facts"] == {"command": recorded_fact_check(base), "exit_code": None}


def session_brief(repository: Path, capsys) -> str | None:
    capsys.readouterr()
    _do_check_updates(types.SimpleNamespace(target=str(repository)))
    printed = capsys.readouterr().out
    if not printed.strip():
        return None
    return json.loads(printed)["hookSpecificOutput"]["additionalContext"]


def check_updates(repository: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(RUN_PHASE), "check-updates", "--target", str(repository)],
        env=clean_env(), capture_output=True, text=True,
    )


def behind_note(*package_sentences: str) -> str:
    return f"{SHEET} is behind package-lock.json. {' '.join(package_sentences)} See {GUIDE}."


def test_the_session_brief_adds_nothing_without_a_sheet(game):
    (game / SHEET).unlink()
    bump_lockfile(game)

    assert engine_facts.session_note(game) == ""
    result = check_updates(game)
    assert (result.returncode, result.stdout, result.stderr) == (0, "", "")


def test_the_session_brief_adds_nothing_when_every_claim_is_right(game, capsys):
    assert engine_facts.session_note(game) == ""
    assert session_brief(game, capsys) is None


def test_the_session_brief_names_the_package_and_fact_ids_behind_the_lockfile(game):
    write_sheet(game, facts=[old_thing(), other_thing()])
    bump_lockfile(game)

    expected = behind_note(
        f"three is locked at {NEW}: update [packages.three] locked "
        f"and re-verify three-old-thing, three-other-thing."
    )

    result = check_updates(game)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    assert json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"] == expected


def test_the_session_brief_names_only_the_facts_still_behind(game, capsys):
    write_sheet(game, packages={"three": (RANGE, NEW)}, facts=[old_thing(verified_version=NEW), other_thing()])
    bump_lockfile(game)

    assert session_brief(game, capsys) == behind_note(
        f"three is locked at {NEW}: re-verify three-other-thing."
    )


def test_the_session_brief_names_a_package_whose_only_wrong_claim_is_its_locked_version(game, capsys):
    write_sheet(game, facts=[])
    bump_lockfile(game)

    assert session_brief(game, capsys) == behind_note(
        f"three is locked at {NEW}: update [packages.three] locked."
    )


def test_the_session_note_runs_no_command(game, monkeypatch):
    bump_lockfile(game)
    commands = []
    real_popen = subprocess.Popen

    def recording_popen(arguments, *rest, **options):
        commands.append(arguments)
        return real_popen(arguments, *rest, **options)

    monkeypatch.setattr(subprocess, "Popen", recording_popen)

    assert engine_facts.session_note(game) != ""
    assert commands == []


@pytest.mark.parametrize("arrange", [sheet_that_is_not_toml, no_lockfile, lockfile_version_one])
def test_check_updates_exits_zero_and_keeps_its_other_lines_when_the_facts_cannot_be_read(game, arrange):
    owe_a_unit(game)
    bump_lockfile(game)
    arrange(game)

    result = check_updates(game)

    assert engine_facts.session_note(game) == ""
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    blocks = json.loads(result.stdout)["hookSpecificOutput"]["additionalContext"].split("\n\n")
    assert len(blocks) == 1
    assert blocks[0].startswith("Unfinished work:")


def test_a_fact_note_that_raises_keeps_the_other_lines(game, monkeypatch, capsys):
    owe_a_unit(game)
    bump_lockfile(game)

    def explode(target):
        raise RuntimeError("the fact note fell over")

    monkeypatch.setattr(engine_facts, "session_note", explode)
    blocks = session_brief(game, capsys).split("\n\n")

    assert len(blocks) == 1
    assert blocks[0].startswith("Unfinished work:")


def test_the_fact_note_comes_after_the_unfinished_work(game, capsys):
    owe_a_unit(game)
    bump_lockfile(game)

    blocks = session_brief(game, capsys).split("\n\n")

    assert len(blocks) == 2
    assert blocks[0].startswith("Unfinished work:")
    assert blocks[1] == engine_facts.session_note(game)
