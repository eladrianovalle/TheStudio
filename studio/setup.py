from __future__ import annotations

import json
import os
import re
import textwrap
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

import pin
from config_loading import tomllib
from install import studio_owned_claude_paths

CURRENT_SETUP_VERSION = 6

SETUP_STEPS: List[Dict[str, Any]] = [
    {"name": "role_pack", "introduced_at": 1, "label": "Role Pack Selection"},
    {"name": "role_customization", "introduced_at": 1, "label": "Role Customization"},
    {"name": "cleanup", "introduced_at": 1, "label": "Cleanup Settings"},
    {"name": "persona_customization", "introduced_at": 2, "label": "Phase Persona Customization"},
    {"name": "unstale_config", "introduced_at": 3, "label": "Unstale Audit Configuration"},
    {"name": "smoke_config", "introduced_at": 4, "label": "Smoke Test Configuration"},
    {"name": "implementation_loop_config", "introduced_at": 5, "label": "Forge Gate Commands"},
    {"name": "claude_sources", "introduced_at": 6, "label": "Claude Commands and Skills"},
]

_STEPS_BY_NAME: Dict[str, Dict[str, Any]] = {s["name"]: s for s in SETUP_STEPS}

SETUP_FILE = "SETUP.json"
SCHEMA_VERSION = 1

DEFAULT_CLEANUP = {"ttl_days": 30, "size_limit_mb": 900}


def _empty_state() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "setup_version": 0,
        "completed_steps": {},
        "choices": {},
        "timestamps": {},
    }


def load_setup_state(target: Path) -> Dict[str, Any]:
    setup_path = Path(target).resolve() / ".studio" / SETUP_FILE
    if not setup_path.exists():
        return _empty_state()
    try:
        data = json.loads(setup_path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return _empty_state()
        return data
    except (json.JSONDecodeError, ValueError):
        return _empty_state()


def save_setup_state(target: Path, state: Dict[str, Any]) -> None:
    target = Path(target).resolve()
    setup_path = target / ".studio" / SETUP_FILE
    setup_path.parent.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    state.setdefault("timestamps", {})
    if "first_setup" not in state["timestamps"]:
        state["timestamps"]["first_setup"] = now
    state["timestamps"]["last_setup"] = now
    state["setup_version"] = CURRENT_SETUP_VERSION
    setup_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def pending_steps(state: Dict[str, Any]) -> List[Dict[str, Any]]:
    completed = state.get("completed_steps", {})
    result: List[Dict[str, Any]] = []
    for step in SETUP_STEPS:
        completed_at = completed.get(step["name"], 0)
        if completed_at < step["introduced_at"]:
            result.append(step)
    return result


def _mark_step(state: Dict[str, Any], step_name: str) -> None:
    state.setdefault("completed_steps", {})
    step = _STEPS_BY_NAME.get(step_name)
    if step is not None:
        state["completed_steps"][step_name] = step["introduced_at"]


def _find_studio_dir(target: Path) -> Path:
    if pin.tag_pin(Path(target).resolve()) is not None:
        return Path(__file__).resolve().parent
    installed = Path(target).resolve() / ".studio" / "source"
    if (installed / "studio.manifest.json").exists():
        return installed
    return Path(__file__).resolve().parent


def get_manifest_roles(studio_dir: Optional[Path] = None) -> Dict[str, Dict]:
    if studio_dir is None:
        studio_dir = Path(__file__).resolve().parent
    from run_phase_roles import load_manifest
    manifest = load_manifest(studio_dir)
    return manifest.get("roles", {})


def get_available_packs(studio_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    if studio_dir is None:
        studio_dir = Path(__file__).resolve().parent
    packs_dir = studio_dir / "role_packs"
    if not packs_dir.is_dir():
        return []
    result: List[Dict[str, Any]] = []
    for path in sorted(packs_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            result.append({
                "name": data.get("name", path.stem),
                "description": data.get("description", ""),
                "roles": data.get("roles", []),
            })
        except (json.JSONDecodeError, ValueError):
            continue
    return result


def get_default_pack_name(studio_dir: Optional[Path] = None) -> str:
    if studio_dir is None:
        studio_dir = Path(__file__).resolve().parent
    from run_phase_roles import load_manifest, default_role_pack_name
    manifest = load_manifest(studio_dir)
    try:
        return default_role_pack_name(manifest)
    except Exception:
        return "studio_core"


def apply_role_pack(
    target: Path,
    pack_name: str,
    overrides: Optional[List[str]] = None,
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> Dict[str, Any]:
    from run_phase_roles import load_manifest, load_role_pack, resolve_role_list

    target = Path(target).resolve()
    studio_dir = _find_studio_dir(target)
    manifest = load_manifest(studio_dir)

    pack_data = load_role_pack(studio_dir, pack_name)
    roles = resolve_role_list(manifest, pack_data, overrides)

    if state is None:
        state = load_setup_state(target)

    state.setdefault("choices", {})
    state["choices"]["role_pack"] = pack_name
    state["choices"]["role_overrides"] = overrides or []
    state["choices"]["resolved_roles"] = roles
    _mark_step(state, "role_pack")
    if _save:
        save_setup_state(target, state)

    return {"pack": pack_name, "roles": roles}


def apply_role_customization(
    target: Path,
    customizations: Dict[str, Dict],
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    from role_overrides import validate_role_override

    target = Path(target).resolve()
    roles_dir = target / ".studio" / "roles"
    roles_dir.mkdir(parents=True, exist_ok=True)

    for role_name, fields in customizations.items():
        validate_role_override(role_name, fields)
        override_path = roles_dir / f"{role_name}.json"
        override_path.write_text(
            json.dumps(fields, indent=2), encoding="utf-8"
        )

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["role_customizations"] = {
        k: list(v.keys()) for k, v in customizations.items()
    }
    _mark_step(state, "role_customization")
    if _save:
        save_setup_state(target, state)


def _toml_quote(value: str) -> str:
    out = value.replace("\\", "\\\\").replace('"', '\\"')
    for raw, esc in (
        ("\n", "\\n"), ("\t", "\\t"), ("\r", "\\r"),
        ("\b", "\\b"), ("\f", "\\f"),
    ):
        out = out.replace(raw, esc)
    return '"' + out + '"'


def _format_personas_toml(customizations: Dict[str, Dict]) -> str:
    lines = ["# Phase persona overrides (generated by setup wizard)\n"]
    for phase, fields in customizations.items():
        implementer = fields.get("implementer")
        lines.append(f"[{phase}]")
        for key, value in fields.items():
            if key == "implementer":
                continue
            lines.append(f"{key} = {_toml_quote(value)}")
        lines.append("")
        if isinstance(implementer, dict):
            lines.append(f"[{phase}.implementer]")
            if "title" in implementer:
                lines.append(f"title = {_toml_quote(implementer['title'])}")
            if "deliverables" in implementer:
                items = ", ".join(_toml_quote(d) for d in implementer["deliverables"])
                lines.append(f"deliverables = [{items}]")
            lines.append("")
    return "\n".join(lines)


def apply_persona_customization(
    target: Path,
    customizations: Dict[str, Dict],
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    from persona_overrides import validate_persona_overrides

    target = Path(target).resolve()

    for phase, fields in customizations.items():
        validate_persona_overrides({phase: fields})

    if customizations:
        content = _format_personas_toml(customizations)
        personas_path = target / ".studio" / "personas.toml"
        personas_path.parent.mkdir(parents=True, exist_ok=True)
        personas_path.write_text(content, encoding="utf-8")

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["persona_customizations"] = {
        phase: list(fields.keys()) for phase, fields in customizations.items()
    }
    _mark_step(state, "persona_customization")
    if _save:
        save_setup_state(target, state)


def suggest_personas_from_stack(target: Path) -> Dict[str, Dict]:
    target = Path(target).resolve()

    def _exists(*names: str) -> bool:
        return any((target / name).exists() for name in names)

    if _exists("Cargo.toml"):
        return {
            "tech": {
                "advocate": "Rust Systems Architect — define a performant, "
                "memory-safe architecture for the Rust stack.",
                "implementer": {
                    "title": "Rust Systems Architect & Code Generator",
                },
            }
        }
    if _exists("package.json"):
        return {
            "tech": {
                "advocate": "JS/TS Application Architect — define a maintainable "
                "TypeScript architecture for the Node/web stack.",
                "implementer": {
                    "title": "JS/TS Application Architect & Code Generator",
                },
            }
        }
    if _exists("ProjectSettings") or any(target.glob("*.csproj")):
        return {
            "tech": {
                "advocate": "Unity/C# Gameplay Architect — define a performant, "
                "component-driven architecture for the Unity stack.",
                "implementer": {
                    "title": "Unity/C# Gameplay Architect & Code Generator",
                },
            }
        }
    return {}


_UNSTALE_DEFAULT_DOCS = [
    "README.md", "CHANGELOG.md", "CLAUDE.md", "AGENTS.md", "docs/**/*.md",
]


def suggest_unstale_from_stack(target: Path) -> Dict[str, Any]:
    target = Path(target).resolve()

    def _exists(*names: str) -> bool:
        return any((target / name).exists() for name in names)

    def _cfg(snapshot: Dict[str, str], source_globs: List[str]) -> Dict[str, Any]:
        return {
            "snapshot": snapshot,
            "audit": {"doc_globs": list(_UNSTALE_DEFAULT_DOCS), "source_globs": source_globs},
        }

    if _exists("Cargo.toml"):
        return _cfg(
            {"test_count": "cargo test 2>&1 | tail -3",
             "module_inventory": "find src -name '*.rs' | wc -l"},
            ["src/**/*.rs"],
        )
    if _exists("package.json"):
        return _cfg(
            {"test_count": "npm test --silent 2>&1 | tail -5",
             "module_inventory": "find src -type f \\( -name '*.ts' -o -name '*.tsx' -o -name '*.js' \\) | wc -l"},
            ["src/**/*.ts", "src/**/*.tsx", "src/**/*.js"],
        )
    if _exists("ProjectSettings") or any(target.glob("*.csproj")):
        return _cfg(
            {"module_inventory": "find Assets/Scripts -name '*.cs' | wc -l"},
            ["Assets/Scripts/**/*.cs"],
        )
    if _exists("go.mod"):
        return _cfg(
            {"test_count": "go test ./... 2>&1 | tail -3",
             "module_inventory": "find . -name '*.go' -not -path './vendor/*' | wc -l"},
            ["**/*.go"],
        )
    if _exists("pyproject.toml", "setup.py"):
        return _cfg(
            {"test_count": "python -m pytest -q --no-header 2>&1 | tail -1",
             "module_inventory": "find . -name '*.py' | wc -l"},
            ["**/*.py"],
        )
    return {}


def _format_unstale_toml(config: Dict[str, Any]) -> str:
    def _arr(values: List[str]) -> str:
        return "[" + ", ".join(_toml_quote(v) for v in values) + "]"

    lines = ["# Unstale audit configuration (generated by setup wizard)\n"]
    snapshot = config.get("snapshot") or {}
    if snapshot:
        lines.append("[snapshot]")
        for key in ("test_count", "module_inventory", "cli_help"):
            if key in snapshot:
                lines.append(f"{key} = {_toml_quote(snapshot[key])}")
        lines.append("")
    audit = config.get("audit") or {}
    if audit:
        lines.append("[audit]")
        for key in ("doc_globs", "source_globs", "cross_refs"):
            if key in audit:
                lines.append(f"{key} = {_arr(audit[key])}")
        lines.append("")
    return "\n".join(lines)


def apply_unstale_config(
    target: Path,
    config: Optional[Dict[str, Any]] = None,
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    target = Path(target).resolve()
    config = config or {}

    if config:
        content = _format_unstale_toml(config)
        unstale_path = target / ".studio" / "unstale.toml"
        unstale_path.parent.mkdir(parents=True, exist_ok=True)
        unstale_path.write_text(content, encoding="utf-8")

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["unstale_config"] = {
        "snapshot": list((config.get("snapshot") or {}).keys()),
        "audit": list((config.get("audit") or {}).keys()),
    }
    _mark_step(state, "unstale_config")
    if _save:
        save_setup_state(target, state)


_SMOKE_STRING_KEYS = ("kind", "launch", "url", "ready_probe", "ready_log")
_SMOKE_LIST_KEYS = ("setup", "build", "golden_path", "teardown")


def suggest_smoke_from_stack(target: Path) -> Dict[str, Any]:
    target = Path(target).resolve()

    def _exists(*names: str) -> bool:
        return any((target / name).exists() for name in names)

    if _exists("package.json"):
        return {
            "kind": "web",
            "setup": ["npm install"],
            "launch": "npm run dev",
            "url": "http://localhost:3000",
            "ready_log": "ready",
            "golden_path": [
                "Open the URL and confirm the app loads",
                "Walk the primary user flow end to end",
            ],
        }
    if _exists("Cargo.toml"):
        return {
            "kind": "cli",
            "build": ["cargo build --release"],
            "launch": "cargo run",
            "golden_path": [
                "Run the binary with a representative command",
                "Confirm the output and behavior are correct",
            ],
        }
    if _exists("ProjectSettings") or any(target.glob("*.csproj")):
        return {
            "kind": "game",
            "golden_path": [
                "Enter Play mode in the Unity editor",
                "Play the core loop for about a minute",
                "Confirm the console shows no errors",
            ],
        }
    if _exists("go.mod"):
        return {
            "kind": "service",
            "build": ["go build ./..."],
            "launch": "go run .",
            "url": "http://localhost:8080",
            "ready_log": "listening",
            "golden_path": [
                "Hit the health endpoint",
                "Exercise the primary API path",
            ],
        }
    if _exists("pyproject.toml", "setup.py"):
        return {
            "kind": "cli",
            "setup": ["pip install -e ."],
            "golden_path": [
                "Run the CLI's primary command",
                "Confirm it produces the expected result",
            ],
        }
    return {}


def _format_smoke_toml(config: Dict[str, Any]) -> str:
    def _arr(values: List[str]) -> str:
        return "[" + ", ".join(_toml_quote(v) for v in values) + "]"

    lines = ["# Smoke test configuration (generated by setup wizard)\n", "[smoke]"]
    for key in _SMOKE_STRING_KEYS:
        if key in config:
            lines.append(f"{key} = {_toml_quote(config[key])}")
    for key in _SMOKE_LIST_KEYS:
        if key in config:
            lines.append(f"{key} = {_arr(config[key])}")
    lines.append("")
    return "\n".join(lines)


def apply_smoke_config(
    target: Path,
    config: Optional[Dict[str, Any]] = None,
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    target = Path(target).resolve()
    config = config or {}

    if config:
        content = _format_smoke_toml(config)
        smoke_path = target / ".studio" / "smoke.toml"
        smoke_path.parent.mkdir(parents=True, exist_ok=True)
        smoke_path.write_text(content, encoding="utf-8")

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["smoke_config"] = {
        "kind": config.get("kind", ""),
        "keys": [k for k in config if k != "kind"],
    }
    _mark_step(state, "smoke_config")
    if _save:
        save_setup_state(target, state)


WIZARD_STAMP = "# Written by /studio-setup on {date}. Edit freely — setup never overwrites this file."

_WIZARD_STAMP_PATTERN = re.compile(
    r"^# Written by /studio-setup on \d{4}-\d{2}-\d{2}\. "
    r"Edit freely — setup never overwrites this file\.$"
)


def _comment_lines(text: str) -> List[str]:
    return ["# " + line for line in textwrap.wrap(text, width=88)]


def _format_loop_toml(profile: Any, root: Path) -> str:
    import impl_loop

    checks = ", ".join(_toml_quote(check) for check in profile.static_checks)
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if profile.test_command:
        found = [
            f"# /forge gate commands, detected from this repo's stack "
            f"({', '.join(profile.stacks)}) by the setup wizard."
        ]
    else:
        found = _comment_lines(f"Detected: {impl_loop._detected_line(profile, root)}")
    lines = [
        WIZARD_STAMP.format(date=today),
        *found,
        "#",
        "# Edit anything here. /forge reads this file *instead of* Studio's shipped",
        "# config/implementation_loop.toml: a [gate] key you delete is empty, not a guess — this",
        "# file is the only thing that says how /forge gates this repo — while [loop]/[editor]",
        "# keys you leave out fall back to Studio's built-in defaults.",
        "#",
        "# static_checks holds commands: /forge replaces {paths} with the files this unit is",
        "# scoped to, and a command with no {paths} in it runs exactly as written.",
    ]
    if not profile.test_command:
        lines += [
            "#",
            *_comment_lines(
                "Nothing below is filled in, because Studio has no command it can honestly "
                "run here. Writing test_command is what makes /forge work in this repo: "
                "until it is set, /forge refuses to start."
            ),
        ]
        fill_in = "  # ← the command that runs this repo's tests"
    else:
        fill_in = ""
    if profile.mutation_note:
        lines += ["#", *_comment_lines(profile.mutation_note)]
    lines += [
        "",
        "[gate]",
        f"test_command = {_toml_quote(profile.test_command or '')}{fill_in}",
        f"static_checks = [{checks}]",
        f"require_mutation_check = {str(profile.require_mutation_check).lower()}",
        f"mutation_command = {_toml_quote(profile.mutation_command or '')}",
        "",
    ]
    return "\n".join(lines)


def is_wizard_template(path: Path) -> bool:
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False

    first_line = text.split("\n", 1)[0].strip()
    if not _WIZARD_STAMP_PATTERN.match(first_line):
        return False

    try:
        data = tomllib.loads(text)
    except ValueError:
        return False
    gate = data.get("gate")
    if not isinstance(gate, dict):
        gate = {}
    return not str(gate.get("test_command") or "").strip()


def apply_implementation_loop_config(
    target: Path,
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    import impl_loop

    target = Path(target).resolve()
    config_path = impl_loop.project_config_root(target) / ".studio" / "implementation_loop.toml"

    redirect = os.environ.get("STUDIO_ARTIFACT_ROOT")
    gated = impl_loop.project_artifact_root(impl_loop.STUDIO_ROOT)
    knows_what_forge_gates = bool(redirect) or gated != impl_loop.STUDIO_ROOT
    if knows_what_forge_gates and gated != target:
        pointed_by = "STUDIO_ARTIFACT_ROOT points /forge at" if redirect else "/forge gates"
        print(
            f"Note: {pointed_by} {gated}, not {target}. "
            f"This step detects and writes for {target}, so /forge will gate a different repo."
        )

    if config_path.exists():
        print(f"Kept the existing {config_path} — setup never overwrites one.")
        outcome = {"status": "kept"}
    else:
        profile = impl_loop.resolve_profile(target)
        config_path.parent.mkdir(parents=True, exist_ok=True)
        config_path.write_text(_format_loop_toml(profile, target), encoding="utf-8")
        if profile.test_command:
            print(f"Wrote {config_path}: test_command = {profile.test_command}")
            outcome = {"status": "written", "test_command": profile.test_command}
        else:
            print(
                f"Wrote {config_path} as a blank template: Studio has no command it can "
                "run here. Fill in gate.test_command — /forge refuses until you do."
            )
            outcome = {"status": "template"}

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["implementation_loop_config"] = outcome
    _mark_step(state, "implementation_loop_config")
    if _save:
        save_setup_state(target, state)


def _format_settings_toml(ttl_days: int, size_limit_mb: int) -> str:
    return (
        "# Studio settings (generated by setup wizard)\n"
        "\n"
        "[cleanup]\n"
        f"ttl_days = {ttl_days}\n"
        f"size_limit_mb = {size_limit_mb}\n"
    )


def apply_cleanup(
    target: Path,
    ttl_days: int = 30,
    size_limit_mb: int = 900,
    state: Optional[Dict[str, Any]] = None,
    _save: bool = True,
) -> None:
    target = Path(target).resolve()
    content = _format_settings_toml(ttl_days, size_limit_mb)
    settings_path = target / ".studio" / "config" / "studio_settings.toml"
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(content, encoding="utf-8")

    if state is None:
        state = load_setup_state(target)
    state.setdefault("choices", {})
    state["choices"]["cleanup"] = {
        "ttl_days": ttl_days,
        "size_limit_mb": size_limit_mb,
    }
    _mark_step(state, "cleanup")
    if _save:
        save_setup_state(target, state)


def _claude_source_paths(target: Path, owned: set[Path]) -> tuple[list[Path], list[Path], list[Path]]:
    claude = target / ".claude"
    commands = claude / "commands"
    skills = claude / "skills"
    candidates = []
    excluded = []
    markers = []

    def visit(path: Path) -> None:
        in_commands = commands in path.parents
        skill = path.parent == skills
        if (in_commands or skill) and path.match(".*.studio-link"):
            markers.append(path)
        elif path.is_symlink() or path in owned:
            excluded.append(path)
        elif skill and path.is_dir():
            if any(path in entry.parents for entry in owned):
                excluded.append(path)
            else:
                candidates.append(path)
        elif in_commands and path.is_file():
            candidates.append(path)
        elif path.is_dir():
            for child in sorted(path.iterdir()):
                visit(child)
            if not (in_commands or path in (claude, commands, skills)):
                excluded.append(path)
        else:
            excluded.append(path)

    if os.path.lexists(claude):
        visit(claude)
    return candidates, excluded, markers


def list_claude_sources(target: Path) -> str:
    owned = {target / key for key in studio_owned_claude_paths(target)}
    candidates, excluded, markers = _claude_source_paths(target, owned)
    lines = []
    for label, paths in (("Candidates", candidates), ("Excluded", excluded), ("Temporary links", markers)):
        lines.append(label)
        lines.extend(f"  {path.relative_to(target)}" for path in paths)
        if not paths:
            lines.append("  (none)")
    return "\n".join(lines)


def _source_destination(target: Path, source: Path) -> Path:
    destination = target / "claude-sources" / source.relative_to(target / ".claude")
    for ancestor in destination.parents:
        if ancestor == target:
            break
        resolved = ancestor.resolve()
        if not resolved.is_relative_to(target):
            raise ValueError(f"{destination}: {ancestor} resolves outside the repository")
        if resolved.is_relative_to(target / ".claude") or resolved.is_relative_to(target / ".git"):
            raise ValueError(f"{destination}: {ancestor} redirects into {resolved}")
        if os.path.lexists(ancestor) and not ancestor.is_dir():
            raise ValueError(f"{destination}: {ancestor} is not a directory")
    return destination


def _inspect_source_link(marker: Path, target: Path, owned: set[Path]) -> tuple[Path, bool]:
    name = marker.name[1:-len(".studio-link")]
    if name in ("", ".", ".."):
        raise ValueError(f"ambiguous temporary link {marker}")
    source = marker.with_name(name)
    destination = _source_destination(target, source)
    ambiguous = f"ambiguous temporary link {marker} for {source} and {destination}"
    if (
        not marker.is_symlink() or os.readlink(marker) != os.path.relpath(destination, source.parent)
        or source in owned or any(source in path.parents for path in owned)
    ):
        raise ValueError(ambiguous)

    moved = not os.path.lexists(source)
    present = destination if moved else source
    valid_type = present.is_dir() if source.parent == target / ".claude/skills" else present.is_file()
    if present.is_symlink() or not valid_type or (not moved and os.path.lexists(destination)):
        raise ValueError(ambiguous)
    return source, moved


def _move_claude_source(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    marker = source.with_name(f".{source.name}.studio-link")
    marker.symlink_to(os.path.relpath(destination, source.parent), target_is_directory=source.is_dir())
    try:
        source.rename(destination)
    except OSError:
        marker.unlink()
        raise
    try:
        marker.rename(source)
    except OSError:
        destination.rename(source)
        marker.unlink()
        raise


def _check_moved_links(source: Path, destination: Path, pairs: list[tuple[Path, Path]]) -> None:
    if not source.is_dir():
        return
    for root, dirs, files in os.walk(source):
        for name in dirs + files:
            link = Path(root) / name
            if not link.is_symlink() or os.path.isabs(os.readlink(link)):
                continue
            before = Path(os.path.normpath(link.parent / os.readlink(link)))
            expected = before
            for moved, moved_to in pairs:
                if before == moved or moved in before.parents:
                    expected = moved_to.resolve() / before.relative_to(moved)
            after = destination.resolve() / link.relative_to(source)
            if Path(os.path.normpath(after.parent / os.readlink(link))) != expected:
                raise ValueError(f"{link}: its relative link to {os.readlink(link)} would break once {source} "
                                 f"moves to {destination}; make it absolute or point it inside {source.name}")


def _convert_claude_sources(target: Path) -> None:
    if not (target / ".git").exists():
        raise ValueError(f"Run Claude source conversion at the repository root: {target}")

    owned = {target / key for key in studio_owned_claude_paths(target)}
    candidates, _, markers = _claude_source_paths(target, owned)
    recovery = []
    for marker in markers:
        source, moved = _inspect_source_link(marker, target, owned)
        recovery.append((marker, source, moved))
    pairs = []
    destinations = {}
    for source in candidates:
        destination = _source_destination(target, source)
        if os.path.lexists(destination):
            raise ValueError(f"{source}: destination already exists: {destination}")
        resolved = destination.resolve()
        if resolved in destinations:
            raise ValueError(f"{source}: destination also used by {destinations[resolved]}: {destination}")
        destinations[resolved] = source
        pairs.append((source, destination))
    for source, destination in pairs:
        _check_moved_links(source, destination, pairs)

    done = []
    try:
        for marker, source, moved in recovery:
            if moved:
                marker.rename(source)
                done.append(source.relative_to(target))
            else:
                marker.unlink()
        for source, destination in pairs:
            _move_claude_source(source, destination)
            done.append(source.relative_to(target))
    except OSError as error:
        completed = ", ".join(map(str, done)) or "none"
        raise ValueError(f"Completed pairs: {completed}. Conversion failed at {source}: {error}") from error
    if done:
        print("Converted " + ", ".join(map(str, done)))
    else:
        print("Nothing to convert.")


@contextmanager
def _source_conversion_lock(target: Path) -> Iterator[None]:
    import fcntl

    directory = os.open(target, os.O_RDONLY)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX)
        yield
    finally:
        os.close(directory)


def _answer_claude_sources(target: Path, state: dict, answer: dict) -> None:
    if not isinstance(answer, dict) or not isinstance(answer.get("convert"), bool):
        raise ValueError("claude_sources.convert must be true or false")

    convert = answer["convert"]
    if convert and os.name == "nt":
        save_setup_state(target, state)
        raise ValueError("Claude source conversion is unavailable on Windows")
    lock = _source_conversion_lock(target) if convert else nullcontext()
    with lock:
        choices = state.setdefault("choices", {})
        if convert:
            state.setdefault("completed_steps", {}).pop("claude_sources", None)
            choices.pop("claude_sources", None)
            save_setup_state(target, state)
            _convert_claude_sources(target)
        choices["claude_sources"] = "converted" if convert else "declined"
        _mark_step(state, "claude_sources")
        save_setup_state(target, state)


def apply_defaults(target: Path) -> Dict[str, Any]:
    target = Path(target).resolve()
    state = load_setup_state(target)
    studio_dir = _find_studio_dir(target)

    pending = {step["name"] for step in pending_steps(state)}

    if "role_pack" in pending:
        apply_role_pack(target, get_default_pack_name(studio_dir), state=state, _save=False)
    if "role_customization" in pending:
        apply_role_customization(target, {}, state=state, _save=False)
    if "persona_customization" in pending:
        apply_persona_customization(target, {}, state=state, _save=False)
    if "cleanup" in pending:
        apply_cleanup(target, state=state, _save=False)
    if "unstale_config" in pending:
        apply_unstale_config(target, {}, state=state, _save=False)
    if "smoke_config" in pending:
        apply_smoke_config(target, {}, state=state, _save=False)
    if "implementation_loop_config" in pending:
        apply_implementation_loop_config(target, state=state, _save=False)

    if "claude_sources" in pending:
        _answer_claude_sources(target, state, {"convert": False})
    else:
        save_setup_state(target, state)
    return state


def apply_from_answers(target: Path, answers: Dict[str, Any]) -> Dict[str, Any]:
    target = Path(target).resolve()
    state = load_setup_state(target)

    if "role_pack" in answers:
        apply_role_pack(
            target,
            answers["role_pack"],
            answers.get("role_overrides", []),
            state=state,
            _save=False,
        )

    if "role_customizations" in answers:
        apply_role_customization(
            target, answers["role_customizations"], state=state, _save=False,
        )

    if "persona_customizations" in answers:
        apply_persona_customization(
            target, answers["persona_customizations"], state=state, _save=False,
        )

    if "unstale_config" in answers:
        apply_unstale_config(
            target, answers["unstale_config"], state=state, _save=False,
        )

    if "smoke_config" in answers:
        apply_smoke_config(
            target, answers["smoke_config"], state=state, _save=False,
        )

    if "implementation_loop_config" in answers:
        apply_implementation_loop_config(target, state=state, _save=False)

    cleanup = answers.get("cleanup")
    if cleanup is not None:
        apply_cleanup(
            target,
            ttl_days=cleanup.get("ttl_days", DEFAULT_CLEANUP["ttl_days"]),
            size_limit_mb=cleanup.get("size_limit_mb", DEFAULT_CLEANUP["size_limit_mb"]),
            state=state,
            _save=False,
        )

    if "claude_sources" in answers:
        _answer_claude_sources(target, state, answers["claude_sources"])
    else:
        save_setup_state(target, state)
    return state


def show_status(target: Path) -> str:
    target = Path(target).resolve()
    state = load_setup_state(target)
    pend = pending_steps(state)
    choices = state.get("choices", {})

    lines: List[str] = []

    if not state.get("completed_steps"):
        lines.append("Studio setup: NOT CONFIGURED")
        lines.append(f"  {len(pend)} step(s) pending: {', '.join(s['label'] for s in pend)}")
        lines.append("")
        lines.append(
            "Run /studio-setup to answer them, or accept defaults for the pending ones "
            "with: studio setup --target . --defaults"
        )
        return "\n".join(lines)

    lines.append("Studio setup status:")
    lines.append("")

    if "role_pack" in choices:
        pack = choices["role_pack"]
        roles = choices.get("resolved_roles", [])
        overrides = choices.get("role_overrides", [])
        lines.append(f"  Role pack: {pack}")
        lines.append(f"  Roles: {', '.join(roles)}")
        if overrides:
            lines.append(f"  Overrides: {' '.join(overrides)}")
    else:
        lines.append("  Role pack: not configured")

    custs = choices.get("role_customizations", {})
    if custs:
        lines.append(f"  Role customizations: {', '.join(custs.keys())}")
    else:
        lines.append("  Role customizations: none (using defaults)")

    personas = choices.get("persona_customizations", {})
    if personas:
        lines.append(f"  Phase personas: {', '.join(personas.keys())}")
    else:
        lines.append("  Phase personas: none (using neutral defaults)")

    unstale = choices.get("unstale_config", {})
    if unstale.get("snapshot") or unstale.get("audit"):
        keys = unstale.get("snapshot", []) + unstale.get("audit", [])
        lines.append(f"  Unstale audit: custom override ({', '.join(keys)})")
    else:
        lines.append("  Unstale audit: self-detect (no override)")

    smoke = choices.get("smoke_config", {})
    if smoke.get("kind") or smoke.get("keys"):
        kind = smoke.get("kind") or "custom"
        lines.append(f"  Smoke test: custom profile ({kind})")
    else:
        lines.append("  Smoke test: self-detect (no override)")

    gates = choices.get("implementation_loop_config", {})
    gate_status = gates.get("status")
    if gate_status == "written":
        lines.append(
            f"  Forge gates: {gates.get('test_command')} "
            "(written to .studio/implementation_loop.toml)"
        )
    elif gate_status == "kept":
        lines.append("  Forge gates: your own .studio/implementation_loop.toml (left alone)")
    elif gate_status == "template":
        lines.append(
            "  Forge gates: none detected — blank template written, fill in test_command "
            "in .studio/implementation_loop.toml"
        )
    else:
        lines.append("  Forge gates: not configured")

    if "claude_sources" in choices:
        lines.append(f"  Claude commands and skills: {choices['claude_sources']}")

    cleanup = choices.get("cleanup")
    if cleanup:
        lines.append(
            f"  Cleanup: {cleanup.get('ttl_days', 30)}d TTL, "
            f"{cleanup.get('size_limit_mb', 900)}MB limit"
        )
    else:
        lines.append("  Cleanup: not configured")

    if pend:
        lines.append("")
        lines.append(f"  Pending: {', '.join(s['label'] for s in pend)}")
        lines.append("  Run /studio-setup to configure new features.")
    else:
        lines.append("")
        lines.append("  All steps configured.")

    ts = state.get("timestamps", {})
    if ts.get("last_setup"):
        lines.append(f"  Last configured: {ts['last_setup']}")

    return "\n".join(lines)
