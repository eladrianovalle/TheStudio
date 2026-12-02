from __future__ import annotations

from typing import Dict, Optional, Sequence


def _summarize_decisions(decisions: Sequence) -> Dict:
    surfaced = {"P0": 0, "P1": 0, "P2": 0}
    answered_by_user = 0
    answered_by_assumption = 0
    unanswered = 0
    p0_assumed = 0

    for decision in decisions:
        priority = getattr(decision, "priority", "P2")
        if priority in surfaced:
            surfaced[priority] += 1

        answer = getattr(decision, "answer", None)
        answered_by = getattr(decision, "answered_by", None)

        if answer is None:
            unanswered += 1
        elif answered_by == "assumption":
            answered_by_assumption += 1
            if priority == "P0":
                p0_assumed += 1
        else:
            answered_by_user += 1

    return {
        "surfaced": surfaced,
        "answered_by_user": answered_by_user,
        "answered_by_assumption": answered_by_assumption,
        "unanswered": unanswered,
        "p0_assumed": p0_assumed,
    }


def build_session_record(
    *,
    run_id: str,
    repo: str,
    phase: str,
    mode: str,
    finalized_iso: str,
    verdict: str,
    iterations: int = 0,
    max_iterations: int = 0,
    rejections: int = 0,
    decisions: Optional[Sequence] = None,
    clarity_mean_before: Optional[float] = None,
    clarity_mean_after: Optional[float] = None,
    clarity_topics_touched: int = 0,
) -> Dict:
    decisions = decisions or []
    decision_summary = _summarize_decisions(decisions)

    return {
        "run_id": run_id,
        "repo": repo,
        "phase": phase,
        "mode": mode,
        "finalized_iso": finalized_iso,
        "verdict": verdict,
        "convergence": {
            "iterations": iterations,
            "max_iterations": max_iterations,
            "rejections": rejections,
        },
        "decisions": decision_summary,
        "clarity": {
            "mean_before": clarity_mean_before,
            "mean_after": clarity_mean_after,
            "topics_touched": clarity_topics_touched,
        },
    }
