from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import run_phase
from obligations import STALE_STATUS, UNBUILT_UNIT, Obligation
from test_update_check import _git, _make_source
from stats import (
    PlannedUnit,
    UnitLedger,
    built_unit_ids,
    format_obligations,
    mentioned_unit_ids,
    parse_build_plan,
    reconcile_units,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS_DIR = REPO_ROOT / "specs"

GIT_LOG_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "git_log_built_units.txt"


def _spec(
    build_plan: str,
    *,
    status: str = "approved",
    slug: str = "a-feature",
    verification_due: str = "",
) -> str:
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


def _plan(spec_text: str, slug: str = "a-feature") -> list[PlannedUnit]:
    return parse_build_plan(spec_text, slug, f"specs/{slug}.md")


def test_both_entry_openers_are_read_in_document_order():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `first_unit` — the first usable outcome\n\n"
        "Body text.\n\n"
        "2. **`second_unit` — the second usable outcome**\n\n"
        "More body text.\n\n"
        "### 3. `third_unit` — the third usable outcome\n"
    )
    units = _plan(spec)

    assert [unit.unit_id for unit in units] == ["first_unit", "second_unit", "third_unit"]
    assert units[0].title == "the first usable outcome"
    assert units[1].title == "the second usable outcome"
    assert all(unit.slug == "a-feature" for unit in units)


def test_an_opener_whose_backticked_token_is_not_an_id_is_skipped():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `studio/tests/test_doc_parity.py` — built by hand, not by /motora:forge\n\n"
        "### 2. `Capitalised` — not an id either\n\n"
        "### 3. `real_unit` — the one unit here\n"
    )
    assert [unit.unit_id for unit in _plan(spec)] == ["real_unit"]


def test_a_spec_with_no_build_plan_plans_nothing():
    assert _plan(_spec("## Risks\n\nNothing here opens a unit.\n")) == []


def test_a_fenced_build_plan_is_not_the_plan():
    spec = _spec(
        "## How to write one\n\n"
        "```markdown\n"
        "## Build Plan\n\n"
        "### 1. `unit_id` — the shape to copy\n"
        "```\n\n"
        "## Build Plan\n\n"
        "### 1. `real_unit` — the real one\n"
    )
    assert [unit.unit_id for unit in _plan(spec)] == ["real_unit"]


def test_a_drop_needs_both_a_date_and_a_reason():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `dropped_properly` — closed on purpose\n"
        "- **Dropped:** 2026-09-16 — superseded by `rank_the_ladder`.\n\n"
        "### 2. `no_date` — a drop with no date\n"
        "- **Dropped:** superseded by something.\n\n"
        "### 3. `no_reason` — a drop with no reason\n"
        "- **Dropped:** 2026-09-16 —\n"
    )
    units = {unit.unit_id: unit for unit in _plan(spec)}

    assert units["dropped_properly"].dropped_on == "2026-09-16"
    assert units["dropped_properly"].dropped_reason == "superseded by `rank_the_ladder`."
    assert units["no_date"].dropped_on == "" and units["no_date"].dropped_reason == ""
    assert units["no_reason"].dropped_on == "" and units["no_reason"].dropped_reason == ""


def test_a_hand_built_unit_needs_a_commit_and_a_reason():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `marked_properly` — built outside the loop\n"
        "- **Built by hand:** 733efd5 — built before /motora:forge read this plan.\n\n"
        "### 2. `no_commit` — a marker with no commit\n"
        "- **Built by hand:** built before the loop.\n\n"
        "### 3. `reason_on_the_next_paragraph` — a marker whose line ends at the dash\n"
        "- **Built by hand:** 733efd5 —\n\n"
        "What gets built: the case set.\n\n"
        "### 4. `no_separator` — a marker with no dash before the next bullet\n"
        "- **Built by hand:** 733efd5\n"
        "- Acceptance: the case set exists.\n\n"
        "### 5. `no_reason` — a marker with no reason\n"
        "- **Built by hand:** 733efd5 —\n"
    )
    units = {unit.unit_id: unit for unit in _plan(spec)}

    assert units["marked_properly"].built_by_hand == "733efd5"
    assert units["no_commit"].built_by_hand == ""
    assert units["reason_on_the_next_paragraph"].built_by_hand == ""
    assert units["no_separator"].built_by_hand == ""
    assert units["no_reason"].built_by_hand == ""


def test_a_drop_belongs_to_the_unit_it_sits_under():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `live_unit` — still owed\n\n"
        "Body text.\n\n"
        "### 2. `closed_unit` — closed on purpose\n"
        "- **Dropped:** 2026-09-16 — the divisor cannot satisfy both ranking rules.\n"
    )
    units = {unit.unit_id: unit for unit in _plan(spec)}

    assert units["live_unit"].dropped_on == ""
    assert units["closed_unit"].dropped_on == "2026-09-16"


def test_a_unit_entry_stops_at_the_next_heading_that_is_not_a_unit():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `live_unit` — still owed\n\n"
        "Body text.\n\n"
        "### Tests\n\n"
        "- **Dropped:** 2026-09-16 — an example of the line, not a drop of the unit above.\n\n"
        "### Notes\n\n"
        "More prose.\n"
    )
    units = _plan(spec)

    assert [unit.unit_id for unit in units] == ["live_unit"]
    assert units[0].dropped_on == ""


def test_a_drop_belongs_to_its_own_unit_even_with_no_blank_lines():
    spec = _spec(
        "## Build Plan\n"
        "### 1. `closed_unit` — closed on purpose\n"
        "- **Dropped:** 2026-09-16 — superseded.\n"
        "### 2. `live_unit` — still owed\n"
        "### Tests\n"
        "- **Dropped:** 2026-09-17 — an example of the line, in a section that is not a unit.\n"
    )
    units = {unit.unit_id: unit for unit in _plan(spec)}

    assert units["closed_unit"].dropped_on == "2026-09-16"
    assert units["live_unit"].dropped_on == ""
    assert units["live_unit"].dropped_reason == ""


def test_a_list_form_entry_is_bounded_by_the_next_entry():
    spec = _spec(
        "## Build Plan\n\n"
        "1. **`first_unit` — still owed**\n"
        "   Some body text.\n\n"
        "2. **`second_unit` — closed on purpose**\n"
        "   - **Dropped:** 2026-09-16 — superseded.\n\n"
        "3. **`third_unit` — still owed too**\n"
        "   Some more body text.\n"
    )
    units = {unit.unit_id: unit for unit in _plan(spec)}

    assert [unit.unit_id for unit in _plan(spec)] == [
        "first_unit", "second_unit", "third_unit",
    ]
    assert units["first_unit"].dropped_on == ""
    assert units["second_unit"].dropped_on == "2026-09-16"
    assert units["third_unit"].dropped_on == ""


@pytest.mark.parametrize("separator", ["—", "--", "-"])
def test_a_hand_typed_hyphen_closes_a_unit_too(separator):
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `closed_unit` — closed on purpose\n"
        f"- **Dropped:** 2026-09-16 {separator} a reason.\n"
    )
    assert _plan(spec)[0].dropped_reason == "a reason."


def test_every_unit_carries_the_file_the_caller_read_it_from():
    spec = _spec(
        "## Build Plan\n\n"
        "### 1. `first_unit` — the first outcome\n\n"
        "### 2. `second_unit` — the second outcome\n"
    )
    units = parse_build_plan(spec, "a-feature", "specs/somewhere/a-feature.md")

    assert [unit.spec_file for unit in units] == ["specs/somewhere/a-feature.md"] * 2

    with pytest.raises(TypeError):
        parse_build_plan(spec, "a-feature")


def test_built_ids_come_from_subjects_and_bodies():
    log = (
        "writer: first_unit\nA body line.\n\x1e\n"
        "Squashed commit of the following:\n\n"
        "    writer: second_unit\n    editor: third_unit\n\x1e\n"
    )
    built, escalated = built_unit_ids(log)

    assert built == {"first_unit", "second_unit", "third_unit"}
    assert escalated == set()


def test_githubs_default_squash_body_reads_as_built():
    log = (
        "Some pull request title (#186)\n\n"
        "* writer: first_unit\n"
        "* editor: first_unit\n"
        "- writer(stuck): second_unit\n\x1e\n"
    )
    built, escalated = built_unit_ids(log)

    assert built == {"first_unit"}
    assert escalated == {"second_unit"}


def test_an_escalation_alone_is_not_built():
    built, escalated = built_unit_ids("writer(stuck): foo\n\x1e\n")

    assert built == set()
    assert escalated == {"foo"}


def test_built_wins_over_an_earlier_escalation():
    built, escalated = built_unit_ids("writer(stuck): foo\n\x1e\nwriter: foo\n\x1e\n")

    assert built == {"foo"}
    assert escalated == set()


def test_prose_that_merely_mentions_a_writer_commit_is_not_a_build():
    built, escalated = built_unit_ids("Docs: explain what writer: means\n\x1e\n")

    assert built == set() and escalated == set()


def _planned(
    unit_id: str, *, slug: str = "a-feature", dropped: bool = False, spec_file: str = ""
) -> PlannedUnit:
    return PlannedUnit(
        slug=slug,
        unit_id=unit_id,
        title=f"what {unit_id} is for",
        dropped_on="2026-09-16" if dropped else "",
        dropped_reason="a reason" if dropped else "",
        spec_file=spec_file or f"specs/{slug}.md",
    )


def test_every_planned_unit_lands_in_exactly_one_state():
    planned = [
        _planned("unbuilt_unit"),
        _planned("escalated_unit"),
        _planned("built_unit"),
        _planned("dropped_unit", dropped=True),
    ]
    ledger = reconcile_units(planned, {"built_unit"}, {"escalated_unit"}, set())

    assert [unit.unit_id for unit in ledger.unbuilt] == ["unbuilt_unit"]
    assert [unit.unit_id for unit in ledger.escalated] == ["escalated_unit"]
    assert [unit.unit_id for unit in ledger.dropped] == ["dropped_unit"]
    reported = [
        unit.unit_id
        for group in (ledger.unbuilt, ledger.escalated, ledger.dropped)
        for unit in group
    ]
    assert len(reported) == len(set(reported)) == 3
    assert "built_unit" not in reported


def test_a_dropped_unit_stays_closed_even_with_no_build():
    ledger = reconcile_units([_planned("closed", dropped=True)], set(), set(), set())

    assert ledger.unbuilt == () and ledger.escalated == ()
    assert [unit.unit_id for unit in ledger.dropped] == ["closed"]


def test_an_unreadable_built_set_reports_nothing_as_unbuilt():
    planned = [_planned("one"), _planned("two"), _planned("closed", dropped=True)]
    ledger = reconcile_units(planned, None, None, set())

    assert ledger.unbuilt == ()
    assert ledger.escalated == ()
    assert ledger.unplanned == ()
    assert ledger.dropped == ()
    assert ledger.built_known is False


def test_a_drop_on_a_built_unit_is_not_a_drop():
    ledger = reconcile_units([_planned("shipped_then_closed", dropped=True)],
                             {"shipped_then_closed"}, set(), set())

    assert ledger.dropped == ()
    assert ledger.unbuilt == () and ledger.escalated == ()


def test_an_unreadable_built_set_says_it_is_unreadable():
    planned = [_planned("one"), _planned("two")]

    assert reconcile_units(planned, None, None, set()).built_known is False
    assert reconcile_units(planned, set(), set(), set()).built_known is True


def test_half_a_drop_closes_nothing():
    planned = [
        PlannedUnit("a-feature", "no_reason", "a title", "2026-09-16", "", "specs/a-feature.md"),
        PlannedUnit("a-feature", "no_date", "a title", "", "superseded", "specs/a-feature.md"),
    ]
    ledger = reconcile_units(planned, set(), set(), set())

    assert ledger.dropped == ()
    assert [unit.unit_id for unit in ledger.unbuilt] == ["no_reason", "no_date"]


def test_an_id_any_spec_mentions_is_not_unplanned():
    ledger = reconcile_units([], {"mentioned_somewhere", "nobody_planned_this"}, set(),
                             {"mentioned_somewhere"})

    assert ledger.unplanned == ("nobody_planned_this",)


def test_mentioned_ids_are_read_from_anywhere_in_a_spec():
    text = "A shipped spec that says `some_unit_id` in its prose and `CamelCase` too.\n"

    assert mentioned_unit_ids(text) == {"some_unit_id"}


def test_the_audit_count_against_this_repo_stays_near_the_truth():
    built, escalated = built_unit_ids(GIT_LOG_FIXTURE.read_text(encoding="utf-8"))
    mentioned: set = set()
    for spec_path in sorted(SPECS_DIR.glob("*.md")):
        if spec_path.name.endswith("-eval-results.md"):
            continue
        mentioned |= mentioned_unit_ids(spec_path.read_text(encoding="utf-8"))

    ledger = reconcile_units([], built, escalated, mentioned)

    assert len(built) > 20, "the fixture should carry a real repository's worth of built units"
    assert len(ledger.unplanned) <= 20, (
        f"{len(ledger.unplanned)} ids read as built-but-never-planned; the ceiling is 20.\n"
        "20 is a MEASUREMENT of this repository on 2026-09-19, not a property of the code. The git\n"
        "side is frozen in the fixture, but the mention set is read from the live specs/ directory,\n"
        "so deleting a spec, renaming one to *-eval-results.md, or rewriting prose that quoted a\n"
        "built id raises this count without touching the reader.\n"
        "If mentioned_unit_ids or reconcile_units changed, fix the reader. If specs/ changed,\n"
        "re-measure and re-pin this number in the same commit that moved it."
    )
    assert len(reconcile_units([], built, escalated, set()).unplanned) > len(ledger.unplanned)


def _owed(unit_id: str, *, slug: str = "a-feature", spec_file: str = "") -> Obligation:
    return Obligation(
        kind=UNBUILT_UNIT,
        subject=unit_id,
        spec_file=spec_file or f"specs/{slug}.md",
        detail=f"`{unit_id}`, planned by `{slug}`, is not in any commit",
        command=f"/motora:forge --spec {spec_file or f'specs/{slug}.md'} --unit {unit_id}",
        silence="open a PR adding `- **Dropped:** YYYY-MM-DD — <reason>`",
    )


def test_an_empty_queue_prints_one_line_and_no_empty_headings():
    lines = format_obligations((), UnitLedger((), (), (), ()))

    assert lines == [
        "",
        "What this repository owes (approved specs vs. git):",
        "  Nothing owed — every unit an approved spec plans is built or dropped, and every "
        "finished spec says so.",
    ]


def test_an_unknown_built_set_prints_no_block_at_all():
    ledger = reconcile_units([_planned("owed_unit")], None, None, set())

    assert format_obligations((), ledger) == []


def test_the_block_names_each_state_it_has_something_to_say_about():
    ledger = UnitLedger(
        unbuilt=(_planned("owed_unit"),),
        escalated=(_planned("stuck_unit", slug="other-feature"),),
        dropped=(_planned("closed_unit", dropped=True),),
        unplanned=("stray_id",),
    )
    block = "\n".join(format_obligations((_owed("owed_unit"),), ledger))

    assert "1 obligation, most important first:" in block
    assert "Planned and never built: 1" in block
    assert "`owed_unit`, planned by `a-feature`, is not in any commit" in block
    assert "Run: /motora:forge --spec specs/a-feature.md --unit owed_unit" in block
    assert "Started and escalated" in block and "[other-feature] stuck_unit" in block
    assert "Dropped on purpose: 1 unit" in block
    assert "Built but never planned: 1 id" in block
    assert "Nothing owed" not in block


def test_obligations_are_listed_even_when_nothing_else_has_news():
    block = "\n".join(format_obligations((_owed("owed_unit"),), UnitLedger((), (), (), ())))

    assert "`owed_unit`" in block
    assert "Nothing owed" not in block


def test_each_kind_gets_its_own_heading_its_own_count_and_its_own_indent():
    stale = Obligation(
        kind=STALE_STATUS, subject="b-feature", spec_file="specs/b-feature.md",
        detail="every unit `b-feature` plans is built", command="", silence="",
    )
    lines = format_obligations(
        (stale, _owed("first"), _owed("second")), UnitLedger((), (), (), ())
    )

    assert lines == [
        "",
        "What this repository owes (approved specs vs. git):",
        "  3 obligations, most important first:",
        "  Finished but still `approved` — waiting for /motora:sprint-review: 1",
        "    every unit `b-feature` plans is built",
        "  Planned and never built: 2",
        "    `first`, planned by `a-feature`, is not in any commit",
        "      Run: /motora:forge --spec specs/a-feature.md --unit first",
        "      Or close it on purpose: open a PR adding "
        "`- **Dropped:** YYYY-MM-DD — <reason>`",
        "    `second`, planned by `a-feature`, is not in any commit",
        "      Run: /motora:forge --spec specs/a-feature.md --unit second",
        "      Or close it on purpose: open a PR adding "
        "`- **Dropped:** YYYY-MM-DD — <reason>`",
    ]


def test_the_counts_read_as_plurals_when_there_is_more_than_one():
    ledger = UnitLedger(
        unbuilt=(),
        escalated=(),
        dropped=(_planned("closed", dropped=True), _planned("also_closed", dropped=True)),
        unplanned=("one_id", "another_id"),
    )
    block = "\n".join(format_obligations(
        (_owed("first"), _owed("second", slug="other-feature")), ledger
    ))

    assert "2 obligations, most important first:" in block
    assert "Dropped on purpose: 2 units" in block
    assert "Built but never planned: 2 ids" in block


def test_two_specs_sharing_a_slug_each_name_their_own_file():
    block = "\n".join(format_obligations(
        (
            _owed("first", spec_file="specs/a-feature.md"),
            _owed("second", spec_file="specs/a-feature-revised.md"),
        ),
        UnitLedger((), (), (), ()),
    ))

    assert "/motora:forge --spec specs/a-feature.md --unit first" in block
    assert "/motora:forge --spec specs/a-feature-revised.md --unit second" in block


def test_escalated_units_from_two_specs_sharing_a_slug_name_their_files():
    ledger = UnitLedger(
        unbuilt=(),
        escalated=(
            _planned("first", spec_file="specs/a-feature.md"),
            _planned("second", spec_file="specs/a-feature-revised.md"),
            _planned("third", slug="b-feature"),
        ),
        dropped=(),
        unplanned=(),
    )
    lines = format_obligations((), ledger)

    assert "    [a-feature] first — what first is for" in lines
    assert "    [a-feature-revised] second — what second is for" in lines
    assert "    [b-feature] third — what third is for" in lines


def test_a_long_escalated_title_is_cut_and_a_missing_one_is_left_out():
    long_title = PlannedUnit("a-feature", "wordy_unit", "x" * 81, "", "", "specs/a-feature.md")
    just_short = PlannedUnit("a-feature", "terse_unit", "y" * 80, "", "", "specs/a-feature.md")
    untitled = PlannedUnit("a-feature", "bare_unit", "", "", "", "specs/a-feature.md")
    lines = format_obligations(
        (), UnitLedger((), (long_title, just_short, untitled), (), ())
    )

    assert "    [a-feature] wordy_unit — " + "x" * 77 + "..." in lines
    assert "    [a-feature] terse_unit — " + "y" * 80 in lines
    assert "    [a-feature] bare_unit" in lines


def test_counts_that_have_nothing_to_report_are_left_out():
    block = "\n".join(format_obligations((), UnitLedger((), (), (), ("stray_id",))))

    assert "Built but never planned" in block
    assert "Planned and never built" not in block
    assert "Dropped on purpose" not in block


def _repo_with_commits(root: Path, *subjects: str) -> Path:
    root.mkdir(parents=True)

    def run(*args: str) -> None:
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)

    run("init", "-q")
    run("config", "user.email", "test@example.com")
    run("config", "user.name", "Test")
    for subject in subjects:
        run("commit", "-q", "--allow-empty", "-m", subject)
    return root


def test_built_ids_are_read_out_of_a_real_repository(tmp_path):
    repo = _repo_with_commits(
        tmp_path / "repo",
        "init",
        "writer: a_built_unit",
        "writer(stuck): a_stuck_unit",
    )
    built, escalated = run_phase._built_unit_ids(repo)

    assert built == {"a_built_unit"}
    assert escalated == {"a_stuck_unit"}


def test_a_squashed_pull_request_is_read_out_of_a_real_repository(tmp_path):
    repo = _repo_with_commits(
        tmp_path / "squashed",
        "init",
        "A pull request title (#186)\n\n* writer: a_built_unit\n* editor: a_built_unit\n",
    )
    built, escalated = run_phase._built_unit_ids(repo)

    assert built == {"a_built_unit"}
    assert escalated == set()


def test_a_directory_that_is_not_a_work_tree_reads_as_unknown(tmp_path):
    outside = tmp_path / "not-a-repo"
    outside.mkdir()

    assert run_phase._built_unit_ids(outside) is None


def test_git_missing_from_the_path_reads_as_unknown(tmp_path, monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(run_phase.subprocess, "run", no_git)

    assert run_phase._built_unit_ids(tmp_path) is None


def test_a_shallow_clone_reads_as_unknown(tmp_path, monkeypatch):
    answers = {"--is-inside-work-tree": "true", "--is-shallow-repository": "true"}

    def fake_git(command, **kwargs):
        return SimpleNamespace(returncode=0, stdout=answers.get(command[-1], ""), stderr="")

    monkeypatch.setattr(run_phase.subprocess, "run", fake_git)

    assert run_phase._built_unit_ids(tmp_path) is None


def test_a_log_that_hangs_reads_as_unknown(tmp_path, monkeypatch):
    def slow_git(command, **kwargs):
        raise subprocess.TimeoutExpired(command, 5)

    monkeypatch.setattr(run_phase.subprocess, "run", slow_git)

    assert run_phase._built_unit_ids(tmp_path) is None


@pytest.fixture
def specs_root(studio_root, monkeypatch):
    monkeypatch.setattr(run_phase, "_artifact_root_override", None)
    return studio_root


def _seed_spec(studio_root: Path, text: str, name: str = "a-feature.md") -> Path:
    specs_dir = studio_root.parent / "specs"
    specs_dir.mkdir(exist_ok=True)
    spec_path = specs_dir / name
    spec_path.write_text(text, encoding="utf-8")
    return spec_path


def _stats_output(capsys) -> str:
    run_phase.show_stats(SimpleNamespace(artifact_root=None, phase=None, json=False))
    return capsys.readouterr().out


def test_stats_prints_the_obligation_queue(specs_root, monkeypatch, capsys):
    _seed_spec(specs_root, _spec(
        "## Build Plan\n\n"
        "### 1. `already_built` — done\n\n"
        "### 2. `still_owed` — the one nobody built\n\n"
        "### 3. `closed_on_purpose` — closed\n"
        "- **Dropped:** 2026-09-16 — superseded.\n"
    ))
    monkeypatch.setattr(run_phase, "_built_unit_ids", lambda target: ({"already_built"}, set()))

    output = _stats_output(capsys)

    assert "What this repository owes (approved specs vs. git):" in output
    assert "1 obligation, most important first:" in output
    assert "Planned and never built: 1" in output
    assert "`still_owed`, planned by `a-feature` in specs/a-feature.md" in output
    assert '— "the one nobody built"' in output
    assert "Run: /motora:forge --spec specs/a-feature.md --unit still_owed" in output
    assert "already_built" not in output
    assert "Dropped on purpose: 1 unit" in output


def test_stats_prints_the_two_spec_level_obligations(specs_root, monkeypatch, capsys):
    _seed_spec(specs_root, _spec("## Build Plan\n\n### 1. `already_built` — done\n"))
    _seed_spec(specs_root, _spec(
        "## Build Plan\n\n### 1. `also_built` — done\n\n"
        "## Verification\n\nEvidence was promised.\n",
        slug="b-feature", verification_due="2020-01-01",
    ), name="b-feature.md")
    monkeypatch.setattr(
        run_phase, "_built_unit_ids", lambda target: ({"already_built", "also_built"}, set())
    )

    output = _stats_output(capsys)

    assert "Finished but still `approved` — waiting for /motora:sprint-review: 1" in output
    finished_row = output.index("every unit `a-feature` plans in")
    assert output[finished_row:].splitlines()[1].strip() == "Run: /motora:sprint-review"
    queue = output.split("What this repository owes (approved specs vs. git):", 1)[1]
    assert "status: shipped" not in queue
    assert "Evidence overdue — the results file is still blank: 1" in output
    assert "specs/b-feature-eval-results.md is still blank" in output
    assert "2 obligations, most important first:" in output


def test_stats_says_nothing_is_owed_rather_than_printing_an_empty_block(
    specs_root, monkeypatch, capsys
):
    _seed_spec(specs_root, _spec(
        "## Build Plan\n\n### 1. `already_built` — done\n\n"
        "## Verification\n\nEvidence is due later.\n",
        verification_due="2099-01-01",
    ))
    monkeypatch.setattr(run_phase, "_built_unit_ids", lambda target: ({"already_built"}, set()))

    output = _stats_output(capsys)

    assert "Nothing owed" in output
    assert "Planned and never built" not in output
    assert "Finished but still" not in output


def test_stats_does_not_nag_about_every_unit_when_git_cannot_be_read(
    specs_root, monkeypatch, capsys
):
    _seed_spec(specs_root, _spec(
        "## Build Plan\n\n### 1. `one_unit` — a\n\n### 2. `another_unit` — b\n"
    ))
    monkeypatch.setattr(run_phase, "_built_unit_ids", lambda target: None)

    output = _stats_output(capsys)

    assert "one_unit" not in output and "another_unit" not in output
    assert "Nothing owed" not in output
    assert "What this repository owes (approved specs vs. git):" not in output


def test_a_draft_spec_owes_nobody_a_build(specs_root, monkeypatch, capsys):
    _seed_spec(specs_root, _spec(
        "## Build Plan\n\n### 1. `argued_about` — not agreed yet\n", status="draft"
    ))
    monkeypatch.setattr(run_phase, "_built_unit_ids", lambda target: (set(), set()))

    output = _stats_output(capsys)

    assert "argued_about" not in output
    assert "Nothing owed" in output


def test_the_dashboard_reads_the_specs_and_git_once(specs_root, monkeypatch, capsys):
    _seed_spec(
        specs_root,
        "---\nstatus: approved\n---\n\n## Build Plan\n\n"
        "### 1. `owed_unit` — something nobody built\n\n"
        "**Acceptance criteria:**\n- [ ] it works\n",
    )

    spec_reads = []
    git_reads = []
    real_specs = run_phase._approved_specs
    real_built = run_phase._built_unit_ids

    def counting_specs(*args, **kwargs):
        spec_reads.append(1)
        return real_specs(*args, **kwargs)

    def counting_built(*args, **kwargs):
        git_reads.append(1)
        return real_built(*args, **kwargs)

    monkeypatch.setattr(run_phase, "_approved_specs", counting_specs)
    monkeypatch.setattr(run_phase, "_built_unit_ids", counting_built)

    _stats_output(capsys)

    assert len(git_reads) == 1, (
        f"the dashboard asked git what was built {len(git_reads)} times for one answer"
    )
    assert len(spec_reads) == 1, (
        f"the dashboard read the specs directory {len(spec_reads)} times for one answer"
    )


def _queue_cli_outputs(target):
    import json

    def cli(*args):
        return subprocess.run(
            [sys.executable, str(REPO_ROOT / "studio/run_phase.py"), *args], cwd=target,
            capture_output=True, check=True, text=True,
        ).stdout

    dashboard = cli("stats", "--artifact-root", str(target))
    brief_json = cli("check-updates", "--target", str(target))
    brief = json.loads(brief_json)["hookSpecificOutput"]["additionalContext"] if brief_json else ""
    queue = dashboard.split("What this repository owes (approved specs vs. git):", 1)[1]
    return queue, brief


def _verification_spec(target, slug, unit_id, due="2000-01-01", *, promised=True):
    plan = f"## Build Plan\n\n### 1. `{unit_id}` — unit outcome\n"
    if promised:
        plan += "\n## Verification\n\nRecord the measured verdict.\n"
    specs = target / ".studio" / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    (specs / f"{slug}.md").write_text(_spec(plan, slug=slug, verification_due=due))
    return specs / f"{slug}-eval-results.md"


@pytest.mark.parametrize(("body", "action", "due"), [
    ("game-design-board", "failed", "2000-01-01"),
    ("shipped-finish-check", "/motora:sprint-review", "2999-01-01"),
    ("## Verdict\nInCoNcLuSiVe: too few runs.", "resolve", "2000-01-01"),
    ("## Verdict\nOne of **criterion met** / **criterion not met** / **inconclusive, and why**.",
     "clarify", "2000-01-01"),
    ("## Verdict\nMaybe the intervention helped.", "clarify", "2000-01-01"),
    ("## Verdict\nCriterion met.\n\n**Criterion not met.**", "clarify", "2000-01-01"),
    ("## Verdict\nCriterion met. The rerun changed the conclusion. Criterion not met.", "clarify", "2000-01-01"),
    ("## Verdict\nCriterion met, on the pilot; criterion not met, on the full evaluation.", "clarify", "2000-01-01"),
    ("## Verdict\nSee below.\n## Notes\n**Criterion met**", "clarify", "2000-01-01"),
    ("## Verdict\n```md\nCriterion met.\n```\n> Criterion met.", "clarify", "2000-01-01"),
])
def test_evidence_action_through_both_commands(tmp_path, body, action, due):
    target = _repo_with_commits(tmp_path / "consumer", "writer: planned_unit")
    evidence = _verification_spec(target, "measured", "planned_unit", due)
    if not body.startswith("##"):
        body = (SPECS_DIR / f"{body}-eval-results.md").read_text()
    evidence.write_text(body)

    dashboard, brief = _queue_cli_outputs(target)
    if action != "/motora:sprint-review":
        detail = next(line.strip() for line in dashboard.splitlines()
                      if str(evidence.relative_to(target)) in line)
        assert f"{detail}. Built work is read from all branches" in brief
    for output in (dashboard, brief):
        assert action in output.lower()
        assert "still blank" not in output
        assert "status: shipped" not in output
        assert "Discharging it is an edit to the spec" not in output
        if action != "/motora:sprint-review":
            assert str(evidence.relative_to(target)) in output
        if action == "failed":
            assert "revise" in output and "rerun" in output


@pytest.mark.parametrize("blank", ["missing", "unreadable", "whitespace", "placeholder"])
def test_blank_evidence_only_prompts_at_deadline(tmp_path, blank):
    target = _repo_with_commits(tmp_path / "consumer", "writer: planned_unit")
    evidence = _verification_spec(target, "measured", "planned_unit", "2999-01-01")
    if blank == "unreadable":
        evidence.write_bytes(b"\xff")
    elif blank == "whitespace":
        evidence.write_text(" \t\n\n")
    elif blank == "placeholder":
        evidence.write_bytes((SPECS_DIR / "message-draft-eval-results.md").read_bytes())

    dashboard, brief = _queue_cli_outputs(target)
    assert "Nothing owed" in dashboard and "Unfinished work" not in brief
    _verification_spec(target, "measured", "planned_unit", "2000-01-01")
    for output in _queue_cli_outputs(target):
        assert str(evidence.relative_to(target)) + " is still blank" in output
        assert "status: shipped" not in output


def test_both_commands_share_the_four_kind_queue(tmp_path):
    target = _repo_with_commits(tmp_path / "consumer", "writer: ready", "writer: failed",
                                "writer: overdue")
    _verification_spec(target, "z-ready", "ready", "", promised=False)
    evidence = _verification_spec(target, "x-failed", "failed")
    evidence.write_text("## Verdict\nCriterion not met as written.\n")
    _verification_spec(target, "y-overdue", "overdue")
    _verification_spec(target, "a-unbuilt", "pending", "2999-01-01")

    dashboard, brief = _queue_cli_outputs(target)
    assert "4 obligations, most important first" in dashboard
    ordered = ["every unit `z-ready`", str(evidence.relative_to(target)),
               "y-overdue-eval-results.md is still blank", "`pending`, planned by"]
    for item in ordered:
        assert dashboard.count(item) == 1
    assert sorted(ordered, key=dashboard.index) == ordered
    assert "4 obligations" in brief and ordered[0] in brief
    assert all(item not in brief for item in ordered[1:])


def _stats_json(target: Path) -> dict:
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "studio/run_phase.py"), "stats", "--json",
         "--artifact-root", str(target)],
        cwd=target, capture_output=True, check=True, text=True,
    )
    return json.loads(result.stdout)


def _installed_spec(target: Path, build_plan: str, slug: str = "a-feature") -> None:
    specs = target / ".studio" / "specs"
    specs.mkdir(parents=True, exist_ok=True)
    (specs / f"{slug}.md").write_text(_spec(build_plan, slug=slug), encoding="utf-8")


_SQUASHED_UNMERGED_AND_DROPPED = (
    "## Build Plan\n\n"
    "### 1. `squashed_unit` — merged by a squash\n\n"
    "### 2. `unmerged_unit` — built on a branch nobody merged\n\n"
    "### 3. `closed_unit` — closed on purpose\n"
    "- **Dropped:** 2026-09-16 — superseded.\n"
)


def _repo_with_a_squash_and_an_unmerged_branch(tmp_path: Path) -> Path:
    repo, _ = _make_source(tmp_path)
    _git(repo, "commit", "-q", "--allow-empty", "-m",
         "Ship a feature (#12)\n\n* writer: squashed_unit\n* editor: squashed_unit\n")
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "switch", "-q", "-c", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "writer: unmerged_unit")
    _git(repo, "push", "-q", "origin", "side")
    _git(repo, "switch", "-q", "main")
    return repo


def test_the_default_branch_follows_origin_head_to_a_branch_named_trunk(tmp_path):
    repo, _ = _make_source(tmp_path)
    _git(repo, "push", "-q", "origin", "main:trunk")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "remote", "set-head", "origin", "trunk")

    assert run_phase._default_branch(repo) == "trunk"
    assert _stats_json(repo)["default_branch"] == "trunk"


def test_the_default_branch_falls_back_to_origin_master_once_origin_head_is_removed(tmp_path):
    repo, _ = _make_source(tmp_path)
    _git(repo, "push", "-q", "origin", "main:master")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "remote", "set-head", "origin", "master")
    _git(repo, "remote", "set-head", "origin", "--delete")
    _git(repo, "update-ref", "-d", "refs/remotes/origin/main")

    assert run_phase._default_branch(repo) == "master"


def test_both_main_and_master_with_no_origin_head_is_no_default_branch(tmp_path):
    repo, _ = _make_source(tmp_path)
    _git(repo, "push", "-q", "origin", "main:master")
    _git(repo, "fetch", "-q", "origin")
    _git(repo, "update-ref", "--no-deref", "-d", "refs/remotes/origin/HEAD")

    assert run_phase._default_branch(repo) is None

    _git(repo, "remote", "set-head", "origin", "master")
    assert run_phase._default_branch(repo) == "master"


def test_a_repository_with_no_remote_has_no_default_branch_even_with_a_local_main(tmp_path):
    repo = _repo_with_commits(tmp_path / "local", "init", "writer: built_unit")
    subprocess.run(["git", "-C", str(repo), "branch", "-M", "main"], check=True)
    _installed_spec(repo, "## Build Plan\n\n### 1. `built_unit` — done\n")

    assert run_phase._default_branch(repo) is None
    feed = _stats_json(repo)
    assert feed["default_branch"] is None
    assert [(owed["kind"], owed["units_off_default_branch"]) for owed in feed["obligations"]] == [
        (STALE_STATUS, None),
    ]


def test_a_directory_git_cannot_read_has_no_default_branch(tmp_path, monkeypatch):
    outside = tmp_path / "not-a-repo"
    outside.mkdir()
    assert run_phase._default_branch(outside) is None

    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(run_phase.subprocess, "run", no_git)
    assert run_phase._default_branch(outside) is None


def test_merged_units_are_read_from_the_default_branch_only(tmp_path):
    repo = _repo_with_a_squash_and_an_unmerged_branch(tmp_path)

    assert run_phase._merged_unit_ids(repo, "main") == {"squashed_unit"}
    assert run_phase._merged_unit_ids(repo, "side") == {"squashed_unit", "unmerged_unit"}
    assert run_phase._merged_unit_ids(repo, "no-such-branch") is None
    built, _ = run_phase._built_unit_ids(repo)
    assert built == {"squashed_unit", "unmerged_unit"}


def test_the_feed_names_the_unit_whose_only_writer_commit_never_merged(tmp_path):
    repo = _repo_with_a_squash_and_an_unmerged_branch(tmp_path)
    _installed_spec(repo, _SQUASHED_UNMERGED_AND_DROPPED)

    feed = _stats_json(repo)

    assert feed["default_branch"] == "main"
    assert len(feed["obligations"]) == 1
    owed = feed["obligations"][0]
    assert set(owed) == {
        "kind", "subject", "spec_file", "detail", "command", "silence",
        "units_off_default_branch",
    }
    assert owed["kind"] == "stale_status"
    assert owed["subject"] == "a-feature"
    assert owed["spec_file"] == ".studio/specs/a-feature.md"
    assert owed["units_off_default_branch"] == ["unmerged_unit"]


def test_a_hand_built_unit_counts_as_built_and_merged_only_where_its_commit_is(tmp_path):
    repo, _ = _make_source(tmp_path)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Build the merged unit by hand")
    merged_commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip()
    _git(repo, "push", "-q", "origin", "main")
    _git(repo, "switch", "-q", "-c", "side")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Build the unmerged unit by hand")
    unmerged_commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                            check=True, capture_output=True, text=True).stdout.strip()
    _git(repo, "push", "-q", "origin", "side")
    _git(repo, "switch", "-q", "main")
    _installed_spec(repo, (
        "## Build Plan\n\n"
        "### 1. `hand_merged` — built by hand on main\n"
        f"- **Built by hand:** {merged_commit[:10]} — built before the loop read plans.\n\n"
        "### 2. `hand_unmerged` — built by hand on a branch nobody merged\n"
        f"- **Built by hand:** {unmerged_commit} — built before the loop read plans.\n"
    ))

    owed = _stats_json(repo)["obligations"]

    assert [(item["kind"], item["units_off_default_branch"]) for item in owed] == [
        (STALE_STATUS, ["hand_unmerged"]),
    ]


def test_a_hand_built_marker_naming_no_commit_in_the_repository_leaves_the_unit_unbuilt(tmp_path):
    repo, _ = _make_source(tmp_path)
    _installed_spec(repo, (
        "## Build Plan\n\n"
        "### 1. `claimed_unit` — the marker names a commit this repository lacks\n"
        "- **Built by hand:** 0123456789abcdef0123456789abcdef01234567 — a typo.\n"
    ))

    owed = _stats_json(repo)["obligations"]

    assert [(item["kind"], item["subject"]) for item in owed] == [(UNBUILT_UNIT, "claimed_unit")]
    assert "**Built by hand:** <commit> — <reason>" in owed[0]["silence"]


def test_the_feed_has_nothing_off_the_default_branch_once_every_unit_merged(tmp_path):
    repo, _ = _make_source(tmp_path)
    _git(repo, "commit", "-q", "--allow-empty", "-m", "Ship it (#3)\n\n* writer: squashed_unit\n")
    _git(repo, "push", "-q", "origin", "main")
    _installed_spec(repo, "## Build Plan\n\n### 1. `squashed_unit` — merged by a squash\n")

    owed = _stats_json(repo)["obligations"]

    assert [(entry["kind"], entry["units_off_default_branch"]) for entry in owed] == [
        (STALE_STATUS, []),
    ]


def test_the_feed_carries_every_obligation_kind_with_its_command(tmp_path):
    repo, _ = _make_source(tmp_path)
    _installed_spec(repo, "## Build Plan\n\n### 1. `owed_unit` — nobody built it\n")

    owed = _stats_json(repo)["obligations"]

    assert owed == [{
        "kind": "unbuilt_unit",
        "subject": "owed_unit",
        "spec_file": ".studio/specs/a-feature.md",
        "detail": (
            "`owed_unit`, planned by `a-feature` in .studio/specs/a-feature.md, is not in any "
            'commit — "nobody built it"'
        ),
        "command": "/motora:forge --spec .studio/specs/a-feature.md --unit owed_unit",
        "silence": (
            "open a PR adding `- **Dropped:** YYYY-MM-DD — <reason>` under that unit's "
            "heading in .studio/specs/a-feature.md, or `- **Built by hand:** <commit> — <reason>` "
            "if it was built without /motora:forge"
        ),
        "units_off_default_branch": None,
    }]


def test_the_feed_says_nothing_is_owed_with_an_empty_list(tmp_path):
    repo, _ = _make_source(tmp_path)

    assert _stats_json(repo)["obligations"] == []


def test_a_shallow_clone_cannot_say_what_is_owed_or_what_merged(tmp_path):
    source, remote = _make_source(tmp_path)
    _git(source, "commit", "-q", "--allow-empty", "-m", "writer: built_unit")
    _git(source, "commit", "-q", "--allow-empty", "-m", "a later commit")
    _git(source, "push", "-q", "origin", "main")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", f"file://{remote}", str(shallow)], check=True
    )
    _installed_spec(shallow, "## Build Plan\n\n### 1. `built_unit` — done\n")

    assert run_phase._merged_unit_ids(shallow, "main") is None
    feed = _stats_json(shallow)
    assert feed["obligations"] is None
    assert feed["default_branch"] == "main"


def test_both_unit_readers_search_the_log_through_one_function(tmp_path, monkeypatch):
    revisions = []

    def recording_search(target, revision):
        revisions.append(revision)
        return ({"a_built_unit"}, {"a_stuck_unit"})

    monkeypatch.setattr(run_phase, "_unit_ids_in_log", recording_search)

    assert run_phase._built_unit_ids(tmp_path) == ({"a_built_unit"}, {"a_stuck_unit"})
    assert run_phase._merged_unit_ids(tmp_path, "trunk") == {"a_built_unit"}
    assert revisions == ["--all", "refs/remotes/origin/trunk"]


def test_the_commit_search_pattern_is_written_once():
    source = Path(run_phase.__file__).read_text(encoding="utf-8")

    assert source.count('"--grep"') == 1
    assert source.count("(writer|editor)") == 1
