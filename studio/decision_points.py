from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

from stats import strip_fenced_blocks


_PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2}

DECISION_BLOCK_TEMPLATE = (
    "> **DECISION [P0]:** [question]\n"
    "> **Unblocks:** [what this decision affects]\n"
    "> **Options:** (a) ... (b) ..."
)

DECISION_BLOCK_EXAMPLE = (
    "> **DECISION [P0]:** Should the social deduction mechanic be real-time or turn-based?\n"
    "> **Unblocks:** Core loop design — fundamentally different gameplay\n"
    "> **Options:** (a) Real-time (Among Us style) (b) Turn-based (Mafia style)"
)

DECISION_LINE_RE = re.compile(
    r"^>\s*\*\*DECISION\s*\[P[012]\]:", re.MULTILINE | re.IGNORECASE
)

_BLOCK_RE = re.compile(
    r"^> \*\*DECISION \[(P[012])\]:\*\*\s*(.+)\n"
    r"((?:> .+\n?)*)",
    re.MULTILINE | re.IGNORECASE,
)
_BLOCK_RE_ALT = re.compile(
    r"^> \*\*DECISION \[(P[012])\]:\s*(.+?)\*\*\s*\n"
    r"((?:> .+\n?)*)",
    re.MULTILINE | re.IGNORECASE,
)

_UNBLOCKS_RE = re.compile(
    r"\*\*Unblocks:\*\*\s*(.+)", re.IGNORECASE
)
_OPTIONS_RE = re.compile(
    r"\*\*Options:\*\*\s*(.+)", re.IGNORECASE
)
_OPTION_ITEM_RE = re.compile(r"\([a-z]\)\s*([^()]+)")


@dataclass
class DecisionPoint:
    priority: str
    question: str
    unblocks: str
    options: Optional[List[str]] = field(default=None)
    source_file: Optional[str] = field(default=None)
    answer: Optional[str] = field(default=None)
    answered_by: Optional[str] = field(default=None)


def parse_decision_points(
    text: str, source_file: str | None = None
) -> list[DecisionPoint]:
    results: list[DecisionPoint] = []
    seen_spans: set[tuple[int, int]] = set()

    for match in itertools.chain(_BLOCK_RE.finditer(text), _BLOCK_RE_ALT.finditer(text)):
        span = (match.start(), match.end())
        if span in seen_spans:
            continue
        seen_spans.add(span)
        priority = match.group(1).upper()
        question = match.group(2).strip()
        body_lines = match.group(3)

        body = "\n".join(
            line[2:] if line.startswith("> ") else line
            for line in body_lines.splitlines()
        )

        unblocks_m = _UNBLOCKS_RE.search(body)
        unblocks = unblocks_m.group(1).strip() if unblocks_m else ""

        options: Optional[List[str]] = None
        options_m = _OPTIONS_RE.search(body)
        if options_m:
            raw = options_m.group(1).strip()
            items = _OPTION_ITEM_RE.findall(raw)
            if items:
                options = [item.strip() for item in items]

        results.append(
            DecisionPoint(
                priority=priority,
                question=question,
                unblocks=unblocks,
                options=options,
                source_file=source_file,
            )
        )

    results.sort(key=lambda dp: _PRIORITY_ORDER.get(dp.priority, 99))
    return results


def format_decision_point(dp: DecisionPoint) -> str:
    lines = [
        f"> **DECISION [{dp.priority}]:** {dp.question}",
        f"> **Unblocks:** {dp.unblocks}",
    ]
    if dp.options:
        opts = " ".join(
            f"({chr(97 + i)}) {opt}" for i, opt in enumerate(dp.options)
        )
        lines.append(f"> **Options:** {opts}")
    return "\n".join(lines)


def format_decisions_log(decisions: list[DecisionPoint]) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    sections: list[str] = [f"# Decision Points\n\n_Generated {now}_\n"]

    grouped: dict[str, list[DecisionPoint]] = {"P0": [], "P1": [], "P2": []}
    for dp in decisions:
        if dp.priority in grouped:
            grouped[dp.priority].append(dp)

    labels = {"P0": "Blocking", "P1": "Important", "P2": "Nice-to-know"}

    for pri in ("P0", "P1", "P2"):
        items = grouped[pri]
        if not items:
            continue
        sections.append(f"## [{pri}] {labels.get(pri, pri)} ({len(items)})\n")
        for i, dp in enumerate(items, 1):
            source = f" _(from {dp.source_file})_" if dp.source_file else ""
            sections.append(f"{i}. **{dp.question}**{source}")
            sections.append(f"   *Unblocks:* {dp.unblocks}")
            if dp.options:
                opts = " ".join(
                    f"({chr(97 + j)}) {opt}"
                    for j, opt in enumerate(dp.options)
                )
                sections.append(f"   *Options:* {opts}")
            sections.append("")

    return "\n".join(sections)


def extract_decisions_from_run(run_dir: Path) -> list[DecisionPoint]:
    results: list[DecisionPoint] = []
    run_path = Path(run_dir)

    if not run_path.is_dir():
        return results

    for md_file in sorted(run_path.glob("*.md")):
        name = md_file.name
        is_advocate = name.startswith("advocate")
        is_contrarian = name.startswith("contrarian")
        if not (is_advocate or is_contrarian):
            continue

        text = md_file.read_text(encoding="utf-8")
        points = parse_decision_points(text, source_file=name)
        results.extend(points)

    results.sort(key=lambda dp: _PRIORITY_ORDER.get(dp.priority, 99))
    return results


def merge_decisions(
    existing: list[DecisionPoint], extracted: list[DecisionPoint]
) -> list[DecisionPoint]:
    existing_qs = {dp.question for dp in existing}
    for dp in extracted:
        if dp.question not in existing_qs:
            existing.append(dp)
            existing_qs.add(dp.question)
    return existing


def is_owner_answer(dp: DecisionPoint) -> bool:
    has_answer = isinstance(dp.answer, str) and dp.answer.strip() != ""
    return has_answer and dp.answered_by == "user"


def filter_unsettled(
    extracted: list[DecisionPoint], settled: list[DecisionPoint]
) -> list[DecisionPoint]:
    answered_qs = {dp.question for dp in settled if is_owner_answer(dp)}
    return [dp for dp in extracted if dp.question not in answered_qs]


HELD_ROLE_FILE_PATTERNS = (
    "advocate*.md",
    "contrarian*.md",
    "integrator-advocate_*.md",
    "integrator-contrarian_*.md",
    "polish--consolidated--S3-01.md",
)

DECISIONS_JSON_SOURCE = "decisions.json"

TOO_BROAD_THRESHOLD = 9

_CODE_FENCE = re.compile(r"^\s*(`{3,}|~{3,})")


@dataclass
class OpenQuestion:
    priority: str
    question: str
    unblocks: str
    options: Optional[List[str]]
    source_files: List[str]

    def to_dict(self) -> dict:
        return {
            "priority": self.priority,
            "question": self.question,
            "unblocks": self.unblocks,
            "options": self.options,
            "source_file": self.source_files[0],
            "source_files": list(self.source_files),
            "answer": "",
            "answered_by": "user",
        }


def _role_file_decisions(run_dir: Path) -> list[DecisionPoint]:
    role_files: set[Path] = set()
    for pattern in HELD_ROLE_FILE_PATTERNS:
        role_files.update(path for path in run_dir.glob(pattern) if path.is_file())

    decisions: list[DecisionPoint] = []
    for role_file in sorted(role_files):
        text = role_file.read_text(encoding="utf-8")
        text_outside_fences = strip_fenced_blocks(text, fence=_CODE_FENCE)
        decisions.extend(parse_decision_points(text_outside_fences, source_file=role_file.name))
    return decisions


def _merge_open_questions(candidates: list[tuple[DecisionPoint, str]]) -> list[OpenQuestion]:
    merged: dict[str, OpenQuestion] = {}
    for dp, source in candidates:
        entry = merged.get(dp.question)
        if entry is None:
            merged[dp.question] = OpenQuestion(
                priority=dp.priority,
                question=dp.question,
                unblocks=dp.unblocks,
                options=dp.options,
                source_files=[source],
            )
            continue
        if _PRIORITY_ORDER[dp.priority] < _PRIORITY_ORDER[entry.priority]:
            entry.priority = dp.priority
        if source not in entry.source_files:
            entry.source_files.append(source)
        if not entry.unblocks and dp.unblocks:
            entry.unblocks = dp.unblocks
        if not entry.options and dp.options:
            entry.options = dp.options
    return list(merged.values())


def open_questions(run_dir: Path) -> list[OpenQuestion]:
    run_path = Path(run_dir)
    rows = load_decisions_json(run_path)
    released = {row.question for row in rows if is_owner_answer(row)}

    candidates: list[tuple[DecisionPoint, str]] = []
    for dp in _role_file_decisions(run_path):
        candidates.append((dp, dp.source_file))
    for row in rows:
        candidates.append((row, DECISIONS_JSON_SOURCE))

    unreleased = [
        (dp, source)
        for dp, source in candidates
        if dp.priority in _PRIORITY_ORDER and dp.question not in released
    ]
    merged = _merge_open_questions(unreleased)
    merged.sort(key=lambda entry: _PRIORITY_ORDER[entry.priority])
    return merged


def held_decisions(run_dir: Path) -> list[OpenQuestion]:
    return [entry for entry in open_questions(run_dir) if entry.priority in ("P0", "P1")]


def optional_decisions(run_dir: Path) -> list[OpenQuestion]:
    return [entry for entry in open_questions(run_dir) if entry.priority == "P2"]


def format_settled_decisions(decisions: list[DecisionPoint]) -> str:
    answered = [dp for dp in decisions if is_owner_answer(dp)]

    if not answered:
        return "# Settled Decisions\n\n_No decisions have been answered yet._\n"

    lines: list[str] = [
        "# Settled Decisions",
        "",
        "_Treat these as hard constraints. Do not re-litigate._",
        "",
        "| # | Decision | Answer | Priority | Source |",
        "|---|----------|--------|----------|--------|",
    ]

    for i, dp in enumerate(answered, 1):
        source = dp.source_file or ""
        lines.append(f"| {i} | {dp.question} | {dp.answer} | {dp.priority} | {source} |")

    lines.append("")
    lines.append("## Details")
    lines.append("")

    for i, dp in enumerate(answered, 1):
        lines.append(f"### {i}. {dp.question} [{dp.priority}]")
        lines.append(f"- **Answer:** {dp.answer}")
        lines.append(f"- **Answered by:** {dp.answered_by or 'unknown'}")
        lines.append(f"- **Unblocks:** {dp.unblocks}")
        if dp.source_file:
            lines.append(f"- **Source:** {dp.source_file}")
        lines.append("")

    return "\n".join(lines)


def save_decisions_json(run_dir: Path, decisions: list[DecisionPoint]) -> Path:
    data = [
        {
            "priority": dp.priority,
            "question": dp.question,
            "unblocks": dp.unblocks,
            "options": dp.options,
            "source_file": dp.source_file,
            "answer": dp.answer,
            "answered_by": dp.answered_by,
        }
        for dp in decisions
    ]
    path = run_dir / "decisions.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load_decisions_json(run_dir: Path) -> list[DecisionPoint]:
    path = run_dir / "decisions.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    return [
        DecisionPoint(
            priority=d["priority"],
            question=d["question"],
            unblocks=d["unblocks"],
            options=d.get("options"),
            source_file=d.get("source_file"),
            answer=d.get("answer"),
            answered_by=d.get("answered_by"),
        )
        for d in data
    ]
