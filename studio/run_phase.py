#!/usr/bin/env python3
from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import shlex
import subprocess
import sys
import textwrap
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

if sys.argv[1:2] in (["forge"], ["repeats"]):
    sys.dont_write_bytecode = True

from cleanup import (
    cleanup_runs,
    format_bytes,
    load_cleanup_settings,
)
from validators.document_validator import DocumentValidator
from role_overrides import load_role_overrides
from persona_overrides import load_persona_overrides, apply_persona_overrides
from run_phase_roles import (
    RUNTIMES,
    _exclusive_lock,
    add_debate_parser,
    gate_report,
    launch_refusal,
    opposite_runtime,
    refusal_message,
    run_debate_role,
    starting_runtime,
    verify_roles,
    RoleConfigError,
    RoleDetails,
    build_role_details,
    collect_role_artifacts,
    default_role_pack_name,
    get_role_spec,
    parse_role_filename,
    load_manifest,
    load_role_pack,
    normalize_role_filename,
    parse_iteration_from_filename,
    resolve_role_list,
)
from design_mandate import DESIGN_CRITIQUE_GUIDE, DESIGN_GROUNDING, DESIGN_NOVELTY, GROUNDING_FILENAME
from scopes import (
    CONTRARIAN_MANDATE,
    ScopesConfig,
    allocate_iterations,
    generate_scope_instructions,
    generate_scope_prompt,
    load_scopes_config,
)
from decision_points import (
    DECISION_BLOCK_EXAMPLE,
    DecisionPoint,
    extract_decisions_from_run,
    filter_unsettled,
    format_decisions_log,
    format_settled_decisions,
    load_decisions_json,
    merge_decisions,
    parse_decision_points,
    save_decisions_json,
)
from findings import (
    extract_findings_from_run,
    load_findings_json,
    save_findings_json,
)
from question_mode import (
    generate_question_instructions,
    generate_question_integrator_instructions,
    is_question_mode,
)
from rerun import (
    detect_rerun_mode,
    generate_rerun_instructions,
)
from validators.code_validator import CodeValidator

import clarity
from verdict import extract_verdict
from session import build_session_record
from integrations.slack_digest import (
    load_integrations_config,
    notify_run,
)

import spec_rules
from config_loading import tomllib
from impl_loop import artifact_root_of, project_root
from obligations import (
    EVIDENCE_FOLLOW_UP,
    Evidence,
    Obligation,
    SpecView,
    derive,
    evidence_file_for,
)
from stats import (
    PlannedUnit,
    UnitLedger,
    _parse_usage_log,
    aggregate_stats,
    built_unit_ids,
    format_count,
    format_stats,
    mentioned_unit_ids,
    parse_build_plan,
    parse_evidence,
    parse_frontmatter,
    reconcile_units,
    summarize_session_health,
    summarize_shipped_specs,
)


def get_storage_stats() -> dict:
    try:
        from cleanup import _collect_runs
        output_root = get_output_root()
        runs = _collect_runs(output_root)
        
        if not runs:
            return {
                "total_size_mb": 0,
                "file_count": 0,
                "oldest_artifact_days": 0,
                "cleanup_suggested": False
            }
        
        total_size_bytes = sum(run.size_bytes for run in runs)
        total_size_mb = total_size_bytes / (1024 * 1024)
        
        now = datetime.now(timezone.utc)
        oldest_run = min(runs, key=lambda run: run.created_at)
        oldest_age_days = (now - oldest_run.created_at).days
        
        cleanup_suggested = (
            total_size_mb > 50 or
            oldest_age_days > 45
        )
        
        return {
            "total_size_mb": round(total_size_mb, 1),
            "file_count": len(runs),
            "oldest_artifact_days": oldest_age_days,
            "cleanup_suggested": cleanup_suggested
        }
    except Exception:
        return {
            "total_size_mb": 0,
            "file_count": 0,
            "oldest_artifact_days": 0,
            "cleanup_suggested": False
        }


PHASE_DETAILS = {
    "market": {
        "advocate": "Market Growth Strategist — steel-man the idea into a high-virality launch hook for its target platform.",
        "contrarian": "The Reality Check & Editor — cut the pitch to its essential hook, kill fatal market flaws, and issue VERDICT: APPROVED/REJECTED.",
        "implementer": {
            "title": "Market Research Analyst",
            "deliverables": [
                "Target audience profile with segments + motivations.",
                "Competitor analysis table (at least 3 comparables).",
                "Unique value proposition statement.",
                "Go-to-market plan focused on low-cost tactics.",
                "Success metrics/KPIs to watch.",
            ],
        },
        "notes": "Stop iterating once the contrarian returns VERDICT: APPROVED, then run implementation.",
    },
    "design": {
        "advocate": "Lead Systems Designer — craft the Minimum Viable Fun core loop.",
        "contrarian": "Scope-Creep Police & Editor — cut the loop to its essence; attack complexity, timeline, and missing UX safeguards.",
        "implementer": {
            "title": "Game Design Documenter",
            "deliverables": [
                "Annotated gameplay loop (bullets or diagram).",
                "Progression system outline.",
                "Key mechanics with rules/exceptions.",
                "UI/UX wireframe descriptions for critical screens.",
                "Technical/design constraints checklist.",
            ],
        },
        "notes": "Keep scope laser-focused on what can be shipped in weeks, not months.",
    },
    "tech": {
        "advocate": "Technical Architect — define a performant, idiomatic architecture for the project's stack.",
        "contrarian": "Senior SRE & Editor — delete needless moving parts; flag performance, compatibility, and ops risks.",
        "implementer": {
            "title": "Technical Architect & Code Generator",
            "deliverables": [
                "High-level architecture diagram or structured description.",
                "Technology stack with justifications + fallbacks.",
                "Suggested file/module structure.",
                "Test specifications (what will be tested, expected behaviors).",
                "Test code (unit tests, integration tests as appropriate).",
                "Implementation code (written to pass the tests).",
                "Key algorithms/data-structure notes.",
                "Instructions to run tests and verify the implementation.",
            ],
        },
        "notes": "Test-driven discipline: Define testable requirements, write tests first, then implement to pass tests. Account for the target platform's runtime, performance, and ops constraints when approving.",
    },
    "studio": {
        "advocate": "Studio Workflow Producer — articulate the inspiring yet actionable vision.",
        "contrarian": "Bootstrapped Reality Auditor & Editor — cut scope to the essential; interrogate costs, scope, and maintenance burden.",
        "integrator": "Systems Integrator & Ops Lead — merge inspiration + constraints into a pragmatic upgrade plan after approval.",
        "notes": (
            "Iterate like every other phase until the Contrarian issues VERDICT: APPROVED. "
            "Then hand off to the Integrator for the roadmap before summarizing."
        ),
    },
}

INDEX_HEADER = [
    "# Studio Run Index",
    "",
    "| Run ID | Phase | Created (UTC) | Status | Input | Summary |",
    "| --- | --- | --- | --- | --- | --- |",
]

CLEANUP_SKIP_ENV = "STUDIO_SKIP_CLEANUP"
CLEANUP_DRY_ENV = "STUDIO_CLEANUP_DRY_RUN"
ARTIFACT_ROOT_ENV = "STUDIO_ARTIFACT_ROOT"

SUBCOMMANDS = {
    "prepare", "finalize", "cleanup", "validate",
    "record-decisions", "check-decisions",
    "extract-decisions", "held-decisions", "inject-context",
    "where", "init", "prompt", "findings", "check-install", "check-updates", "update",
    "show-clarity", "set-clarity", "recompute-clarity",
    "offload", "setup",
    "stats", "notify",
}


def _resolve_env_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (Path.cwd() / path).resolve()


def get_studio_root() -> Path:
    env_override = os.environ.get("STUDIO_ROOT")
    if env_override:
        return _resolve_env_path(env_override)
    return Path(__file__).resolve().parent


def _entrypoint() -> str:
    return shlex.join([sys.executable, str(Path(__file__).resolve())])


def _phase_from_run_id(run_id: str) -> str:
    parts = run_id.split("_")
    if len(parts) >= 3 and parts[0] == "run" and parts[1] in PHASE_DETAILS:
        return parts[1]
    raise ValueError(
        f"Cannot derive phase from run_id '{run_id}' — pass --phase explicitly."
    )


_artifact_root_override: Path | None = None
_artifact_root_warned: bool = False


def set_artifact_root(path: Path | None) -> None:
    global _artifact_root_override
    _artifact_root_override = path


def get_artifact_root() -> Path:
    if _artifact_root_override is not None:
        return _artifact_root_override.resolve()

    env_override = os.environ.get(ARTIFACT_ROOT_ENV)
    if env_override:
        return _resolve_env_path(env_override)

    studio_root = get_studio_root().resolve()
    project = project_root(studio_root)
    if project is not None:
        return artifact_root_of(project, studio_root)

    cwd = Path.cwd().resolve()
    global _artifact_root_warned
    if not _artifact_root_warned:
        print(
            f"Warning: artifact root defaulting to current directory ({cwd}). "
            f"Set STUDIO_ARTIFACT_ROOT or use --artifact-root to override.",
            file=sys.stderr,
        )
        _artifact_root_warned = True
    return cwd


def get_output_root() -> Path:
    artifact_root = get_artifact_root().resolve()
    studio_root = get_studio_root().resolve()
    if artifact_root == studio_root:
        return studio_root / "output"
    return artifact_root / ".studio" / "output"


def get_knowledge_log_path() -> Path:
    artifact_root = get_artifact_root().resolve()
    studio_root = get_studio_root().resolve()
    if artifact_root == studio_root:
        return studio_root / "knowledge" / "run_log.md"
    return artifact_root / ".studio" / "knowledge" / "run_log.md"


def _project_name() -> str:
    artifact_root = get_artifact_root().resolve()
    studio_root = get_studio_root().resolve()
    if artifact_root == studio_root:
        return studio_root.parent.name
    return artifact_root.name


def get_specs_dir() -> Path:
    artifact_root = get_artifact_root().resolve()
    studio_root = get_studio_root().resolve()
    if artifact_root == studio_root:
        return studio_root.parent / "specs"
    return artifact_root / ".studio" / "specs"


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def sanitize_cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ").strip()


def write_json(path: Path, payload: Dict) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def load_json(path: Path) -> Dict:
    return json.loads(path.read_text(encoding="utf-8"))


def collect_runs(base_output: Path) -> List[Dict]:
    entries: List[Dict] = []
    if not base_output.exists():
        return entries

    for phase_dir in sorted(base_output.iterdir()):
        if not phase_dir.is_dir():
            continue
        for run_dir in sorted(phase_dir.glob("run_*")):
            meta_path = run_dir / "run.json"
            if meta_path.exists():
                try:
                    meta = load_json(meta_path)
                except (json.JSONDecodeError, OSError) as exc:
                    print(f"Warning: skipping {meta_path} (corrupt or unreadable: {exc})")
                    continue
                meta["run_dir"] = run_dir.as_posix()
                entries.append(meta)
    return entries


def write_index(entries: List[Dict], index_path: Path) -> None:
    lines = INDEX_HEADER.copy()
    entries_sorted = sorted(
        entries,
        key=lambda item: item.get("created_iso", ""),
        reverse=True,
    )
    for entry in entries_sorted:
        summary_cell = entry.get("summary_path") or "_pending_"
        if summary_cell not in ("", "_pending_"):
            summary_cell = f"[summary]({summary_cell})"
        elif summary_cell == "":
            summary_cell = "_pending_"

        lines.append(
            "| {run_id} | {phase} | {created} | {status} | {input} | {summary} |".format(
                run_id=entry.get("run_id", "unknown"),
                phase=entry.get("phase", "unknown"),
                created=entry.get("created_display", entry.get("created_iso", "")),
                status=entry.get("status", "PENDING"),
                input=sanitize_cell(entry.get("input", "")),
                summary=summary_cell,
            )
        )

    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def _run_depth(args: argparse.Namespace) -> str:
    return getattr(args, "depth", None) or "full"


def _log_cleanup_report(report) -> None:
    if report.total_runs == 0:
        print("Cleanup: no prior runs detected.")
        return

    print(
        f"Cleanup: scanned {report.total_runs} runs "
        f"({format_bytes(report.total_size_bytes)})"
    )
    if report.deletions:
        reason_counts = report.reasons_summary()
        reason_str = ", ".join(f"{k}={v}" for k, v in sorted(reason_counts.items()))
        verb = "Would remove" if report.dry_run else "Removed"
        print(
            f"- {verb} {len(report.deletions)} runs "
            f"({format_bytes(report.freed_bytes)}) [{reason_str}]"
        )
    else:
        print("- No deletions required.")
    if getattr(report, "over_budget_mb", 0):
        print(
            f"- Still {report.over_budget_mb} MB over the size limit, and every run left "
            "is one somebody finished. Those are kept: the transcript, the decisions and "
            "the findings cannot be regenerated. Move some somewhere else, or raise "
            "cleanup.size_limit_mb."
        )
    if report.errors:
        for msg in report.errors:
            print(f"- Cleanup warning: {msg}")


def _maybe_run_cleanup(*, dry_run: bool = False) -> None:
    studio_root = get_studio_root()
    output_root = get_output_root()
    settings = load_cleanup_settings(studio_root)
    report = cleanup_runs(output_root, settings, dry_run=dry_run)
    _log_cleanup_report(report)


def _find_previous_run_dir(current_run_dir: Path) -> Path | None:
    phase_dir = current_run_dir.parent
    prior_runs = sorted(
        [d for d in phase_dir.glob("run_*") if d.is_dir() and d != current_run_dir],
    )
    return prior_runs[-1] if prior_runs else None


def _is_same_objective(prev_run_dir: Path, current_input: str) -> bool:
    meta_path = prev_run_dir / "run.json"
    if not meta_path.is_file():
        return False
    try:
        meta = load_json(meta_path)
        prev_input = meta.get("input", "")
    except Exception:
        return False
    def _norm(s: str) -> str:
        return " ".join(s.strip().lower().split())
    normed_prev, normed_cur = _norm(prev_input), _norm(current_input)
    return bool(normed_prev and normed_cur and normed_prev == normed_cur)


def _norm_objective(s: str) -> str:
    return " ".join(s.strip().lower().split())


def _objective_changed(
    project_clarity: "clarity.ClaritySnapshot | None",
    prev_run_dir: Path | None,
    current_input: str,
) -> bool:
    normed_cur = _norm_objective(current_input)
    if project_clarity is not None:
        prev = _norm_objective(project_clarity.context.scope_description)
        return bool(prev and normed_cur and prev != normed_cur)
    if prev_run_dir is not None:
        return not _is_same_objective(prev_run_dir, current_input)
    return False


STOPPED_STATUS = "STOPPED"
HANDOFF_KINDS = ("spec", "note", "none")
HANDOFF_HEADING = "## Hand-off"


def _iterations_shown(phase: str, run_dir: Path) -> int:
    if phase == "studio":
        role_files = list(run_dir.glob("advocate--*--*.md")) + list(run_dir.glob("contrarian--*--*.md"))
        return max((parse_iteration_from_filename(path.name) for path in role_files), default=0)
    return len(list(run_dir.glob("advocate_*.md")))


def _handoff_section(summary_path: Path) -> str:
    section: List[str] = []
    in_handoff = False
    fence = ""
    for line in summary_path.read_text(encoding="utf-8").splitlines():
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)$", line)
        if marker:
            delimiter, rest = marker.groups()
            if not fence:
                fence = delimiter
            elif delimiter.startswith(fence) and not rest.strip():
                fence = ""
        elif not fence and re.match(r"^ {0,3}#{1,2}(?:[ \t]|$)", line):
            if in_handoff:
                break
            heading = re.sub(r"[ \t]+#+$", "", line.strip())
            in_handoff = " ".join(heading.split()).lower() == HANDOFF_HEADING.lower()
            continue
        if in_handoff:
            section.append(line)
    text = "\n".join(section).strip()
    if not text:
        raise ValueError(
            f"{summary_path} has no {HANDOFF_HEADING} section, or it is blank. Nothing was written.\n"
            f"  Fix: add {HANDOFF_HEADING} with the next step (for --handoff none, the reason the run ends here)."
        )
    return text


def _ensure_summary_path(meta: Dict, run_dir: Path) -> Path:
    summary_path = meta.get("summary_path")
    if summary_path:
        return Path(summary_path)
    summary_file = run_dir / "summary.md"
    meta["summary_path"] = summary_file.as_posix()
    return summary_file


def _validate_artifacts(
    phase: str, run_dir: Path, summary_path: Path, meta: Dict | None = None
) -> Tuple[int, List[str], List[str], str]:
    errors: List[str] = []
    completed_roles: List[str] = []
    missing_roles: List[str] = []
    if (meta or {}).get("status") == STOPPED_STATUS:
        iterations_value = _iterations_shown(phase, run_dir)
    elif phase == "studio":
        studio_meta = (meta or {}).get("studio_roles") or {}
        invited_roles = studio_meta.get("invited") or []
        if not invited_roles:
            errors.append(
                "run.json is missing invited Studio roles. Re-run prepare after updating studio.manifest.json."
            )
        max_iteration = 0
        for role in invited_roles:
            advocate_files = collect_role_artifacts(run_dir, role, "advocate")
            contrarian_files = collect_role_artifacts(run_dir, role, "contrarian")
            if not advocate_files or not contrarian_files:
                missing_roles.append(role)
                continue
            completed_roles.append(role)
            role_iterations = max(
                [parse_iteration_from_filename(path.name) for path in contrarian_files],
                default=0,
            )
            max_iteration = max(max_iteration, role_iterations or len(contrarian_files))

        if not completed_roles:
            errors.append(
                "No Studio role produced both advocate and contrarian artifacts. "
                "Ensure at least one invited role completes the loop."
            )

        integrator_file = run_dir / "integrator.md"
        if not integrator_file.exists():
            errors.append("Missing integrator roadmap (integrator.md).")

        iterations_value = max_iteration or 0
    else:
        advocate_files = sorted(run_dir.glob("advocate_*.md"))
        if not advocate_files:
            errors.append("Missing advocate outputs (advocate_*.md).")

        contrarian_files = sorted(run_dir.glob("contrarian_*.md"))
        if not contrarian_files:
            errors.append("Missing contrarian outputs (contrarian_*.md).")

        iterations_value = len(advocate_files)

    if not summary_path.exists():
        errors.append(f"Missing summary file at {summary_path}.")

    if errors:
        raise FileNotFoundError(
            "Finalize aborted due to missing artifacts:\n- " + "\n- ".join(errors)
        )

    handoff_text = _handoff_section(summary_path)

    quality_warnings: List[str] = []
    quality_errors: List[str] = []
    checks_run = 0
    doc_validator = DocumentValidator()

    all_advocate_paths: List[Path] = []
    all_contrarian_paths: List[Path] = []
    if phase == "studio":
        for role in completed_roles:
            all_advocate_paths.extend(collect_role_artifacts(run_dir, role, "advocate"))
            all_contrarian_paths.extend(collect_role_artifacts(run_dir, role, "contrarian"))
    else:
        all_advocate_paths = sorted(run_dir.glob("advocate_*.md"))
        all_contrarian_paths = sorted(run_dir.glob("contrarian_*.md"))

    all_artifact_paths = all_advocate_paths + all_contrarian_paths

    contrarian_set = set(all_contrarian_paths)
    scope_stats: Dict[str, Dict] = {}

    for fpath in all_artifact_paths:
        try:
            content = fpath.read_text(encoding="utf-8")
        except OSError:
            quality_warnings.append(f"{fpath.name}: could not read file")
            continue

        if fpath in contrarian_set:
            checks_run += 1
            verdict_result = doc_validator.check_verdict(fpath)
            if not verdict_result.passed:
                quality_warnings.append(f"{fpath.name}: no VERDICT found")
            quality_warnings.extend(f"{fpath.name}: {w}" for w in verdict_result.warnings)

        checks_run += 1
        stripped_len = len(content.strip())
        if stripped_len < 200:
            quality_warnings.append(
                f"{fpath.name}: only {stripped_len} chars (possible rubber-stamp)"
            )

        checks_run += 1
        fmt_result = doc_validator.check_format(fpath)
        quality_warnings.extend(f"{fpath.name}: {w}" for w in fmt_result.warnings)
        quality_errors.extend(f"{fpath.name}: {issue}" for issue in fmt_result.issues)

        _, _, scope, _ = parse_role_filename(fpath.name)
        scope_key = scope or "flat"
        if scope_key not in scope_stats:
            scope_stats[scope_key] = {"files": 0, "total_chars": 0, "total_words": 0}
        scope_stats[scope_key]["files"] += 1
        scope_stats[scope_key]["total_chars"] += len(content)
        scope_stats[scope_key]["total_words"] += len(content.split())

    if quality_warnings or quality_errors:
        print("Quality warnings:")
        for w in quality_warnings:
            print(f"  ⚠ {w}")
        for e in quality_errors:
            print(f"  ✗ {e}")

    if meta is not None:
        meta["quality"] = {
            "checks_run": checks_run,
            "warnings": quality_warnings,
            "errors": quality_errors,
        }

        for stats in scope_stats.values():
            stats["avg_words"] = round(stats["total_words"] / max(stats["files"], 1))
        meta["scope_stats"] = scope_stats

    return iterations_value, completed_roles, missing_roles, handoff_text


def _append_run_log(meta: Dict) -> None:
    log_path = get_knowledge_log_path()
    log_path.parent.mkdir(parents=True, exist_ok=True)
    if not log_path.exists():
        log_path.write_text("# Studio Run Log\n\n", encoding="utf-8")

    summary_path = meta.get("summary_path", "")
    summary_cell = (
        summary_path if not summary_path else f"[summary]({summary_path})"
    )
    lines = [
        f"## {meta.get('run_id', 'unknown')} ({meta.get('phase', 'unknown')}) – {meta.get('status', 'PENDING')}",
        f"- Created: {meta.get('created_display', meta.get('created_iso', ''))}",
        f"- Verdict: {meta.get('verdict', 'N/A')}",
        f"- Iterations: {meta.get('iterations_run', 'N/A')}",
        f"- Summary: {summary_cell}",
        "",
    ]
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write("\n".join(lines))


def build_instruction_doc(
    meta: Dict, run_dir: Path, studio_roles: List[RoleDetails] | None = None,
    scopes_config=None, scopes_allocations: Dict[str, int] | None = None,
    clarity_snapshot=None,
    same_objective: bool | None = None,
    phase_details: Dict | None = None,
) -> str:
    phase = meta["phase"]
    info = (phase_details or PHASE_DETAILS)[phase]
    rel_dir = run_dir.as_posix()
    is_lite = meta.get("depth") == "lite"
    lite_studio = is_lite and phase == "studio"
    studio_suffix = "--<role>--S1-<nn>.md" if lite_studio else "--<role>--<iteration>.md"
    integrator_timing = "after alignment" if lite_studio else "after approval"
    run_dir_arg = shlex.quote(rel_dir)
    base_section = [
        f"# Studio Instructions — {meta['run_id']}",
        "",
        f"- **Phase:** {phase.title()}",
        f"- **Run directory:** `{rel_dir}`",
    ]
    if not is_lite:
        base_section.append(f"- **Max iterations:** {meta['max_iterations']}")
    base_section.append(f"- **Input:** {meta['input']}")
    if phase == "studio":
        base_section.append(f"- **Budget Cap:** {meta['budget_cap']}")
        studio_info = meta.get("studio_roles") or {}
        pack = studio_info.get("pack", "n/a")
        overrides = studio_info.get("overrides") or []
        overrides_display = ", ".join(overrides) if overrides else "none"
        base_section.append(f"- **Role pack:** {pack} (overrides: {overrides_display})")
    base_section.extend(
        [
            f"- **Created:** {meta['created_display']} (UTC)",
            "- **Artifacts:**",
        ]
    )
    if phase == "studio":
        base_section.append(
            "  - Advocate outputs → per-role files like "
            f"`{rel_dir}/advocate{studio_suffix}` (see Role Menu)"
        )
        base_section.append(
            "  - Contrarian outputs → per-role files like "
            f"`{rel_dir}/contrarian{studio_suffix}`"
        )
    else:
        base_section.append(f"  - Advocate outputs → `{rel_dir}/advocate_<iteration>.md`")
        base_section.append(f"  - Contrarian outputs → `{rel_dir}/contrarian_<iteration>.md`")
    if phase != "studio":
        if not is_lite:
            base_section.append(f"  - Implementation → `{rel_dir}/implementation.md` (after approval)")
    else:
        base_section.append(
            "  - Integrator/Roadmap → "
            f"`{rel_dir}/integrator.md` ({integrator_timing}; include integrator duel sections)"
        )
    base_section.append(f"  - Summary → `{rel_dir}/summary.md`")

    if meta.get("advocate_runtime"):
        author = meta["advocate_runtime"]
        if is_lite:
            reviewers = "Contrarians run"
        else:
            reviewers = "Contrarians and the consolidated polish reviewer run"
        base_section.extend([
            "",
            "## Dispatch every debate role",
            f"Advocates run on {author}. {reviewers} on {opposite_runtime(author)}.",
            "From the project root, supply the assembled role prompt on stdin. Include the scope context, "
            "settled decisions and relevant file paths. The host saves the returned Markdown and execution record.",
            f'`{_entrypoint()} debate-role --run-dir "{run_dir.resolve()}" --output <role-filename> < prompt.txt`',
            "Run each matching advocate before its contrarian. The host supplies the exact proposal to the reviewer. "
            "Use a new iteration number for revisions. Stop on a provider error.",
        ])
        if phase == "studio" or not is_lite:
            base_section.append(
                "For the integrator duel use integrator-advocate_1.md and integrator-contrarian_1.md "
                "(increment together on revision). Include their text verbatim in integrator.md before the integrated plan."
            )

    scope_section: List[str] = []
    if scopes_config and scopes_allocations:
        scope_instructions = generate_scope_instructions(scopes_config, scopes_allocations)
        scope_section.append(scope_instructions)
        scope_section.extend([
            "",
            "### Per-Scope Agent Prompt Templates",
            "",
            "The orchestrator **must** generate scope-specific agent context before spawning each agent:",
            "",
            "```bash",
            f'{_entrypoint()} inject-context --run-dir {{run_dir}} --scope {{scope}} --role {{role}} --stance {{stance}}',
            "```",
            "",
            "This writes `context--<role>--<scope>--<stance>.md` into the run directory. Read that file and prepend its contents to the agent prompt.",
            "",
            "To review the run's decision history, use:",
            "",
            "```bash",
            f'{_entrypoint()} extract-decisions --run-dir {{run_dir}}',
            "```",
            "",
        ])
    
    rerun_section: List[str] = []
    is_qmode = is_question_mode(meta.get("output_type"))
    if same_objective is None:
        prev_run_dir = _find_previous_run_dir(run_dir)
        same_objective = prev_run_dir is not None and _is_same_objective(
            prev_run_dir, meta.get("input", "")
        )
    elif same_objective:
        prev_run_dir = _find_previous_run_dir(run_dir)
        if prev_run_dir is not None and not _is_same_objective(
            prev_run_dir, meta.get("input", "")
        ):
            prev_run_dir = None
    else:
        prev_run_dir = None
    if not is_qmode and prev_run_dir and same_objective and detect_rerun_mode(prev_run_dir):
        rerun_instructions = generate_rerun_instructions(prev_run_dir)
        rerun_section.append(rerun_instructions)
        rerun_section.append("")

    question_mode_section: List[str] = []
    if is_qmode:
        question_mode_section.extend([
            "",
            "## Output Mode: Question Surfacing",
            "",
            "> **This run surfaces open questions — NOT deliverables.**",
            "> Advocates produce prioritised question lists; contrarians challenge priorities",
            "> and surface missing questions. The integrator consolidates and deduplicates.",
            "",
        ])

    roles_section = [
        "",
        "## Agent Roles",
        "",
        f"- **Advocate:** {info['advocate']}",
        f"- **Contrarian:** {info['contrarian']}",
    ]
    if not is_qmode:
        roles_section.append("")
        roles_section.extend(CONTRARIAN_MANDATE)
        roles_section.append("")
        if phase == "design":
            roles_section.extend([
                f"Before launching the first role, write `{GROUNDING_FILENAME}` in the run directory with the board "
                "region or game files you read and an excerpt. If evidence is missing, record what is missing and why. "
                "Include the design critique guide and the matching design role guidance below in each role prompt.",
                "",
            ])
            roles_section.extend(DESIGN_CRITIQUE_GUIDE)
            roles_section.append("")
            roles_section.extend(DESIGN_GROUNDING)
            roles_section.append("")
            roles_section.extend(DESIGN_NOVELTY)
            roles_section.append("")
    if phase != "studio":
        if is_qmode:
            roles_section.extend([
                "",
                "### Question-Surfacing Instructions",
                "",
                "The advocate surfaces 5–15 prioritised questions (P0/P1/P2) that must be",
                "answered before deliverables can be produced. The contrarian challenges",
                "priorities, surfaces unstated assumptions, and identifies missing questions.",
                "",
                "**Do NOT produce deliverables, specs, or recommendations — only questions.**",
            ])
        elif not is_lite:
            impl = info["implementer"]
            roles_section.extend(
                [
                    f"- **Implementer:** {impl['title']} — generate the deliverables listed below once APPROVED.",
                    "",
                    "### Implementation Checklist",
                    "",
                ]
            )
            roles_section.extend([f"- {item}" for item in impl["deliverables"]])
    else:
        roles_section.append(f"- **Integrator:** {info['integrator']}")
        if is_qmode:
            roles_section.append(
                "- Integrator consolidates questions across roles into a single deduplicated set — NO roadmap."
            )
        else:
            roles_section.append(
                f"- Integrator runs its own capped duel (Advocate vs. Contrarian) inside `integrator.md` {integrator_timing}."
            )

    artifact_suffix = studio_suffix if phase == "studio" else "_<n>.md"
    loop_section = [
        "",
        "## Iteration Loop",
        "",
        "1. Start at iteration 1.",
        f"2. Run the Advocate prompt with `--output advocate{artifact_suffix}`.",
        f"3. Run the Contrarian prompt with the matching `--output contrarian{artifact_suffix}`.",
    ]
    loop_section.extend(
        [
            "4. If the contrarian verdict is `VERDICT: REJECTED` and you still have iterations left, feed the rejection back into the Advocate and repeat.",
        ]
    )
    if phase != "studio":
        if is_qmode and not is_lite:
            loop_section.append(
                "5. As soon as a contrarian returns `VERDICT: APPROVED`, write `summary.md` with the consolidated question set."
            )
        else:
            held_decisions_command = f'{_entrypoint()} held-decisions --run-dir {run_dir_arg}'
            if is_lite:
                closing = "After the closing contrarian (approval or alignment budget exhausted)"
                next_step = "write `summary.md`"
                if is_qmode:
                    next_step += " with the consolidated question set"
            else:
                closing = "As soon as a contrarian returns `VERDICT: APPROVED`"
                next_step = "move to the Implementer checklist"
            refusal = "" if is_qmode else " and handle a refusal as in the Decision Point Protocol"
            loop_section.extend([
                f"5. {closing}, run `{held_decisions_command}`{refusal}.",
                f"6. Once `held-decisions` exits 0, {next_step}.",
            ])
    else:
        if is_qmode:
            loop_section.append(
                "5. Once all contrarians return `VERDICT: APPROVED`, the Integrator consolidates all questions into `integrator.md`."
            )
        elif is_lite:
            loop_section.append(
                "5. After the alignment round closes (all roles approved or its iteration budget exhausted), "
                "run the Integrator Duel using the S1 files."
            )
        else:
            loop_section.append(
                "5. Once the contrarian returns `VERDICT: APPROVED`, operate as the Integrator to merge inspiration + constraints into a roadmap (`integrator.md`)."
            )
    if not is_lite:
        loop_section.extend(["", f"**Notes:** {info['notes']}"])

    decision_point_section: List[str] = []
    if not is_qmode:
        decision_point_section.extend([
            "",
            "## Decision Point Protocol",
            "",
            "When you encounter a gap, ambiguity, or fork that could meaningfully change your approach, flag it as a decision point. Do NOT silently assume — surface it. This applies to **every pass**.",
            "",
            "- **The first advocate opens with its open questions.** Before any deliverable content, the run's first advocate lists the open questions that must be answered to build the *simplest system that actually solves the problem*, each as a decision point.",
            "- **Do not raise what is already answered.** A question that `decisions.md` in the run directory or the repository already answers is not a decision point.",
            "",
            "### When the decision gate refuses",
            "",
            "`debate-role` starts no agent while a P0 or P1 lacks the owner's answer, or while another role is still running. Advocates of one parallel round can run together, and its contrarians can run together once the advocates finish. The refusal lists running roles, held questions and optional P2s as JSON. Wait for active roles to publish or retry an interrupted role. If there are held questions, ask the owner all of them in one batch. Offer the P2s as optional, save the answered entries, and record them:",
            "",
            "```bash",
            f'{_entrypoint()} record-decisions --run-dir {run_dir_arg} --decisions-file <answers.json>',
            "```",
            "",
            "Then retry the command. Only an answer recorded as the owner's releases a question; an assumption does not.",
            "",
            "> **Known failure mode — do not repeat.** An earlier version let agents hold their decisions and present them in a batch at the end (or leave them for the integrator). By then the run had already built on top of the unasked question, so the answer arrived too late to matter. Surface each decision the moment you hit it, per agent, inline — never collect them into a closing section and never defer them downstream.",
            "",
            "### Format",
            "",
            "Use a markdown blockquote with a bold DECISION header:",
            "",
            "```",
            *DECISION_BLOCK_EXAMPLE.splitlines(),
            "```",
            "",
            "### Priority Levels",
            "",
            "- **P0 (Blocking):** Cannot proceed without an answer. No further agent starts until the owner answers.",
            "- **P1 (Important):** Shapes the approach significantly. Held like a P0: no further agent starts until the owner answers.",
            "- **P2 (Context):** Nice-to-know. Shown to the owner as optional; it never holds the run.",
            "",
            "### For Advocates",
            "Flag only what is genuinely unsettled; if nothing is, say so in one line. Prefer fewer, high-quality P0/P1 flags over many P2s. Each decision point must name what it unblocks — if you can't articulate the impact, it's not worth flagging.",
            "",
            "### Think-First Checkpoint (Advocates)",
            "After any opening decision points and before producing analysis, state in 2-3 sentences: (1) what you understand the objective to be, (2) what constraints you are treating as fixed, and (3) what you are unsure about.",
            "",
            "### For Contrarians",
            "If the advocate assumed something that is actually unsettled, you MUST flag it as a decision point. Decision points are required output when assumptions are unsettled — do not let unexamined assumptions pass.",
            "",
            "If the advocate's stated understanding of the objective differs from yours, flag that FIRST — it outranks any deliverable critique. A correct analysis of the wrong problem is worse than an imperfect analysis of the right one.",
        ])

    clarity_section: List[str] = []
    if clarity_snapshot is not None and not is_qmode:
        if scopes_config and scopes_config.scopes:
            for scope in scopes_config.scopes:
                clarity_section.append(clarity.generate_clarity_instructions(clarity_snapshot, scope.name))
        else:
            clarity_section.append(clarity.generate_clarity_instructions(clarity_snapshot, "depth"))

    role_menu_section: List[str] = []
    if phase == "studio" and studio_roles:
        role_menu_section.extend(
            [
                "",
                "## Role Menu",
                "",
                "| Role | Advocate focus | Contrarian focus | Deliverables | Files | Prompt |",
                "| --- | --- | --- | --- | --- | --- |",
            ]
        )
        role_scope = "S1" if lite_studio else None
        for details in studio_roles:
            slug = details.name.replace(" ", "-")
            deliverables_text = "<br>".join(details.deliverables) or "-"
            files_text = "<br>".join(
                [
                    f"`{normalize_role_filename(details.name, 1, 'advocate', scope=role_scope)}`",
                    f"`{normalize_role_filename(details.name, 1, 'contrarian', scope=role_scope)}`",
                ]
            )
            prompt_link = details.prompt_doc or "-"
            if details.prompt_doc:
                prompt_link = f"[{slug}]({details.prompt_doc})"
            role_menu_section.append(
                f"| {details.title} | {details.advocate_focus} | {details.contrarian_focus} | "
                f"{deliverables_text} | {files_text} | {prompt_link} |"
            )

        if any(details.escalate_on for details in studio_roles):
            role_menu_section.extend(
                [
                    "",
                    "### Escalation cues",
                    "",
                ]
            )
            for details in studio_roles:
                if details.escalate_on:
                    cues = "; ".join(details.escalate_on)
                    role_menu_section.append(f"- **{details.title}:** {cues}")

        if is_qmode:
            role_menu_section.extend(["", "### Per-Role Question Instructions", ""])
            for details in studio_roles:
                role_data = {
                    "title": details.title,
                    "advocate_focus": details.advocate_focus,
                    "contrarian_focus": details.contrarian_focus,
                    "deliverables": details.deliverables,
                    "escalate_on": details.escalate_on or [],
                }
                adv_instr, con_instr = generate_question_instructions(role_data)
                role_menu_section.extend([
                    f"#### {details.title}",
                    "",
                    "**Advocate question prompt:**",
                    "",
                    adv_instr.strip(),
                    "",
                    "**Contrarian question prompt:**",
                    "",
                    con_instr.strip(),
                    "",
                ])

    integrator_duel_section: List[str] = []
    if phase == "studio":
        if is_qmode:
            integrator_duel_section.extend([
                "",
                "## Question Integrator (after approval)",
                "",
                generate_question_integrator_instructions().strip(),
                "",
                "Save the consolidated question set to `integrator.md`.",
            ])
        else:
            integrator_duel_section.extend(
                [
                    "",
                    f"## Integrator Duel ({integrator_timing})",
                    "",
                    "1. Inside `integrator.md`, add `### Integrator Advocate` summarizing the fused plan.",
                    "2. Add `### Integrator Contrarian` critiquing feasibility, ops risk, and sequencing. End with `VERDICT: APPROVED/REJECTED`.",
                    "3. If REJECTED, adjust with one additional mini-iteration (max 2 total) before continuing.",
                    "4. Close with `### Integrated Plan` that synthesizes both perspectives and lists next steps.",
                    "   **Lone-critical override:** a single serious finding from one role's contrarian must not be dropped just because it wasn't the consensus or another role disagreed. Carry it into the plan — either resolved, or explicitly logged as an accepted risk with the reason. Synthesis reconciles findings; it never quietly buries the inconvenient one.",
                ]
            )
            if is_lite:
                integrator_duel_section.extend([
                    "",
                    "**Lite run:** the integrator pair follows the alignment scope directly. "
                    "Give both `integrator-advocate_<n>.md` and `integrator-contrarian_<n>.md` every S1 file "
                    f"(`{rel_dir}/advocate{studio_suffix}` and `{rel_dir}/contrarian{studio_suffix}`) as their input.",
                ])

    finalize_snippet = textwrap.dedent(
        f"""
        ```
        {_entrypoint()} finalize --phase {phase} --run-id {meta['run_id']} --status completed --handoff note
        ```
        """
    ).strip()

    summary_section = [
        "",
        "## Summary & Packaging",
        "",
        "- Summarize the entire run (inputs, iterations, verdict, key recommendations, next actions) in `summary.md`.",
        "- End `summary.md` with a `## Hand-off` section stating the run's next step: for `spec`, its first line is the `/spec` objective; for `note`, the note for the person who acts next; for `none`, the reason the run ends here.",
        "- Finalize with the matching `--handoff`. The example uses `note`. While a question is held or a role is running, use `--status stopped --handoff none` to close the run.",
        finalize_snippet,
        "- `finalize` will update `output/index.md` so other projects can discover this run.",
    ]

    return (
        textwrap.dedent(
            "\n".join(
                base_section
                + question_mode_section
                + scope_section
                + rerun_section
                + roles_section
                + loop_section
                + decision_point_section
                + clarity_section
                + role_menu_section
                + integrator_duel_section
                + summary_section
            )
        ).strip()
        + "\n"
    )


def _resolve_studio_roles(args: argparse.Namespace) -> Tuple[Dict | None, List[RoleDetails] | None]:
    if args.phase.lower() != "studio":
        return None, None

    studio_root = get_studio_root()
    artifact_root = get_artifact_root()
    manifest = load_manifest(studio_root)
    try:
        pack_name = args.role_pack or default_role_pack_name(manifest)
        pack_data = load_role_pack(studio_root, pack_name)
        cli_overrides = list(args.roles or [])
        invited_roles = resolve_role_list(manifest, pack_data, cli_overrides)
        if not invited_roles:
            raise RoleConfigError(
                "Studio role selection resolved to zero roles. Adjust the pack or overrides."
            )
        role_overrides = load_role_overrides(artifact_root)
        role_details = build_role_details(manifest, invited_roles, overrides=role_overrides)
        role_meta: Dict = {
            "pack": pack_name,
            "overrides": cli_overrides,
            "invited": invited_roles,
            "role_overrides_applied": list(role_overrides.keys()) if role_overrides else [],
        }
        return role_meta, role_details
    except RoleConfigError as exc:
        raise RuntimeError(f"Studio role configuration error: {exc}") from exc


def _resolve_scopes(args: argparse.Namespace):
    if args.no_scopes:
        return None, None, None

    if args.scopes:
        scopes_path = Path(args.scopes)
        if not scopes_path.is_absolute():
            scopes_path = get_artifact_root() / scopes_path
    else:
        default_scopes = get_artifact_root() / ".studio" / "scopes.toml"
        if default_scopes.exists():
            scopes_path = default_scopes
        else:
            shipped_scopes = get_studio_root() / "config" / "scopes.toml"
            scopes_path = shipped_scopes if shipped_scopes.exists() else None

    if not scopes_path:
        if _run_depth(args) == "lite":
            raise ValueError("--depth lite needs a scopes configuration. Pass --scopes or use --depth full.")
        return None, None, None

    try:
        config = load_scopes_config(scopes_path)
        if _run_depth(args) == "lite":
            alignment = config.scopes[0]
            config = ScopesConfig(scopes=[alignment])
            allocations = {alignment.name: min(alignment.max_iterations, args.max_iterations)}
        else:
            allocations = allocate_iterations(config, args.max_iterations)
        meta: Dict = {
            "config_path": scopes_path.as_posix(),
            "scopes": [
                {"name": s.name, "focus": s.focus, "allocated_iterations": allocations[s.name],
                 "debate_mode": s.debate_mode}
                for s in config.scopes
            ],
            "total_iterations": sum(allocations.values()),
        }
        print(f"Loaded scopes config: {scopes_path}")
        print(f"- Total iteration budget: {meta['total_iterations']}")
        for scope_info in meta['scopes']:
            print(f"  - {scope_info['name']}: {scope_info['allocated_iterations']} iterations")
        return config, allocations, meta
    except FileNotFoundError as exc:
        raise RuntimeError(
            f"Scopes configuration file not found: {exc}\n\n"
            f"To fix:\n"
            f"1. Create .studio/scopes.toml with scope definitions, or\n"
            f"2. Use --no-scopes to disable scope-based iteration, or\n"
            f"3. See {get_studio_root() / 'docs' / 'SCOPES_GUIDE.md'} for examples"
        ) from exc
    except ValueError as exc:
        raise RuntimeError(
            f"Invalid scopes configuration: {exc}\n\n"
            f"To fix:\n"
            f"1. Check TOML syntax in your scopes config\n"
            f"2. Ensure all scopes have 'focus' and 'max_iterations' fields\n"
            f"3. See {get_studio_root() / 'docs' / 'SCOPES_GUIDE.md'} for valid examples"
        ) from exc


def _build_run_meta(
    phase: str,
    text: str,
    now: datetime,
    run_id: str,
    args: argparse.Namespace,
    studio_role_meta: Dict | None,
    scopes_meta: Dict | None,
) -> Dict:
    meta: Dict = {
        "run_id": run_id,
        "phase": phase,
        "input": text,
        "advocate_runtime": getattr(args, "runtime", None) or starting_runtime(),
        "budget_cap": args.budget if phase == "studio" else "",
        "max_iterations": args.max_iterations,
        "created_iso": now.isoformat(timespec="seconds"),
        "created_display": now.strftime("%Y-%m-%d %H:%M"),
        "status": "PENDING",
        "summary_path": "",
        "verdict": "",
        "iterations_run": None,
        "output_type": getattr(args, "mode", "deliverables"),
        "depth": _run_depth(args),
    }
    if studio_role_meta:
        meta["studio_roles"] = studio_role_meta
    if scopes_meta:
        meta["scopes"] = scopes_meta
    meta["storage"] = get_storage_stats()
    return meta


def _ensure_bridge_doc(artifact_root: Path, studio_root: Path) -> None:
    bridge_candidates = [
        artifact_root / "docs" / "studio-bridge.md",
        artifact_root / "studio-bridge.md",
    ]
    if any(c.exists() for c in bridge_candidates):
        return
    template_path = studio_root / "docs" / "STUDIO_BRIDGE_TEMPLATE.md"
    if not template_path.exists():
        return
    dest = artifact_root / "docs" / "studio-bridge.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    template = template_path.read_text(encoding="utf-8")
    template = template.replace(
        'export STUDIO_ROOT="/path/to/studio"',
        f'export STUDIO_ROOT="{studio_root}"',
    )
    dest.write_text(template, encoding="utf-8")
    print(f"  Created bridge doc: {dest}")
    print("  Fill in the canon table and project summary.")


def _scaffold_external_repo(artifact_root: Path, studio_root: Path) -> None:
    studio_dir = artifact_root / ".studio"
    fresh = not studio_dir.exists()

    studio_dir.mkdir(parents=True, exist_ok=True)
    (studio_dir / "output").mkdir(exist_ok=True)
    (studio_dir / "knowledge").mkdir(exist_ok=True)

    _ensure_bridge_doc(artifact_root, studio_root)

    if fresh:
        print(f"  Initialized .studio/ in {artifact_root}")


def prepare_run(args: argparse.Namespace) -> str:
    phase = args.phase.lower()
    if phase not in PHASE_DETAILS:
        raise ValueError(f"Unsupported phase '{phase}'.")
    text = args.text.strip()
    if not text:
        raise ValueError("Input text cannot be empty.")
    depth = _run_depth(args)
    if depth == "lite" and args.no_scopes:
        raise ValueError(
            "--depth lite runs only the alignment scope, so it cannot be combined with --no-scopes. "
            "Drop --no-scopes, or pass --depth full."
        )

    artifact_root = get_artifact_root()
    effective_details = apply_persona_overrides(
        PHASE_DETAILS, load_persona_overrides(artifact_root)
    )
    studio_root = get_studio_root()
    if artifact_root != studio_root:
        _scaffold_external_repo(artifact_root, studio_root)

    skip_cleanup = getattr(args, "skip_cleanup", False) or _env_flag(CLEANUP_SKIP_ENV)
    cleanup_dry = getattr(args, "cleanup_dry_run", False) or _env_flag(CLEANUP_DRY_ENV)
    if not skip_cleanup:
        _maybe_run_cleanup(dry_run=cleanup_dry)

    scopes_config, scopes_allocations, scopes_meta = _resolve_scopes(args)
    now = utc_now()
    timestamp_slug = now.strftime("%Y%m%d_%H%M%S")
    run_id = f"run_{phase}_{timestamp_slug}"
    run_dir = get_output_root() / phase / run_id

    try:
        run_dir.mkdir(parents=True, exist_ok=False)
    except FileExistsError:
        raise RuntimeError(
            f"Run directory {run_id} already exists. "
            f"This may be due to concurrent prepare commands or a timestamp collision. "
            f"Wait 1 second and retry, or use a different phase/text combination."
        )
    run_dir_abs = run_dir.resolve()

    studio_role_meta, studio_role_details = _resolve_studio_roles(args)
    meta = _build_run_meta(phase, text, now, run_id, args, studio_role_meta, scopes_meta)

    project_clarity = clarity.load_project_clarity(artifact_root)
    prev_run = _find_previous_run_dir(run_dir)
    had_prior = project_clarity is not None or prev_run is not None
    objective_changed = _objective_changed(project_clarity, prev_run, text)
    if objective_changed or project_clarity is None:
        (artifact_root / ".studio" / "clarity.json").unlink(missing_ok=True)
        project_clarity = clarity.empty_snapshot(text, run_id, now)

    instructions = build_instruction_doc(
        meta, run_dir, studio_role_details, scopes_config, scopes_allocations,
        clarity_snapshot=project_clarity,
        same_objective=(not objective_changed) if had_prior else None,
        phase_details=effective_details,
    )
    instructions_path = run_dir / "instructions.md"
    instructions_path.write_text(instructions, encoding="utf-8")
    instructions_abs_path = instructions_path.resolve()

    write_json(run_dir / "run.json", meta)
    rebuild_index()

    emit_json = getattr(args, "json", False)
    if emit_json:
        print(json.dumps({
            "run_id": run_id,
            "phase": phase,
            "run_dir": str(run_dir_abs),
            "instructions": str(instructions_abs_path),
            "scoped": bool(scopes_meta),
            "advocate_runtime": meta["advocate_runtime"],
            "contrarian_runtime": opposite_runtime(meta["advocate_runtime"]),
            "objective_changed": bool(objective_changed),
            "depth": depth,
        }))
    else:
        print(f"Prepared {run_id} ({phase})")
        author = meta["advocate_runtime"]
        print(f"- Advocate: {author}. Contrarian: {opposite_runtime(author)}.")
        print(f"- Run directory: {run_dir_abs}")
        print(f"- Instructions: {instructions_abs_path}")
        if depth == "lite":
            print("- Depth: lite (alignment only; pass --depth full for depth and polish)")
        else:
            print("- Depth: full")
        if objective_changed:
            print("- Fresh run: cleared stale clarity from previous objective")

        if scopes_meta:
            print(f"\n💡 Tip: Scopes are active. Work through {scopes_meta['scopes'][0]['name']} scope first.")
        else:
            print("\n💡 Tip: Want to optimize iteration budgets? Create .studio/scopes.toml")
            print(f"   See: {get_studio_root() / 'docs' / 'SCOPES_GUIDE.md'}")

    try:
        mode = getattr(args, "mode", "deliverables")
        roles_str = ",".join(r.name for r in (studio_role_details or []))
        scoped = "true" if scopes_meta else "false"
        log_line = f"{now.isoformat(timespec='seconds')} | prepare | {phase} | {mode} | roles={roles_str} | scoped={scoped} | depth={depth}\n"
        _append_usage_line(artifact_root, log_line)
    except Exception:
        pass

    storage_stats = meta.get("storage", {})
    if storage_stats.get("cleanup_suggested", False) and not emit_json:
        print(f"\n🧹 Storage Tip: You have {storage_stats['total_size_mb']}MB of Studio artifacts")
        print(f"   (oldest: {storage_stats['oldest_artifact_days']} days ago). Consider cleanup:")
        print(f"   {_entrypoint()} cleanup --dry-run  # Preview what would be deleted")
        print(f"   {_entrypoint()} cleanup           # Execute cleanup")

    return run_id


def _main_checkout_usage_log(artifact_root: Path) -> Optional[Path]:
    try:
        top_level = _git(artifact_root, "rev-parse", "--show-toplevel")
        if top_level is None:
            return None
        worktrees = _git(artifact_root, "worktree", "list", "--porcelain", "-z")
        if not worktrees:
            return None
        main_record = worktrees.split("\0\0", 1)[0]
        main_worktree, *attributes = main_record.split("\0")
        if not main_worktree.startswith("worktree ") or "bare" in attributes:
            return None
        main_checkout = Path(main_worktree.removeprefix("worktree ")).resolve()
        top_level_path = Path(top_level).resolve()
        if main_checkout == top_level_path:
            return None
        relative_artifact_root = artifact_root.resolve().relative_to(top_level_path)
        matching_directory = main_checkout / relative_artifact_root
        if matching_directory.is_dir():
            return matching_directory / ".studio" / "usage.log"
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return None


def _append_usage_line(artifact_root: Path, log_line: str) -> None:
    main_log = _main_checkout_usage_log(artifact_root)
    if main_log is not None:
        try:
            main_log.parent.mkdir(parents=True, exist_ok=True)
            main_log_file = open(main_log, "a", encoding="utf-8")
        except OSError:
            pass
        else:
            try:
                with main_log_file:
                    main_log_file.write(log_line)
            except OSError as error:
                print(f"Warning: could not write the usage log at {main_log}: {error}", file=sys.stderr)
            return
    local_log = artifact_root / ".studio" / "usage.log"
    local_log.parent.mkdir(parents=True, exist_ok=True)
    with open(local_log, "a", encoding="utf-8") as local_log_file:
        local_log_file.write(log_line)


def _ordered_agent_files(run_dir: Path, phase: str, kind: str) -> List[Path]:
    if phase == "studio":
        paths = list(run_dir.glob(f"{kind}--*--*.md"))

        def studio_key(path: Path) -> Tuple[str, int, str]:
            _, role, scope, iteration = parse_role_filename(path.name)
            return (scope or "", iteration, role)

        paths.sort(key=studio_key)
    else:
        paths = list(run_dir.glob(f"{kind}_*.md"))

        def simple_key(path: Path) -> int:
            suffix = path.stem.split("_")[-1]
            return int(suffix) if suffix.isdigit() else 0

        paths.sort(key=simple_key)
    return paths


def _count_rejections(run_dir: Path, phase: str) -> int:
    paths = _ordered_agent_files(run_dir, phase, "contrarian")
    rejections = 0
    for path in paths[:-1]:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        if extract_verdict(text) == "REJECTED":
            rejections += 1
    return rejections


def _write_session_record(
    run_dir: Path,
    meta: Dict,
    phase: str,
    run_id: str,
    clarity_mean_before: Optional[float],
    clarity_mean_after: Optional[float],
    clarity_topics_touched: int,
) -> None:
    try:
        record = build_session_record(
            run_id=run_id,
            repo=_project_name(),
            phase=phase,
            mode=meta.get("output_type", "deliverables"),
            finalized_iso=meta.get("updated_iso")
            or utc_now().isoformat(timespec="seconds"),
            verdict=meta.get("verdict", ""),
            iterations=meta.get("iterations_run") or 0,
            max_iterations=meta.get("max_iterations") or 0,
            rejections=_count_rejections(run_dir, phase),
            decisions=load_decisions_json(run_dir),
            clarity_mean_before=clarity_mean_before,
            clarity_mean_after=clarity_mean_after,
            clarity_topics_touched=clarity_topics_touched,
        )
        write_json(run_dir / "session.json", record)
    except Exception as exc:
        print(f"Session record skipped: {exc}", file=sys.stderr)


def _debate_verdict(run_dir: Path, phase: str) -> Optional[str]:
    if phase == "studio":
        verdict_file = run_dir / "integrator.md"
    else:
        contrarian_files = _ordered_agent_files(run_dir, phase, "contrarian")
        if not contrarian_files:
            return None
        verdict_file = contrarian_files[-1]
    if not verdict_file.exists():
        return None
    verdict = extract_verdict(verdict_file.read_text(encoding="utf-8"))
    if verdict == "UNKNOWN":
        return None
    return verdict


def _final_verdict(
    run_dir: Path, phase: str, status: str, requested_verdict: Optional[str]
) -> Optional[str]:
    requested = requested_verdict.upper() if requested_verdict else None
    if status == STOPPED_STATUS:
        return requested
    debate_verdict = _debate_verdict(run_dir, phase)
    if debate_verdict is None:
        return requested
    if requested is not None and requested != debate_verdict:
        raise ValueError(
            f"--verdict {requested} does not match the debate's verdict, {debate_verdict}. Nothing was written.\n"
            f"  Fix: drop --verdict to record {debate_verdict}, or finalize with --status stopped.\n"
            f"  See .claude/commands/run-phase.md"
        )
    return debate_verdict


def finalize_run(args: argparse.Namespace) -> None:
    run_id = args.run_id
    phase = (args.phase or _phase_from_run_id(run_id)).lower()
    run_dir = get_output_root() / phase / run_id
    meta_path = run_dir / "run.json"
    if not meta_path.exists():
        raise FileNotFoundError(f"Could not find metadata for {run_id} at {meta_path}")

    handoff_kind = getattr(args, "handoff", None)
    if handoff_kind not in HANDOFF_KINDS:
        raise ValueError(
            f"finalize needs --handoff spec, note or none, with the next step under {HANDOFF_HEADING} in summary.md. Nothing was written."
        )

    meta = load_json(meta_path)
    meta["status"] = args.status.upper()
    stopped = meta["status"] == STOPPED_STATUS
    records = run_dir / ".roles"
    records.mkdir(exist_ok=True)
    with _exclusive_lock(records / "launch.lock"):
        refusal = launch_refusal(run_dir, None)
        held_run_may_stop = stopped and handoff_kind == "none"
        if refusal is not None and not held_run_may_stop:
            raise ValueError(
                refusal_message(refusal, run_dir)
                + "\nWhile this holds, the run can only stop: finalize --status stopped --handoff none."
                + "\n" + json.dumps(refusal, indent=2)
            )
        final_verdict = _final_verdict(run_dir, phase, meta["status"], args.verdict)
        if args.summary:
            meta["summary_path"] = args.summary
        summary_path = _ensure_summary_path(meta, run_dir)

        (
            iterations_count,
            completed_roles,
            missing_roles,
            handoff_text,
        ) = _validate_artifacts(phase, run_dir, summary_path, meta)

        if meta.get("advocate_runtime") and not stopped:
            verify_roles(run_dir, meta)

        meta["handoff"] = {"kind": handoff_kind, "text": handoff_text}
        if final_verdict:
            meta["verdict"] = final_verdict
        if not stopped and args.iterations_run is not None:
            iterations_count = args.iterations_run
        meta["iterations_run"] = iterations_count
        if phase == "studio":
            studio_meta = meta.setdefault("studio_roles", {})
            studio_meta["completed"] = completed_roles
            studio_meta["missing"] = missing_roles
        meta["updated_iso"] = utc_now().isoformat(timespec="seconds")

        write_json(meta_path, meta)
    rebuild_index()
    _append_run_log(meta)
    _maybe_notify(run_dir)

    clarity_mean_before: Optional[float] = None
    clarity_mean_after: Optional[float] = None
    clarity_topics_touched = 0

    existing = load_decisions_json(run_dir)
    extracted = extract_decisions_from_run(run_dir)
    if existing or extracted:
        merge_decisions(existing, extracted)
        save_decisions_json(run_dir, existing)
        has_answers = any(dp.answer is not None for dp in existing)
        decisions_path = run_dir / "decisions.md"
        if has_answers:
            decisions_path.write_text(
                format_settled_decisions(existing), encoding="utf-8"
            )
        else:
            decisions_path.write_text(
                format_decisions_log(existing), encoding="utf-8"
            )
        print(f"Generated {decisions_path.name} with {len(existing)} decision point(s)")

        art_root = get_artifact_root()
        context = clarity.detect_context_scope(meta.get("input", ""))
        prior = clarity.load_project_clarity(art_root)
        snapshot = clarity.compute_clarity_snapshot(
            existing, context, run_id=run_id, prior_snapshot=prior
        )
        clarity.save_clarity_json(run_dir / "clarity.json", snapshot)
        clarity.save_project_clarity(art_root, snapshot)
        print(f"Updated clarity scores ({len(snapshot.topics)} topic(s), mean: {snapshot.mean_score:.2f})")

        clarity_mean_before = prior.mean_score if prior is not None else None
        clarity_mean_after = snapshot.mean_score
        clarity_topics_touched = len(snapshot.topics)

    findings_path = run_dir / "findings.json"
    if not findings_path.exists():
        findings = extract_findings_from_run(run_dir)
        if findings:
            save_findings_json(run_dir, findings)
            print(f"Generated {findings_path.name} with {len(findings)} finding(s)")
    _report_unverified_findings(findings_path, run_dir)

    _write_session_record(
        run_dir,
        meta,
        phase,
        run_id,
        clarity_mean_before,
        clarity_mean_after,
        clarity_topics_touched,
    )

    print(f"Finalized {run_id} ({phase}) → {meta['status']}")
    _print_handoff(meta["handoff"], summary_path)

    if meta['status'] == 'COMPLETED' and meta.get('verdict') == 'REJECTED':
        print("\n💡 Run was rejected. Consider:")
        print("   1. Review rejection reasons in contrarian files")
        print("   2. Prepare a rerun with revised approach")
        print("   3. Rerun will automatically inject failure context")


def _print_handoff(handoff: Dict, summary_path: Path) -> None:
    if handoff["kind"] == "spec":
        first_line = handoff["text"].split("\n", 1)[0].rstrip()
        objective = json.dumps(first_line, ensure_ascii=False)
        print(f"\nNext: /spec {objective}")
        print(f"   Full hand-off: {summary_path.resolve()}")
    elif handoff["kind"] == "note":
        print("\nHand-off note:")
        print(handoff["text"])
    else:
        print(f"\nHand-off: none. The reason is recorded under {HANDOFF_HEADING} in summary.md.")


def _report_unverified_findings(findings_path: Path, run_dir: Path) -> None:
    if not findings_path.exists():
        return
    try:
        findings = load_findings_json(run_dir)
    except (OSError, ValueError):
        return

    unverified = [
        f for f in findings
        if str(f.confidence).lower() == "medium" and f.verified_confidence is None
    ]
    if not unverified:
        return

    print(
        f"\n⚖️  {len(unverified)} medium-confidence finding(s) have had no second opinion."
    )
    print("   A fresh agent re-checks each one from its quote alone, never the")
    print("   contrarian's reasoning, and writes an adjusted confidence back:")
    print(f"\n     /studio:finding-verifier {run_dir}\n")


def _maybe_notify(run_dir: Path) -> None:
    try:
        config = load_integrations_config(get_artifact_root())
    except Exception as exc:
        print(f"Notify skipped (config error): {exc}", file=sys.stderr)
        return
    if not any(config.get(t, {}).get("enabled") for t in ("slack", "n8n")):
        return
    try:
        for line in notify_run(run_dir, config):
            print(f"Notify: {line}")
    except Exception as exc:
        print(f"Notify failed: {exc}", file=sys.stderr)


def rebuild_index() -> None:
    base_output = get_output_root()
    entries = collect_runs(base_output)
    write_index(entries, base_output / "index.md")


def _normalize_prepare_roles_tokens(argv: Sequence[str]) -> List[str]:
    normalized: List[str] = []
    index = 0
    while index < len(argv):
        token = argv[index]

        if token.startswith("--roles="):
            normalized.append(token)
            index += 1
            continue

        if token != "--roles":
            normalized.append(token)
            index += 1
            continue

        index += 1
        collected: List[str] = []
        while index < len(argv):
            candidate = argv[index]
            if candidate.startswith("--"):
                break
            if candidate in SUBCOMMANDS:
                break
            collected.append(candidate)
            index += 1

        for role in collected:
            normalized.append(f"--roles={role}")

    return normalized


def _normalize_cli_args(argv: Sequence[str]) -> List[str]:
    if not argv:
        return []
    if argv[0] != "prepare":
        return list(argv)
    return _normalize_prepare_roles_tokens(argv)


def parse_cli_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = build_parser()
    raw_args = list(argv) if argv is not None else sys.argv[1:]
    normalized_args = _normalize_cli_args(raw_args)
    return parser.parse_args(normalized_args)


def _add_artifact_root_arg(subparser: argparse.ArgumentParser) -> None:
    subparser.add_argument(
        "--artifact-root",
        type=Path,
        default=None,
        help="Override where artifacts are written. Defaults to cwd (external repo) or Studio root.",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Studio run helper.")
    subparsers = parser.add_subparsers(dest="command", required=True)
    import forge
    forge.add_parser(subparsers)
    add_debate_parser(subparsers)
    import repeats
    repeats.add_parser(subparsers)

    prepare_parser = subparsers.add_parser("prepare", help="Create a new run_id and instructions.")
    prepare_parser.add_argument("--runtime", choices=RUNTIMES, help="Runtime for every advocate in this run.")
    prepare_parser.add_argument(
        "--phase",
        required=True,
        choices=sorted(PHASE_DETAILS.keys()),
        help="Studio phase to run.",
    )
    prepare_parser.add_argument(
        "--text",
        required=True,
        help="Idea/objective text that seeds the run.",
    )
    prepare_parser.add_argument(
        "--budget",
        default="$0-20/mo",
        help="Budget cap (only used with --phase studio).",
    )
    prepare_parser.add_argument(
        "--max-iterations",
        type=int,
        default=3,
        help="Iteration cap for Advocate/Contrarian loop.",
    )
    prepare_parser.add_argument(
        "--role-pack",
        help="Studio-only: role pack preset to load (defaults to manifest setting).",
    )
    prepare_parser.add_argument(
        "--roles",
        action="append",
        default=None,
        help=(
            "Studio-only: role overrides like +qa or -marketing. "
            "You can pass them as '--roles +qa -marketing' or repeated '--roles=+qa --roles=-marketing'."
        ),
    )
    prepare_parser.add_argument(
        "--mode",
        choices=["deliverables", "questions"],
        default="deliverables",
        help="Output mode: 'deliverables' (default) produces specs; 'questions' surfaces open questions.",
    )
    prepare_parser.add_argument(
        "--scopes",
        type=Path,
        default=None,
        help="Path to scopes TOML config (default: .studio/scopes.toml if exists).",
    )
    prepare_parser.add_argument(
        "--no-scopes",
        action="store_true",
        help="Disable scope-based iteration (skip default .studio/scopes.toml).",
    )
    prepare_parser.add_argument(
        "--depth",
        choices=["lite", "full"],
        default="full",
        help="'lite' runs only the first configured scope (alignment); 'full' runs every scope.",
    )
    prepare_parser.add_argument(
        "--skip-cleanup",
        action="store_true",
        help="Skip the automatic cleanup pass that enforces age/size budgets.",
    )
    prepare_parser.add_argument(
        "--cleanup-dry-run",
        action="store_true",
        help="Preview cleanup deletions without removing any files.",
    )
    prepare_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit a machine-readable JSON object {run_id, run_dir, instructions, phase, ...} "
             "as the final line of stdout (instead of the prose summary + tips).",
    )
    _add_artifact_root_arg(prepare_parser)

    finalize_parser = subparsers.add_parser("finalize", help="Mark a run completed: refresh index, write session.json, append the run log.")
    finalize_parser.add_argument(
        "--phase",
        required=False,
        default=None,
        choices=sorted(PHASE_DETAILS.keys()),
        help="Phase the run belongs to (optional — derived from --run-id when omitted).",
    )
    finalize_parser.add_argument(
        "--run-id",
        required=True,
        help="Run identifier created via `prepare`.",
    )
    finalize_parser.add_argument(
        "--status",
        default="COMPLETED",
        help="Final status label (default: COMPLETED).",
    )
    finalize_parser.add_argument(
        "--summary",
        help="Override summary path recorded in the index.",
    )
    finalize_parser.add_argument(
        "--verdict",
        help="Final verdict (APPROVED/REJECTED/N/A).",
    )
    finalize_parser.add_argument(
        "--handoff",
        required=True,
        choices=HANDOFF_KINDS,
        help="The run's next step: spec, note or none. Its text is the ## Hand-off section of summary.md.",
    )
    finalize_parser.add_argument(
        "--iterations-run",
        type=int,
        help="Override the iteration count. Stopped runs always count their role artifacts.",
    )
    _add_artifact_root_arg(finalize_parser)

    cleanup_parser = subparsers.add_parser(
        "cleanup", help="Manually enforce cleanup thresholds."
    )
    cleanup_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report what would be deleted without removing files.",
    )
    _add_artifact_root_arg(cleanup_parser)

    validate_parser = subparsers.add_parser(
        "validate", help="Validate Studio run outputs (documents and/or code)."
    )
    validate_parser.add_argument(
        "--phase",
        required=False,
        default=None,
        choices=sorted(PHASE_DETAILS.keys()),
        help="Phase the run belongs to (optional — derived from --run-id when omitted).",
    )
    validate_parser.add_argument(
        "--run-id",
        required=True,
        help="Run identifier to validate.",
    )
    validate_parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Path to validation config TOML (default: .studio/validation.toml).",
    )
    _add_artifact_root_arg(validate_parser)

    record_parser = subparsers.add_parser(
        "record-decisions", help="Record an answered decision into a run's decisions.json."
    )
    record_parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Path to the run directory.",
    )
    record_parser.add_argument(
        "--question",
        default=None,
        help="The decision question text (required unless --decisions-file is used).",
    )
    record_parser.add_argument(
        "--answer",
        default=None,
        help="The answer to the decision (required unless --decisions-file is used).",
    )
    record_parser.add_argument(
        "--priority",
        default=None,
        choices=["P0", "P1", "P2"],
        help="Decision priority level (required unless --decisions-file is used).",
    )
    record_parser.add_argument(
        "--source",
        default=None,
        help="Source file the decision came from (optional).",
    )
    record_parser.add_argument(
        "--unblocks",
        default="",
        help="What this decision unblocks (optional).",
    )
    record_parser.add_argument(
        "--answered-by",
        default="user",
        help="Who answered: 'user' or 'assumption' (default: user).",
    )
    record_parser.add_argument(
        "--decisions-file",
        type=Path,
        default=None,
        help="Path to a JSON file with multiple decisions to record at once.",
    )

    check_parser = subparsers.add_parser(
        "check-decisions", help="Parse decision points from a single agent output file."
    )
    check_parser.add_argument(
        "--file",
        type=Path,
        required=True,
        help="Path to an agent output file to scan for decision points.",
    )

    extract_parser = subparsers.add_parser(
        "extract-decisions", help="Extract decision points from agent files in a run directory."
    )
    extract_parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Path to the run directory.",
    )
    extract_parser.add_argument(
        "--scope",
        default=None,
        help="Filter by scope (e.g., 'alignment', 'S1', 'depth', 'S2').",
    )
    extract_parser.add_argument(
        "--all",
        action="store_true",
        dest="show_all",
        help="Show all decisions including already-settled ones (default: only unsettled).",
    )
    extract_parser.add_argument(
        "--json",
        action="store_true",
        help="Emit machine-readable JSON {count, decisions:[...]} instead of markdown (gate on count, not empty stdout).",
    )

    held_parser = subparsers.add_parser(
        "held-decisions",
        help="List the run's P0/P1 questions that have no owner answer; exit 1 while any is held.",
    )
    held_parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Path to the run directory.",
    )

    inject_parser = subparsers.add_parser(
        "inject-context", help="Generate context block for the next agent in a scoped run."
    )
    inject_parser.add_argument(
        "--run-dir",
        type=Path,
        required=True,
        help="Path to the run directory.",
    )
    inject_parser.add_argument(
        "--scope",
        required=True,
        help="Current scope name (alignment, depth, polish).",
    )
    inject_parser.add_argument(
        "--role",
        required=True,
        help="Role name (e.g., marketing, engineering).",
    )
    inject_parser.add_argument(
        "--stance",
        required=True,
        choices=["advocate", "contrarian"],
        help="Agent stance.",
    )
    inject_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory.",
    )

    where_parser = subparsers.add_parser(
        "where", help="Report the engine that runs here, its project and whether its cache entry verifies."
    )
    where_parser.add_argument(
        "--engine-dir",
        action="store_true",
        help="Print only the engine directory.",
    )

    init_parser = subparsers.add_parser(
        "init", help="Pin this repository to a Studio release tag in .studio/VERSION."
    )
    init_parser.add_argument(
        "--target",
        type=Path,
        help="Run the legacy installer into this project directory.",
    )
    init_parser.add_argument(
        "--to",
        help="The release tag to pin. Defaults to the tag of the engine that runs this command.",
    )
    init_parser.add_argument(
        "--no-hook",
        action="store_true",
        help="Do not install the SessionStart update-check hook. This covers this "
             "run only; to keep it off, create .studio/update-check.off.",
    )
    init_parser.add_argument(
        "--no-finish-check",
        action="store_true",
        help="Do not install the Stop finish-check hook, which holds the first "
             "stop of each turn open once to ask whether anything was left undone. This "
             "covers this run only; to keep it off, create "
             ".studio/finish-check.off.",
    )

    migrate_parser = subparsers.add_parser(
        "migrate", help="Move a legacy install to its pin: retire the old hooks and delete the installed files "
                        "that are unchanged since Studio wrote them."
    )
    migrate_parser.add_argument("--to", help="The release tag to migrate to. Under a tag pin it must equal the pin.")
    migrate_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print what the migration would do now as one JSON object and write nothing.",
    )

    prompt_parser = subparsers.add_parser(
        "prompt", help="Print a command's prompt body as this release ships it, without its frontmatter."
    )
    prompt_parser.add_argument("name", help="The command name, such as forge.")
    prompt_parser.add_argument("--to", help="The release tag to read from when the repository has no pin.")

    findings_parser = subparsers.add_parser(
        "findings", help="Select a run's Medium-confidence findings for a second opinion, or write the verdicts back."
    )
    findings_steps = findings_parser.add_subparsers(dest="findings_step", required=True)
    findings_select_parser = findings_steps.add_parser(
        "select", help="Print the Medium-confidence findings as [{index, quote}]."
    )
    findings_select_parser.add_argument("run_dir", type=Path, help="The run directory holding findings.json.")
    findings_apply_parser = findings_steps.add_parser(
        "apply", help="Write adjusted confidences back from a verdicts file."
    )
    findings_apply_parser.add_argument("run_dir", type=Path, help="The run directory holding findings.json.")
    findings_apply_parser.add_argument(
        "verdicts", type=Path,
        help='A JSON file holding [{"index": <int>, "verdict": "confirmed" | "unconfirmed" | "uncertain"}].',
    )

    check_install_parser = subparsers.add_parser(
        "check-install", help="Check if installed Studio is up to date."
    )
    check_install_parser.add_argument(
        "--target",
        type=Path,
        required=True,
        help="Path to the target project directory.",
    )
    check_install_parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Skip the network fetch of the Studio source's remote; compare "
             "against cached refs only (for offline use).",
    )

    check_updates_parser = subparsers.add_parser(
        "check-updates",
        help="Print the session brief: unfinished work, spec problems, the pack note, "
             "and a pointer to the migration while an old Studio hook is still "
             "registered. Silent when there is none. Invoked by the SessionStart hook.",
    )
    check_updates_parser.add_argument(
        "--target",
        type=Path,
        required=True,
        help="Path to the target project directory.",
    )

    install_guard_parser = subparsers.add_parser(
        "install-guard",
        help="Register the command guard in a repository's .claude/settings.local.json. "
             "For a Studio source checkout, which has no install step; install and "
             "update register it everywhere else.",
    )
    install_guard_parser.add_argument(
        "--target",
        type=Path,
        required=True,
        help="Path to the repository whose settings get the guard.",
    )

    update_parser = subparsers.add_parser(
        "update", help="Update installed Studio from source."
    )
    update_parser.add_argument(
        "--target",
        type=Path,
        required=True,
        help="Path to the target project directory.",
    )
    update_parser.add_argument(
        "--force",
        action="store_true",
        help="Overwrite even locally-modified snapshot files (default: refuse and list them).",
    )
    update_parser.add_argument(
        "--no-fetch",
        action="store_true",
        help="Skip the network fetch of the Studio source's remote; compare "
             "against cached refs only (for offline use).",
    )
    update_parser.add_argument(
        "--no-hook",
        action="store_true",
        help="Do not install the SessionStart update-check hook. This covers this "
             "run only; the next plain update puts it back, so to keep it off "
             "create .studio/update-check.off.",
    )
    update_parser.add_argument(
        "--no-finish-check",
        action="store_true",
        help="Remove (or skip installing) the Stop finish-check hook, which "
             "holds the first stop of each turn open once to ask whether anything was "
             "left undone. This covers this run only; the next plain update puts "
             "it back, so to keep it off create .studio/finish-check.off.",
    )
    update_parser.add_argument(
        "--pull-source",
        action="store_true",
        help="Fast-forward your own Studio SOURCE checkout to origin before "
             "installing, when it is cleanly behind (overrides the source config).",
    )

    show_clarity_parser = subparsers.add_parser(
        "show-clarity", help="Display current project clarity scores."
    )
    show_clarity_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory.",
    )

    set_clarity_parser = subparsers.add_parser(
        "set-clarity", help="Override a topic's clarity score."
    )
    set_clarity_parser.add_argument("--topic", required=True, help="Topic slug.")
    set_clarity_parser.add_argument("--score", type=float, default=None, help="Override score (0.0-1.0).")
    set_clarity_parser.add_argument("--reset", action="store_true", help="Remove user override.")
    set_clarity_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory.",
    )

    recompute_clarity_parser = subparsers.add_parser(
        "recompute-clarity", help="Recompute clarity from a run's decisions."
    )
    recompute_clarity_parser.add_argument(
        "--phase", required=False, default=None, choices=sorted(PHASE_DETAILS.keys()),
        help="Phase the run belongs to (optional — derived from --run-id when omitted).",
    )
    recompute_clarity_parser.add_argument("--run-id", required=True)
    recompute_clarity_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory.",
    )

    stats_parser = subparsers.add_parser(
        "stats", help="Cross-run diagnostics: shipped features, verdicts, decisions, usage."
    )
    stats_parser.add_argument(
        "--phase", default=None, choices=sorted(PHASE_DETAILS.keys()),
        help="Filter to a single phase.",
    )
    stats_parser.add_argument("--json", action="store_true", help="Emit aggregated stats as JSON.")
    stats_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory.",
    )

    notify_parser = subparsers.add_parser(
        "notify", help="Post a run digest to configured Slack/n8n webhooks."
    )
    notify_parser.add_argument("--run-dir", type=Path, required=True, help="Path to the run directory.")
    notify_parser.add_argument("--dry-run", action="store_true", help="Build and print payloads without posting.")
    notify_parser.add_argument(
        "--artifact-root", type=Path, default=None,
        help="Override artifact root directory (where .studio/integrations.toml lives).",
    )

    offload_parser = subparsers.add_parser(
        "offload", help="Analyze CLAUDE.md for offload opportunities."
    )
    offload_parser.add_argument("--target", type=Path, default=Path("."), help="Directory containing the CLAUDE.md to analyze.")
    offload_parser.add_argument("--apply", action="store_true", help="Apply changes after report.")
    offload_parser.add_argument("--rollback", action="store_true", help="Restore from most recent backup.")
    offload_parser.add_argument("--verify", action="store_true", help="Run canary verification.")

    check_specs_parser = subparsers.add_parser(
        "check-specs",
        help="Check every spec in the repository's specs directory against Studio's spec "
             "convention and print each problem. Exits 1 when it finds any.",
    )
    check_specs_parser.add_argument(
        "--target", type=Path, default=Path("."),
        help="Path to the project directory whose specs to check.",
    )

    check_packs_parser = subparsers.add_parser(
        "check-packs",
        help="Run each declared pack's asset command and judge its report against the pack's contract.",
    )
    check_packs_parser.add_argument(
        "--config", type=Path, default=None,
        help="The config that declares the packs. Defaults to the repository's .studio/implementation_loop.toml.",
    )

    setup_parser = subparsers.add_parser(
        "setup", help="Configure Studio for a project (roles, personas, scopes, cleanup, unstale)."
    )
    setup_parser.add_argument(
        "--target", type=Path, default=Path("."),
        help="Path to the target project directory.",
    )
    setup_parser.add_argument(
        "--status", action="store_true",
        help="Show current setup configuration status.",
    )
    setup_parser.add_argument(
        "--list-claude-sources", action="store_true",
        help="List the commands and skills eligible for conversion and the excluded paths.",
    )
    setup_parser.add_argument(
        "--defaults", action="store_true",
        help="Apply all default configuration non-interactively.",
    )
    setup_parser.add_argument(
        "--answers", type=str, default=None,
        help="Apply configuration from a JSON answers file, or from a JSON object given inline.",
    )
    setup_parser.add_argument(
        "--role-pack", type=str, default=None,
        help="Set role pack (shorthand for role_pack step).",
    )
    setup_parser.add_argument(
        "--roles", nargs="*", default=None,
        help="Role overrides (+role to add, -role to remove). Use with --role-pack.",
    )

    return parser


def validate_run(args: argparse.Namespace) -> None:
    run_id = args.run_id
    phase = (args.phase or _phase_from_run_id(run_id)).lower()
    run_dir = get_output_root() / phase / run_id
    
    if not run_dir.exists():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")
    
    config_path = args.config
    if not config_path:
        config_path = get_artifact_root() / ".studio" / "validation.toml"
    
    if not config_path.exists():
        print(f"Warning: Validation config not found at {config_path}")
        print("Using default validation rules.")
        config = {}
    else:
        with open(config_path, "rb") as f:
            config = tomllib.load(f)
    
    print(f"\n{'='*60}")
    print(f"Validating {run_id} ({phase} phase)")
    print(f"{'='*60}\n")
    
    doc_validator = DocumentValidator()
    
    discussion_key = f"{phase}_phase.discussion"
    required_sections = config.get(discussion_key, {}).get("required_sections", [])
    
    print("## Discussion Phase Validation\n")
    
    if required_sections:
        print(f"Checking for required sections: {', '.join(required_sections)}\n")
    
    result = doc_validator.validate_run(run_dir, phase)
    
    if result.passed:
        print("✓ All document checks PASSED")
    else:
        print("✗ Document validation FAILED")
        print("\nIssues:")
        for issue in result.issues:
            print(f"  - {issue}")
    
    if result.warnings:
        print("\nWarnings:")
        for warning in result.warnings:
            print(f"  ⚠ {warning}")
    
    impl_key = f"{phase}_phase.implementation"
    if impl_key in config:
        print("\n## Implementation Phase Validation\n")
        
        impl_config = config[impl_key]
        checks = impl_config.get("checks", [])
        timeout = impl_config.get("timeout", 60)
        
        if checks:
            code_validator = CodeValidator(timeout=timeout)
            
            impl_file = run_dir / "implementation.md"
            integrator_file = run_dir / "integrator.md"
            
            if not impl_file.exists() and not integrator_file.exists():
                print("⚠ No implementation artifacts found (implementation.md or integrator.md)")
                print("  Skipping code validation.")
            else:
                print(f"Running code checks: {', '.join(checks)}\n")
                
                check_results = code_validator.validate_implementation(run_dir, checks)
                
                passed_count = sum(1 for r in check_results if r.passed)
                total_count = len(check_results)
                
                print(f"Results: {passed_count}/{total_count} checks passed\n")
                
                for check_result in check_results:
                    if check_result.passed:
                        print(f"  ✓ {check_result.check_name} - PASSED ({check_result.duration_seconds:.2f}s)")
                    else:
                        print(f"  ✗ {check_result.check_name} - FAILED ({check_result.duration_seconds:.2f}s)")
                        error_lines = check_result.output.split('\n')[:5]
                        for line in error_lines:
                            if line.strip():
                                print(f"      {line}")
    
    print(f"\n{'='*60}")
    print("Validation complete")
    print(f"{'='*60}\n")


_REQUIRED_DECISION_FIELDS = ("priority", "question", "answer")


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _incomplete_entries_message(entries: list) -> str:
    problems = []
    for position, entry in enumerate(entries, start=1):
        if not isinstance(entry, dict):
            problems.append(f"entry {position} is not an object")
            continue
        for field_name in _REQUIRED_DECISION_FIELDS:
            if _is_blank(entry.get(field_name)):
                problems.append(f"entry {position} has no {field_name}")
    if not problems:
        return ""
    return (
        "The decisions file was not recorded: " + "; ".join(problems) + ". "
        "Every entry needs a priority, a question and an answer. Nothing was written."
    )


def record_decisions(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    decisions = load_decisions_json(run_dir)
    existing_qs = {dp.question for dp in decisions}

    def _append(dp: DecisionPoint) -> None:
        if dp.question in existing_qs:
            for i, existing in enumerate(decisions):
                if existing.question == dp.question:
                    decisions[i] = dp
                    print(f"Updated [{dp.priority}] {dp.question} -> {dp.answer}")
                    return
        existing_qs.add(dp.question)
        decisions.append(dp)
        print(f"Recorded [{dp.priority}] {dp.question} -> {dp.answer}")

    if args.decisions_file:
        batch_data = json.loads(args.decisions_file.read_text(encoding="utf-8"))
        incomplete = _incomplete_entries_message(batch_data)
        if incomplete:
            raise ValueError(incomplete)
        for d in batch_data:
            _append(DecisionPoint(
                priority=d["priority"],
                question=d["question"],
                unblocks=d.get("unblocks", ""),
                answer=d["answer"],
                answered_by=d.get("answered_by", "user"),
                source_file=d.get("source_file"),
            ))
    else:
        if _is_blank(args.question) or _is_blank(args.answer) or _is_blank(args.priority):
            raise ValueError(
                "Single-decision mode requires --question, --answer, and --priority. "
                "Use --decisions-file for batch mode."
            )
        _append(DecisionPoint(
            priority=args.priority,
            question=args.question,
            unblocks=args.unblocks,
            answer=args.answer,
            answered_by=args.answered_by,
            source_file=args.source,
        ))

    save_decisions_json(run_dir, decisions)

    settled_md = format_settled_decisions(decisions)
    (run_dir / "decisions.md").write_text(settled_md, encoding="utf-8")

    print(f"  decisions.json: {run_dir / 'decisions.json'}")
    print(f"  decisions.md:   {run_dir / 'decisions.md'}")


def _decision_to_dict(dp) -> dict:
    return {
        "priority": dp.priority,
        "question": dp.question,
        "unblocks": dp.unblocks,
        "options": dp.options,
        "source_file": dp.source_file,
    }


def check_decisions(args: argparse.Namespace) -> None:
    file_path = Path(args.file)
    if not file_path.is_file():
        raise FileNotFoundError(f"File not found: {file_path}")

    text = file_path.read_text(encoding="utf-8")
    points = parse_decision_points(text, source_file=file_path.name)

    grouped: dict[str, list[dict]] = {"P0": [], "P1": [], "P2": []}
    for dp in points:
        entry = _decision_to_dict(dp)
        grouped[entry.pop("priority")].append(entry)

    print(json.dumps(grouped, indent=2))


def extract_decisions(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    all_decisions = extract_decisions_from_run(run_dir)

    scope_filter = getattr(args, "scope", None)
    if scope_filter:
        scope_tag = f"S{scope_filter[-1]}" if scope_filter[0].isalpha() else scope_filter
        all_decisions = [
            dp for dp in all_decisions
            if dp.source_file and scope_tag in dp.source_file
        ]

    if not getattr(args, "show_all", False):
        settled = load_decisions_json(run_dir)
        all_decisions = filter_unsettled(all_decisions, settled)

    if getattr(args, "json", False):
        decisions = [_decision_to_dict(dp) for dp in all_decisions]
        print(json.dumps({"count": len(decisions), "decisions": decisions}, indent=2))
        return

    if not all_decisions:
        return

    print(format_decisions_log(all_decisions))


def report_held_decisions(args: argparse.Namespace) -> int:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    report = gate_report(run_dir, None)
    print(json.dumps(report, indent=2))
    if not report["held"] and not report["running"]:
        return 0
    print(refusal_message(report, run_dir), file=sys.stderr)
    return 1


def _load_session(run_dir: Path) -> Optional[Dict]:
    try:
        return json.loads((run_dir / "session.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (json.JSONDecodeError, OSError):
        return None


def _shipped_spec_records() -> List[Dict]:
    specs_dir = get_specs_dir()
    if not specs_dir.is_dir():
        return []

    records: List[Dict] = []
    for spec_path in sorted(specs_dir.glob("*.md")):
        if spec_path.name.endswith("-eval-results.md"):
            continue
        try:
            frontmatter = parse_frontmatter(spec_path.read_text(encoding="utf-8"))
        except OSError:
            continue
        if frontmatter.get("status", "").strip() != "shipped":
            continue
        records.append({
            "slug": frontmatter.get("slug", "").strip() or spec_path.stem,
            "impact": frontmatter.get("shipped_impact", "").strip(),
            "changed": frontmatter.get("shipped_changed", "").strip(),
        })
    return records


def _approved_specs(specs_dir: Optional[Path] = None) -> List[Tuple[Path, str, str]]:
    approved: List[Tuple[Path, str, str]] = []
    for spec_path, spec_text in _readable_specs(specs_dir):
        frontmatter = parse_frontmatter(spec_text)
        if frontmatter.get("status", "").strip() != "approved":
            continue
        slug = frontmatter.get("slug", "").strip() or spec_path.stem
        approved.append((spec_path, slug, spec_text))
    return approved


def _mentioned_unit_ids() -> set:
    mentioned: set = set()
    for _, spec_text in _readable_specs():
        mentioned |= mentioned_unit_ids(spec_text)
    return mentioned


def _readable_specs(specs_dir: Optional[Path] = None) -> List[Tuple[Path, str]]:
    specs_dir = specs_dir or get_specs_dir()
    if not specs_dir.is_dir():
        return []

    specs: List[Tuple[Path, str]] = []
    for spec_path in spec_rules.spec_files(specs_dir):
        try:
            specs.append((spec_path, spec_path.read_text(encoding="utf-8")))
        except (OSError, UnicodeDecodeError):
            continue
    return specs


def _built_unit_ids(target: Path) -> Optional[Tuple[set, set]]:
    return _unit_ids_in_log(target, "--all")


def _unit_ids_in_log(target: Path, revision: str) -> Optional[Tuple[set, set]]:
    try:
        if _git(target, "rev-parse", "--is-inside-work-tree") != "true":
            return None
        if _git(target, "rev-parse", "--is-shallow-repository") != "false":
            return None
        log = _git(
            target, "log", revision, "--no-merges", "-E",
            "--grep", r"^[[:space:]*+-]*(writer|editor)", "--format=%s%n%b%n%x1e",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if log is None:
        return None
    return built_unit_ids(log)


def _default_branch(target: Path) -> Optional[str]:
    remote_prefix = "refs/remotes/origin/"
    try:
        origin_head = _git(target, "symbolic-ref", "--quiet", remote_prefix + "HEAD")
        if origin_head is not None and origin_head.startswith(remote_prefix):
            named = origin_head[len(remote_prefix):]
            if _git(target, "rev-parse", "--verify", "--quiet", remote_prefix + named) is not None:
                return named
        present = [
            branch for branch in ("main", "master")
            if _git(target, "rev-parse", "--verify", "--quiet", remote_prefix + branch) is not None
        ]
    except (OSError, subprocess.SubprocessError):
        return None
    return present[0] if len(present) == 1 else None


def _merged_unit_ids(target: Path, branch: str) -> Optional[set]:
    unit_ids = _unit_ids_in_log(target, f"refs/remotes/origin/{branch}")
    if unit_ids is None:
        return None
    merged, _ = unit_ids
    return merged


def _git(target: Path, *arguments: str) -> Optional[str]:
    result = subprocess.run(
        ["git", "-C", str(target), *arguments],
        capture_output=True, text=True, timeout=5,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def show_stats(args: argparse.Namespace) -> None:
    root = Path(args.artifact_root).resolve() if getattr(args, "artifact_root", None) else get_artifact_root()
    runs = collect_runs(get_output_root())

    phase_filter = getattr(args, "phase", None)
    if phase_filter:
        runs = [r for r in runs if r.get("phase") == phase_filter]

    for run in runs:
        run_dir = Path(run["run_dir"])
        run["_session"] = _load_session(run_dir)
        try:
            run["_decisions"] = load_decisions_json(run_dir)
        except Exception:
            run["_decisions"] = []

    agg = aggregate_stats(runs)

    session_records = [run["_session"] for run in runs if run.get("_session")]
    session_records.sort(key=lambda record: record.get("finalized_iso") or "")
    session_health = summarize_session_health(session_records)

    shipped_specs = summarize_shipped_specs(_shipped_spec_records())

    if getattr(args, "json", False):
        default_branch = _default_branch(root)
        merged_ids = None
        if default_branch is not None:
            merged_ids = _merged_unit_ids(root, default_branch)
        queue, ledger = _obligations_and_ledger(
            root, today=date.today(), specs_dir=get_specs_dir(), merged_ids=merged_ids,
        )
        obligations = None
        if ledger.built_known:
            obligations = [dataclasses.asdict(obligation) for obligation in queue]
        print(json.dumps(
            {
                **agg,
                "shipped_specs": shipped_specs,
                "session_health": session_health,
                "default_branch": default_branch,
                "obligations": obligations,
            },
            indent=2,
        ))
        return

    obligations, unit_ledger = _obligations_and_ledger(
        root,
        today=date.today(),
        specs_dir=get_specs_dir(),
        mentioned_ids=_mentioned_unit_ids(),
    )

    usage = None
    usage_path = root / ".studio" / "usage.log"
    if usage_path.exists():
        try:
            usage = _parse_usage_log(usage_path.read_text(encoding="utf-8"))
        except OSError:
            usage = None

    clarity_note = None
    snapshot = clarity.load_project_clarity(root)
    if snapshot is not None and snapshot.topics:
        clarity_note = f"{len(snapshot.topics)} topics tracked (run 'show-clarity' for the table)"

    print(format_stats(
        agg, usage=usage, clarity_note=clarity_note, shipped_specs=shipped_specs,
        session_health=session_health, unit_ledger=unit_ledger, obligations=obligations,
    ))


def inject_context(args: argparse.Namespace) -> None:
    run_dir = Path(args.run_dir)
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    scope_name = args.scope
    role = args.role
    stance = args.stance

    meta_path = run_dir / "run.json"
    if not meta_path.is_file():
        raise FileNotFoundError(f"run.json not found in {run_dir}")
    meta = load_json(meta_path)
    user_text = meta.get("input", "")
    qmode = is_question_mode(meta.get("output_type"))

    studio_root = get_studio_root()
    scopes_meta = meta.get("scopes")
    scopes_config = None
    scope = None
    scope_index = 0

    if scopes_meta:
        scopes_path = Path(scopes_meta.get("config_path", ""))
        if scopes_path.exists():
            scopes_config = load_scopes_config(scopes_path)
            scope = scopes_config.get_scope(scope_name)
            if scope:
                scope_index = next(
                    (i for i, s in enumerate(scopes_config.scopes) if s.name == scope.name),
                    0,
                )
        else:
            print(
                f"Warning: scopes config {scopes_path} (from run.json) not found; "
                "emitting context without scope guidance.",
                file=sys.stderr,
            )
        listed_scopes = [entry.get("name") for entry in scopes_meta.get("scopes", [])]
        resolved_name = scope.name if scope else scope_name
        if resolved_name not in listed_scopes:
            raise ValueError(
                f"Scope '{scope_name}' is not part of this run. run.json lists: {', '.join(listed_scopes)}."
            )

    manifest = load_manifest(studio_root)
    try:
        role_detail = get_role_spec(manifest, role)
        advocate_focus = role_detail.advocate_focus
        contrarian_focus = role_detail.contrarian_focus
        deliverables = role_detail.deliverables
        role_title = role_detail.title
    except RoleConfigError:
        advocate_focus = ""
        contrarian_focus = ""
        deliverables = []
        role_title = role.title()

    decisions_md_exists = (run_dir / "decisions.md").exists()
    s2_brief_exists = (run_dir / "S2-brief.md").exists()

    s1_files: List[str] | None = None
    if scope_index >= 1:
        s1_files = [f.name for f in sorted(run_dir.glob(f"*--{role}--S1-*.md"))]
        if not s1_files:
            s1_files = [f.name for f in sorted(run_dir.glob("*--*--S1-*.md"))]

    output_parts: List[str] = []

    if scope:
        output_parts.append(generate_scope_prompt(
            scope=scope,
            scope_index=scope_index,
            role_title=role_title,
            stance=stance,
            run_dir=str(run_dir),
            advocate_focus=advocate_focus,
            contrarian_focus=contrarian_focus,
            deliverables=deliverables,
            user_text=user_text,
            decisions_md_exists=decisions_md_exists,
            s1_files=s1_files,
            s2_brief_exists=s2_brief_exists,
            question_mode=qmode,
        ))

    if decisions_md_exists and not scope:
        output_parts.extend([
            "## Settled Decisions",
            "",
            f"Read `{run_dir}/decisions.md` for settled constraints. Treat as hard constraints — do not re-litigate.",
            "",
        ])

    root = get_artifact_root()
    snapshot = clarity.load_project_clarity(root)
    if snapshot is not None:
        output_parts.append(clarity.generate_clarity_instructions(snapshot, scope_name))

    if output_parts:
        context_text = "\n".join(output_parts)
        context_file = run_dir / f"context--{role}--{scope_name}--{stance}.md"
        context_file.write_text(context_text, encoding="utf-8")
        print(context_file)
    else:
        print(f"No prior context for {scope_name} {role} {stance} — starting fresh.", file=sys.stderr)


def notify(args: argparse.Namespace) -> None:
    root = Path(args.artifact_root).resolve() if args.artifact_root else get_artifact_root()
    config = load_integrations_config(root)
    for line in notify_run(args.run_dir, config, dry_run=args.dry_run):
        print(line)


def show_clarity(args: argparse.Namespace) -> None:
    root = Path(args.artifact_root).resolve() if args.artifact_root else get_artifact_root()
    snapshot = clarity.load_project_clarity(root)
    if snapshot is None:
        print("No clarity data yet. Run a phase with decision points first.")
        return
    print(clarity.format_clarity_summary(snapshot))


def set_clarity(args: argparse.Namespace) -> None:
    root = Path(args.artifact_root).resolve() if args.artifact_root else get_artifact_root()
    snapshot = clarity.load_project_clarity(root)
    if snapshot is None:
        print("No clarity data yet. Run a phase with decision points first.")
        return
    if args.reset:
        snapshot = clarity.apply_user_overrides(snapshot, {args.topic: None})
    elif args.score is not None:
        snapshot = clarity.apply_user_overrides(snapshot, {args.topic: args.score})
    else:
        print("Provide --score VALUE or --reset")
        return
    clarity.save_project_clarity(root, snapshot)
    print(clarity.format_clarity_summary(snapshot))


def recompute_clarity(args: argparse.Namespace) -> None:
    root = Path(args.artifact_root).resolve() if args.artifact_root else get_artifact_root()
    run_id = args.run_id
    phase = (args.phase or _phase_from_run_id(run_id)).lower()
    run_dir = get_output_root() / phase / run_id
    if not run_dir.is_dir():
        raise FileNotFoundError(f"Run directory not found: {run_dir}")

    decisions = load_decisions_json(run_dir)
    extracted = extract_decisions_from_run(run_dir)
    merge_decisions(decisions, extracted)

    meta_path = run_dir / "run.json"
    input_text = ""
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        input_text = meta.get("input", "")
    context = clarity.detect_context_scope(input_text)
    prior = clarity.load_project_clarity(root)
    snapshot = clarity.compute_clarity_snapshot(decisions, context, run_id=run_id, prior_snapshot=prior)
    clarity.save_clarity_json(run_dir / "clarity.json", snapshot)
    clarity.save_project_clarity(root, snapshot)
    print(clarity.format_clarity_summary(snapshot))


def _do_where(args: argparse.Namespace) -> int:
    import pin
    studio_root = get_studio_root().resolve()
    report, exit_code = pin.where(studio_root, project_root(studio_root), get_output_root())
    if args.engine_dir:
        print(report["engine_dir"])
    else:
        print(json.dumps(report))
    return exit_code


def _do_pin_init(args: argparse.Namespace) -> int:
    import pin
    report, exit_code = pin.init(Path(__file__).resolve().parent, Path.cwd(), args.to)
    print(json.dumps(report))
    return exit_code


def _do_migrate(args: argparse.Namespace) -> int:
    import migrate
    studio_root = get_studio_root().resolve()
    project = project_root(studio_root)
    if project is None:
        raise ValueError("migrate found no project; run it inside the repository to migrate")
    migration = migrate.plan if args.dry_run else migrate.run
    report, exit_code = migration(project, studio_root, get_output_root(), args.to)
    print(json.dumps(report))
    return exit_code


def _do_findings(args: argparse.Namespace) -> int:
    import verifier
    run_dir = args.run_dir
    if not (run_dir / "findings.json").is_file():
        print(f"studio findings: no findings.json in {run_dir}", file=sys.stderr)
        return 2
    if args.findings_step == "select":
        print(json.dumps(verifier.select_rows_for_run(run_dir)))
        return 0
    verdicts = json.loads(args.verdicts.read_text(encoding="utf-8"))
    verifier.apply_verdicts_to_run(run_dir, verdicts)
    print(json.dumps({"schema": 1, "updated": len(verdicts)}, separators=(",", ":")))
    return 0


def _do_init(args: argparse.Namespace) -> None:
    from install import (
        SLASH_COMMANDS, _get_studio_root, _source_at_default_branch, install_studio,
    )
    target = Path(args.target).resolve()
    if not target.is_dir():
        raise FileNotFoundError(f"Target directory not found: {target}")
    source_dir = _get_studio_root()
    from_snapshot = source_dir.resolve() == (target / ".studio" / "source").resolve()
    if from_snapshot:
        print(
            f"WARNING: running from {target}'s own installed snapshot, so there is no "
            "upstream to install from — no source file and no slash command is "
            "refreshed. From the upstream Studio checkout, run "
            f"studio init --target {shlex.quote(str(target))}\n"
        )
    with _source_at_default_branch(source_dir, not from_snapshot) as (effective_dir, note):
        if note:
            print(f"Note: {note}.")
        elif effective_dir != source_dir:
            print("Note: read Studio source from the committed default branch; "
                  "uncommitted edits in the source checkout are not installed.")
        override = source_dir if effective_dir != source_dir else None
        dot_studio = install_studio(
            target, effective_dir, source_path_override=override,
            install_hook=not args.no_hook,
            install_finish_check=not args.no_finish_check,
        )
        commands_src = effective_dir / "commands"
        shipped_commands = any((commands_src / name).is_file() for name in SLASH_COMMANDS)
        commands_where = (
            "in its committed default branch"
            if effective_dir != source_dir else "beside it"
        )
    if from_snapshot:
        print(f"No source file copied. Left as it was: {dot_studio / 'source'}")
        return
    print(f"Studio installed to {dot_studio}")
    if shipped_commands:
        print(f"  Slash commands: {target / '.claude' / 'commands'}")
    print(f"  Source: {dot_studio / 'source'}")
    if not shipped_commands:
        print(f"\nWARNING: no slash command was installed — the source this ran from "
              f"({source_dir}) has no '.claude/commands/' {commands_where}, which is what "
              "an installed snapshot looks like rather than an upstream checkout. Re-run "
              "from an upstream Studio repo to get the commands.")
        return
    print("\nRun /studio-setup to configure roles, personas, scopes, cleanup, and unstale audit.")
    print("Then use /run-phase or /run-studio-phase — pause-and-ask included.")
    print("NOTE: Start a NEW Claude Code session (not just /clear) to discover the commands.")


def _installed_display_path(rel: str) -> str:
    from install import installed_display_path
    return installed_display_path(rel)


def _print_local_edits_preview(locally_modified: list) -> None:
    if not locally_modified:
        return
    print(f"\n⚠️  {len(locally_modified)} installed file(s) have LOCAL EDITS that update would overwrite:")
    for rel in locally_modified:
        print(f"   - {_installed_display_path(rel)}")
    print("   If any is project config, move it to <repo>/.studio/<name>.toml (update never")
    print("   touches that). update will refuse to clobber these unless run with --force.")


def _do_check_install(args: argparse.Namespace) -> None:
    from install import check_studio, _resolve_source_dir
    target = Path(args.target).resolve()
    status = check_studio(target, fetch=not args.no_fetch)
    if not status["installed"]:
        print(f"Studio is NOT installed at {target}")
        print(f"Run: {_entrypoint()} init --target {target}")
        return
    if status.get("warning"):
        print(f"WARNING: {status['warning']}\n")
    if status.get("source_note"):
        print(f"Note: {status['source_note']}.")

    staleness = status.get("staleness")
    if staleness and staleness["is_stale"]:
        source_dir, _ = _resolve_source_dir(target, None)
        print(
            f"Studio source is {staleness['behind']} commit(s) behind "
            f"{staleness['remote_ref']}; comparing against {staleness['remote_ref']} "
            f"instead of the stale local copy."
        )
        if status["changed"]:
            print(f"  Changed: {', '.join(status['changed'])}")
        if status["missing"]:
            print(f"  Missing: {', '.join(status['missing'])}")
        if status.get("retired"):
            print(f"  Retired (update will delete): {', '.join(status['retired'])}")
        if status.get("orphaned"):
            print(f"  Left over from an older Studio (delete by hand): {', '.join(status['orphaned'])}")
        if status.get("claude_md_stale"):
            print("  CLAUDE.md: coding-principles block is behind the current template")
        print(f"\nCatch your source up first:  git -C {source_dir} pull")
        print(f"Then:  {_entrypoint()} update --target {target}")
        _print_local_edits_preview(status["locally_modified"])
        sys.exit(1)

    if status["up_to_date"]:
        print(f"Studio at {target} is up to date.")
    else:
        print(f"Studio at {target} needs updating:")
        if status["changed"]:
            print(f"  Changed: {', '.join(status['changed'])}")
        if status["missing"]:
            print(f"  Missing: {', '.join(status['missing'])}")
        if status.get("retired"):
            print(f"  Retired (update will delete): {', '.join(status['retired'])}")
        if status.get("orphaned"):
            print(f"  Left over from an older Studio (delete by hand): {', '.join(status['orphaned'])}")
        if status.get("claude_md_stale"):
            print("  CLAUDE.md: coding-principles block is behind the current template")
        print(f"\nRun: {_entrypoint()} update --target {target}")

    _print_local_edits_preview(status["locally_modified"])


OBLIGATION_ADDITIONAL_CONTEXT = (
    "Unfinished work: this repository owes {count}, most important first. The top one: "
    "{detail}. {action}{escape}Built work is read from all branches including unmerged ones, "
    "so a teammate who has not fetched may see a different count. Run `{entrypoint} stats` "
    "for the full list, both directions."
)


def _specs_dir_for(target: Path) -> Path:
    installed = target / ".studio" / "specs"
    return installed if installed.is_dir() else target / "specs"


def _spec_display_path(spec_path: Path, target: Path) -> str:
    try:
        return spec_path.resolve().relative_to(target.resolve()).as_posix()
    except (ValueError, OSError):
        return spec_path.as_posix()


def _project_root_for_specs(specs_dir: Path) -> Path:
    return specs_dir.parent.parent if specs_dir.parent.name == ".studio" else specs_dir.parent


def _read_evidence(spec_path: Path) -> Evidence:
    evidence_path = spec_path.with_name(evidence_file_for(spec_path.name))
    try:
        return parse_evidence(evidence_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return Evidence.BLANK


def _obligations_and_ledger(
    target: Path,
    *,
    today: date,
    specs_dir: Optional[Path] = None,
    mentioned_ids: Optional[set] = None,
    merged_ids: Optional[set] = None,
) -> Tuple[List[Obligation], UnitLedger]:
    specs_dir = specs_dir or _specs_dir_for(target)
    display_root = _project_root_for_specs(specs_dir)

    views: List[SpecView] = []
    planned: List[PlannedUnit] = []
    for spec_path, slug, spec_text in _approved_specs(specs_dir):
        try:
            spec_file = _spec_display_path(spec_path, display_root)
            units = tuple(parse_build_plan(spec_text, slug, spec_file))
            views.append(SpecView(
                slug=slug,
                spec_file=spec_file,
                status="approved",
                promises_evidence=any(
                    line.startswith("## Verification") for line in spec_text.splitlines()
                ),
                verification_due=parse_frontmatter(spec_text).get("verification_due", ""),
                evidence=_read_evidence(spec_path),
                units=units,
            ))
            planned.extend(units)
        except Exception:
            continue

    built_ids = _built_unit_ids(target)
    built, escalated = built_ids if built_ids is not None else (None, set())
    ledger = reconcile_units(planned, built, escalated, mentioned_ids or set())
    return derive(views, ledger, today=today, merged_ids=merged_ids), ledger


def _collect_obligations(
    target: Path, *, today: date, specs_dir: Optional[Path] = None
) -> List[Obligation]:
    queue, _ = _obligations_and_ledger(target, today=today, specs_dir=specs_dir)
    return queue


def _unfinished_context(target: Path) -> str:
    queue = _collect_obligations(target, today=date.today())
    if not queue:
        return ""

    top = queue[0]
    action = ""
    if top.command:
        action = f"Tell the user they can discharge it with: {top.command}. "
    elif top.kind != EVIDENCE_FOLLOW_UP:
        action = "Discharging it is an edit to the spec, not a command. "
    escape = f"To close it on purpose instead, {top.silence}. " if top.silence else ""
    return OBLIGATION_ADDITIONAL_CONTEXT.format(
        count=format_count(len(queue), "obligation"),
        detail=top.detail,
        action=action,
        escape=escape,
        entrypoint=_entrypoint(),
    )


def _read_text_or_none(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _skeleton_printed_lines(project_root: Path) -> Optional[frozenset]:
    command_text = _read_text_or_none(project_root / ".claude" / "commands" / "spec.md")
    if command_text is None:
        return None
    return spec_rules.printed_lines(spec_rules.skeleton_block(command_text))


def _spec_check_findings(target: Path) -> List[Tuple[str, List[str]]]:
    specs_dir = _specs_dir_for(target)
    if not specs_dir.is_dir():
        return []
    skeleton_printed_lines = _skeleton_printed_lines(target)

    problems_by_spec: Dict[str, List[str]] = {}
    readable_specs: List[Tuple[str, str]] = []
    for spec_path in spec_rules.spec_files(specs_dir):
        spec_text = _read_text_or_none(spec_path)
        if spec_text is None:
            continue
        spec_file = spec_path.relative_to(target).as_posix()
        readable_specs.append((spec_file, spec_text))
        results_path = spec_path.with_name(evidence_file_for(spec_path.name))
        problems = spec_rules.violations(
            spec_file,
            spec_text,
            results_path.relative_to(target).as_posix(),
            _read_text_or_none(results_path),
            skeleton_printed_lines,
        )
        if problems:
            problems_by_spec[spec_file] = problems

    for duplicate in spec_rules.duplicate_unit_ids(readable_specs):
        problems_by_spec.setdefault(duplicate.first_spec_file, []).append(duplicate.problem)

    return sorted(problems_by_spec.items())


def _do_check_specs(args: argparse.Namespace) -> int:
    target = Path(args.target).resolve()
    findings = _spec_check_findings(target)
    if not findings:
        print(f"No spec problems in {target}.")
        return 0

    for spec_file, problems in findings:
        print(f"{spec_file}:\n")
        for problem in problems:
            print(f"{problem}\n")
    problem_count = sum(len(problems) for _, problems in findings)
    print(f"{format_count(problem_count, 'problem')} in {format_count(len(findings), 'spec')}.")
    return 1


def _spec_check_context(target: Path) -> str:
    findings = _spec_check_findings(target)
    if not findings:
        return ""
    problem_count = sum(len(problems) for _, problems in findings)
    command = shlex.join(
        [sys.executable, str(Path(__file__).resolve()), "check-specs", "--target", str(target)]
    )
    return (
        f"The spec check found {format_count(problem_count, 'problem')} in "
        f"{format_count(len(findings), 'spec')}, the first in {findings[0][0]}, "
        f"and `{command}` prints the full report."
    )


def _old_handler_context(target: Path) -> str:
    import pin
    return pin.OLD_HANDLER_CONTEXT if pin.registers_old_handler(target) else ""


def _do_check_updates(args: argparse.Namespace) -> None:
    target = Path(args.target).resolve()
    blocks: List[str] = []

    try:
        unfinished = _unfinished_context(target)
        if unfinished:
            blocks.append(unfinished)
    except Exception:
        pass

    try:
        spec_check = _spec_check_context(target)
        if spec_check:
            blocks.append(spec_check)
    except Exception:
        pass

    try:
        import packs
        pack_note = packs.session_note(target)
        if pack_note:
            blocks.append(pack_note)
    except Exception:
        pass

    try:
        old_handler = _old_handler_context(target)
        if old_handler:
            blocks.append(old_handler)
    except Exception:
        pass

    if blocks:
        print(json.dumps({
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": "\n\n".join(blocks),
            }
        }))


def _do_update(args: argparse.Namespace) -> None:
    from install import update_studio, _resolve_source_dir
    target = Path(args.target).resolve()
    result = update_studio(
        target,
        force=getattr(args, "force", False),
        fetch=not getattr(args, "no_fetch", False),
        install_hook=not getattr(args, "no_hook", False),
        install_finish_check=not getattr(args, "no_finish_check", False),
        pull_source=getattr(args, "pull_source", False),
    )
    if result.get("warning"):
        print(f"WARNING: {result['warning']}\n")
    if result.get("source_note"):
        print(f"Note: {result['source_note']}.")

    source_pull = result.get("source_pull")
    staleness = result.get("staleness")
    if source_pull and source_pull["pulled"]:
        print(
            f"Fast-forwarded your Studio source to {source_pull['new_head']}; "
            "your local checkout is now current."
        )
    else:
        if source_pull and source_pull["reason"]:
            print(
                "Wanted to fast-forward your Studio source but couldn't: "
                f"{source_pull['reason']}."
            )
        if staleness and staleness["is_stale"]:
            source_dir, _ = _resolve_source_dir(target, None)
            print(
                f"Studio source was {staleness['behind']} commit(s) behind "
                f"{staleness['remote_ref']}; installed from {staleness['remote_ref']} "
                f"instead of the stale local copy."
            )
            print(f"Catch your source up:  git -C {source_dir} pull")

    if result.get("skipped_no_source"):
        print("Update SKIPPED — nothing was changed, and nothing was deleted.")
        print("Studio couldn't find the live source to update from, and the copy installed")
        print("here can't stand in for it: updating from it would delete every installed")
        print("command. Point VERSION's source_path at your Studio checkout (the warning")
        print("above says what went wrong), then run this again.")
        return
    if result.get("blocked"):
        mods = result["locally_modified"]
        print(f"Update BLOCKED: {len(mods)} installed file(s) have local edits that would be overwritten:")
        for rel in mods:
            print(f"   - {_installed_display_path(rel)}")
        print("\nThese are edits to the Studio snapshot (it gets replaced on update). If any is")
        print("project config, move it to <repo>/.studio/<name>.toml — the project-override location")
        print(f"update never touches. To overwrite anyway: {_entrypoint()} update --target {target} --force")
        return
    if (
        result["updated"] == 0
        and result["added"] == 0
        and result.get("removed", 0) == 0
        and not result.get("claude_md_refreshed")
        and not result.get("orphaned")
    ):
        print(f"Studio at {target} is already up to date.")
    else:
        print(f"Studio updated at {target}:")
        if result["updated"]:
            print(f"  Updated: {result['updated']} file(s)")
        if result["added"]:
            print(f"  Added: {result['added']} file(s)")
        if result.get("removed"):
            print(f"  Removed: {result['removed']} file(s) Studio no longer ships — "
                  f"{', '.join(result.get('retired', []))}")
        if result.get("claude_md_refreshed"):
            print("  CLAUDE.md: refreshed the coding-principles block (your own notes left untouched)")
        if result.get("orphaned"):
            print(f"  Left over from an older Studio, delete by hand: {', '.join(result['orphaned'])}")
            print("    (Studio shipped these once and no longer does. Nothing records that it")
            print("     wrote them, so update will not remove a file you may have written.)")
        try:
            import setup as _setup
            state = _setup.load_setup_state(target)
            pend = _setup.pending_steps(state)
            if pend:
                labels = ", ".join(s["label"] for s in pend)
                print(f"\n  New features available: {labels}")
                print("  Run /studio-setup to configure.")
        except ImportError:
            pass


def _do_setup(args: argparse.Namespace) -> None:
    import setup as _setup

    target = Path(args.target).resolve()

    if args.status:
        print(_setup.show_status(target))
    elif args.defaults:
        state = _setup.apply_defaults(target)
        pend = _setup.pending_steps(state)
        print(f"Applied default configuration ({len(_setup.SETUP_STEPS)} steps).")
        if pend:
            print(f"  Pending: {', '.join(s['label'] for s in pend)}")
    elif args.list_claude_sources:
        print(_setup.list_claude_sources(target))
    elif args.answers:
        raw = args.answers.strip()
        if raw.startswith("{"):
            source = "inline JSON"
            text = raw
        else:
            source = raw
            try:
                text = Path(raw).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError) as exc:
                raise ValueError(f"--answers ({source}) could not be read: {exc}") from exc
        try:
            answers = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"--answers ({source}) is not valid JSON: {exc}") from exc
        _setup.apply_from_answers(target, answers)
        print(f"Applied configuration from {source}.")
    elif args.role_pack:
        _setup.apply_role_pack(target, args.role_pack, args.roles or [])
        print(f"Role pack set to '{args.role_pack}'.")
        if args.roles:
            print(f"  Overrides: {' '.join(args.roles)}")
    else:
        print(_setup.show_status(target))


def do_offload(args: argparse.Namespace) -> None:
    import offload as _offload

    target = Path(args.target).resolve()
    claude_md = target / "CLAUDE.md"

    if args.rollback:
        backup_dir = target / ".studio" / "offload-backup"
        if not backup_dir.is_dir():
            print("No backup directory found.")
            return
        backups = sorted(backup_dir.iterdir(), reverse=True)
        if not backups:
            print("No backups found.")
            return
        restored = _offload.restore_backup(str(backups[0]))
        print(f"Restored {len(restored)} file(s) from {backups[0].name}")
    elif args.verify:
        if not claude_md.exists():
            print(f"No CLAUDE.md found at {target}")
            return
        content = claude_md.read_text(encoding="utf-8")
        sections = _offload.classify_sections(content)
        canaries = {
            s["name"]: _offload.generate_canary_token(s["name"])
            for s in sections if s["tier"] != _offload.TIER_ALWAYS_INLINE
        }
        leaked = _offload.verify_canary_isolation(content, list(canaries.values()))
        if leaked:
            print(f"WARNING: {len(leaked)} canary token(s) found in CLAUDE.md")
        else:
            print("Canary isolation verified — no tokens in CLAUDE.md")
    else:
        if not claude_md.exists():
            print(f"No CLAUDE.md found at {target}")
            return
        content = claude_md.read_text(encoding="utf-8")
        sections = _offload.classify_sections(content)
        constraints = _offload.detect_embedded_constraints(sections)
        context = _offload.detect_cross_repo_context()
        companion_root = context.get("companion_root", ".")
        existing = _offload.scan_existing_docs(companion_root)
        reconciliation = _offload.reconcile_with_existing(sections, existing)
        pointers = [
            _offload.generate_pointer_stub(s, r.get("target", ""))
            for s, r in zip(
                [s for s in sections if s["tier"] != _offload.TIER_ALWAYS_INLINE],
                reconciliation,
            )
        ]
        canaries = {
            s["name"]: _offload.generate_canary_token(s["name"])
            for s in sections if s["tier"] != _offload.TIER_ALWAYS_INLINE
        }
        report = _offload.generate_report(
            sections, constraints, pointers, canaries, reconciliation,
        )
        print(report)


def _do_install_guard(args: argparse.Namespace) -> None:
    from install import _install_command_guard_hook
    target = Path(args.target).resolve()
    script = target / "studio" / "command_guard.py"
    if not script.is_file():
        script = target / ".studio" / "source" / "command_guard.py"
    if not script.is_file():
        print(
            f"No command_guard.py in {target / '.studio' / 'source'} or {target / 'studio'}; "
            "registered nothing.",
            file=sys.stderr,
        )
        sys.exit(1)
    if not _install_command_guard_hook(target, script):
        sys.exit(f"Could not register the command guard in {target / '.claude' / 'settings.local.json'}.")
    print(f"Registered the command guard: {script}")


def _dispatch(args: argparse.Namespace) -> None:
    if args.command == "forge":
        import forge
        forge.run(args)
    elif args.command == "debate-role":
        run_debate_role(args)
    elif args.command == "prepare":
        prepare_run(args)
    elif args.command == "finalize":
        finalize_run(args)
    elif args.command == "cleanup":
        dry_run = getattr(args, "dry_run", False)
        _maybe_run_cleanup(dry_run=dry_run or _env_flag(CLEANUP_DRY_ENV))
    elif args.command == "validate":
        validate_run(args)
    elif args.command == "record-decisions":
        record_decisions(args)
    elif args.command == "check-decisions":
        check_decisions(args)
    elif args.command == "extract-decisions":
        extract_decisions(args)
    elif args.command == "held-decisions":
        sys.exit(report_held_decisions(args))
    elif args.command == "inject-context":
        inject_context(args)
    elif args.command == "where":
        sys.exit(_do_where(args))
    elif args.command == "init":
        if args.target is None:
            sys.exit(_do_pin_init(args))
        _do_init(args)
    elif args.command == "migrate":
        sys.exit(_do_migrate(args))
    elif args.command == "findings":
        sys.exit(_do_findings(args))
    elif args.command == "check-install":
        _do_check_install(args)
    elif args.command == "check-updates":
        _do_check_updates(args)
    elif args.command == "install-guard":
        _do_install_guard(args)
    elif args.command == "update":
        _do_update(args)
    elif args.command == "show-clarity":
        show_clarity(args)
    elif args.command == "set-clarity":
        set_clarity(args)
    elif args.command == "recompute-clarity":
        recompute_clarity(args)
    elif args.command == "stats":
        show_stats(args)
    elif args.command == "notify":
        notify(args)
    elif args.command == "offload":
        do_offload(args)
    elif args.command == "setup":
        _do_setup(args)
    elif args.command == "check-specs":
        sys.exit(_do_check_specs(args))
    elif args.command == "check-packs":
        import packs
        sys.exit(packs.check_packs(args.config))
    elif args.command == "repeats":
        import repeats
        sys.exit(repeats.run(args))
    else:
        raise ValueError("Unknown command")


def main() -> None:
    prompt_arguments = sys.argv[2:]
    if sys.argv[1:2] == ["prompt"] and not {"-h", "--help"}.intersection(prompt_arguments):
        import served_prompts
        sys.exit(served_prompts.run(Path(__file__).resolve().parent, prompt_arguments))

    args = parse_cli_args()

    artifact_root = getattr(args, "artifact_root", None)
    if artifact_root is not None:
        set_artifact_root(artifact_root)

    try:
        _dispatch(args)
    except Exception as exc:
        if os.environ.get("STUDIO_DEBUG"):
            raise
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
