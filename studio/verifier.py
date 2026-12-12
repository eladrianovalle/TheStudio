from __future__ import annotations

from findings import Finding, load_findings_json, save_findings_json

_VERDICT_TO_CONFIDENCE: dict[str, str | None] = {
    "confirmed": "high",
    "unconfirmed": "low",
    "uncertain": None,
}


def _is_eligible(finding: Finding) -> bool:
    return finding.confidence == "medium"


def select_findings_to_verify(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if _is_eligible(f)]


def select_rows_for_run(run_dir) -> list[dict]:
    findings = load_findings_json(run_dir)
    return [
        {"index": i, "quote": f.quote}
        for i, f in enumerate(findings)
        if _is_eligible(f)
    ]


def apply_verdict(finding: Finding, verdict: str) -> Finding:
    if verdict not in _VERDICT_TO_CONFIDENCE:
        raise ValueError(
            f"unknown verdict {verdict!r}; "
            f"expected one of {sorted(_VERDICT_TO_CONFIDENCE)}"
        )

    finding.verdict = verdict
    derived = _VERDICT_TO_CONFIDENCE[verdict]
    finding.verified_confidence = derived if derived is not None else finding.confidence
    return finding


def apply_verdicts_to_run(run_dir, verdicts: list[dict]) -> list[Finding]:
    findings = load_findings_json(run_dir)
    judged_indexes = set()
    for verdict_record in verdicts:
        index = verdict_record["index"]
        if not 0 <= index < len(findings):
            raise ValueError(
                f"verdict index {index} is out of range for "
                f"{len(findings)} finding(s); findings.json may have changed "
                f"since the verdicts were selected"
            )
        if not _is_eligible(findings[index]):
            raise ValueError(
                f"verdict index {index} is not a finding select offers; "
                f"only medium-confidence findings get a second opinion"
            )
        if index in judged_indexes:
            raise ValueError(f"verdict index {index} appears twice; give each finding one verdict")
        judged_indexes.add(index)
        apply_verdict(findings[index], verdict_record["verdict"])
    save_findings_json(run_dir, findings)
    return findings
