from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from obligations import (
    EVIDENCE_FOLLOW_UP,
    EVIDENCE_OVERDUE,
    RANK,
    STALE_STATUS,
    UNBUILT_UNIT,
    Evidence,
    Obligation,
    SpecView,
    derive,
    evidence_file_for,
    format_queue,
    parse_due,
)
from stats import PlannedUnit, parse_evidence, reconcile_units

TODAY = date(2026, 9, 25)


def _unit(unit_id: str, *, slug: str = "a-feature", dropped: bool = False) -> PlannedUnit:
    return PlannedUnit(
        slug=slug,
        unit_id=unit_id,
        title=f"what {unit_id} is for",
        dropped_on="2026-09-16" if dropped else "",
        dropped_reason="a reason" if dropped else "",
        spec_file=f"specs/{slug}.md",
    )


def _view(
    *units: PlannedUnit,
    slug: str = "a-feature",
    status: str = "approved",
    promises_evidence: bool = False,
    verification_due: str = "",
    evidence: Evidence = Evidence.BLANK,
) -> SpecView:
    return SpecView(
        slug=slug,
        spec_file=f"specs/{slug}.md",
        status=status,
        promises_evidence=promises_evidence,
        verification_due=verification_due,
        evidence=evidence,
        units=units,
    )


def _queue(views, *, built=(), escalated=(), today=TODAY, merged_ids=None):
    planned = [unit for view in views for unit in view.units]
    ledger = reconcile_units(planned, set(built), set(escalated), set())
    return derive(views, ledger, today=today, merged_ids=merged_ids)


def test_an_unbuilt_unit_carries_its_spec_its_id_and_its_outcome():
    queue = _queue([_view(_unit("built_one"), _unit("owed_one"))], built=["built_one"])

    assert [owed.kind for owed in queue] == [UNBUILT_UNIT]
    owed = queue[0]
    assert owed.subject == "owed_one"
    assert owed.spec_file == "specs/a-feature.md"
    assert owed.detail == (
        "`owed_one`, planned by `a-feature` in specs/a-feature.md, is not in any commit "
        '— "what owed_one is for"'
    )
    assert owed.command == "/motora:forge --spec specs/a-feature.md --unit owed_one"
    assert owed.silence == (
        "open a PR adding `- **Dropped:** YYYY-MM-DD — <reason>` under that unit's heading "
        "in specs/a-feature.md, or `- **Built by hand:** <commit> — <reason>` "
        "if it was built without /motora:forge"
    )


def test_a_unit_with_no_outcome_still_names_itself():
    bare = PlannedUnit("a-feature", "bare_unit", "", "", "", "specs/a-feature.md")
    queue = _queue([_view(bare)])

    assert queue[0].detail.endswith("is not in any commit")
    assert "`bare_unit`" in queue[0].detail


def test_a_dropped_unit_owes_nothing():
    queue = _queue([_view(_unit("owed_one"), _unit("closed_one", dropped=True))])

    assert [owed.subject for owed in queue] == ["owed_one"]


def test_an_escalated_unit_is_not_reported_as_unbuilt():
    assert _queue([_view(_unit("stuck_one"))], escalated=["stuck_one"]) == []


def test_a_spec_with_every_unit_built_is_sent_to_sprint_review():
    queue = _queue(
        [_view(_unit("built_one"), _unit("built_two"))],
        built=["built_one", "built_two"],
    )

    assert [(owed.kind, owed.subject) for owed in queue] == [(STALE_STATUS, "a-feature")]
    owed = queue[0]
    assert owed.spec_file == "specs/a-feature.md"
    assert owed.detail == (
        "every unit `a-feature` plans in specs/a-feature.md is built or dropped and nothing "
        "is waiting on evidence, but its frontmatter still says `status: approved`. Leave the "
        "frontmatter alone: finished specs are reviewed with the human and flipped together "
        "in one pull request"
    )
    assert "status: shipped" not in owed.detail
    assert "shipped_impact" not in owed.detail
    assert owed.command == "/motora:sprint-review"
    assert owed.silence == ""


def test_a_spec_that_still_owes_a_unit_owes_no_flip():
    queue = _queue(
        [_view(_unit("built_one"), _unit("owed_one"))],
        built=["built_one"],
    )

    assert [owed.kind for owed in queue] == [UNBUILT_UNIT]


def test_a_built_spec_whose_evidence_is_in_owes_the_flip():
    view = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="2099-01-01",
        evidence=Evidence.PASSED,
    )

    assert [owed.kind for owed in _queue([view], built=["built_one"])] == [STALE_STATUS]


def test_a_unit_both_built_and_dropped_still_counts_as_built():
    view = _view(_unit("built_one", dropped=True), _unit("built_two"))

    assert [owed.kind for owed in _queue([view], built=["built_one", "built_two"])] == [
        STALE_STATUS
    ]


def test_a_spec_waiting_on_evidence_owes_neither_a_flip_nor_anything_else():
    view = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="2099-01-01",
        evidence=Evidence.BLANK,
    )

    assert _queue([view], built=["built_one"]) == []


def test_a_spec_that_planned_nothing_owes_no_flip():
    assert _queue([_view()]) == []


def test_a_spec_whose_every_unit_was_dropped_owes_no_flip():
    view = _view(_unit("closed_one", dropped=True), _unit("closed_two", dropped=True))

    assert _queue([view]) == []


def test_a_verification_due_that_is_not_a_date_produces_nothing():
    view = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="whenever we get to it",
    )

    assert _queue([view], built=["built_one"]) == []


def test_a_spec_that_is_not_approved_is_skipped_and_the_next_one_is_still_read():
    draft = _view(_unit("built_one"), status="draft", verification_due="2020-01-01")
    approved = _view(
        _unit("built_two", slug="b-feature"),
        slug="b-feature",
        promises_evidence=True,
        verification_due="2020-01-01",
    )
    queue = _queue([draft, approved], built=["built_one", "built_two"])

    assert [(owed.kind, owed.subject) for owed in queue] == [(EVIDENCE_OVERDUE, "b-feature")]


def test_evidence_past_its_date_is_owed_and_moving_the_date_removes_it():
    overdue = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="2026-09-01",
    )
    queue = _queue([overdue], built=["built_one"])

    assert [(owed.kind, owed.subject) for owed in queue] == [(EVIDENCE_OVERDUE, "a-feature")]
    assert queue[0].detail == (
        "`a-feature` promised evidence by 2026-09-01 and specs/a-feature-eval-results.md is "
        "still blank — fill it in, replacing every `FILL_ME`"
    )
    assert queue[0].command == ""
    assert queue[0].silence == (
        "move `verification_due` in specs/a-feature.md past today, which is an edit anyone "
        "reviewing the spec can see"
    )

    moved = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="2099-01-01",
    )
    assert _queue([moved], built=["built_one"]) == []


def test_evidence_due_today_is_already_owed():
    view = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due=TODAY.isoformat(),
    )

    assert [owed.kind for owed in _queue([view], built=["built_one"])] == [EVIDENCE_OVERDUE]


def test_evidence_that_is_in_owes_nothing_however_late_it_was():
    view = _view(
        _unit("built_one"),
        promises_evidence=True,
        verification_due="2020-01-01",
        evidence=Evidence.PASSED,
    )

    assert [owed.kind for owed in _queue([view], built=["built_one"])] == [STALE_STATUS]


def test_an_unknown_built_set_derives_nothing_at_all():
    views = [_view(_unit("owed_one"), _unit("built_one"))]
    ledger = reconcile_units([unit for view in views for unit in view.units], None, set(), set())

    assert ledger.built_known is False
    assert derive(views, ledger, today=TODAY) == []


def test_the_queue_sorts_by_kind_then_spec_then_subject():
    finished = _view(_unit("done_one", slug="z-feature"), slug="z-feature")
    overdue = _view(
        _unit("done_two", slug="m-feature"),
        slug="m-feature",
        promises_evidence=True,
        verification_due="2020-01-01",
    )
    owing = _view(
        _unit("second_owed", slug="a-feature"),
        _unit("first_owed", slug="a-feature"),
    )
    queue = _queue(
        [owing, overdue, finished],
        built=["done_one", "done_two"],
    )

    assert [(owed.kind, owed.subject) for owed in queue] == [
        (STALE_STATUS, "z-feature"),
        (EVIDENCE_OVERDUE, "m-feature"),
        (UNBUILT_UNIT, "first_owed"),
        (UNBUILT_UNIT, "second_owed"),
    ]
    assert RANK == (STALE_STATUS, EVIDENCE_FOLLOW_UP, EVIDENCE_OVERDUE, UNBUILT_UNIT)


def test_two_specs_sharing_a_slug_each_keep_their_own_units():
    first = SpecView("shared", "specs/a-feature.md", "approved", False, "", Evidence.BLANK,
                     (PlannedUnit("shared", "built_one", "t", "", "", "specs/a-feature.md"),))
    second = SpecView("shared", "specs/b-feature.md", "approved", False, "", Evidence.BLANK,
                      (PlannedUnit("shared", "owed_one", "t", "", "", "specs/b-feature.md"),))
    queue = _queue([first, second], built=["built_one"])

    assert [(owed.kind, owed.spec_file) for owed in queue] == [
        (STALE_STATUS, "specs/a-feature.md"),
        (UNBUILT_UNIT, "specs/b-feature.md"),
    ]


def test_the_evidence_file_sits_beside_the_spec():
    assert evidence_file_for("specs/a-feature.md") == "specs/a-feature-eval-results.md"
    assert evidence_file_for(".studio/specs/a.md") == ".studio/specs/a-eval-results.md"


def test_a_trailing_comment_is_not_part_of_the_date():
    assert parse_due("2026-09-30   # 30 days from approval") == date(2026, 9, 30)
    assert parse_due("") is None
    assert parse_due("soon") is None


def test_the_derived_values_cannot_be_edited_after_the_fact():
    import dataclasses

    assert dataclasses.fields(Obligation)
    for shape in (Obligation, SpecView):
        assert shape.__dataclass_params__.frozen, f"{shape.__name__} must be frozen"


@pytest.mark.parametrize(("record", "expected"), [
    ("## Verdict\n**Criterion met**, on one controlled pair.", Evidence.PASSED),
    ("## Verdict ##\n__Criterion met.__", Evidence.PASSED),
    ("## Verdict\nCriterion<!-- formatting note --> met.", Evidence.PASSED),
    ("Criterion met.", Evidence.UNCLEAR),
    ("## Results\nCriterion met.", Evidence.UNCLEAR),
    ("## Verdict#\nCriterion met.", Evidence.UNCLEAR),
    ("## Verdict\n### Decision\nCRITERION NOT MET AS WRITTEN.", Evidence.FAILED),
    ("## Verdict\nInconclusive — missing a baseline.", Evidence.INCONCLUSIVE),
    ("## Verdict\nCriterion met? We cannot tell.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met only if next week's trial passes.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met. Criterion not met.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met, but criterion not met.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met, on the pilot; criterion not met, on the full evaluation.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met, on the pilot, but criterion not met, on the full evaluation.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met, on the pilot, for example: inconclusive.", Evidence.PASSED),
    ("## Verdict\nCriterion met, for example: inconclusive; criterion not met.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met. For example, inconclusive; criterion not met.", Evidence.PASSED),
    ("## Verdict\nCriterion met: criterion not met.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met — criterion not met.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met, criterion not met or inconclusive.", Evidence.UNCLEAR),
    ("## Verdict\nCriterion met. For example, inconclusive.", Evidence.PASSED),
    ("## Verdict\n**Criterion met.** **Inconclusive.**", Evidence.UNCLEAR),
    ("## Verdict\n### Example\nCriterion met.", Evidence.UNCLEAR),
    ("## Verdict\n### Example\nCriterion met.\n### Conclusion\nInconclusive.", Evidence.INCONCLUSIVE),
    ("## Verdict\nCriterion met / criterion not met / inconclusive", Evidence.UNCLEAR),
    ("## Verdict\nExample: criterion met.\n    Criterion met.", Evidence.UNCLEAR),
    ("## Verdict\n~~~markdown\nCriterion met.\n~~~", Evidence.UNCLEAR),
    ("## Verdict\n<!--\nCriterion met.\n-->", Evidence.UNCLEAR),
    ("## Verdict\n# Appendix\nCriterion met.", Evidence.UNCLEAR),
    ("## Verdict\n\nFILL_ME\nCriterion met.", Evidence.BLANK),
    ("  \n", Evidence.BLANK),
])
def test_only_an_authored_verdict_supplies_the_result(record, expected):
    assert parse_evidence(record) is expected


@pytest.mark.parametrize("case", ["unbuilt", "escalated", "dropped", "empty", "draft", "no_git"])
def test_failed_measurement_only_creates_follow_up_for_completed_approved_work(case):
    units = [] if case == "empty" else [_unit("one", dropped=case == "dropped")]
    view = _view(*units, status="draft" if case == "draft" else "approved",
                 promises_evidence=True, evidence=Evidence.FAILED)
    built = None if case == "no_git" else ({"one"} if case == "draft" else set())
    ledger = reconcile_units(units, built, {"one"} if case == "escalated" else set(), set())
    queue = derive([view], ledger, today=TODAY)
    assert [owed.kind for owed in queue] == ([UNBUILT_UNIT] if case == "unbuilt" else [])


@pytest.mark.parametrize(("result", "instruction"), [
    (Evidence.FAILED, "shows the measurement failed — revise the spec or rerun the evaluation"),
    (Evidence.INCONCLUSIVE, "is inconclusive — resolve the uncertainty"),
    (Evidence.UNCLEAR, "has no clear verdict — clarify the declaration under `## Verdict`"),
])
def test_filled_follow_up_has_one_action_and_path(result, instruction):
    view = _view(_unit("one"), evidence=result, promises_evidence=True, verification_due="2000-01-01")
    queue = _queue([view], built=["one"])
    assert format_queue(queue)[0] == "  Evidence needs follow-up: 1"
    assert queue == [
        Obligation(EVIDENCE_FOLLOW_UP, "a-feature", "specs/a-feature.md",
                   f"Evidence for `a-feature` (specs/a-feature-eval-results.md) {instruction}", "", ""),
    ]


@pytest.mark.parametrize(("slug", "result"), [
    ("board-build-path", Evidence.FAILED),
    ("game-design-board", Evidence.FAILED),
    ("shipped-finish-check", Evidence.PASSED),
    ("message-draft", Evidence.BLANK),
])
def test_published_results_record(slug, result):
    path = Path(__file__).resolve().parents[2] / "specs" / f"{slug}-eval-results.md"
    assert parse_evidence(path.read_text()) is result


def test_a_finished_spec_cannot_say_what_merged_when_nobody_asked():
    queue = _queue([_view(_unit("built_one"))], built=["built_one"])

    assert [owed.kind for owed in queue] == [STALE_STATUS]
    assert queue[0].units_off_default_branch is None


def test_a_finished_spec_whose_every_unit_merged_has_nothing_off_the_default_branch():
    queue = _queue(
        [_view(_unit("built_one"), _unit("built_two"))],
        built=["built_one", "built_two"],
        merged_ids={"built_one", "built_two"},
    )

    assert [owed.kind for owed in queue] == [STALE_STATUS]
    assert queue[0].units_off_default_branch == ()


def test_a_finished_spec_names_each_unit_the_default_branch_has_not_got_in_plan_order():
    queue = _queue(
        [_view(_unit("zeta_unit"), _unit("merged_unit"), _unit("alpha_unit"))],
        built=["zeta_unit", "merged_unit", "alpha_unit"],
        merged_ids={"merged_unit"},
    )

    assert queue[0].kind == STALE_STATUS
    assert queue[0].units_off_default_branch == ("zeta_unit", "alpha_unit")


def test_a_dropped_unit_is_never_named_as_off_the_default_branch():
    queue = _queue(
        [_view(_unit("built_one"), _unit("closed_one", dropped=True))],
        built=["built_one"],
        merged_ids=set(),
    )

    assert queue[0].kind == STALE_STATUS
    assert queue[0].units_off_default_branch == ("built_one",)


def test_each_finished_spec_gets_its_own_default_branch_answer():
    queue = _queue(
        [_view(_unit("shared_id")), _view(_unit("other_unit", slug="b-feature"), slug="b-feature")],
        built=["shared_id", "other_unit"],
        merged_ids={"shared_id"},
    )

    assert [(owed.subject, owed.units_off_default_branch) for owed in queue] == [
        ("a-feature", ()),
        ("b-feature", ("other_unit",)),
    ]


def test_only_a_finished_spec_carries_the_default_branch_answer():
    views = [
        _view(_unit("owed_unit")),
        _view(_unit("measured_unit", slug="b-feature"), slug="b-feature",
              promises_evidence=True, evidence=Evidence.FAILED),
        _view(_unit("waiting_unit", slug="c-feature"), slug="c-feature",
              promises_evidence=True, verification_due="2000-01-01"),
    ]
    queue = _queue(views, built=["measured_unit", "waiting_unit"], merged_ids=set())

    assert sorted(owed.kind for owed in queue) == sorted(
        [UNBUILT_UNIT, EVIDENCE_FOLLOW_UP, EVIDENCE_OVERDUE]
    )
    assert [owed.units_off_default_branch for owed in queue] == [None, None, None]


def test_merged_ids_change_nothing_but_the_default_branch_answer():
    views = [
        _view(_unit("built_one"), _unit("owed_one")),
        _view(_unit("done", slug="b-feature"), slug="b-feature"),
    ]
    without = _queue(views, built=["built_one", "done"])
    with_merged = _queue(views, built=["built_one", "done"], merged_ids={"done"})

    assert [_without_default_branch_answer(owed) for owed in with_merged] == without


def _without_default_branch_answer(obligation):
    import dataclasses

    return dataclasses.replace(obligation, units_off_default_branch=None)
