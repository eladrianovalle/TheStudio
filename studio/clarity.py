from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from decision_points import DecisionPoint


@dataclass
class TopicClarity:
    topic: str
    display_name: str
    score: float
    answered_count: int
    total_count: int
    challenged_count: int
    user_override: float | None = None

    @property
    def effective_score(self) -> float:
        return self.user_override if self.user_override is not None else self.score


@dataclass
class ClarityContext:
    scope_label: str
    scope_description: str


@dataclass
class ClaritySnapshot:
    topics: list[TopicClarity]
    context: ClarityContext
    created_iso: str
    run_id: str | None = None

    @property
    def mean_score(self) -> float:
        if not self.topics:
            return 0.0
        return sum(t.effective_score for t in self.topics) / len(self.topics)

    def get_topic(self, slug: str) -> TopicClarity | None:
        for t in self.topics:
            if t.topic == slug:
                return t
        return None


def empty_snapshot(input_text: str, run_id: str, created_iso: str) -> ClaritySnapshot:
    return ClaritySnapshot(
        topics=[],
        context=detect_context_scope(input_text),
        created_iso=created_iso,
        run_id=run_id,
    )


_PUNCTUATION_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")
_EM_DASH_RE = re.compile(r"\s*[—–]\s*")

_NARROW_KEYWORDS = frozenset({
    "system", "feature", "screen", "module", "component",
    "flow", "menu", "mechanic", "ui", "inventory", "lobby",
})


def slugify_topic(unblocks: str) -> str:
    if not unblocks or not unblocks.strip():
        return "uncategorized"

    before_dash = _EM_DASH_RE.split(unblocks, maxsplit=1)[0].strip()
    if not before_dash:
        return "uncategorized"

    cleaned = _PUNCTUATION_RE.sub("", before_dash).strip().lower()
    slug = _WHITESPACE_RE.sub("_", cleaned)
    return slug or "uncategorized"


def display_name_from_unblocks(unblocks: str) -> str:
    if not unblocks or not unblocks.strip():
        return "Uncategorized"

    before_dash = _EM_DASH_RE.split(unblocks, maxsplit=1)[0].strip()
    return before_dash or "Uncategorized"


def compute_topic_clarity(
    topic_slug: str, decisions: list[DecisionPoint]
) -> TopicClarity:
    matching = [
        dp for dp in decisions if slugify_topic(dp.unblocks) == topic_slug
    ]

    total = len(matching)
    if total == 0:
        display = display_name_from_unblocks("")
        return TopicClarity(
            topic=topic_slug,
            display_name=display,
            score=0.0,
            answered_count=0,
            total_count=0,
            challenged_count=0,
        )

    display = display_name_from_unblocks(matching[0].unblocks)
    answered = sum(1 for dp in matching if dp.answer is not None)
    challenged = sum(
        1 for dp in matching
        if dp.source_file and dp.source_file.startswith("contrarian")
    )

    raw_score = (answered / total) - (0.1 * challenged)
    score = max(0.0, min(1.0, raw_score))

    return TopicClarity(
        topic=topic_slug,
        display_name=display,
        score=score,
        answered_count=answered,
        total_count=total,
        challenged_count=challenged,
    )


def compute_clarity_snapshot(
    decisions: list[DecisionPoint],
    context: ClarityContext,
    run_id: str | None = None,
    prior_snapshot: ClaritySnapshot | None = None,
) -> ClaritySnapshot:
    slug_order: list[str] = []
    seen_slugs: set[str] = set()
    for dp in decisions:
        slug = slugify_topic(dp.unblocks)
        if slug not in seen_slugs:
            seen_slugs.add(slug)
            slug_order.append(slug)

    topics: list[TopicClarity] = []
    for slug in slug_order:
        tc = compute_topic_clarity(slug, decisions)

        if prior_snapshot is not None:
            prior_topic = prior_snapshot.get_topic(slug)
            if prior_topic is not None and prior_topic.user_override is not None:
                tc.user_override = prior_topic.user_override

        topics.append(tc)

    topics.sort(key=lambda t: t.effective_score)

    created_iso = datetime.now(timezone.utc).isoformat()
    return ClaritySnapshot(
        topics=topics,
        context=context,
        created_iso=created_iso,
        run_id=run_id,
    )


def detect_context_scope(input_text: str) -> ClarityContext:
    words = set(re.findall(r"\w+", input_text.lower()))
    is_narrow = bool(words & _NARROW_KEYWORDS)

    if is_narrow:
        return ClarityContext(
            scope_label="narrow",
            scope_description=input_text.strip(),
        )
    return ClarityContext(
        scope_label="broad",
        scope_description=input_text.strip(),
    )


def question_density_for_scope(
    scope_name: str, topic_clarity: TopicClarity
) -> str:
    score = topic_clarity.effective_score
    scope = scope_name.lower()

    if scope == "alignment":
        return "low" if score >= 0.8 else "high"
    elif scope == "depth":
        if score < 0.4:
            return "high"
        elif score < 0.7:
            return "medium"
        else:
            return "low"
    elif scope == "polish":
        return "high" if score < 0.3 else "low"
    else:
        if score < 0.4:
            return "high"
        elif score < 0.7:
            return "medium"
        return "low"


def format_clarity_summary(snapshot: ClaritySnapshot) -> str:
    lines: list[str] = [
        "## Clarity Summary",
        "",
        f"**Context:** {snapshot.context.scope_label} — {snapshot.context.scope_description}",
        "",
        "| Topic | Score | Decisions | Status |",
        "|-------|-------|-----------|--------|",
    ]

    for t in snapshot.topics:
        score_str = f"{t.effective_score:.2f}"
        decisions_str = f"{t.answered_count}/{t.total_count} answered"
        if t.effective_score >= 0.7:
            status = "Settled"
        elif t.effective_score >= 0.4:
            status = "Settling"
        else:
            status = "Needs work"
        lines.append(f"| {t.display_name} | {score_str} | {decisions_str} | {status} |")

    lines.append("")
    lines.append(f"**Mean clarity:** {snapshot.mean_score:.2f}")
    lines.append("")

    return "\n".join(lines)


def generate_clarity_instructions(
    snapshot: ClaritySnapshot, scope_name: str
) -> str:
    lines: list[str] = [
        "## Clarity-Guided Focus",
        "",
        f"**Scope:** {scope_name}",
        f"**Context:** {snapshot.context.scope_label} — {snapshot.context.scope_description}",
        f"**Mean clarity:** {snapshot.mean_score:.2f}",
        "",
    ]

    settled: list[TopicClarity] = []
    unsettled: list[TopicClarity] = []
    for t in snapshot.topics:
        if t.effective_score >= 0.7:
            settled.append(t)
        else:
            unsettled.append(t)

    if settled:
        lines.append("### Settled Topics (treat as constraints)")
        lines.append("")
        for t in settled:
            density = question_density_for_scope(scope_name, t)
            lines.append(
                f"- **{t.display_name}** — score {t.effective_score:.2f}, "
                f"density: {density}"
            )
        lines.append("")

    if unsettled:
        lines.append("### Unsettled Topics (surface decision points)")
        lines.append("")
        for t in unsettled:
            density = question_density_for_scope(scope_name, t)
            lines.append(
                f"- **{t.display_name}** — score {t.effective_score:.2f}, "
                f"density: {density}"
            )
        lines.append("")

    if not settled and not unsettled:
        lines.append("_No topics tracked yet._")
        lines.append("")

    return "\n".join(lines)


def apply_user_overrides(
    snapshot: ClaritySnapshot, overrides: dict[str, float]
) -> ClaritySnapshot:
    for slug, value in overrides.items():
        if value is not None and not (0.0 <= value <= 1.0):
            raise ValueError(
                f"Override for '{slug}' must be in [0.0, 1.0], got {value}"
            )

    new_topics: list[TopicClarity] = []
    for t in snapshot.topics:
        if t.topic in overrides:
            new_override = overrides[t.topic]
        else:
            new_override = t.user_override
        new_topics.append(TopicClarity(
            topic=t.topic,
            display_name=t.display_name,
            score=t.score,
            answered_count=t.answered_count,
            total_count=t.total_count,
            challenged_count=t.challenged_count,
            user_override=new_override,
        ))

    new_topics.sort(key=lambda t: t.effective_score)

    return ClaritySnapshot(
        topics=new_topics,
        context=snapshot.context,
        created_iso=snapshot.created_iso,
        run_id=snapshot.run_id,
    )


_SCHEMA_VERSION = "1.0"


def _topic_to_dict(t: TopicClarity) -> dict:
    return {
        "topic": t.topic,
        "display_name": t.display_name,
        "score": t.score,
        "answered_count": t.answered_count,
        "total_count": t.total_count,
        "challenged_count": t.challenged_count,
        "user_override": t.user_override,
    }


def _topic_from_dict(d: dict) -> TopicClarity:
    return TopicClarity(
        topic=d["topic"],
        display_name=d["display_name"],
        score=d["score"],
        answered_count=d["answered_count"],
        total_count=d["total_count"],
        challenged_count=d["challenged_count"],
        user_override=d.get("user_override"),
    )


def save_clarity_json(path: Path, snapshot: ClaritySnapshot) -> Path:
    data = {
        "schema_version": _SCHEMA_VERSION,
        "run_id": snapshot.run_id,
        "created_iso": snapshot.created_iso,
        "context": {
            "scope_label": snapshot.context.scope_label,
            "scope_description": snapshot.context.scope_description,
        },
        "topics": [_topic_to_dict(t) for t in snapshot.topics],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load_clarity_json(path: Path) -> ClaritySnapshot | None:
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None

    try:
        data = json.loads(raw)
        context = ClarityContext(
            scope_label=data["context"]["scope_label"],
            scope_description=data["context"]["scope_description"],
        )
        topics = [_topic_from_dict(d) for d in data.get("topics", [])]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None

    return ClaritySnapshot(
        topics=topics,
        context=context,
        created_iso=data.get("created_iso", ""),
        run_id=data.get("run_id"),
    )


def load_project_clarity(artifact_root: Path) -> ClaritySnapshot | None:
    return load_clarity_json(artifact_root / ".studio" / "clarity.json")


def save_project_clarity(
    artifact_root: Path, snapshot: ClaritySnapshot
) -> Path:
    return save_clarity_json(
        artifact_root / ".studio" / "clarity.json", snapshot
    )
