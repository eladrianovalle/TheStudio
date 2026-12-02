from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path
from typing import NamedTuple

import pytest

from stats import (
    DROPPED_LINE,
    UNIT_HEADING_SHAPE,
    VALID_IMPACT,
    build_plan_section,
    indistinguishable_build_plan_headings,
    near_miss_build_plan_headings,
    near_miss_build_plan_section,
    parse_frontmatter,
    strip_fenced_blocks,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS_DIR = REPO_ROOT / "specs"
SPEC_COMMAND = REPO_ROOT / ".claude" / "commands" / "spec.md"
FORGE_COMMAND = REPO_ROOT / ".claude" / "commands" / "forge.md"

_STATUSES = {"draft", "approved", "shipped"}
_RESULTS_SUFFIX = "-eval-results.md"
_FILL = "FILL_ME"

_DUE_FIELD = "verification_due"

_REQUIRED_HEADINGS = (
    "## Pass criterion (written before the build)",
    "## What happened",
    "## What this doesn't prove",
    "## Verdict",
)

_SKELETON_TITLE = "# <Feature> — Verification Results"

_TEMPLATE_FIRST_LINE = "feature: <human title>"
_APPROVAL_EVIDENCE_STEP = "**If the spec carries a `## Verification` section**"

_ENTRY_OPENER = re.compile(r"^(###\s+\d+\.|\d+\.)\s*\**\s*`([^`\n]+)`(.*)$")

_INTENDED_UNIT_HEADING = re.compile(r"^###\s+" + UNIT_HEADING_SHAPE)

_SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]{2,}$")

_TITLE_AFTER_ID = re.compile(r"^—\s*\S")

_THIRD_LEVEL_HEADING = re.compile(r"^###\s")

_CRITERION = re.compile(r"^\s*-\s+\[[ xX]\]\s*\S", re.M)

_RETIRED_UNIQUENESS = "unique within this spec"


class _UnitEntry(NamedTuple):
    opener: str
    unit_id: str
    tail: str
    body: str


def _unit_entries(build_plan: str) -> list[_UnitEntry]:
    lines = build_plan.splitlines()
    openers = [
        (index, match)
        for index, line in enumerate(lines)
        if (match := _ENTRY_OPENER.match(line))
    ]
    entries = []
    for position, (index, match) in enumerate(openers):
        limit = openers[position + 1][0] if position + 1 < len(openers) else len(lines)
        end = limit
        for offset in range(index + 1, limit):
            if _THIRD_LEVEL_HEADING.match(lines[offset]):
                end = offset
                break
        entries.append(
            _UnitEntry(
                opener=match.group(1),
                unit_id=match.group(2),
                tail=match.group(3),
                body="\n".join(lines[index + 1:end]),
            )
        )
    return entries


def _unreadable_unit_headings(build_plan: str) -> list[str]:
    return [
        line.strip()
        for line in build_plan.splitlines()
        if _INTENDED_UNIT_HEADING.match(line) and not _ENTRY_OPENER.match(line)
    ]


def _build_plan_problems(spec_name: str, spec_text: str) -> list[str]:
    build_plan = build_plan_section(spec_text)
    if build_plan is None:
        return [
            f"specs/{spec_name} has no `## Build Plan` heading, but it does have "
            f"`{heading}`. The heading has to read exactly `## Build Plan` — the readers "
            "match it exactly so a superseded plan kept under a label cannot be mistaken for "
            "the plan in force, which means a renamed heading is not found at all and every "
            "unit under it is invisible. Write the heading exactly as above — same case, one "
            "space, no indentation — and put whatever a suffix said in a line beneath it."
            for heading in near_miss_build_plan_headings(spec_text)
        ]

    twins = indistinguishable_build_plan_headings(spec_text)
    if twins:
        return [
            f"specs/{spec_name} has a second heading that reads as `## Build Plan` but is not "
            f"it: `{heading}`. It says the same words with nothing appended — the difference "
            "is only the case, the spacing or the heading level — so nothing about it says "
            "this section is not the plan, while the readers match the exact heading and every "
            "unit under this one is invisible. Make it the exact heading and fold the two "
            "plans into one, or, if this one is superseded, label it so it says so."
            for heading in twins
        ]

    entries = _unit_entries(build_plan)
    unreadable = _unreadable_unit_headings(build_plan)
    if not entries and not unreadable:
        return [
            f"specs/{spec_name} is marked `status: approved` and has a `## Build Plan` "
            "section, but nothing in it opens a unit. Every unit starts with a heading like "
            "``### 1. `some_unit_id` — one-line usable outcome``; the /spec Build Plan "
            "template shows the whole shape. A plan with no readable units is a plan nothing "
            "can follow up on."
        ]

    problems: list[str] = [
        f"specs/{spec_name} has a Build Plan heading that reads as a unit but cannot be "
        f"parsed as one: `{heading}`. Write it as ``### N. `some_unit_id` — one-line usable "
        "outcome``: the ordinal and the backticks around the id are both required, and a "
        "heading missing either is invisible to everything that reads the plan — the ledger, "
        "`/forge --unit`, and the id-collision check alike."
        for heading in unreadable
    ]
    for entry in entries:
        if not entry.opener.startswith("###"):
            problems.append(
                f"specs/{spec_name} opens the `{entry.unit_id}` unit with "
                f"`{entry.opener}` instead of a heading. Write it as "
                f"``### N. `{entry.unit_id}` — one-line usable outcome``: a heading bounds the "
                "entry at the next `###`, so a nested list inside a unit can never be read as "
                "another unit."
            )
        if not _SNAKE_CASE.match(entry.unit_id):
            problems.append(
                f"specs/{spec_name} plans a unit whose id is `{entry.unit_id}`, which is not "
                "snake_case (lower-case letters, digits and underscores, starting with a "
                "letter, at least three characters). The id is what `/forge --spec <slug> "
                "--unit <id>` takes and what the commit subject records, so an id outside that "
                "shape cannot be matched back to the work."
            )
        if not _TITLE_AFTER_ID.match(entry.tail.lstrip("*").strip()):
            problems.append(
                f"specs/{spec_name}'s `{entry.unit_id}` unit has no `— <one-line outcome>` "
                "after its id. Write an em dash — not a hyphen and not an en dash — and then "
                "what someone can do once this is built, straight after the backticked id: "
                "that sentence is what a session brief prints when it names the unit, and an "
                "id on its own says nothing to whoever reads it next."
            )
        if not _CRITERION.search(entry.body) and not DROPPED_LINE.search(entry.body):
            problems.append(
                f"specs/{spec_name}'s `{entry.unit_id}` unit has no `- [ ]` acceptance "
                "criteria. Either write the checkable statements the /forge editor grades the "
                "built unit against, or, if the unit was dropped on purpose, close it with "
                "`- **Dropped:** YYYY-MM-DD — <reason>` inside the entry. Both the date and "
                "the reason are required; a bare 'dropped' stops the nag without deciding "
                "anything."
            )
    return problems


def _duplicate_unit_ids(specs: list[tuple[str, str]]) -> list[str]:
    planned: dict[str, list[str]] = {}
    approved: set[str] = set()
    for name, spec_text in specs:
        if parse_frontmatter(spec_text).get("status") == "approved":
            approved.add(name)
        build_plan = build_plan_section(spec_text) or near_miss_build_plan_section(spec_text)
        if build_plan is None:
            continue
        for entry in _unit_entries(build_plan):
            planned.setdefault(entry.unit_id, []).append(name)

    problems = []
    for unit_id, names in sorted(planned.items()):
        owners = sorted(set(names))
        if not approved.intersection(owners):
            continue
        if len(owners) > 1:
            problems.append(
                f"`{unit_id}` is planned by more than one spec: "
                f"{', '.join(f'specs/{name}' for name in owners)}. A commit subject carries no "
                "slug, so building it once would read as building both. Rename it in whichever "
                "spec has not been built against yet."
            )
        elif len(names) > 1:
            problems.append(
                f"`{unit_id}` is planned {len(names)} times inside specs/{owners[0]}. "
                "`/forge --spec <slug> --unit <id>` is a direct lookup on the id and cannot "
                "tell the two entries apart, so one of them would be built twice and the other "
                "never. Rename one."
            )
    return problems


def _spec_files(specs_dir: Path) -> list[Path]:
    return sorted(
        path for path in specs_dir.glob("*.md") if not path.name.endswith(_RESULTS_SUFFIX)
    )


def _approved_specs() -> list[Path]:
    return [
        spec
        for spec in _spec_files(SPECS_DIR)
        if parse_frontmatter(spec.read_text(encoding="utf-8")).get("status") == "approved"
    ]


def _as_a_list_item(spec_text: str) -> str:
    lines = spec_text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        match = re.match(r"^###\s+(\d+)\.\s+(`[^`\n]+`)\s+(—.*?)\s*$", line)
        if match:
            ordinal, backticked_id, title = match.groups()
            lines[index] = f"{ordinal}. **{backticked_id} {title}**\n"
            break
    return "".join(lines)


def _spec_template(command_text: str) -> str:
    opener = "````markdown"
    if opener not in command_text:
        return ""
    inside = command_text.split(opener, 1)[1]
    return inside.split("\n````", 1)[0]


def _has_verification_section(spec_text: str) -> bool:
    return any(line.startswith("## Verification") for line in spec_text.splitlines())


def _parse_due(raw_value: str) -> date | None:
    date_token = raw_value.split("#", 1)[0].strip()
    try:
        return date.fromisoformat(date_token)
    except ValueError:
        return None


def _section_of_first_fill(results_text: str) -> str:
    heading = "(no heading)"
    for line in results_text.splitlines():
        if line.startswith("##"):
            heading = line.strip()
        if _FILL in line:
            return heading
    return heading


def _skeleton_block(command_text: str) -> list[str]:
    lines = [line.strip() for line in command_text.splitlines()]
    if _SKELETON_TITLE not in lines:
        return []
    block: list[str] = []
    for line in lines[lines.index(_SKELETON_TITLE):]:
        if line.startswith("```"):
            break
        block.append(line)
    return block


def _printed_lines(skeleton_lines: list[str]) -> frozenset[str]:
    printed: set[str] = set()
    in_section = False
    for line in skeleton_lines:
        if line.startswith("#"):
            in_section = line.startswith("## ")
            continue
        if in_section and line:
            printed.add(line)
    return frozenset(printed)


def _preamble_rules(skeleton_lines: list[str]) -> str:
    preamble: list[str] = []
    for line in skeleton_lines[1:]:
        if line.startswith("## "):
            break
        preamble.append(line)
    paragraphs = "\n".join(preamble).strip().split("\n\n")
    return paragraphs[-1].strip() if paragraphs else ""


def _section_body(results_text: str, heading: str) -> str | None:
    lines = results_text.splitlines()
    stripped = [line.strip() for line in lines]
    if heading not in stripped:
        return None
    body: list[str] = []
    for line in lines[stripped.index(heading) + 1:]:
        if line.strip().startswith("#"):
            break
        body.append(line)
    return "\n".join(body)


def _own_words(body: str, printed: frozenset[str]) -> bool:
    return any(line.strip() and line.strip() not in printed for line in body.splitlines())


def _frontmatter_template(command_text: str) -> list[str]:
    lines = command_text.splitlines()
    if _TEMPLATE_FIRST_LINE not in lines:
        return []
    block: list[str] = []
    for line in lines[lines.index(_TEMPLATE_FIRST_LINE):]:
        if line.strip() == "---":
            break
        block.append(line)
    return block


def _approval_step(command_text: str) -> str:
    if _APPROVAL_EVIDENCE_STEP not in command_text:
        return ""
    after_marker = command_text.split(_APPROVAL_EVIDENCE_STEP, 1)[1]
    return after_marker.split("```markdown", 1)[0]


_SKELETON_LINES = _skeleton_block(SPEC_COMMAND.read_text(encoding="utf-8"))
_PRINTED_LINES = _printed_lines(_SKELETON_LINES)
_PREAMBLE_RULES = _preamble_rules(_SKELETON_LINES)


def _violations(
    spec_name: str,
    spec_text: str,
    results_name: str,
    results_text: str | None,
) -> list[str]:
    problems: list[str] = []
    frontmatter = parse_frontmatter(spec_text)
    status = frontmatter.get("status", "")
    promised_evidence = _has_verification_section(spec_text)

    if status not in _STATUSES:
        problems.append(
            f"specs/{spec_name} has `status: {status or '(missing)'}`, which is not one of "
            f"{', '.join(sorted(_STATUSES))}. An unrecognized status silently switches off "
            "the rest of this convention, so use one of the three."
        )

    if promised_evidence and status in {"approved", "shipped"} and results_text is None:
        problems.append(
            f"specs/{spec_name} has a `## Verification` section and is marked "
            f"`status: {status}`, but {results_name} does not exist. Create it from the "
            "skeleton in /spec's approval step — empty, with the criterion copied over — so "
            "the shape of the answer is committed before the answer is known."
        )

    if promised_evidence and status == "shipped" and results_text is not None:
        remaining = results_text.count(_FILL)
        if remaining:
            problems.append(
                f"specs/{spec_name} is marked `status: shipped`, but {results_name} still has "
                f"{remaining} {_FILL} placeholders — the first under "
                f"'{_section_of_first_fill(results_text)}'. A results file still at {_FILL} is "
                "not evidence. Either fill it in with what you actually observed, or set this "
                "spec back to `status: approved` and stop describing the feature as working."
            )

    if promised_evidence and status == "shipped" and results_text is not None:
        for heading in _REQUIRED_HEADINGS:
            body = _section_body(results_text, heading)
            if body is None:
                problems.append(
                    f"specs/{spec_name} is marked `status: shipped`, but {results_name} no longer "
                    f"has '{heading}'. These headings were written before the data existed so they "
                    "could not be dropped once the data turned out inconvenient. Either put the "
                    "section back and answer it, or set this spec back to `status: approved`."
                )
            elif not _own_words(body, _PRINTED_LINES):
                problems.append(
                    f"specs/{spec_name} is marked `status: shipped`, but nothing under '{heading}' "
                    f"in {results_name} was written by you — every line there is one /spec's "
                    "skeleton printed, so the section is still asking its question with no answer "
                    "under it. Either write what you actually found, or set this spec back to "
                    "`status: approved`."
                )

    if status == "shipped":
        impact = frontmatter.get("shipped_impact", "")
        changed = frontmatter.get("shipped_changed", "")
        if not impact or not changed:
            fields = (("shipped_impact", impact), ("shipped_changed", changed))
            missing = " and ".join(name for name, value in fields if not value)
            problems.append(
                f"specs/{spec_name} is marked `status: shipped`, but its frontmatter has no "
                f"{missing}. Shipping is the claim that this feature landed; those two lines "
                "are the only record of what landing bought, and they are what `stats` reads. "
                "Fill them in — impact is one of none, minor, major, and changed is one line "
                "on what actually changed — or set this spec back to `status: approved`."
            )
        elif impact not in VALID_IMPACT:
            problems.append(
                f"specs/{spec_name} has `shipped_impact: {impact}`, which is not one of "
                f"{', '.join(VALID_IMPACT)}. An unrecognized value is counted by nothing and "
                "read by no one, so pick the bucket that fits."
            )

    if promised_evidence and status == "approved":
        due = _parse_due(frontmatter.get(_DUE_FIELD, ""))
        if due is None:
            problems.append(
                f"specs/{spec_name} has a `## Verification` section and is marked "
                f"`status: approved`, but its frontmatter has no readable `{_DUE_FIELD}` "
                "date (write it as YYYY-MM-DD; 30 days out is the convention). Approving a "
                "spec that promised evidence means saying when you expect to have it. With "
                "no date there is no deadline, and this spec can sit here forever holding an "
                "empty results file while the feature is already in daily use."
            )
        elif date.today() > due:
            problems.append(
                f"specs/{spec_name} is marked `status: approved` with "
                f"`{_DUE_FIELD}: {due.isoformat()}`, and that date has passed. Two honest "
                f"ways out: fill in {results_name} with what you actually observed and run "
                "/sprint-review, which flips finished specs with the human, or move the date to "
                "when you now expect the evidence. Moving the date is allowed and sometimes "
                "correct — the point is that it becomes a visible edit somebody can question, "
                "rather than silence nobody notices."
            )

    if status == "approved":
        problems += _build_plan_problems(spec_name, spec_text)

    return problems


_FUTURE_DUE = (date.today() + timedelta(days=30)).isoformat()


_CANONICAL_BUILD_PLAN = """## Build Plan

One unit.

### 1. `synthetic_unit` — the synthetic thing becomes usable

**Acceptance criteria:**
- [ ] The synthetic thing happens.
"""


def _synthetic_spec(
    status: str,
    *,
    verification: bool,
    heading: str = "## Verification",
    impact: str | None = "minor",
    changed: str | None = "The synthetic feature started doing the synthetic thing.",
    due: str | None = _FUTURE_DUE,
    build_plan: str | None = _CANONICAL_BUILD_PLAN,
) -> str:
    lines = ["---", "feature: Synthetic", "slug: synthetic", f"status: {status}"]
    if due is not None:
        lines.append(f"{_DUE_FIELD}: {due}")
    if impact is not None:
        lines.append(f"shipped_impact: {impact}")
    if changed is not None:
        lines.append(f"shipped_changed: {changed}")
    lines += ["---", ""]
    lines += ["# Synthetic — Architecture Spec", ""]
    if verification:
        lines += [
            heading,
            "",
            "- **Pass criterion.** This works if and only if something observable happens.",
            "",
        ]
    if build_plan is not None:
        lines += build_plan.splitlines() + [""]
    return "\n".join(lines)


_SKELETON = (
    "# Synthetic — Verification Results\n\n"
    "## Pass criterion (written before the build)\n\n"
    "This works if and only if something observable happens.\n\n"
    "## What happened\n\n"
    "| Condition | What was run | Criterion met |\n"
    "|---|---|---|\n"
    f"| Baseline (feature off) | {_FILL} | {_FILL} |\n"
    f"| With the feature | {_FILL} | {_FILL} |\n\n"
    "## What this doesn't prove\n\n"
    f"{_FILL}\n\n"
    "## Verdict\n\n"
    f"{_FILL}\n"
)

_FILLED_CRITERION = "This works if and only if something observable happens.\n"
_FILLED_LIMITS = "Three runs is a small sample, and the same author read all six outputs.\n"

_FILLED = (
    "# Synthetic — Verification Results\n\n"
    "## Pass criterion (written before the build)\n\n"
    f"{_FILLED_CRITERION}\n"
    "## What happened\n\n"
    "| Condition | What was run | Criterion met |\n"
    "|---|---|---|\n"
    "| Baseline (feature off) | three runs, feature off | no |\n"
    "| With the feature | three runs, feature on | yes |\n\n"
    "## What this doesn't prove\n\n"
    f"{_FILLED_LIMITS}\n"
    "## Verdict\n\n"
    "Criterion met — the effect held in all three runs.\n"
)

_SKELETON_TEXT = "\n".join(_SKELETON_LINES)
_UNANSWERED = "".join(
    f"{line}\n"
    for line in (_section_body(_SKELETON_TEXT, "## What this doesn't prove") or "").splitlines()
    if line.strip() and _FILL not in line
)

_HOLLOW = _FILLED.replace(_FILLED_LIMITS, _UNANSWERED)
_MISSING_HEADING = _FILLED.replace(f"## What this doesn't prove\n\n{_FILLED_LIMITS}\n", "")
_ANSWER_AS_BLOCKQUOTE = _FILLED.replace(_FILLED_LIMITS, f"> {_FILLED_LIMITS}")
_CRITERION_AS_BLOCKQUOTE = _FILLED.replace(_FILLED_CRITERION, f"> {_FILLED_CRITERION}")


class TestFrontmatterReader:
    def test_reads_the_key_value_lines(self):
        fields = parse_frontmatter("---\nslug: thing\nstatus: shipped\n---\n\n# Thing\n")
        assert fields == {"slug": "thing", "status": "shipped"}

    def test_a_document_with_no_frontmatter_reads_as_empty(self):
        assert parse_frontmatter("# Thing\n\nstatus: shipped\n") == {}

    def test_a_block_further_down_the_page_is_not_frontmatter(self):
        assert parse_frontmatter("# Thing\n\nA header looks like:\n\n---\nstatus: shipped\n---\n") == {}

    def test_only_the_leading_block_counts(self):
        text = (
            "---\nstatus: approved\n---\n\n"
            "# Thing\n\nSet `status: shipped` once the evidence is in.\n\n"
            "---\nstatus: shipped\n---\n"
        )
        assert parse_frontmatter(text)["status"] == "approved"

    def test_values_are_stripped_and_may_hold_a_colon(self):
        text = "---\nshipped_changed:   it stopped lying: about being current  \n---\n"
        assert parse_frontmatter(text)["shipped_changed"] == "it stopped lying: about being current"

    def test_lines_that_are_not_key_value_are_skipped(self):
        assert parse_frontmatter("---\nstatus: draft\nnot a field\n\n---\n") == {"status": "draft"}


class TestRealSpecs:
    def test_specs_dir_is_not_empty(self):
        specs = _spec_files(SPECS_DIR)
        assert specs, f"no specs found in {SPECS_DIR} — has the directory moved?"

    def test_every_spec_satisfies_the_convention(self):
        problems: list[str] = []
        for spec in _spec_files(SPECS_DIR):
            results = SPECS_DIR / f"{spec.stem}{_RESULTS_SUFFIX}"
            problems += _violations(
                spec.name,
                spec.read_text(encoding="utf-8"),
                results.name,
                results.read_text(encoding="utf-8") if results.exists() else None,
            )
        assert not problems, "\n\n".join(problems)

    def test_specs_without_a_verification_section_are_left_alone(self):
        for spec in _spec_files(SPECS_DIR):
            text = spec.read_text(encoding="utf-8")
            if _has_verification_section(text):
                continue
            assert _violations(spec.name, text, f"{spec.stem}{_RESULTS_SUFFIX}", None) == [], (
                f"specs/{spec.name} has no `## Verification` section, so the evidence rules "
                "must not fire on it"
            )

    def test_the_skeleton_block_is_findable_and_prints_body_lines(self):
        assert _SKELETON_LINES, (
            f"{_SKELETON_TITLE!r} is no longer in {SPEC_COMMAND.name} — has the evidence "
            "skeleton moved or been retitled? Rule 4 cannot tell boilerplate from a report "
            "without it, and would pass everything."
        )
        assert _PRINTED_LINES, (
            f"the skeleton in {SPEC_COMMAND.name} was found but prints no lines under any of "
            "its headings, so rule 4 would read every line of an evidence file as a finding."
        )
        assert _UNANSWERED.strip(), (
            "the skeleton prints no guidance under \"What this doesn't prove\", so the "
            "unanswered-section case below has nothing to be unanswered with."
        )

    def test_every_copy_of_the_skeleton_preamble_matches_the_live_one(self):
        assert _PREAMBLE_RULES, (
            f"no rules paragraph found above the first section of the skeleton in "
            f"{SPEC_COMMAND.name}; the copies below cannot be checked against anything."
        )
        assert "status: shipped" in _PREAMBLE_RULES, (
            f"the skeleton's rules paragraph in {SPEC_COMMAND.name} no longer mentions "
            "`status: shipped`, so it has stopped naming when these rules bite. Either the "
            "wording drifted or the preamble's last paragraph is no longer the rules."
        )

        transcribers = [
            path
            for path in sorted(SPECS_DIR.glob("*.md"))
            if _SKELETON_TITLE in path.read_text(encoding="utf-8")
        ]
        for path in transcribers:
            assert _PREAMBLE_RULES in path.read_text(encoding="utf-8"), (
                f"specs/{path.name} transcribes the evidence skeleton but its rules paragraph "
                f"no longer matches {SPEC_COMMAND.name}. Update the copy, or stop copying it."
            )

        for results in sorted(SPECS_DIR.glob(f"*{_RESULTS_SUFFIX}")):
            assert _PREAMBLE_RULES in results.read_text(encoding="utf-8"), (
                f"specs/{results.name} states different rules than the skeleton in "
                f"{SPEC_COMMAND.name} prints. An evidence file that quotes a rule the skeleton "
                "no longer states tells its reporter the wrong thing about what filling it in "
                "requires."
            )

    def test_the_skeleton_prints_exactly_the_required_headings(self):
        printed_headings = [line for line in _SKELETON_LINES if line.startswith("## ")]
        assert printed_headings == list(_REQUIRED_HEADINGS), (
            f"the skeleton in {SPEC_COMMAND.name} prints {printed_headings}, but rule 4 "
            f"requires {list(_REQUIRED_HEADINGS)}. Change both or neither."
        )

    def test_the_frontmatter_template_offers_the_due_date_field(self):
        template = _frontmatter_template(SPEC_COMMAND.read_text(encoding="utf-8"))
        assert template, (
            f"{_TEMPLATE_FIRST_LINE!r} is no longer in {SPEC_COMMAND.name}, so the frontmatter "
            "template cannot be found — has it moved or been reworded?"
        )
        assert any(line.strip().startswith(f"{_DUE_FIELD}:") for line in template), (
            f"{SPEC_COMMAND.name}'s frontmatter template no longer carries a `{_DUE_FIELD}:` "
            "line, but rule 6a still demands one at `approved`. Put it back, or drop the rule."
        )
        assert "## Verification" in "\n".join(template), (
            f"the template offers `{_DUE_FIELD}` without saying it is required only of a spec "
            "carrying a `## Verification` section, which is how rule 6 is gated. An author "
            "reading it cannot tell whether their spec needs a date at all."
        )

    def test_the_approval_step_sets_the_due_date_where_it_creates_the_evidence_file(self):
        step = _approval_step(SPEC_COMMAND.read_text(encoding="utf-8"))
        assert step, (
            f"{SPEC_COMMAND.name} no longer has the approval bullet that creates the evidence "
            f"file ({_APPROVAL_EVIDENCE_STEP!r}), so there is nowhere for the deadline to be set."
        )
        assert _DUE_FIELD in step, (
            f"the approval step in {SPEC_COMMAND.name} creates the evidence file but never sets "
            f"`{_DUE_FIELD}`, so a spec approved by following it fails rule 6a the moment it "
            "lands."
        )
        assert "30 days" in step, (
            f"the approval step in {SPEC_COMMAND.name} no longer says how far out the date goes, "
            "and rule 6a's own failure message tells an author 30 days is the convention."
        )

    def test_unfilled_sections_are_regenerable_from_the_skeleton(self):
        for results in sorted(SPECS_DIR.glob(f"*{_RESULTS_SUFFIX}")):
            text = results.read_text(encoding="utf-8")
            for heading in _REQUIRED_HEADINGS:
                body = _section_body(text, heading)
                if body is None or _FILL not in body:
                    continue
                for line in body.splitlines():
                    stray = line.strip()
                    if not stray or stray in _PRINTED_LINES:
                        continue
                    pytest.fail(
                        f"{results.name} still has {_FILL} under '{heading}', so nothing there "
                        f"has been reported yet — but {stray!r} is not a line the skeleton in "
                        f"{SPEC_COMMAND.name} prints. Rebuild that section from the skeleton as "
                        "it stands now, or put the guidance line back the way it prints."
                    )


class TestBuildPlanShape:
    def test_there_are_approved_specs_to_check(self):
        assert _approved_specs(), (
            f"no `status: approved` spec found in {SPECS_DIR}. Rule 7 only fires on those, so "
            "every case below would be vacuous."
        )

    def test_rewriting_one_entry_as_a_list_item_turns_the_suite_red(self):
        spec = _approved_specs()[0]
        original = spec.read_text(encoding="utf-8")
        results = SPECS_DIR / f"{spec.stem}{_RESULTS_SUFFIX}"
        results_text = results.read_text(encoding="utf-8") if results.exists() else None
        assert _violations(spec.name, original, results.name, results_text) == []

        rewritten = _as_a_list_item(original)
        assert rewritten != original, (
            f"specs/{spec.name} has no `### N. `id` — title` entry to rewrite, so this case "
            "cannot show the rule firing."
        )
        problems = _violations(spec.name, rewritten, results.name, results_text)
        assert problems, f"rewriting an entry of specs/{spec.name} as a list item was accepted"
        assert all(f"specs/{spec.name}" in problem for problem in problems)
        assert any("instead of a heading" in problem for problem in problems)

    def test_a_fenced_build_plan_does_not_hide_the_real_one(self):
        spec = SPECS_DIR / "unit-acceptance-criteria.md"
        raw = spec.read_text(encoding="utf-8")
        headings = [line for line in raw.splitlines() if line.startswith("## Build Plan")]
        assert len(headings) == 2, (
            f"{spec.name} no longer has both a fenced and a real `## Build Plan` heading, so it "
            "has stopped being the case this reader was written for. Point this at another "
            "spec that has one, or drop it."
        )
        assert len(strip_fenced_blocks(raw).splitlines()) == len(raw.splitlines()), (
            "stripping fences changed the line count, so a violation's line numbers would no "
            "longer match the file"
        )

        build_plan = build_plan_section(raw)
        assert build_plan is not None
        planned = [entry.unit_id for entry in _unit_entries(build_plan)]
        assert planned == ["loop_grades_criteria", "criteria_contract"], planned
        assert "<unit_id>" not in build_plan, (
            "the section reader landed on the fenced template rather than the real plan"
        )

    def test_no_two_specs_plan_the_same_unit_id(self):
        problems = _duplicate_unit_ids(
            [(spec.name, spec.read_text(encoding="utf-8")) for spec in _spec_files(SPECS_DIR)]
        )
        assert not problems, "\n\n".join(problems)

    def test_two_specs_planning_the_same_id_is_caught(self):
        shared = _synthetic_spec("approved", verification=False)
        problems = _duplicate_unit_ids([("one.md", shared), ("two.md", shared)])
        assert len(problems) == 1
        assert "`synthetic_unit`" in problems[0]
        assert "specs/one.md" in problems[0] and "specs/two.md" in problems[0]

    def test_one_spec_planning_the_same_id_twice_is_caught(self):
        problems = _duplicate_unit_ids([("one.md", _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] It happens.\n\n"
                "### 2. `synthetic_unit` — it becomes usable again\n\n"
                "- [ ] It happens twice.\n"
            ),
        ))])
        assert len(problems) == 1
        assert "`synthetic_unit` is planned 2 times inside specs/one.md" in problems[0]

    def test_an_id_outside_snake_case_still_collides(self):
        odd = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `studio/tests/test_thing.py` — the tests exist\n\n"
                "- [ ] They do.\n"
            ),
        )
        problems = _duplicate_unit_ids([("one.md", odd), ("two.md", odd)])
        assert len(problems) == 1
        assert "`studio/tests/test_thing.py`" in problems[0]

    def test_a_collision_between_drafts_is_left_alone(self):
        draft = _synthetic_spec("draft", verification=False)
        assert _duplicate_unit_ids([("one.md", draft), ("two.md", draft)]) == []

    def test_a_collision_with_a_shipped_spec_is_caught(self):
        problems = _duplicate_unit_ids([
            ("shipped.md", _synthetic_spec("shipped", verification=False)),
            ("approved.md", _synthetic_spec("approved", verification=False)),
        ])
        assert len(problems) == 1
        assert "`synthetic_unit`" in problems[0]

    def test_the_build_plan_template_teaches_the_canonical_entry(self):
        template = _spec_template(SPEC_COMMAND.read_text(encoding="utf-8"))
        assert template, (
            f"the spec template block in {SPEC_COMMAND.name} could not be found — has the "
            "four-backtick fence around it moved or changed width?"
        )
        build_plan = build_plan_section(template)
        assert build_plan is not None, (
            f"{SPEC_COMMAND.name}'s template no longer shows a `## Build Plan` section, so an "
            "author following it has nothing to copy."
        )
        entries = _unit_entries(build_plan)
        assert entries, (
            f"{SPEC_COMMAND.name}'s Build Plan template shows no unit entry at all."
        )
        for entry in entries:
            assert entry.opener.startswith("###"), (
                f"{SPEC_COMMAND.name}'s Build Plan template opens a unit with "
                f"`{entry.opener}`, which rule 7 refuses in an approved spec. Change both or "
                "neither."
            )
            assert _TITLE_AFTER_ID.match(entry.tail.lstrip("*").strip()), (
                f"{SPEC_COMMAND.name}'s Build Plan template shows no one-line outcome after "
                f"`{entry.unit_id}`, which rule 7 demands."
            )
            assert _CRITERION.search(entry.body), (
                f"{SPEC_COMMAND.name}'s Build Plan template shows no `- [ ]` acceptance "
                f"criteria under `{entry.unit_id}`, which rule 7 demands of every unit."
            )
        assert "unique repo-wide" in build_plan, (
            f"{SPEC_COMMAND.name}'s Build Plan template no longer says a `unit_id` is unique "
            "repo-wide, but `_duplicate_unit_ids` enforces exactly that across the directory."
        )

    def test_forge_points_at_the_template_rather_than_restating_it(self):
        forge = FORGE_COMMAND.read_text(encoding="utf-8")
        assert "numbered list of\nunits" not in forge and "numbered list of units" not in forge, (
            f"{FORGE_COMMAND.name} still describes the Build Plan as a numbered list of units. "
            f"Point at the shape {SPEC_COMMAND.name}'s template defines instead of restating a "
            "format in its own words."
        )
        assert SPEC_COMMAND.name in forge, (
            f"{FORGE_COMMAND.name} no longer names {SPEC_COMMAND.name} as where the Build Plan "
            "entry shape is defined, so a reader following it has nowhere to look it up."
        )

    def test_no_doc_states_the_retired_uniqueness_rule(self):
        docs = sorted(
            [*SPECS_DIR.glob("*.md"), *(REPO_ROOT / ".claude" / "commands").glob("*.md"),
             *(REPO_ROOT / "studio" / "docs").glob("*.md"),
             REPO_ROOT / "README.md", REPO_ROOT / "CLAUDE.md"]
        )
        for doc in docs:
            stated = doc.read_text(encoding="utf-8").replace(
                f'"{_RETIRED_UNIQUENESS}"', ""
            )
            assert _RETIRED_UNIQUENESS not in stated, (
                f"{doc.relative_to(REPO_ROOT)} still states that a `unit_id` is "
                f"{_RETIRED_UNIQUENESS}. Ids have to be unique repo-wide: a commit subject "
                "carries no slug, so two specs planning the same id cannot be told apart."
            )


class TestSyntheticSpecs:
    def test_shipped_with_placeholders_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _SKELETON,
        )
        placeholders = [problem for problem in problems if _FILL in problem]
        assert len(placeholders) == 1
        assert "fill it in" in placeholders[0]
        assert "`status: approved`" in placeholders[0]

    def test_approved_with_missing_results_file_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "does not exist" in problems[0]

    def test_a_widened_verification_heading_is_still_gated(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec("approved", verification=True, heading="## Verification & Evidence"),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "does not exist" in problems[0]

    def test_unknown_status_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("Shipped", verification=True),
            "synthetic-eval-results.md", _SKELETON,
        )
        assert len(problems) == 1
        assert "`status: Shipped`" in problems[0]

    def test_approved_with_placeholders_passes(self):
        assert _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True),
            "synthetic-eval-results.md", _SKELETON,
        ) == []

    @pytest.mark.parametrize("status", sorted(_STATUSES))
    def test_spec_without_a_verification_section_is_ignored(self, status):
        assert _violations(
            "synthetic.md", _synthetic_spec(status, verification=False),
            "synthetic-eval-results.md", None,
        ) == []

    def test_shipped_and_filled_in_passes(self):
        assert _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _FILLED,
        ) == []

    def test_shipped_with_a_required_heading_deleted_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _MISSING_HEADING,
        )
        assert len(problems) == 1
        assert "no longer has '## What this doesn't prove'" in problems[0]
        assert "put the section back and answer it" in problems[0]
        assert "`status: approved`" in problems[0]

    def test_shipped_with_an_unanswered_section_fails(self):
        assert _FILL not in _HOLLOW
        problems = _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _HOLLOW,
        )
        assert len(problems) == 1
        assert "nothing under '## What this doesn't prove'" in problems[0]
        assert "was written by you" in problems[0]
        assert "write what you actually found" in problems[0]
        assert "`status: approved`" in problems[0]

    def test_an_answer_written_as_a_blockquote_passes(self):
        assert _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _ANSWER_AS_BLOCKQUOTE,
        ) == []

    def test_a_copied_criterion_written_as_a_blockquote_passes(self):
        assert _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True),
            "synthetic-eval-results.md", _CRITERION_AS_BLOCKQUOTE,
        ) == []

    @pytest.mark.parametrize(
        "impact, changed, named",
        [
            (None, None, "shipped_impact and shipped_changed"),
            (None, "It got faster.", "shipped_impact"),
            ("minor", None, "shipped_changed"),
        ],
    )
    def test_shipped_without_an_outcome_line_fails(self, impact, changed, named):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec("shipped", verification=True, impact=impact, changed=changed),
            "synthetic-eval-results.md", _FILLED,
        )
        assert len(problems) == 1
        assert f"has no {named}." in problems[0]
        assert "Fill them in" in problems[0]
        assert "`status: approved`" in problems[0]

    def test_shipped_with_an_impact_outside_the_vocabulary_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("shipped", verification=True, impact="huge"),
            "synthetic-eval-results.md", _FILLED,
        )
        assert len(problems) == 1
        assert "`shipped_impact: huge`" in problems[0]
        assert "none, minor, major" in problems[0]

    @pytest.mark.parametrize("status", ["draft", "approved"])
    @pytest.mark.parametrize(
        "impact, changed", [(None, None), ("huge", "It got faster.")],
    )
    def test_the_outcome_lines_are_not_demanded_before_shipped(self, status, impact, changed):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(status, verification=True, impact=impact, changed=changed),
            "synthetic-eval-results.md", _SKELETON,
        ) == []

    def test_approved_without_a_due_date_fails(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True, due=None),
            "synthetic-eval-results.md", _SKELETON,
        )
        assert len(problems) == 1
        assert f"no readable `{_DUE_FIELD}`" in problems[0]

    def test_a_due_date_nothing_can_parse_counts_as_missing(self):
        problems = _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True, due="next quarter"),
            "synthetic-eval-results.md", _SKELETON,
        )
        assert len(problems) == 1
        assert f"no readable `{_DUE_FIELD}`" in problems[0]

    def test_a_due_date_written_only_in_the_prose_does_not_satisfy_the_rule(self):
        spec_naming_the_field_in_its_body = (
            _synthetic_spec("approved", verification=True, due=None)
            + f"\n## Notes\n\nWhen you approve one of these, set `{_DUE_FIELD}: {_FUTURE_DUE}`:\n"
            + f"\n```\n---\nstatus: approved\n{_DUE_FIELD}: {_FUTURE_DUE}\n---\n```\n"
        )
        problems = _violations(
            "synthetic.md", spec_naming_the_field_in_its_body,
            "synthetic-eval-results.md", _SKELETON,
        )
        assert len(problems) == 1
        assert f"no readable `{_DUE_FIELD}`" in problems[0]

    def test_a_due_date_with_a_trailing_comment_still_reads_as_a_date(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=True, due=f"{_FUTURE_DUE}   # 30 days from approval",
            ),
            "synthetic-eval-results.md", _SKELETON,
        ) == []

    def test_approved_past_its_due_date_fails(self):
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        problems = _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True, due=yesterday),
            "synthetic-eval-results.md", _SKELETON,
        )
        assert len(problems) == 1
        assert f"`{_DUE_FIELD}: {yesterday}`" in problems[0]
        assert "fill in synthetic-eval-results.md" in problems[0]
        assert "move the date" in problems[0]
        assert "/sprint-review" in problems[0]
        assert "status: shipped" not in problems[0]

    def test_the_deadline_fires_even_when_the_evidence_is_filled_in(self):
        assert _FILL not in _FILLED
        yesterday = (date.today() - timedelta(days=1)).isoformat()
        problems = _violations(
            "synthetic.md", _synthetic_spec("approved", verification=True, due=yesterday),
            "synthetic-eval-results.md", _FILLED,
        )
        assert len(problems) == 1
        assert f"`{_DUE_FIELD}: {yesterday}`" in problems[0]

    def test_a_spec_promising_no_evidence_needs_no_deadline(self):
        assert _violations(
            "synthetic.md", _synthetic_spec("approved", verification=False, due=None),
            "synthetic-eval-results.md", None,
        ) == []

    @pytest.mark.parametrize("status", ["draft", "shipped"])
    def test_the_deadline_is_demanded_only_at_approved(self, status):
        assert _violations(
            "synthetic.md", _synthetic_spec(status, verification=True, due=None),
            "synthetic-eval-results.md", _FILLED,
        ) == []

    def test_approved_with_a_build_plan_holding_no_units_fails(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan="## Build Plan\n\nWe will build it in roughly three goes.\n",
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "specs/synthetic.md" in problems[0]
        assert "nothing in it opens a unit" in problems[0]

    @pytest.mark.parametrize("heading", [
        "### `ghost_unit` — the number was forgotten",
        "### 2. ghost_unit — the backticks were forgotten",
        "### **2. `ghost_unit`** — the whole heading was bolded",
        "### **`ghost_unit`** — bolded whole, and the number forgotten",
    ])
    def test_approved_with_a_malformed_unit_heading_beside_a_good_one_fails(self, heading):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `synthetic_unit` — it becomes usable\n\n"
                    "- [ ] The synthetic thing happens.\n\n"
                    f"{heading}\n\n"
                    "- [ ] The ghost happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "specs/synthetic.md" in problems[0]
        assert heading in problems[0]
        assert "cannot be parsed as one" in problems[0]

    def test_a_plan_whose_only_unit_is_malformed_names_the_heading(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### `ghost_unit` — the number was forgotten\n\n"
                    "- [ ] The ghost happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "cannot be parsed as one" in problems[0]
        assert "nothing in it opens a unit" not in problems[0]

    def test_a_third_level_heading_that_is_not_a_unit_stays_legal(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `synthetic_unit` — it becomes usable\n\n"
                    "- [ ] The synthetic thing happens.\n\n"
                    "### Tests\n\n"
                    "Run the suite.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        ) == []

    def test_a_third_level_heading_quoting_a_filename_stays_legal(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `synthetic_unit` — it becomes usable\n\n"
                    "- [ ] The synthetic thing happens.\n\n"
                    "### Tests for `stats.py`\n\n"
                    "Run the suite.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        ) == []

    def test_approved_with_a_unit_written_as_a_list_item_fails(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "1. **`synthetic_unit` — the synthetic thing becomes usable.** What gets "
                    "built.\n"
                    "   - **Acceptance criteria:**\n"
                    "     - [ ] The synthetic thing happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "specs/synthetic.md" in problems[0]
        assert "instead of a heading" in problems[0]

    @pytest.mark.parametrize("unit_id", ["Synthetic_Unit", "synthetic-unit", "ui", "3_units"])
    def test_approved_with_an_id_outside_snake_case_fails(self, unit_id):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    f"## Build Plan\n\n### 1. `{unit_id}` — it becomes usable\n\n"
                    "- [ ] It happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert f"`{unit_id}`" in problems[0]
        assert "snake_case" in problems[0]

    def test_approved_with_a_unit_carrying_no_outcome_fails(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan="## Build Plan\n\n### 1. `synthetic_unit`\n\n- [ ] It happens.\n",
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "`— <one-line outcome>`" in problems[0]

    @pytest.mark.parametrize("separator", ["-", "–"])
    def test_a_unit_titled_after_the_wrong_dash_is_told_which_dash(self, separator):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    f"## Build Plan\n\n### 1. `synthetic_unit` {separator} it becomes usable\n\n"
                    "- [ ] It happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "em dash" in problems[0]

    def test_approved_with_a_unit_holding_no_criteria_fails(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n### 1. `synthetic_unit` — it becomes usable\n\n"
                    "What gets built: the files, the behavior, the tests.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "no `- [ ]` acceptance" in problems[0]
        assert "write the checkable statements" in problems[0]
        assert "**Dropped:**" in problems[0]

    def test_a_unit_dropped_on_purpose_needs_no_criteria(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n### 1. `synthetic_unit` — it becomes usable\n\n"
                    "- **Dropped:** 2026-09-16 — superseded by `other_unit`.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        ) == []

    @pytest.mark.parametrize(
        "dropped_line, why",
        [
            ("- **Dropped:** superseded by `other_unit`.", "no date"),
            ("- **Dropped:** 2026-09-16", "no reason"),
            ("- **Dropped:** 2026-09-16 —", "an empty reason"),
        ],
    )
    def test_a_dropped_line_missing_a_date_or_a_reason_is_not_a_drop(self, dropped_line, why):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n### 1. `synthetic_unit` — it becomes usable\n\n"
                    f"{dropped_line}\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1, f"a Dropped line with {why} was accepted as a drop"
        assert "no `- [ ]` acceptance" in problems[0]

    @pytest.mark.parametrize(
        "criteria",
        [
            "**Acceptance criteria:**\n- [ ] The synthetic thing happens.",
            "- **Acceptance criteria:**\n  - [ ] The synthetic thing happens.",
        ],
        ids=["flush-left", "indented"],
    )
    def test_both_acceptance_criteria_indentations_pass(self, criteria):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    f"## Build Plan\n\n### 1. `synthetic_unit` — it becomes usable\n\n"
                    f"{criteria}\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        ) == []

    def test_a_spec_with_no_build_plan_at_all_is_left_alone(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec("approved", verification=False, build_plan=None),
            "synthetic-eval-results.md", None,
        ) == []

    @pytest.mark.parametrize("status", ["draft", "shipped"])
    def test_the_build_plan_shape_is_demanded_only_at_approved(self, status):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                status, verification=False,
                build_plan="## Build Plan\n\n1. Build it.\n",
            ),
            "synthetic-eval-results.md", None,
        ) == []

    def test_a_fenced_example_before_the_real_plan_is_not_the_plan(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## How It Works\n\n"
                "Every unit is written like this:\n\n"
                "```markdown\n"
                "## Build Plan\n\n"
                "### 1. `unit_id` — x\n"
                "```\n\n"
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert build_plan is not None
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]
        assert _violations(
            "synthetic.md", spec, "synthetic-eval-results.md", None,
        ) == []

    def test_a_fenced_example_inside_the_plan_is_not_part_of_it(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "Write each entry like this:\n\n"
                "```markdown\n"
                "## Anything\n"
                "### 1. `ghost_unit` — x\n"
                "```\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert build_plan is not None
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]

    def test_a_unit_entry_stops_at_the_next_third_level_heading(self):
        problems = _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `synthetic_unit` — it becomes usable\n\n"
                    "What gets built: the files, the behavior, the tests.\n\n"
                    "### Notes on sequencing\n\n"
                    "- [ ] This is a note to ourselves, not a criterion.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        )
        assert len(problems) == 1
        assert "`synthetic_unit` unit has no `- [ ]` acceptance" in problems[0]

    def test_a_deeper_sub_heading_inside_a_unit_does_not_end_it(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `synthetic_unit` — it becomes usable\n\n"
                    "#### What gets built\n\n"
                    "The files, the behavior, the tests.\n\n"
                    "**Acceptance criteria:**\n"
                    "- [ ] The synthetic thing happens.\n"
                ),
            ),
            "synthetic-eval-results.md", None,
        ) == []

    def test_the_last_unfenced_build_plan_heading_wins(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `superseded_unit` — the plan as it stood before the rewrite\n\n"
                "- [ ] It happened.\n\n"
                "## Revised after the second debate\n\n"
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert build_plan is not None
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]

    def test_a_suffixed_build_plan_heading_is_not_the_build_plan(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n\n"
                "## Build Plan (as originally proposed, kept for the record)\n\n"
                "### 1. `old_unit` — what we thought we were building\n\n"
                "- [ ] It happened.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert build_plan is not None
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]
        assert near_miss_build_plan_headings(spec) == []
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []

    @pytest.mark.parametrize("heading", [
        "## Build Plan (revised after review)",
        "## Build Plan — second attempt",
        "## Build plan",
        "## BUILD PLAN",
        "##  Build Plan",
        "### Build Plan",
    ])
    def test_approved_with_only_a_near_miss_build_plan_heading_fails(self, heading):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                f"{heading}\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        assert build_plan_section(spec) is None
        problems = _violations("synthetic.md", spec, "synthetic-eval-results.md", None)
        assert len(problems) == 1
        assert "specs/synthetic.md" in problems[0]
        assert heading.strip() in problems[0]
        assert "exactly `## Build Plan`" in problems[0]

    def test_a_section_about_planning_is_not_a_near_miss_build_plan_heading(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan="## Build Planning notes\n\nWe will write the plan after the spike.\n",
        )
        assert near_miss_build_plan_headings(spec) == []
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []

    def test_a_four_space_indented_build_plan_heading_is_not_a_near_miss(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Notes\n\n"
                "The plan's heading has to read exactly:\n\n"
                "    ## Build Plan\n\n"
                "and every unit under it opens with a level-3 heading.\n"
            ),
        )
        assert near_miss_build_plan_headings(spec) == []
        assert indistinguishable_build_plan_headings(spec) == []
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []

    @pytest.mark.parametrize("pad", [" ", "  ", "   "])
    def test_a_slightly_indented_build_plan_heading_is_still_refused(self, pad):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                f"{pad}## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        assert build_plan_section(spec) is None
        assert near_miss_build_plan_headings(spec) == [f"{pad}## Build Plan"]
        problems = _violations("synthetic.md", spec, "synthetic-eval-results.md", None)
        assert len(problems) == 1
        assert f"`{pad}## Build Plan`" in problems[0]
        assert "no indentation" in problems[0]

    @pytest.mark.parametrize("twin", [
        "##  Build Plan", "## Build plan", "## BUILD PLAN", " ## Build Plan",
    ])
    def test_an_unlabelled_second_build_plan_heading_is_refused_beside_the_real_one(
        self, twin,
    ):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `old_unit` — the plan as it stood before the rewrite\n\n"
                "- [ ] It happened.\n\n"
                f"{twin}\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["old_unit"]
        assert near_miss_build_plan_headings(spec) == []
        problems = _violations("synthetic.md", spec, "synthetic-eval-results.md", None)
        assert len(problems) == 1
        assert twin.strip() in problems[0]
        assert "the case, the spacing or the heading level" in problems[0]

    def test_a_third_level_build_plan_heading_above_the_real_one_is_refused(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "### Build Plan\n\n"
                "### 1. `ghost_unit` — the plan as it stood before the rewrite\n\n"
                "- [ ] It happened.\n\n"
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n"
            ),
        )
        assert [entry.unit_id for entry in _unit_entries(build_plan_section(spec))] == [
            "synthetic_unit"
        ]
        assert near_miss_build_plan_headings(spec) == []
        problems = _violations("synthetic.md", spec, "synthetic-eval-results.md", None)
        assert len(problems) == 1
        assert "`### Build Plan`" in problems[0]
        assert "the case, the spacing or the heading level" in problems[0]

    def test_a_frontmatter_comment_is_not_a_build_plan_heading(self):
        spec = _synthetic_spec("approved", verification=False).replace(
            "status: approved", "# Build Plan\nstatus: approved",
        )
        assert indistinguishable_build_plan_headings(spec) == []
        assert near_miss_build_plan_headings(spec) == []
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []

    def test_a_labelled_second_build_plan_heading_is_still_not_a_defect(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n\n"
                "## Build Plan (as originally proposed, kept for the record)\n\n"
                "### 1. `old_unit` — what we thought we were building\n\n"
                "- [ ] It happened.\n"
            ),
        )
        assert indistinguishable_build_plan_headings(spec) == []
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []

    def test_a_third_level_near_miss_section_stops_at_its_own_level(self):
        shipped = _synthetic_spec(
            "shipped", verification=False,
            build_plan=(
                "### Build Plan\n\n"
                "### 1. `real_unit` — it becomes usable\n\n"
                "- [ ] It happens.\n\n"
                "### Appendix\n\n"
                "An example of the shape, for reference:\n\n"
                "### 2. `synthetic_unit` — what an entry looks like\n\n"
                "- [ ] Never built.\n"
            ),
        )
        section = near_miss_build_plan_section(shipped)
        assert section is not None
        assert [entry.unit_id for entry in _unit_entries(section)] == ["real_unit"]
        assert _duplicate_unit_ids([
            ("shipped.md", shipped),
            ("approved.md", _synthetic_spec("approved", verification=False)),
        ]) == []

    @pytest.mark.parametrize("following", [
        "## `stats.py` — what changes",
        "## 1. Background",
    ])
    def test_a_level_two_heading_shaped_like_a_unit_still_ends_the_plan(self, following):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n\n"
                f"{following}\n\n"
                "An example of the shape, for reference:\n\n"
                "### 2. `appendix_example` — what an entry looks like\n\n"
                "- [ ] Never built.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]
        assert _violations("synthetic.md", spec, "synthetic-eval-results.md", None) == []
        assert _duplicate_unit_ids([
            ("synthetic.md", spec),
            ("appendix.md", _synthetic_spec(
                "approved", verification=False,
                build_plan=(
                    "## Build Plan\n\n"
                    "### 1. `appendix_example` — it becomes usable\n\n"
                    "- [ ] It happens.\n"
                ),
            )),
        ]) == []

    def test_a_near_miss_heading_still_hands_its_ids_to_the_collision_check(self):
        renamed = _synthetic_spec(
            "shipped", verification=False,
            build_plan=(
                "## Build Plan (as we shipped it)\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] It happens.\n"
            ),
        )
        assert build_plan_section(renamed) is None
        assert near_miss_build_plan_section(renamed) is not None
        problems = _duplicate_unit_ids([
            ("shipped.md", renamed),
            ("approved.md", _synthetic_spec("approved", verification=False)),
        ])
        assert len(problems) == 1
        assert "`synthetic_unit`" in problems[0]

    def test_the_section_stops_at_the_next_heading(self):
        spec = _synthetic_spec(
            "approved", verification=False,
            build_plan=(
                "## Build Plan\n\n"
                "### 1. `synthetic_unit` — it becomes usable\n\n"
                "- [ ] The synthetic thing happens.\n\n"
                "## Appendix\n\n"
                "### 1. `ghost_unit` — an example of what we are not building\n\n"
                "- [ ] Never.\n"
            ),
        )
        build_plan = build_plan_section(spec)
        assert build_plan is not None
        assert [entry.unit_id for entry in _unit_entries(build_plan)] == ["synthetic_unit"]
        assert "ghost_unit" not in build_plan

    def test_a_four_backtick_fence_is_not_closed_by_a_three_backtick_one(self):
        stripped = strip_fenced_blocks(
            "before\n````markdown\n## Build Plan\n```mermaid\nflowchart TD\n```\n"
            "### 1. `unit_id` — x\n````\nafter\n"
        )
        assert [line for line in stripped.splitlines() if line] == ["before", "after"]

    def test_an_impact_of_none_is_a_legitimate_answer(self):
        assert _violations(
            "synthetic.md",
            _synthetic_spec("shipped", verification=True, impact="none"),
            "synthetic-eval-results.md", _FILLED,
        ) == []
