from __future__ import annotations

import itertools
import json
import re
from dataclasses import dataclass
from pathlib import Path


FINDING_BLOCK_TEMPLATE = (
    "> **FINDING [confidence: medium]:** [the flaw, one line]\n"
    "> **Quote:** `path/to/file.py:42` — \"[the exact text/claim being critiqued]\"\n"
    "> **Impact:** [what breaks if it is real]"
)

FINDING_BLOCK_EXAMPLE = (
    "> **FINDING [confidence: medium]:** The retry loop never backs off between attempts.\n"
    "> **Quote:** `worker.py:88` — \"for attempt in range(retries): call()\"\n"
    "> **Impact:** A flapping dependency turns into a tight hammering loop that makes the outage worse."
)

_BLOCK_RE = re.compile(
    r"^> \*\*FINDING \[confidence:\s*(high|medium|low)\s*\]:\*\*\s*(.+)\n"
    r"((?:> .+\n?)*)",
    re.MULTILINE | re.IGNORECASE,
)
_BLOCK_RE_ALT = re.compile(
    r"^> \*\*FINDING \[confidence:\s*(high|medium|low)\s*\]:\s*(.+?)\*\*\s*\n"
    r"((?:> .+\n?)*)",
    re.MULTILINE | re.IGNORECASE,
)

_QUOTE_RE = re.compile(r"\*\*Quote:\*\*\s*(.+)", re.IGNORECASE)
_IMPACT_RE = re.compile(r"\*\*Impact:\*\*\s*(.+)", re.IGNORECASE)


@dataclass
class Finding:
    confidence: str
    flaw: str
    quote: str
    impact: str
    source_file: str | None = None
    verdict: str | None = None
    verified_confidence: str | None = None


def parse_findings(text: str, source_file: str | None = None) -> list[Finding]:
    results: list[Finding] = []
    seen_spans: set[tuple[int, int]] = set()

    matches = sorted(
        itertools.chain(_BLOCK_RE.finditer(text), _BLOCK_RE_ALT.finditer(text)),
        key=lambda m: m.start(),
    )
    for match in matches:
        span = (match.start(), match.end())
        if span in seen_spans:
            continue
        seen_spans.add(span)
        confidence = match.group(1).lower()
        flaw = match.group(2).strip()
        body_lines = match.group(3)

        body = "\n".join(
            line[2:] if line.startswith("> ") else line
            for line in body_lines.splitlines()
        )

        quote_m = _QUOTE_RE.search(body)
        quote = quote_m.group(1).strip() if quote_m else ""

        impact_m = _IMPACT_RE.search(body)
        impact = impact_m.group(1).strip() if impact_m else ""

        results.append(
            Finding(
                confidence=confidence,
                flaw=flaw,
                quote=quote,
                impact=impact,
                source_file=source_file,
            )
        )

    return results


def format_finding(f: Finding) -> str:
    lines = [
        f"> **FINDING [confidence: {f.confidence}]:** {f.flaw}",
        f"> **Quote:** {f.quote}",
    ]
    if f.impact:
        lines.append(f"> **Impact:** {f.impact}")
    return "\n".join(lines)


def extract_findings_from_run(run_dir: Path) -> list[Finding]:
    results: list[Finding] = []
    run_path = Path(run_dir)

    if not run_path.is_dir():
        return results

    for md_file in sorted(run_path.glob("*.md")):
        name = md_file.name
        if not name.startswith("contrarian"):
            continue

        text = md_file.read_text(encoding="utf-8")
        findings = parse_findings(text, source_file=name)
        results.extend(findings)

    return results


FINDINGS_SCHEMA_VERSION = 1

_REQUIRED_FINDING_KEYS = ("confidence", "flaw", "quote", "impact")


def save_findings_json(run_dir: Path | str, findings: list[Finding]) -> Path:
    run_dir = Path(run_dir)
    rows = [
        {
            "confidence": f.confidence,
            "flaw": f.flaw,
            "quote": f.quote,
            "impact": f.impact,
            "source_file": f.source_file,
            "verdict": f.verdict,
            "verified_confidence": f.verified_confidence,
        }
        for f in findings
    ]
    data = {"schema_version": FINDINGS_SCHEMA_VERSION, "findings": rows}
    path = run_dir / "findings.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def load_findings_json(run_dir: Path | str) -> list[Finding]:
    run_dir = Path(run_dir)
    path = run_dir / "findings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    if isinstance(data, list):
        rows = data
    elif isinstance(data, dict):
        rows = data.get("findings", [])
    else:
        return []
    if not isinstance(rows, list):
        return []
    return [
        Finding(
            confidence=d["confidence"],
            flaw=d["flaw"],
            quote=d["quote"],
            impact=d["impact"],
            source_file=d.get("source_file"),
            verdict=d.get("verdict"),
            verified_confidence=d.get("verified_confidence"),
        )
        for d in rows
        if isinstance(d, dict) and all(key in d for key in _REQUIRED_FINDING_KEYS)
    ]
