from __future__ import annotations

import json
import os
from pathlib import Path

ENGINE_COMMANDS = Path(__file__).resolve().parent / "commands"

RETIRED_COMMAND_NAMES = [
    "studio-implement.md",
    "studio-update.md",
]

LEGACY_WORKFLOW_NAMES = [
    "implementation-loop.js",
    "finding-verifier.js",
]


def command_names() -> list[str]:
    return sorted(path.name for path in ENGINE_COMMANDS.glob("*.md"))


def _unrecorded_retired_commands(target: Path, manifest: dict) -> set[str]:
    found = set()
    for name in RETIRED_COMMAND_NAMES:
        key = f".claude/commands/{name}"
        if key not in manifest and (target / key).is_file():
            found.add(key)
    return found


def studio_owned_claude_paths(target: Path) -> set[str]:
    target = Path(target)
    manifest_path = target / ".studio" / "MANIFEST.json"
    if os.path.lexists(manifest_path):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            raise ValueError(f"Expected a manifest object in {manifest_path}")
        recorded = {key for key in manifest if key.startswith(".claude/")}
        return recorded | _unrecorded_retired_commands(target, manifest)
    commands = {f".claude/commands/{name}" for name in command_names() + RETIRED_COMMAND_NAMES}
    return commands | {f".claude/workflows/{name}" for name in LEGACY_WORKFLOW_NAMES}
