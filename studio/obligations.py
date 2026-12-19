from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import TYPE_CHECKING, List, Optional, Sequence, Tuple

if TYPE_CHECKING:
    from stats import PlannedUnit, UnitLedger

UNBUILT_UNIT = "unbuilt_unit"
STALE_STATUS = "stale_status"
EVIDENCE_FOLLOW_UP = "evidence_follow_up"
EVIDENCE_OVERDUE = "evidence_overdue"

RANK = (STALE_STATUS, EVIDENCE_FOLLOW_UP, EVIDENCE_OVERDUE, UNBUILT_UNIT)

EVIDENCE_SUFFIX = "-eval-results.md"
EVIDENCE_PLACEHOLDER = "FILL_ME"

_KIND_HEADINGS = {
    STALE_STATUS: "Finished but still `approved` — waiting for /motora:sprint-review",
    EVIDENCE_FOLLOW_UP: "Evidence needs follow-up",
    EVIDENCE_OVERDUE: "Evidence overdue — the results file is still blank",
    UNBUILT_UNIT: "Planned and never built",
}


@dataclass(frozen=True)
class Obligation:
    kind: str
    subject: str
    spec_file: str
    detail: str
    command: str
    silence: str
    units_off_default_branch: Optional[Tuple[str, ...]] = None


class Evidence(Enum):
    BLANK = "blank"
    PASSED = "criterion met"
    FAILED = "criterion not met"
    INCONCLUSIVE = "inconclusive"
    UNCLEAR = "unclear"


_EVIDENCE_ACTIONS = {
    Evidence.FAILED: "shows the measurement failed — revise the spec or rerun the evaluation",
    Evidence.INCONCLUSIVE: "is inconclusive — resolve the uncertainty",
    Evidence.UNCLEAR: "has no clear verdict — clarify the declaration under `## Verdict`",
}


@dataclass(frozen=True)
class SpecView:
    slug: str
    spec_file: str
    status: str
    promises_evidence: bool
    verification_due: str
    evidence: Evidence
    units: Tuple["PlannedUnit", ...]


def evidence_file_for(spec_file: str) -> str:
    stem = spec_file[: -len(".md")] if spec_file.endswith(".md") else spec_file
    return stem + EVIDENCE_SUFFIX


def derive(
    specs: Sequence[SpecView],
    ledger: "UnitLedger",
    *,
    today: date,
    merged_ids: Optional[set] = None,
) -> List[Obligation]:
    if not ledger.built_known:
        return []

    obligations = [_unbuilt_unit(unit) for unit in ledger.unbuilt]

    still_owed = {_key(unit) for unit in ledger.unbuilt + ledger.escalated}
    dropped = {_key(unit) for unit in ledger.dropped}

    for spec in specs:
        if spec.status != "approved":
            continue
        follow_up = _completed_spec(spec, still_owed, dropped, merged_ids)
        if follow_up is not None:
            obligations.append(follow_up)
        overdue = _evidence_overdue(spec, today)
        if overdue is not None:
            obligations.append(overdue)

    return sorted(
        obligations,
        key=lambda owed: (RANK.index(owed.kind), owed.spec_file, owed.subject),
    )


def format_queue(obligations: Sequence[Obligation]) -> List[str]:
    lines: List[str] = []
    current_kind = None
    for obligation in obligations:
        if obligation.kind != current_kind:
            current_kind = obligation.kind
            same_kind = sum(1 for owed in obligations if owed.kind == current_kind)
            lines.append(f"  {_KIND_HEADINGS[current_kind]}: {same_kind}")
        lines.append(f"    {obligation.detail}")
        if obligation.command:
            lines.append(f"      Run: {obligation.command}")
        if obligation.silence:
            lines.append(f"      Or close it on purpose: {obligation.silence}")
    return lines


def _key(unit: "PlannedUnit") -> Tuple[str, str]:
    return (unit.spec_file, unit.unit_id)


def _unbuilt_unit(unit: "PlannedUnit") -> Obligation:
    outcome = f' — "{unit.title}"' if unit.title else ""
    return Obligation(
        kind=UNBUILT_UNIT,
        subject=unit.unit_id,
        spec_file=unit.spec_file,
        detail=(
            f"`{unit.unit_id}`, planned by `{unit.slug}` in {unit.spec_file}, is not in any "
            f"commit{outcome}"
        ),
        command=f"/motora:forge --spec {unit.spec_file} --unit {unit.unit_id}",
        silence=(
            f"open a PR adding `- **Dropped:** YYYY-MM-DD — <reason>` under that unit's "
            f"heading in {unit.spec_file}, or `- **Built by hand:** <commit> — <reason>` "
            f"if it was built without /motora:forge"
        ),
    )


def _completed_spec(
    spec: SpecView,
    still_owed: set,
    dropped: set,
    merged_ids: Optional[set],
) -> Optional[Obligation]:
    if not spec.units:
        return None
    if any(_key(unit) in still_owed for unit in spec.units):
        return None
    if all(_key(unit) in dropped for unit in spec.units):
        return None
    if spec.promises_evidence:
        if spec.evidence is Evidence.BLANK:
            return None
        if spec.evidence is not Evidence.PASSED:
            return Obligation(
                kind=EVIDENCE_FOLLOW_UP,
                subject=spec.slug,
                spec_file=spec.spec_file,
                detail=(f"Evidence for `{spec.slug}` ({evidence_file_for(spec.spec_file)}) "
                        f"{_EVIDENCE_ACTIONS[spec.evidence]}"),
                command="",
                silence="",
            )
    units_off_default_branch = None
    if merged_ids is not None:
        units_off_default_branch = tuple(
            unit.unit_id for unit in spec.units
            if _key(unit) not in dropped and unit.unit_id not in merged_ids
        )
    return Obligation(
        kind=STALE_STATUS,
        subject=spec.slug,
        spec_file=spec.spec_file,
        detail=(
            f"every unit `{spec.slug}` plans in {spec.spec_file} is built or dropped and "
            f"nothing is waiting on evidence, but its frontmatter still says "
            f"`status: approved`. Leave the frontmatter alone: finished specs are reviewed "
            f"with the human and flipped together in one pull request"
        ),
        command="/motora:sprint-review",
        silence="",
        units_off_default_branch=units_off_default_branch,
    )


def _evidence_overdue(spec: SpecView, today: date) -> Optional[Obligation]:
    due = parse_due(spec.verification_due)
    if due is None or due > today or spec.evidence is not Evidence.BLANK:
        return None
    return Obligation(
        kind=EVIDENCE_OVERDUE,
        subject=spec.slug,
        spec_file=spec.spec_file,
        detail=(
            f"`{spec.slug}` promised evidence by {due.isoformat()} and "
            f"{evidence_file_for(spec.spec_file)} is still blank — fill it in, replacing "
            f"every `{EVIDENCE_PLACEHOLDER}`"
        ),
        command="",
        silence=(
            f"move `verification_due` in {spec.spec_file} past today, which is an edit "
            f"anyone reviewing the spec can see"
        ),
    )


def parse_due(raw_value: str) -> Optional[date]:
    date_token = raw_value.split("#", 1)[0].strip()
    try:
        return date.fromisoformat(date_token)
    except ValueError:
        return None
