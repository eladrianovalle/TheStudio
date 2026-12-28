from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import sys
from pathlib import Path

STUDIO = Path(__file__).resolve().parents[1]
UNMANIFESTED_SCRIPTS = ("finish_check.py", "command_guard.py")
SOURCE_GLOBS = (
    "*.py", "*.mjs", "LICENSE", "studio.manifest.json", "validators/*.py", "integrations/*.py",
    "config/*.toml", "docs/CODING_PRINCIPLES.md", "docs/STUDIO_BRIDGE_TEMPLATE.md",
    "docs/DESIGN_LEDGER.md", "docs/SCOPES_GUIDE.md", "docs/role_prompts/*.md",
    "role_packs/*.json", "packs/*/pack.json", "packs/*/*.md",
)
LEGACY_ONLY_SOURCES = {
    "board/capture.mjs": "process.exit(0)\n",
    "docs/BOARD_BUILD.md": "# Building from a design board\n",
    "docs/DESIGN_BOARD.md": "# Working against a design board\n",
}
LEGACY_WORKFLOWS = {
    "implementation-loop.js": "throw Error('Use /forge to run the writer and editor.')\n",
    "finding-verifier.js": "export const meta = {name: 'finding-verifier'}\n",
}
LEGACY_ONLY_COMMANDS = {
    "studio-update.md": "---\ndescription: Update the installed Studio copy.\n---\nRun the update.\n",
}
INSTALLER_AGENTS_LINE = (
    "Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/spec`, `/forge`, "
    "`/run-phase` and `/run-studio-phase`, follow the matching file in `.claude/commands/` and use "
    "`.studio/source/run_phase.py`. Those files are a local Studio install: if they are missing, "
    "Studio is not set up in this checkout."
)
OLDER_INSTALLER_AGENTS_LINE = (
    "For Studio's `/spec`, `/forge`, `/run-phase` and `/run-studio-phase`, follow the matching "
    "file in `.claude/commands/` and use `.studio/source/run_phase.py`."
)
PRINCIPLES_BEGIN = "<!-- STUDIO:CODING_PRINCIPLES:BEGIN -->"
PRINCIPLES_END = "<!-- STUDIO:CODING_PRINCIPLES:END -->"


def session_start_command() -> str:
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/run_phase.py"'
    return f'[ ! -f {script} ] || "{sys.executable}" {script} check-updates --target "$CLAUDE_PROJECT_DIR"'


def finish_check_command() -> str:
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/finish_check.py"'
    return f'[ ! -f {script} ] || "{sys.executable}" {script}'


def board_capture_command() -> str:
    config = '"$CLAUDE_PROJECT_DIR/.studio/board.json"'
    script = '"$CLAUDE_PROJECT_DIR/.studio/source/board/capture.mjs"'
    return f"[ ! -f {config} ] || [ ! -f {script} ] || node {script}"


def command_guard_command(target: Path, script: Path) -> str:
    settings = target / ".claude" / "settings.local.json"
    python = shlex.quote(sys.executable)
    run_phase = shlex.quote(str(target / ".studio" / "source" / "run_phase.py"))
    repair = f"/studio-update, or {python} {run_phase} update --target {shlex.quote(str(target))}"
    ways_out = (
        f"To repair it, re-run Studio's update: {repair}. To remove the guard instead, the "
        f"user deletes the command guard entries naming command_guard.py from {settings}."
    )

    def missing_message(path: str) -> str:
        return (
            f"Studio guard (missing): {path} is missing, so this command was stopped instead "
            f"of going through unchecked. {ways_out}"
        )

    failed_message = (
        "Studio guard (failed): the guard itself failed, with its error above, so this "
        f"command was stopped instead of going through unchecked. {ways_out}"
    )
    quoted_script = shlex.quote(str(script))
    return (
        f"[ -x {python} ] || {{ echo {shlex.quote(missing_message(sys.executable))} >&2; exit 2; }}; "
        f"[ -f {quoted_script} ] || {{ echo {shlex.quote(missing_message(str(script)))} >&2; exit 2; }}; "
        f"{python} {quoted_script} || {{ echo {shlex.quote(failed_message)} >&2; exit 2; }}"
    )


def legacy_handlers(target: Path) -> list[tuple[str, str | None, dict]]:
    guard = command_guard_command(target, target / ".studio" / "source" / "command_guard.py")
    return [
        ("SessionStart", None, {"type": "command", "command": session_start_command()}),
        ("Stop", None, {"type": "command", "command": finish_check_command(), "timeout": 10,
                        "statusMessage": "Finish-check: anything left undone?"}),
        ("PostToolUse", "mcp__.*", {"type": "command", "command": board_capture_command()}),
        ("PreToolUse", "Bash", {"type": "command", "command": guard, "if": "Bash(git *)", "timeout": 10,
                                "onFailure": "block"}),
        ("PreToolUse", "Bash", {"type": "command", "command": guard, "if": "Bash(gh *)", "timeout": 10,
                                "onFailure": "block"}),
    ]


def _write_settings(target: Path) -> None:
    hooks: dict[str, list] = {}
    for event, matcher, handler in legacy_handlers(target):
        if event == "PostToolUse" and not (target / ".studio" / "board.json").is_file():
            continue
        groups = hooks.setdefault(event, [])
        if not groups:
            group = {"hooks": []}
            if matcher is not None:
                group["matcher"] = matcher
            groups.append(group)
        groups[0]["hooks"].append(handler)
    settings = target / ".claude" / "settings.local.json"
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(json.dumps({"hooks": hooks}, indent=2) + "\n", encoding="utf-8")


def _source_files(studio_dir: Path) -> list[Path]:
    found = set()
    for pattern in SOURCE_GLOBS:
        for path in studio_dir.glob(pattern):
            if path.is_file() and path.name not in UNMANIFESTED_SCRIPTS:
                found.add(path.relative_to(studio_dir))
    return sorted(found)


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def legacy_install(target: Path, studio_dir: Path = STUDIO) -> Path:
    target = Path(target).resolve()
    dot_studio = target / ".studio"
    source = dot_studio / "source"
    manifest = {}
    for relative in _source_files(studio_dir):
        destination = source / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(studio_dir / relative, destination)
        manifest[relative.as_posix()] = _digest(destination)
    for name, text in LEGACY_ONLY_SOURCES.items():
        destination = source / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
        manifest[name] = _digest(destination)
    for name in UNMANIFESTED_SCRIPTS:
        shutil.copyfile(studio_dir / name, source / name)

    commands = target / ".claude" / "commands"
    commands.mkdir(parents=True, exist_ok=True)
    for body in sorted((studio_dir / "commands").glob("*.md")):
        shutil.copyfile(body, commands / body.name)
    for name, text in LEGACY_ONLY_COMMANDS.items():
        (commands / name).write_text(text, encoding="utf-8")
    workflows = target / ".claude" / "workflows"
    workflows.mkdir(parents=True, exist_ok=True)
    for name, text in LEGACY_WORKFLOWS.items():
        (workflows / name).write_text(text, encoding="utf-8")
    for folder in (commands, workflows):
        for path in sorted(folder.iterdir()):
            manifest[f".claude/{folder.name}/{path.name}"] = _digest(path)

    (dot_studio / "output").mkdir(parents=True, exist_ok=True)
    (dot_studio / "knowledge").mkdir(parents=True, exist_ok=True)
    (dot_studio / "MANIFEST.json").write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    version = {
        "installed_at": "2026-12-01T00:00:00Z", "source_path": str(studio_dir), "commit": "unknown",
        "commit_date": "", "file_count": len(manifest),
    }
    (dot_studio / "VERSION").write_text(json.dumps(version, indent=2), encoding="utf-8")

    principles = (studio_dir / "docs" / "CODING_PRINCIPLES.md").read_text(encoding="utf-8")
    (target / "CLAUDE.md").write_text(f"{PRINCIPLES_BEGIN}\n{principles}\n{PRINCIPLES_END}\n", encoding="utf-8")
    (target / "AGENTS.md").write_text(INSTALLER_AGENTS_LINE + "\n", encoding="utf-8")
    _write_settings(target)
    return dot_studio
