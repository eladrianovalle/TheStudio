#!/usr/bin/env python3
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

from verdict import extract_verdict


@dataclass
class RejectionContext:
    iteration: int
    role: str | None
    reasons: List[str]
    full_text: str
    
    def format_for_prompt(self) -> str:
        if not self.reasons:
            return ""
        
        lines = ["**Previous iteration was REJECTED for the following reasons:**", ""]
        for i, reason in enumerate(self.reasons, 1):
            lines.append(f"{i}. {reason}")
        lines.append("")
        lines.append("Please address these concerns in your revised proposal.")
        return "\n".join(lines)


def _parse_iter_number(filename: str) -> int:
    match = re.search(r'(\d+)', filename)
    return int(match.group(1)) if match else 0


def detect_rerun_mode(run_dir: Path) -> bool:
    if not run_dir.exists():
        return False
    
    return any(run_dir.glob("contrarian*.md"))


def find_latest_rejection(run_dir: Path, role: str | None = None) -> Path | None:
    if not run_dir.exists():
        return None
    
    if role:
        pattern = f"contrarian--{role}--*.md"
    else:
        pattern = "contrarian*.md"

    contrarian_files = sorted(
        run_dir.glob(pattern),
        key=lambda p: _parse_iter_number(p.name),
        reverse=True,
    )

    for file_path in contrarian_files:
        content = file_path.read_text(encoding="utf-8")
        if extract_verdict(content) == "REJECTED":
            return file_path
    
    return None


def extract_rejection_reasons(contrarian_content: str) -> List[str]:
    reasons: List[str] = []
    
    if "REJECTED" not in contrarian_content.upper():
        return reasons
    
    section_patterns = [
        r'##\s*(?:Critical\s+)?Issues?\s*\n\n.+?\n\n(.+?)(?=\n##|$)',
        r'##\s*(?:Rejection\s+)?Reasons?\s*\n\n.+?\n\n(.+?)(?=\n##|$)',
        r'##\s*Concerns?\s*\n\n.+?\n\n(.+?)(?=\n##|$)',
    ]
    
    section_content = None
    for pattern in section_patterns:
        match = re.search(pattern, contrarian_content, re.DOTALL | re.IGNORECASE)
        if match:
            section_content = match.group(1)
            break
    
    if not section_content:
        verdict_match = re.search(
            r'VERDICT:\s*REJECTED.*?(?=\n##|$)',
            contrarian_content,
            re.DOTALL | re.IGNORECASE
        )
        section_content = verdict_match.group(0) if verdict_match else contrarian_content
    
    numbered_bold_pattern = r'^\s*\d+\.\s*\*\*(.+?)\*\*\s*-\s*(.+?)(?=\n\d+\.|\n\n|$)'
    numbered_matches = list(re.finditer(numbered_bold_pattern, section_content, re.MULTILINE | re.DOTALL))
    
    if numbered_matches:
        for match in numbered_matches:
            title = match.group(1).strip()
            description = match.group(2).strip()
            reason = f"{title} - {description}"
            reasons.append(reason)
    
    if not reasons:
        simple_numbered_pattern = r'^\s*\d+\.\s*(.+?)(?=\n\d+\.|\n\n|$)'
        simple_matches = re.finditer(simple_numbered_pattern, section_content, re.MULTILINE | re.DOTALL)
        for match in simple_matches:
            reason = match.group(1).strip()
            reason = re.sub(r'\*\*(.+?)\*\*', r'\1', reason)
            reason = re.sub(r'\*(.+?)\*', r'\1', reason)
            reason = reason.strip()
            if reason and len(reason) > 10:
                reasons.append(reason)
    
    if not reasons:
        bullet_pattern = r'^\s*[-*]\s*(.+?)(?=\n\s*[-*]|\n\n|$)'
        bullet_matches = re.finditer(bullet_pattern, section_content, re.MULTILINE)
        for match in bullet_matches:
            reason = match.group(1).strip()
            if reason and len(reason) > 10:
                reasons.append(reason)
    
    if not reasons:
        reasons_match = re.search(
            r'(?:Reasons?|Concerns?|Issues?):\s*\n(.+?)(?=\n##|\n\*\*|$)',
            section_content,
            re.DOTALL | re.IGNORECASE
        )
        if reasons_match:
            reasons_text = reasons_match.group(1)
            for line in reasons_text.split('\n'):
                line = line.strip().lstrip('-*•').strip()
                if line and len(line) > 10:
                    reasons.append(line)
    
    if not reasons:
        paragraphs = [p.strip() for p in section_content.split('\n\n') if p.strip()]
        for para in paragraphs[:3]:
            if 'VERDICT:' in para.upper():
                continue
            if len(para) > 20 and not para.startswith('#'):
                reasons.append(para)
    
    cleaned_reasons = []
    for reason in reasons:
        reason = re.sub(r'\*\*(.+?)\*\*', r'\1', reason)
        reason = re.sub(r'\*(.+?)\*', r'\1', reason)
        reason = re.sub(r'`(.+?)`', r'\1', reason)
        reason = reason.strip()
        
        if len(reason) > 15:
            cleaned_reasons.append(reason)
    
    return cleaned_reasons[:5]


def load_rejection_context(run_dir: Path, role: str | None = None) -> RejectionContext | None:
    rejection_file = find_latest_rejection(run_dir, role)
    if not rejection_file:
        return None
    
    content = rejection_file.read_text(encoding="utf-8")
    reasons = extract_rejection_reasons(content)
    
    iteration = _parse_iter_number(rejection_file.name)
    
    return RejectionContext(
        iteration=iteration,
        role=role,
        reasons=reasons,
        full_text=content
    )


def generate_rerun_instructions(run_dir: Path, role: str | None = None) -> str:
    context = load_rejection_context(run_dir, role)
    
    if not context:
        return "No previous rejections found. Starting fresh iteration."
    
    lines = [
        "# Rerun Mode Detected",
        "",
        f"Previous iteration {context.iteration} was **REJECTED**.",
        "",
    ]
    
    if context.role:
        lines.append(f"**Role**: {context.role}")
        lines.append("")
    
    lines.extend([
        "## Rejection Reasons",
        "",
    ])
    
    for i, reason in enumerate(context.reasons, 1):
        lines.append(f"{i}. {reason}")
    
    lines.extend([
        "",
        "## Next Steps",
        "",
        "1. Review the rejection reasons above",
        "2. Address each concern in your revised proposal",
        "3. The advocate prompt will automatically include this context",
        "4. Focus on the specific issues raised rather than starting from scratch",
        "",
    ])
    
    return "\n".join(lines)
