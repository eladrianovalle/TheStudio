from __future__ import annotations

import re
import shlex
from datetime import date
from pathlib import Path
from typing import NamedTuple

from obligations import EVIDENCE_PLACEHOLDER, EVIDENCE_SUFFIX, parse_due
from stats import (
    DROPPED_LINE,
    UNIT_HEADING_SHAPE,
    VALID_IMPACT,
    build_plan_section,
    entry_title,
    indistinguishable_build_plan_headings,
    near_miss_build_plan_headings,
    near_miss_build_plan_section,
    parse_frontmatter,
)

STATUSES = {"draft", "approved", "shipped"}

DUE_FIELD = "verification_due"

REQUIRED_HEADINGS = (
    "## Pass criterion (written before the build)",
    "## What happened",
    "## What this doesn't prove",
    "## Verdict",
)

SKELETON_TITLE = "# <Feature> — Verification Results"

ENTRY_OPENER = re.compile(r"^(###\s+\d+\.|\d+\.)\s*\**\s*`([^`\n]+)`(.*)$")

INTENDED_UNIT_HEADING = re.compile(r"^###\s+" + UNIT_HEADING_SHAPE)

SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]{2,}$")

TITLE_AFTER_ID = re.compile(r"^—\s*\S")

THIRD_LEVEL_HEADING = re.compile(r"^ {0,3}###\s")

CRITERION = re.compile(r"^\s*-\s+\[[ xX]\]\s*\S", re.M)

CRITERION_BULLET = re.compile(r"^(\s*)[-*]\s+\[[ xX]\]\s+(\S.*)$")

LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")

OBSERVE_MARKER_TOKEN = re.compile(r"`[^`]*`|(\(observe:)")

OBSERVE_ARGUMENTS = re.compile(r"\s*`([^`]*)`\s*")

BACKTICK_SPAN = re.compile(r"`[^`]*`")

MISSING_FILE = "missing-file"
NO_BUILD_PLAN = "no-build-plan"
UNKNOWN_UNIT = "unknown-unit"
AMBIGUOUS_UNIT = "ambiguous-unit"
NO_CRITERIA = "no-criteria"
BAD_OBSERVE_MARKER = "bad-observe-marker"
UNRUNNABLE_UNIT_ID = "unrunnable-unit-id"

RUNNABLE_UNIT_ID = re.compile(r"[a-z0-9][a-z0-9_]*")


class UnitEntry(NamedTuple):
    opener: str
    unit_id: str
    tail: str
    body: str


class ResolvedUnit(NamedTuple):
    unit_id: str
    title: str
    acceptance_criteria: list[str]
    acceptance_captures: list[dict]


class UnitRefusal(ValueError):
    def __init__(self, reason: str, detail: str, unit_ids: list[str] | None = None):
        self.reason = reason
        if unit_ids is None:
            found = ""
        elif unit_ids:
            found = f" Unit ids found: {', '.join(unit_ids)}."
        else:
            found = " Unit ids found: none."
        super().__init__(f"{reason}: {detail}{found}")


def require_runnable_unit_id(unit_id: str, unit_ids: list[str] | None = None) -> None:
    if not RUNNABLE_UNIT_ID.fullmatch(unit_id):
        raise UnitRefusal(
            UNRUNNABLE_UNIT_ID,
            f"`{unit_id}` is not a unit id /motora:forge can run, because it names the branch, the record folder "
            "and the commits; it takes lower-case letters, digits and underscores, starting with a letter or digit.",
            unit_ids,
        )


class DuplicateUnitId(NamedTuple):
    first_spec_file: str
    problem: str


def unit_entries(build_plan: str) -> list[UnitEntry]:
    lines = build_plan.splitlines()
    openers = [
        (index, match)
        for index, line in enumerate(lines)
        if (match := ENTRY_OPENER.match(line))
    ]
    entries = []
    for position, (index, match) in enumerate(openers):
        limit = openers[position + 1][0] if position + 1 < len(openers) else len(lines)
        end = limit
        for offset in range(index + 1, limit):
            if THIRD_LEVEL_HEADING.match(lines[offset]):
                end = offset
                break
        entries.append(
            UnitEntry(
                opener=match.group(1),
                unit_id=match.group(2),
                tail=match.group(3),
                body="\n".join(lines[index + 1:end]),
            )
        )
    return entries


def criteria_in(entry_body: str) -> list[str]:
    criteria: list[str] = []
    current: list[str] = []
    dash_indent = 0
    for line in entry_body.splitlines():
        bullet = CRITERION_BULLET.match(line)
        if bullet:
            if current:
                criteria.append(" ".join(current))
            current = [bullet.group(2).strip()]
            dash_indent = len(bullet.group(1).expandtabs())
            continue
        expanded = line.expandtabs()
        indent = len(expanded) - len(expanded.lstrip())
        continues = line.strip() and indent > dash_indent and not LIST_ITEM.match(line)
        if current and continues:
            current.append(line.strip())
        elif current:
            criteria.append(" ".join(current))
            current = []
    if current:
        criteria.append(" ".join(current))
    return criteria


def observe_arguments(criterion: str) -> list[str] | None:
    openings = [match.end() for match in OBSERVE_MARKER_TOKEN.finditer(criterion) if match.group(1)]
    if not openings:
        return None
    marker = criterion[openings[-1]:].strip().removesuffix(".").rstrip()
    _, closing, tail = BACKTICK_SPAN.sub("``", marker).partition(")")
    if not closing:
        raise ValueError("its closing parenthesis is missing")
    if tail.strip(")"):
        return None
    quoted = OBSERVE_ARGUMENTS.fullmatch(marker.removesuffix(")"))
    if quoted is None:
        raise ValueError("its arguments have to sit in one pair of backticks, as in (observe: `title --seconds 3`)")
    try:
        arguments = shlex.split(quoted.group(1))
    except ValueError as error:
        raise ValueError(f"its arguments do not parse as shell words ({error})") from error
    if not arguments:
        raise ValueError("it names no arguments")
    return arguments


def acceptance_captures(criteria: list[str], unit_ids: list[str]) -> list[dict]:
    captures = []
    for criterion_index, criterion in enumerate(criteria, start=1):
        try:
            arguments = observe_arguments(criterion)
        except ValueError as problem:
            raise UnitRefusal(
                BAD_OBSERVE_MARKER,
                f"criterion {criterion_index} ends in an observe marker that cannot be read: {problem}. "
                f"The criterion: {criterion}",
                unit_ids,
            ) from problem
        if arguments is not None:
            captures.append({"criterion_index": criterion_index, "argv": arguments})
    return captures


def unit_criteria(spec_text: str, unit_id: str | None) -> ResolvedUnit:
    build_plan = build_plan_section(spec_text)
    if build_plan is None:
        near_misses = near_miss_build_plan_headings(spec_text)
        detail = "the spec has no `## Build Plan` heading."
        if near_misses:
            detail += f" The nearest heading is `{near_misses[0]}`; the heading has to read exactly `## Build Plan`."
        raise UnitRefusal(NO_BUILD_PLAN, detail)

    entries = unit_entries(build_plan)
    unit_ids = list(dict.fromkeys(entry.unit_id for entry in entries))
    matches = entries if unit_id is None else [entry for entry in entries if entry.unit_id == unit_id]
    if len(matches) != 1:
        reason = AMBIGUOUS_UNIT if matches else UNKNOWN_UNIT
        if unit_id is None:
            detail = f"the Build Plan plans {len(entries)} units and no unit id was given."
        elif matches:
            detail = f"`{unit_id}` opens {len(matches)} Build Plan entries."
        else:
            detail = f"no Build Plan entry carries `{unit_id}`."
        raise UnitRefusal(reason, detail, unit_ids)

    entry = matches[0]
    require_runnable_unit_id(entry.unit_id, unit_ids)
    criteria = criteria_in(entry.body)
    if not criteria:
        raise UnitRefusal(
            NO_CRITERIA, f"the `{entry.unit_id}` entry has no `- [ ]` acceptance criteria.", unit_ids,
        )
    return ResolvedUnit(entry.unit_id, entry_title(entry.tail), criteria, acceptance_captures(criteria, unit_ids))


def _unreadable_unit_headings(build_plan: str) -> list[str]:
    return [
        line.strip()
        for line in build_plan.splitlines()
        if INTENDED_UNIT_HEADING.match(line) and not ENTRY_OPENER.match(line)
    ]


def build_plan_problems(spec_file: str, spec_text: str) -> list[str]:
    build_plan = build_plan_section(spec_text)
    if build_plan is None:
        return [
            f"{spec_file} has no `## Build Plan` heading, but it does have "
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
            f"{spec_file} has a second heading that reads as `## Build Plan` but is not "
            f"it: `{heading}`. It says the same words with nothing appended — the difference "
            "is only the case, the spacing or the heading level — so nothing about it says "
            "this section is not the plan, while the readers match the exact heading and every "
            "unit under this one is invisible. Make it the exact heading and fold the two "
            "plans into one, or, if this one is superseded, label it so it says so."
            for heading in twins
        ]

    entries = unit_entries(build_plan)
    unreadable = _unreadable_unit_headings(build_plan)
    if not entries and not unreadable:
        return [
            f"{spec_file} is marked `status: approved` and has a `## Build Plan` "
            "section, but nothing in it opens a unit. Every unit starts with a heading like "
            "``### 1. `some_unit_id` — one-line usable outcome``; the /motora:spec Build Plan "
            "template shows the whole shape. A plan with no readable units is a plan nothing "
            "can follow up on."
        ]

    problems: list[str] = [
        f"{spec_file} has a Build Plan heading that reads as a unit but cannot be "
        f"parsed as one: `{heading}`. Write it as ``### N. `some_unit_id` — one-line usable "
        "outcome``: the ordinal and the backticks around the id are both required, and a "
        "heading missing either is invisible to everything that reads the plan — the ledger, "
        "`/motora:forge --unit`, and the id-collision check alike."
        for heading in unreadable
    ]
    for entry in entries:
        if not entry.opener.startswith("###"):
            problems.append(
                f"{spec_file} opens the `{entry.unit_id}` unit with "
                f"`{entry.opener}` instead of a heading. Write it as "
                f"``### N. `{entry.unit_id}` — one-line usable outcome``: a heading bounds the "
                "entry at the next `###`, so a nested list inside a unit can never be read as "
                "another unit."
            )
        if not SNAKE_CASE.match(entry.unit_id):
            problems.append(
                f"{spec_file} plans a unit whose id is `{entry.unit_id}`, which is not "
                "snake_case (lower-case letters, digits and underscores, starting with a "
                "letter, at least three characters). The id is what `/motora:forge --spec <slug> "
                "--unit <id>` takes and what the commit subject records, so an id outside that "
                "shape cannot be matched back to the work."
            )
        if not TITLE_AFTER_ID.match(entry.tail.lstrip("*").strip()):
            problems.append(
                f"{spec_file}'s `{entry.unit_id}` unit has no `— <one-line outcome>` "
                "after its id. Write an em dash — not a hyphen and not an en dash — and then "
                "what someone can do once this is built, straight after the backticked id: "
                "that sentence is what a session brief prints when it names the unit, and an "
                "id on its own says nothing to whoever reads it next."
            )
        if not CRITERION.search(entry.body) and not DROPPED_LINE.search(entry.body):
            problems.append(
                f"{spec_file}'s `{entry.unit_id}` unit has no `- [ ]` acceptance "
                "criteria. Either write the checkable statements the /motora:forge editor grades the "
                "built unit against, or, if the unit was dropped on purpose, close it with "
                "`- **Dropped:** YYYY-MM-DD — <reason>` inside the entry. Both the date and "
                "the reason are required; a bare 'dropped' stops the nag without deciding "
                "anything."
            )
    return problems


def duplicate_unit_ids(specs: list[tuple[str, str]]) -> list[DuplicateUnitId]:
    planned: dict[str, list[str]] = {}
    approved: set[str] = set()
    for spec_file, spec_text in specs:
        if parse_frontmatter(spec_text).get("status") == "approved":
            approved.add(spec_file)
        build_plan = build_plan_section(spec_text) or near_miss_build_plan_section(spec_text)
        if build_plan is None:
            continue
        for entry in unit_entries(build_plan):
            planned.setdefault(entry.unit_id, []).append(spec_file)

    duplicates = []
    for unit_id, spec_files in sorted(planned.items()):
        owners = sorted(set(spec_files))
        if not approved.intersection(owners):
            continue
        if len(owners) > 1:
            duplicates.append(DuplicateUnitId(
                owners[0],
                f"`{unit_id}` is planned by more than one spec: {', '.join(owners)}. A commit "
                "subject carries no slug, so building it once would read as building both. "
                "Rename it in whichever spec has not been built against yet.",
            ))
        elif len(spec_files) > 1:
            duplicates.append(DuplicateUnitId(
                owners[0],
                f"`{unit_id}` is planned {len(spec_files)} times inside {owners[0]}. "
                "`/motora:forge --spec <slug> --unit <id>` is a direct lookup on the id and cannot "
                "tell the two entries apart, so one of them would be built twice and the other "
                "never. Rename one.",
            ))
    return duplicates


def spec_files(specs_dir: Path) -> list[Path]:
    return sorted(
        path for path in specs_dir.glob("*.md") if not path.name.endswith(EVIDENCE_SUFFIX)
    )


def has_verification_section(spec_text: str) -> bool:
    return any(line.startswith("## Verification") for line in spec_text.splitlines())


def _section_of_first_fill(results_text: str) -> str:
    heading = "(no heading)"
    for line in results_text.splitlines():
        if line.startswith("##"):
            heading = line.strip()
        if EVIDENCE_PLACEHOLDER in line:
            return heading
    return heading


def skeleton_block(command_text: str) -> list[str]:
    lines = [line.strip() for line in command_text.splitlines()]
    if SKELETON_TITLE not in lines:
        return []
    block: list[str] = []
    for line in lines[lines.index(SKELETON_TITLE):]:
        if line.startswith("```"):
            break
        block.append(line)
    return block


def printed_lines(skeleton_lines: list[str]) -> frozenset[str]:
    printed: set[str] = set()
    in_section = False
    for line in skeleton_lines:
        if line.startswith("#"):
            in_section = line.startswith("## ")
            continue
        if in_section and line:
            printed.add(line)
    return frozenset(printed)


def preamble_rules(skeleton_lines: list[str]) -> str:
    preamble: list[str] = []
    for line in skeleton_lines[1:]:
        if line.startswith("## "):
            break
        preamble.append(line)
    paragraphs = "\n".join(preamble).strip().split("\n\n")
    return paragraphs[-1].strip() if paragraphs else ""


def section_body(results_text: str, heading: str) -> str | None:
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


def _own_words(body: str, skeleton_printed_lines: frozenset[str]) -> bool:
    return any(
        line.strip() and line.strip() not in skeleton_printed_lines
        for line in body.splitlines()
    )


def violations(
    spec_file: str,
    spec_text: str,
    results_file: str,
    results_text: str | None,
    skeleton_printed_lines: frozenset[str] | None,
) -> list[str]:
    problems: list[str] = []
    frontmatter = parse_frontmatter(spec_text)
    status = frontmatter.get("status", "")
    promised_evidence = has_verification_section(spec_text)

    if status not in STATUSES:
        problems.append(
            f"{spec_file} has `status: {status or '(missing)'}`, which is not one of "
            f"{', '.join(sorted(STATUSES))}. An unrecognized status silently switches off "
            "the rest of this convention, so use one of the three."
        )

    if status == "approved" and not promised_evidence:
        problems.append(
            f"{spec_file} is marked `status: approved` but has no `## Verification` section. "
            "Passing tests show the code does what the build asked of it; they do not show the "
            "feature does its job where people use it, so every approved spec says how you "
            "would know.\n"
            "  Fix: add the section from /motora:spec's template, with a pass criterion, a "
            "`verification_due` date and a results file beside the spec, or set the spec back "
            "to `status: draft`.\n"
            "  See studio/commands/spec.md (`motora prompt spec` prints it)"
        )

    if promised_evidence and status in {"approved", "shipped"} and results_text is None:
        problems.append(
            f"{spec_file} has a `## Verification` section and is marked "
            f"`status: {status}`, but {results_file} does not exist. Create it from the "
            "skeleton in /motora:spec's approval step — empty, with the criterion copied over — so "
            "the shape of the answer is committed before the answer is known."
        )

    if promised_evidence and status == "shipped" and results_text is not None:
        remaining = results_text.count(EVIDENCE_PLACEHOLDER)
        if remaining:
            problems.append(
                f"{spec_file} is marked `status: shipped`, but {results_file} still has "
                f"{remaining} {EVIDENCE_PLACEHOLDER} placeholders — the first under "
                f"'{_section_of_first_fill(results_text)}'. A results file still at "
                f"{EVIDENCE_PLACEHOLDER} is not evidence. Either fill it in with what you "
                "actually observed, or set this spec back to `status: approved` and stop "
                "describing the feature as working."
            )

        for heading in REQUIRED_HEADINGS:
            body = section_body(results_text, heading)
            if body is None:
                problems.append(
                    f"{spec_file} is marked `status: shipped`, but {results_file} no longer "
                    f"has '{heading}'. These headings were written before the data existed so they "
                    "could not be dropped once the data turned out inconvenient. Either put the "
                    "section back and answer it, or set this spec back to `status: approved`."
                )
            elif skeleton_printed_lines is not None and not _own_words(
                body, skeleton_printed_lines
            ):
                problems.append(
                    f"{spec_file} is marked `status: shipped`, but nothing under '{heading}' "
                    f"in {results_file} was written by you — every line there is one /motora:spec's "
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
                f"{spec_file} is marked `status: shipped`, but its frontmatter has no "
                f"{missing}. Shipping is the claim that this feature landed; those two lines "
                "are the only record of what landing bought, and they are what `stats` reads. "
                "Fill them in — impact is one of none, minor, major, and changed is one line "
                "on what actually changed — or set this spec back to `status: approved`."
            )
        elif impact not in VALID_IMPACT:
            problems.append(
                f"{spec_file} has `shipped_impact: {impact}`, which is not one of "
                f"{', '.join(VALID_IMPACT)}. An unrecognized value is counted by nothing and "
                "read by no one, so pick the bucket that fits."
            )

    if promised_evidence and status == "approved":
        due = parse_due(frontmatter.get(DUE_FIELD, ""))
        if due is None:
            problems.append(
                f"{spec_file} has a `## Verification` section and is marked "
                f"`status: approved`, but its frontmatter has no readable `{DUE_FIELD}` "
                "date (write it as YYYY-MM-DD; 30 days out is the convention). Approving a "
                "spec that promised evidence means saying when you expect to have it. With "
                "no date there is no deadline, and this spec can sit here forever holding an "
                "empty results file while the feature is already in daily use."
            )
        elif date.today() > due:
            problems.append(
                f"{spec_file} is marked `status: approved` with "
                f"`{DUE_FIELD}: {due.isoformat()}`, and that date has passed. Two honest "
                f"ways out: fill in {results_file} with what you actually observed and run "
                "/motora:sprint-review, which flips finished specs with the human, or move the date to "
                "when you now expect the evidence. Moving the date is allowed and sometimes "
                "correct — the point is that it becomes a visible edit somebody can question, "
                "rather than silence nobody notices."
            )

    if status == "approved":
        problems += build_plan_problems(spec_file, spec_text)

    return problems


if __name__ == "__main__":
    import json
    import sys

    spec_text = Path(sys.argv[1]).read_text(encoding="utf-8")
    try:
        entries = unit_entries(build_plan_section(spec_text) or "")
        ids = [entry.unit_id for entry in entries] or [None]
        print(json.dumps([unit_criteria(spec_text, unit_id).unit_id for unit_id in ids]))
    except UnitRefusal as error:
        sys.exit(str(error))
