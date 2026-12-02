#!/usr/bin/env python3
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import List

from verdict import extract_verdict


@dataclass
class ValidationResult:
    passed: bool
    issues: List[str]
    warnings: List[str] = None
    
    def __post_init__(self):
        if self.warnings is None:
            self.warnings = []
    
    @property
    def has_issues(self) -> bool:
        return len(self.issues) > 0 or len(self.warnings) > 0


class DocumentValidator:
    MAX_FILE_SIZE = 1_000_000
    
    def check_completeness(self, doc_path: Path, required_sections: List[str]) -> ValidationResult:
        if not doc_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Document not found: {doc_path}"]
            )
        
        file_size = doc_path.stat().st_size
        if file_size > self.MAX_FILE_SIZE:
            return ValidationResult(
                passed=False,
                issues=[
                    f"File too large for validation: {file_size:,} bytes (limit: {self.MAX_FILE_SIZE:,} bytes)",
                    "Large files may cause performance issues. Consider splitting into smaller documents."
                ]
            )
        
        content = doc_path.read_text(encoding="utf-8")
        
        section_pattern = r'^#{1,3}\s+(.+?)$'
        found_sections = set()
        for match in re.finditer(section_pattern, content, re.MULTILINE):
            section_title = match.group(1).strip()
            found_sections.add(section_title.lower())
        
        missing = []
        for required in required_sections:
            required_lower = required.lower()
            if not any(required_lower in found or found in required_lower 
                      for found in found_sections):
                missing.append(required)
        
        return ValidationResult(
            passed=len(missing) == 0,
            issues=missing
        )
    
    def check_consistency(self, advocate_path: Path, contrarian_path: Path) -> ValidationResult:
        if not advocate_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Advocate document not found: {advocate_path}"]
            )
        
        if not contrarian_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Contrarian document not found: {contrarian_path}"]
            )
        
        advocate_size = advocate_path.stat().st_size
        contrarian_size = contrarian_path.stat().st_size
        if advocate_size > self.MAX_FILE_SIZE or contrarian_size > self.MAX_FILE_SIZE:
            return ValidationResult(
                passed=False,
                issues=[f"One or more files too large for validation (limit: {self.MAX_FILE_SIZE:,} bytes)"]
            )
        
        advocate_content = advocate_path.read_text(encoding="utf-8")
        contrarian_content = contrarian_path.read_text(encoding="utf-8")
        
        advocate_points = self._extract_key_points(advocate_content)
        
        unaddressed = []
        for point in advocate_points:
            if not self._is_addressed(point, contrarian_content):
                unaddressed.append(point)
        
        return ValidationResult(
            passed=True,
            issues=[],
            warnings=unaddressed if len(unaddressed) > 3 else []
        )
    
    def check_format(self, doc_path: Path) -> ValidationResult:
        if not doc_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Document not found: {doc_path}"]
            )
        
        content = doc_path.read_text(encoding="utf-8")
        issues = []
        warnings = []
        
        if not re.match(r'^#\s+.+', content, re.MULTILINE):
            warnings.append("Missing top-level title (# Header)")
        
        if re.search(r'\n\n\n\n+', content):
            warnings.append("Excessive blank lines (>3 consecutive)")
        
        if re.search(r'^\d+\.[^\s]', content, re.MULTILINE):
            warnings.append("Numbered list items missing space after period")
        
        if re.search(r'^[-*][^\s]', content, re.MULTILINE):
            warnings.append("Bullet list items missing space after marker")
        
        if len(content.strip()) < 100:
            issues.append("Document is too short (<100 characters)")
        
        return ValidationResult(
            passed=len(issues) == 0,
            issues=issues,
            warnings=warnings
        )
    
    def validate_question_mode(self, doc_path: Path) -> ValidationResult:
        if not doc_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Document not found: {doc_path}"]
            )

        content = doc_path.read_text(encoding="utf-8")

        if not content.strip():
            return ValidationResult(
                passed=False,
                issues=[f"[DocumentValidator] question-mode: file is empty. File: {doc_path}"]
            )

        if re.search(r'VERDICT:\s*(APPROVED|REJECTED)', content, re.IGNORECASE):
            return ValidationResult(
                passed=False,
                issues=[f"[DocumentValidator] question-mode: verdict token found but question mode does not produce verdicts. File: {doc_path}"]
            )

        question_pattern = r'^\s*(?:[-*]|\d+\.)\s+.*\?'
        question_lines = re.findall(question_pattern, content, re.MULTILINE)

        from decision_points import DECISION_LINE_RE
        decision_lines = DECISION_LINE_RE.findall(content)

        total_questions = len(question_lines) + len(decision_lines)
        if total_questions < 3:
            return ValidationResult(
                passed=False,
                issues=[f"[DocumentValidator] question-mode: expected ≥3 question-form lines, found {total_questions}. File: {doc_path}"]
            )

        return ValidationResult(passed=True, issues=[])

    def check_decision_points(self, doc_path: Path) -> ValidationResult:
        if not doc_path.exists():
            return ValidationResult(
                passed=True,
                issues=[],
                warnings=[f"Document not found for decision point check: {doc_path}"]
            )

        content = doc_path.read_text(encoding="utf-8")

        from decision_points import DECISION_LINE_RE
        has_decisions = DECISION_LINE_RE.search(content)

        if not has_decisions:
            return ValidationResult(
                passed=True,
                issues=[],
                warnings=[
                    f"{doc_path.name}: No decision points found. "
                    "Consider re-prompting the agent — advocates should surface "
                    "at least 1 P0/P1 decision point per output."
                ]
            )

        return ValidationResult(passed=True, issues=[])

    def check_verdict(self, contrarian_path: Path) -> ValidationResult:
        if not contrarian_path.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Contrarian document not found: {contrarian_path}"]
            )
        
        content = contrarian_path.read_text(encoding="utf-8")
        
        verdict = extract_verdict(content)

        if verdict == "UNKNOWN":
            return ValidationResult(
                passed=False,
                issues=["Missing or invalid verdict (must be 'VERDICT: APPROVED' or 'VERDICT: REJECTED')"]
            )

        
        if verdict == "REJECTED":
            verdict_match = re.search(r'VERDICT:\s*REJECTED', content, re.IGNORECASE)
            content_after_verdict = content[verdict_match.end():] if verdict_match else content
            
            has_reasons = (
                re.search(r'^\s*\d+\.', content_after_verdict, re.MULTILINE) or
                re.search(r'^\s*[-*]', content_after_verdict, re.MULTILINE) or
                re.search(r'(?:Reasons?|Issues?|Concerns?):', content_after_verdict, re.IGNORECASE)
            )
            
            if not has_reasons:
                return ValidationResult(
                    passed=True,
                    issues=[],
                    warnings=["REJECTED verdict without clear rejection reasons"]
                )
        
        return ValidationResult(passed=True, issues=[])
    
    def _extract_key_points(self, content: str) -> List[str]:
        points = []
        
        numbered_pattern = r'^\s*\d+\.\s*(.+?)$'
        for match in re.finditer(numbered_pattern, content, re.MULTILINE):
            point = match.group(1).strip()
            if len(point) > 20:
                points.append(point[:100])
        
        bullet_pattern = r'^\s*[-*]\s*(.+?)$'
        for match in re.finditer(bullet_pattern, content, re.MULTILINE):
            point = match.group(1).strip()
            if len(point) > 20:
                points.append(point[:100])
        
        bold_pattern = r'\*\*(.+?)\*\*'
        for match in re.finditer(bold_pattern, content):
            point = match.group(1).strip()
            if len(point) > 10 and len(point) < 100:
                points.append(point)
        
        return list(dict.fromkeys(points))[:10]
    
    def _is_addressed(self, point: str, contrarian_content: str) -> bool:
        stop_words = {'the', 'a', 'an', 'and', 'or', 'but', 'in', 'on', 'at', 'to', 'for', 'of', 'with', 'is', 'are', 'was', 'were'}
        
        point_clean = re.sub(r'[^\w\s]', ' ', point.lower())
        words = [w for w in point_clean.split() if w not in stop_words and len(w) > 3]
        
        if not words:
            return True
        
        contrarian_lower = contrarian_content.lower()
        matches = sum(1 for word in words if word in contrarian_lower)
        
        return matches >= len(words) * 0.5
    
    def validate_run(self, run_dir: Path, phase: str, required_sections: dict = None) -> ValidationResult:
        all_issues = []
        all_warnings = []
        
        if not run_dir.exists():
            return ValidationResult(
                passed=False,
                issues=[f"Run directory not found: {run_dir}"]
            )
        
        advocate_files = sorted(run_dir.glob("advocate*.md"))
        contrarian_files = sorted(run_dir.glob("contrarian*.md"))
        
        if not advocate_files:
            all_issues.append("No advocate documents found")
        
        if not contrarian_files:
            all_issues.append("No contrarian documents found")
        
        for advocate_file in advocate_files:
            advocate_match = re.search(r'(\d+)', advocate_file.stem)
            if advocate_match:
                iteration = advocate_match.group(1)
                contrarian_pattern = f"contrarian*{iteration}.md"
                contrarian_matches = list(run_dir.glob(contrarian_pattern))
                
                if contrarian_matches:
                    contrarian_file = contrarian_matches[0]
                    
                    format_result = self.check_format(advocate_file)
                    all_warnings.extend(format_result.warnings)
                    all_issues.extend(format_result.issues)
                    
                    format_result = self.check_format(contrarian_file)
                    all_warnings.extend(format_result.warnings)
                    all_issues.extend(format_result.issues)
                    
                    verdict_result = self.check_verdict(contrarian_file)
                    all_issues.extend(verdict_result.issues)
                    all_warnings.extend(verdict_result.warnings)
                    
                    consistency_result = self.check_consistency(advocate_file, contrarian_file)
                    all_issues.extend(consistency_result.issues)
                    all_warnings.extend(consistency_result.warnings)
        
        return ValidationResult(
            passed=len(all_issues) == 0,
            issues=all_issues,
            warnings=all_warnings
        )
