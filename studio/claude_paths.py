from __future__ import annotations

import json
import os
from pathlib import Path

RETIRED_COMMAND_NAMES = [
    "studio-implement.md",
    "studio-update.md",
]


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
    return set()
