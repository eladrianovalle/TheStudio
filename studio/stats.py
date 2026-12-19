from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import PurePath
from statistics import median
from typing import Dict, Iterable, List, Optional, Sequence

from obligations import EVIDENCE_PLACEHOLDER, Evidence, Obligation, format_queue

VALID_IMPACT = ("none", "minor", "major")


def parse_frontmatter(text: str) -> Dict[str, str]:
    block = re.match(r"---\n(.*?)\n---", text, re.DOTALL)
    if not block:
        return {}
    fields: Dict[str, str] = {}
    for line in block.group(1).splitlines():
        key, separator, value = line.partition(":")
        if separator and key.strip():
            fields[key.strip()] = value.strip()
    return fields


_FENCE_LINE = re.compile(r"^\s*(`{3,})")
_EVIDENCE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")

_BUILD_PLAN_HEADING = "## Build Plan"

_HEADING_LINE = re.compile(r"^ {0,3}(#{1,6})\s")

UNIT_HEADING_SHAPE = r"\**(?:\d+\.|`[^`\n]+`)"

_UNIT_HEADING = re.compile(r"^ {0,3}#{3}\s+" + UNIT_HEADING_SHAPE)


def _collapsed(line: str) -> str:
    return " ".join(line.split()).casefold()


_NEAR_MISS_BUILD_PLAN_HEADING = re.compile(r"^#{2,}\s+build plan(?![a-z0-9])")

_UNLABELLED_BUILD_PLAN_HEADING = re.compile(r"^#{2,} build plan$")


def strip_fenced_blocks(text: str, *, fence: re.Pattern = _FENCE_LINE) -> str:
    kept = []
    open_fence = ""
    open_depth = 0
    for line in text.splitlines():
        marker = fence.match(line)
        if open_fence:
            closes = (
                marker
                and marker.group(1).startswith(open_fence)
                and line[:marker.start(1)].count(">") <= open_depth
                and not line[marker.end():].strip()
            )
            if closes:
                open_fence = ""
            kept.append("")
        elif marker:
            open_fence = marker.group(1)
            open_depth = line[:marker.start(1)].count(">")
            kept.append("")
        else:
            kept.append(line)
    return "\n".join(kept)


_VERDICT_LABEL = re.compile(
    r" {0,3}(criterion (?:not )?met|inconclusive)(?: as written)?"
    r"(?=$|[.,:;!]|\s*[-–—]\s)", re.IGNORECASE,
)


def parse_evidence(text: str) -> Evidence:
    if not text.strip() or EVIDENCE_PLACEHOLDER in text:
        return Evidence.BLANK

    declarations = set()
    in_verdict = False
    example_depth = None
    visible = strip_fenced_blocks(text, fence=_EVIDENCE_FENCE)
    visible = re.sub(r"<!--.*?(?:-->|$)", "", visible, flags=re.DOTALL)
    for line in visible.splitlines():
        heading = _HEADING_LINE.match(line)
        if heading:
            depth = len(heading.group(1))
            title = re.sub(r"\s+#+\s*$", "", line[heading.end():]).strip().casefold()
            if depth <= 2:
                in_verdict = depth == 2 and title == "verdict"
            if example_depth is None or depth <= example_depth:
                example_depth = depth if re.match(r"examples?\b", title) else None
            continue
        if not in_verdict or example_depth is not None:
            continue
        plain = line.replace("**", "").replace("__", "").rstrip()
        if not _VERDICT_LABEL.match(plain):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+(?:(?:or|and|but)\s+)?", plain, flags=re.I):
            if not _VERDICT_LABEL.match(sentence):
                continue
            sentence = re.sub(r"\b(?:for (?:example|instance)\b|examples?\s*:|e\.g\.)[^;]*",
                              "", sentence, flags=re.I)
            for clause in re.split(
                r"(?:[,:;]\s+|\s*[-–—]\s+)(?:(?:or|and|but)\s+)?|\s+or\s+",
                sentence, flags=re.I,
            ):
                declaration = _VERDICT_LABEL.match(clause)
                if declaration:
                    declarations.add(Evidence(declaration.group(1).lower()))
    return declarations.pop() if len(declarations) == 1 else Evidence.UNCLEAR


def build_plan_section(spec_text: str) -> str | None:
    lines = strip_fenced_blocks(spec_text).splitlines()
    headings = [
        index for index, line in enumerate(lines) if line.rstrip() == _BUILD_PLAN_HEADING
    ]
    if not headings:
        return None
    return _section_from(lines, headings[-1])


def _section_from(lines: List[str], start: int) -> str:
    depth = len(_HEADING_LINE.match(lines[start]).group(1))
    section = [lines[start]]
    for line in lines[start + 1:]:
        heading = _HEADING_LINE.match(line)
        if heading and len(heading.group(1)) <= depth and not _UNIT_HEADING.match(line):
            break
        section.append(line)
    return "\n".join(section)


def _near_miss_headings(lines: List[str]) -> List[int]:
    if any(line.rstrip() == _BUILD_PLAN_HEADING for line in lines):
        return []
    return [
        index
        for index, line in enumerate(lines)
        if _HEADING_LINE.match(line)
        and _NEAR_MISS_BUILD_PLAN_HEADING.match(_collapsed(line))
    ]


def near_miss_build_plan_headings(spec_text: str) -> List[str]:
    lines = strip_fenced_blocks(spec_text).splitlines()
    return [lines[index].rstrip() for index in _near_miss_headings(lines)]


def indistinguishable_build_plan_headings(spec_text: str) -> List[str]:
    lines = strip_fenced_blocks(spec_text).splitlines()
    return [
        line.rstrip()
        for line in lines
        if line.rstrip() != _BUILD_PLAN_HEADING
        and _HEADING_LINE.match(line)
        and _UNLABELLED_BUILD_PLAN_HEADING.match(_collapsed(line))
    ]


def near_miss_build_plan_section(spec_text: str) -> str | None:
    lines = strip_fenced_blocks(spec_text).splitlines()
    headings = _near_miss_headings(lines)
    if not headings:
        return None
    return _section_from(lines, headings[-1])


UNIT_OPENER = re.compile(r"^(?:###\s+\d+\.|\d+\.)\s*\**\s*`([a-z][a-z0-9_]{2,})`(.*)$", re.M)

_ENTRY_BOUNDARY = re.compile(r"^ {0,3}#{1,3}\s")

DROPPED_LINE = re.compile(
    r"^\s*-\s+\*\*Dropped:\*\*\s+(\d{4}-\d{2}-\d{2})\s+(?:—|--|-)\s+(\S.+)$", re.M
)

BUILT_BY_HAND_LINE = re.compile(
    r"^[ \t]*-[ \t]+\*\*Built by hand:\*\*[ \t]+([0-9a-f]{7,40})[ \t]+(?:—|--|-)[ \t]+(\S.+)$", re.M
)

_LOOP_COMMIT = re.compile(
    r"^\s*(?:[*+-]\s+)?(writer|editor)(\(stuck\))?:\s+([a-z][a-z0-9_]{2,})\b", re.M
)

_BACKTICKED_ID = re.compile(r"`([a-z][a-z0-9_]{2,})`")

_TITLE_LEAD = re.compile(r"^\**\s*(?:—|–|--|-)?\s*")


@dataclass(frozen=True)
class PlannedUnit:
    slug: str
    unit_id: str
    title: str
    dropped_on: str
    dropped_reason: str
    spec_file: str
    built_by_hand: str = ""


@dataclass(frozen=True)
class UnitLedger:
    unbuilt: tuple[PlannedUnit, ...]
    escalated: tuple[PlannedUnit, ...]
    dropped: tuple[PlannedUnit, ...]
    unplanned: tuple[str, ...]
    built_known: bool = True


def entry_title(tail: str) -> str:
    return _TITLE_LEAD.sub("", tail.strip()).strip().strip("*").strip()


def parse_build_plan(spec_text: str, slug: str, spec_file: str) -> List[PlannedUnit]:
    section = build_plan_section(spec_text)
    if section is None:
        return []

    lines = section.splitlines()
    openers = [
        (index, match)
        for index, line in enumerate(lines)
        if (match := UNIT_OPENER.match(line))
    ]

    units: List[PlannedUnit] = []
    for position, (index, match) in enumerate(openers):
        limit = openers[position + 1][0] if position + 1 < len(openers) else len(lines)
        end = limit
        for offset in range(index + 1, limit):
            if _ENTRY_BOUNDARY.match(lines[offset]):
                end = offset
                break
        entry = "\n".join(lines[index + 1:end])
        dropped = DROPPED_LINE.search(entry)
        built_by_hand = BUILT_BY_HAND_LINE.search(entry)
        units.append(
            PlannedUnit(
                slug=slug,
                unit_id=match.group(1),
                title=entry_title(match.group(2)),
                dropped_on=dropped.group(1) if dropped else "",
                dropped_reason=dropped.group(2).strip() if dropped else "",
                spec_file=spec_file,
                built_by_hand=built_by_hand.group(1) if built_by_hand else "",
            )
        )
    return units


def built_unit_ids(git_log_text: str) -> tuple[set[str], set[str]]:
    built: set[str] = set()
    escalated: set[str] = set()
    for match in _LOOP_COMMIT.finditer(git_log_text):
        (escalated if match.group(2) else built).add(match.group(3))
    return built, escalated - built


def mentioned_unit_ids(spec_text: str) -> set[str]:
    return set(_BACKTICKED_ID.findall(spec_text))


def reconcile_units(
    planned: List[PlannedUnit],
    built: set[str] | None,
    escalated: set[str],
    mentioned_ids: set[str],
) -> UnitLedger:
    if built is None:
        return UnitLedger(
            unbuilt=(), escalated=(), dropped=(), unplanned=(), built_known=False
        )

    dropped = tuple(unit for unit in planned if unit.dropped_on and unit.dropped_reason)
    open_units = [unit for unit in planned if not (unit.dropped_on and unit.dropped_reason)]
    return UnitLedger(
        unbuilt=tuple(
            unit for unit in open_units
            if unit.unit_id not in built and unit.unit_id not in escalated
        ),
        escalated=tuple(
            unit for unit in open_units
            if unit.unit_id not in built and unit.unit_id in escalated
        ),
        dropped=tuple(unit for unit in dropped if unit.unit_id not in built),
        unplanned=tuple(sorted(built - set(mentioned_ids))),
    )


def summarize_shipped_specs(records: List[Dict]) -> Dict:
    impact = {k: 0 for k in VALID_IMPACT}
    recent_changed: List[Dict] = []

    for record in records:
        bucket = record.get("impact")
        if bucket in impact:
            impact[bucket] += 1
        changed = (record.get("changed") or "").strip()
        if changed:
            recent_changed.append({
                "slug": record.get("slug", "?"),
                "changed": changed,
            })

    return {
        "records": len(records),
        "impact": impact,
        "recent_changed": recent_changed[-8:],
    }


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _numeric(value) -> float:
    return value if _is_number(value) else 0


def _session_health_signals(records: List[Dict]) -> Dict:
    count = len(records)

    p0_surfaced = 0
    p0_assumed = 0
    for record in records:
        decisions = record.get("decisions") or {}
        surfaced = decisions.get("surfaced") or {}
        p0_surfaced += _numeric(surfaced.get("P0"))
        p0_assumed += _numeric(decisions.get("p0_assumed"))
    assumed_p0_rate = (p0_assumed / p0_surfaced) if p0_surfaced else None

    iteration_counts: List[float] = []
    sessions_with_rejection = 0
    for record in records:
        convergence = record.get("convergence") or {}
        iterations = convergence.get("iterations")
        if _is_number(iterations):
            iteration_counts.append(iterations)
        if _numeric(convergence.get("rejections")) > 0:
            sessions_with_rejection += 1
    median_iterations = median(iteration_counts) if iteration_counts else None
    rejection_rate = (sessions_with_rejection / count) if count else None

    clarity_gains: List[float] = []
    for record in records:
        clarity = record.get("clarity") or {}
        before = clarity.get("mean_before")
        after = clarity.get("mean_after")
        if _is_number(before) and _is_number(after):
            clarity_gains.append(after - before)
    clarity_gain = (sum(clarity_gains) / len(clarity_gains)) if clarity_gains else None

    return {
        "records": count,
        "assumed_p0_rate": assumed_p0_rate,
        "convergence": {
            "median_iterations": median_iterations,
            "rejection_rate": rejection_rate,
        },
        "clarity_gain": clarity_gain,
    }


def summarize_session_health(session_records: List[Dict]) -> Dict:
    records = [r for r in session_records if isinstance(r, dict)]
    summary = _session_health_signals(records)

    if len(records) >= 6:
        midpoint = len(records) // 2
        summary["trend"] = {
            "earlier": _session_health_signals(records[:midpoint]),
            "recent": _session_health_signals(records[midpoint:]),
        }
    else:
        summary["trend"] = None

    return summary


def _parse_usage_log(text: str) -> Dict:
    by_phase: Dict[str, int] = {}
    by_mode: Dict[str, int] = {}
    scoped = {"true": 0, "false": 0}
    total = 0
    for line in text.splitlines():
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 6:
            continue
        _, _command, phase, mode, _roles, scoped_field = parts[:6]
        total += 1
        by_phase[phase] = by_phase.get(phase, 0) + 1
        by_mode[mode] = by_mode.get(mode, 0) + 1
        val = scoped_field.split("=", 1)[1] if "=" in scoped_field else scoped_field
        if val in scoped:
            scoped[val] += 1
    return {"total": total, "by_phase": by_phase, "by_mode": by_mode, "scoped": scoped}


def aggregate_stats(runs: List[Dict]) -> Dict:
    by_phase: Dict[str, int] = {}
    by_status: Dict[str, int] = {}
    verdicts = {"APPROVED": 0, "REJECTED": 0, "UNKNOWN": 0}

    dec_priority = {"P0": 0, "P1": 0, "P2": 0}
    dec_total = 0
    dec_answered = 0

    for run in runs:
        phase = run.get("phase", "unknown")
        status = run.get("status", "UNKNOWN")
        by_phase[phase] = by_phase.get(phase, 0) + 1
        by_status[status] = by_status.get(status, 0) + 1

        verdict = (run.get("verdict") or "").upper()
        if verdict in ("APPROVED", "REJECTED"):
            verdicts[verdict] += 1
        elif verdict:
            verdicts["UNKNOWN"] += 1

        for dp in run.get("_decisions", []):
            dec_total += 1
            pr = getattr(dp, "priority", "P2")
            if pr in dec_priority:
                dec_priority[pr] += 1
            if getattr(dp, "answer", None) is not None:
                dec_answered += 1

    verdict_total = verdicts["APPROVED"] + verdicts["REJECTED"]
    return {
        "total_runs": len(runs),
        "by_phase": by_phase,
        "by_status": by_status,
        "verdicts": verdicts,
        "approval_rate": (verdicts["APPROVED"] / verdict_total) if verdict_total else None,
        "decisions": {
            "total": dec_total,
            "by_priority": dec_priority,
            "answered": dec_answered,
            "answer_rate": (dec_answered / dec_total) if dec_total else None,
        },
    }


def _format_shipped_specs(shipped_specs: Dict) -> List[str]:
    lines = ["", "Shipped features (from specs/):"]
    if shipped_specs["records"] == 0:
        lines.append(
            "  No shipped features recorded yet — a spec gains a line here when "
            "its frontmatter says status: shipped."
        )
        return lines

    lines.append(f"  {shipped_specs['records']} spec(s) at status: shipped")

    impact = shipped_specs["impact"]
    lines.append(
        f"  Impact:  none={impact['none']} minor={impact['minor']} major={impact['major']}"
    )

    if shipped_specs["recent_changed"]:
        lines.append("  Recent changes:")
        for item in reversed(shipped_specs["recent_changed"]):
            changed = item["changed"]
            if len(changed) > 80:
                changed = changed[:77] + "..."
            lines.append(f"    [{item['slug']}] {changed}")
    return lines


def format_count(count: int, noun: str = "unit") -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _shared_slugs(units: Iterable[PlannedUnit]) -> set[str]:
    files: Dict[str, set[str]] = {}
    for unit in units:
        files.setdefault(unit.slug, set()).add(unit.spec_file)
    return {slug for slug, paths in files.items() if len(paths) > 1}


def _unit_line(unit: PlannedUnit, shared_slugs: set[str]) -> str:
    title = unit.title if len(unit.title) <= 80 else unit.title[:77] + "..."
    label = unit.slug
    if unit.slug in shared_slugs:
        label = PurePath(unit.spec_file).stem or unit.slug
    return f"    [{label}] {unit.unit_id}" + (f" — {title}" if title else "")


def format_obligations(
    obligations: Sequence[Obligation], ledger: UnitLedger
) -> List[str]:
    if not ledger.built_known:
        return []

    lines = ["", "What this repository owes (approved specs vs. git):"]

    if not (obligations or ledger.escalated or ledger.dropped or ledger.unplanned):
        lines.append(
            "  Nothing owed — every unit an approved spec plans is built or dropped, and "
            "every finished spec says so."
        )
        return lines

    if obligations:
        lines.append(
            f"  {format_count(len(obligations), 'obligation')}, most important first:"
        )
        lines.extend(format_queue(obligations))

    if ledger.escalated:
        lines.append(
            f"  Started and escalated — a writer stopped on purpose: "
            f"{format_count(len(ledger.escalated))}"
        )
        shared = _shared_slugs(ledger.escalated)
        lines.extend(_unit_line(unit, shared) for unit in ledger.escalated)

    if ledger.dropped:
        lines.append(f"  Dropped on purpose: {format_count(len(ledger.dropped))}")

    if ledger.unplanned:
        lines.append(
            f"  Built but never planned: {format_count(len(ledger.unplanned), 'id')} — a rough "
            "figure. Units built before /motora:forge read a spec's plan are counted here too."
        )
    return lines


def _fmt_signal(value: Optional[float], *, pct: bool) -> str:
    if value is None:
        return "n/a"
    if pct:
        return f"{value*100:.0f}%"
    return f"{value:g}"


def _format_session_health(health: Dict) -> List[str]:
    lines = ["", "Session health (auto-measured at finalize):"]
    lines.append(f"  {health['records']} finalized session(s) on record")

    assumed = health["assumed_p0_rate"]
    if assumed is None:
        lines.append("  Assumed-P0 rate: n/a (no blocking questions surfaced)")
    else:
        lines.append(
            f"  Assumed-P0 rate: {assumed*100:.0f}% "
            "(blocking questions guessed instead of asked; want ~0%)"
        )

    convergence = health["convergence"]
    median_iterations = _fmt_signal(convergence["median_iterations"], pct=False)
    rejection_rate = _fmt_signal(convergence["rejection_rate"], pct=True)
    lines.append(
        f"  Convergence: median {median_iterations} iterations, "
        f"{rejection_rate} of sessions hit a rejection (both extremes are smells)"
    )

    gain = health["clarity_gain"]
    if gain is None:
        lines.append("  Clarity gain: n/a (no before/after snapshots)")
    else:
        lines.append(f"  Clarity gain: {gain:+.2f} mean per session (uncertainty reduced; higher is better)")

    trend = health.get("trend")
    if trend:
        earlier = trend["earlier"]
        recent = trend["recent"]
        lines.append(f"  Trend (recent {recent['records']} vs earlier {earlier['records']}):")
        lines.append(
            "    Assumed-P0 rate: "
            f"{_fmt_signal(earlier['assumed_p0_rate'], pct=True)} -> "
            f"{_fmt_signal(recent['assumed_p0_rate'], pct=True)}"
        )
        lines.append(
            "    Median iterations: "
            f"{_fmt_signal(earlier['convergence']['median_iterations'], pct=False)} -> "
            f"{_fmt_signal(recent['convergence']['median_iterations'], pct=False)}"
        )
    return lines


def format_stats(
    agg: Dict,
    usage: Optional[Dict] = None,
    clarity_note: Optional[str] = None,
    shipped_specs: Optional[Dict] = None,
    session_health: Optional[Dict] = None,
    unit_ledger: Optional[UnitLedger] = None,
    obligations: Sequence[Obligation] = (),
) -> str:
    bar = "=" * 60
    lines: List[str] = [bar, "Studio Cross-Run Stats", bar]

    if agg["total_runs"] == 0:
        lines.append("No local runs found yet. Run a phase first.")
        if shipped_specs is not None:
            lines.extend(_format_shipped_specs(shipped_specs))
        if unit_ledger is not None:
            lines.extend(format_obligations(obligations, unit_ledger))
        lines.append(bar)
        return "\n".join(lines)

    lines.append(f"Total runs: {agg['total_runs']}")
    lines.append("  By phase:  " + ", ".join(f"{k}={v}" for k, v in sorted(agg["by_phase"].items())))
    lines.append("  By status: " + ", ".join(f"{k}={v}" for k, v in sorted(agg["by_status"].items())))

    v = agg["verdicts"]
    lines.append("")
    lines.append("Verdicts (agent):")
    lines.append(f"  APPROVED={v['APPROVED']}  REJECTED={v['REJECTED']}  UNKNOWN={v['UNKNOWN']}")
    if agg["approval_rate"] is not None:
        lines.append(f"  Approval rate: {agg['approval_rate']*100:.0f}% (of decided runs)")

    if shipped_specs is not None:
        lines.extend(_format_shipped_specs(shipped_specs))

    if unit_ledger is not None:
        lines.extend(format_obligations(obligations, unit_ledger))

    d = agg["decisions"]
    lines.append("")
    lines.append("Decision points:")
    if d["total"]:
        bp = d["by_priority"]
        lines.append(f"  {d['total']} total — P0={bp['P0']} P1={bp['P1']} P2={bp['P2']}")
        if d["answer_rate"] is not None:
            lines.append(f"  Answered: {d['answered']}/{d['total']} ({d['answer_rate']*100:.0f}%)")
    else:
        lines.append("  None recorded.")

    if session_health and session_health.get("records"):
        lines.extend(_format_session_health(session_health))

    if usage and usage["total"]:
        lines.append("")
        lines.append("Usage (prepare log):")
        lines.append(f"  {usage['total']} prepares — " + ", ".join(f"{k}={v}" for k, v in sorted(usage["by_phase"].items())))
        lines.append("  Modes: " + ", ".join(f"{k}={v}" for k, v in sorted(usage["by_mode"].items())))
        lines.append(f"  Scoped: {usage['scoped'].get('true', 0)} / Flat: {usage['scoped'].get('false', 0)}")

    if clarity_note:
        lines.append("")
        lines.append(f"Clarity: {clarity_note}")

    lines.append(bar)
    return "\n".join(lines)
