from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from pinned_engine_support import copy_engine_with_results

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.pop("STUDIO_PROJECT_ROOT", None)


def real_node_directory():
    node = shutil.which("node")
    if node is None:
        return None
    executable = subprocess.run(
        [node, "-e", "process.stdout.write(process.execPath)"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return Path(executable).parent


def pytest_sessionstart(session):
    directory = real_node_directory()
    if directory is not None:
        os.environ["PATH"] = f"{directory}{os.pathsep}{os.environ['PATH']}"


@pytest.fixture
def pinned_project(tmp_path, monkeypatch):
    (tmp_path / ".studio").mkdir()
    (tmp_path / ".studio" / "VERSION").write_text("v1.0.0\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("STUDIO_ROOT", raising=False)
    monkeypatch.delenv("STUDIO_ARTIFACT_ROOT", raising=False)
    return tmp_path


@pytest.fixture(scope="session")
def unsuspended_engine(tmp_path_factory):
    nothing_suspended = {"judge": "studio/forge_loop.mjs::editorPrompt", "mark": None, "runs": []}
    return copy_engine_with_results(tmp_path_factory.mktemp("unsuspended-engine"), nothing_suspended) / "run_phase.py"


@pytest.fixture
def temp_dir(tmp_path):
    return tmp_path


@pytest.fixture
def temp_run_dir(tmp_path):
    run_dir = tmp_path / "run_test_000000"
    run_dir.mkdir()
    return run_dir


MINIMAL_MANIFEST = {
    "phases": {
        "studio": {
            "advocate": {"role": "Advocate", "goal": "Goal", "backstory": "Story"},
            "contrarian": {"role": "Contrarian", "goal": "Goal", "backstory": "Story"},
            "integrator": {"role": "Integrator", "goal": "Goal", "backstory": "Story"},
        }
    },
    "roles": {
        "marketing": {
            "title": "Marketing Lead",
            "advocate_focus": "Sell the idea.",
            "contrarian_focus": "Question growth claims.",
            "prompt_doc": "docs/role_prompts/marketing.md",
            "deliverables": ["Hook list"],
            "escalate_on": [],
        },
        "design": {
            "title": "Design Lead",
            "advocate_focus": "Define core loop.",
            "contrarian_focus": "Attack scope.",
            "prompt_doc": "docs/role_prompts/design.md",
            "deliverables": ["Core loop sketch"],
            "escalate_on": [],
        },
        "engineering": {
            "title": "Engineering Lead",
            "advocate_focus": "Build architecture.",
            "contrarian_focus": "Flag ops risk.",
            "prompt_doc": "docs/role_prompts/engineering.md",
            "deliverables": ["System outline"],
            "escalate_on": [],
        },
        "test_engineer": {
            "title": "Staff Test Engineer",
            "advocate_focus": "Enforce scenario-first test design.",
            "contrarian_focus": "Hunt AI-TDD anti-patterns.",
            "prompt_doc": "docs/role_prompts/test_engineer.md",
            "deliverables": ["Test specification", "Anti-pattern audit"],
            "escalate_on": [],
        },
    },
    "defaults": {
        "studio_role_pack": "studio_core",
        "role_dependencies": {"engineering": ["test_engineer"]},
    },
}


def _seed_studio_root(root: Path) -> None:
    (root / "output").mkdir(exist_ok=True)
    (root / "knowledge").mkdir(exist_ok=True)
    (root / "config").mkdir(exist_ok=True)

    (root / "studio.manifest.json").write_text(
        json.dumps(MINIMAL_MANIFEST, indent=2), encoding="utf-8"
    )

    packs_dir = root / "role_packs"
    packs_dir.mkdir(exist_ok=True)
    (packs_dir / "studio_core.json").write_text(
        json.dumps(
            {"name": "studio_core", "description": "Default pack", "roles": ["marketing", "design", "engineering", "test_engineer"]},
            indent=2,
        ),
        encoding="utf-8",
    )

    docs_dir = root / "docs" / "role_prompts"
    docs_dir.mkdir(parents=True, exist_ok=True)
    for role in ("marketing", "design", "engineering", "test_engineer"):
        (docs_dir / f"{role}.md").write_text(f"# {role.title()} prompt\n")


@pytest.fixture
def studio_root(tmp_path, monkeypatch):
    root = tmp_path / "studio"
    root.mkdir()
    _seed_studio_root(root)

    monkeypatch.setenv("STUDIO_ROOT", str(root))
    monkeypatch.setenv("STUDIO_ARTIFACT_ROOT", str(root))
    monkeypatch.chdir(root)
    return root


def make_prepare_args(**overrides) -> SimpleNamespace:
    defaults = {
        "phase": "market",
        "text": "Test idea for Studio workflow",
        "budget": None,
        "max_iterations": 2,
        "role_pack": None,
        "roles": None,
        "scopes": None,
        "no_scopes": True,
        "mode": "deliverables",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def make_finalize_args(**overrides) -> SimpleNamespace:
    defaults = {
        "phase": "market",
        "run_id": "",
        "status": "completed",
        "summary": None,
        "verdict": "APPROVED",
        "iterations_run": None,
        "handoff": "note",
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)

def record_fixture_roles(run_dir):
    author = json.loads((run_dir / "run.json").read_text())["advocate_runtime"]
    reviewer = "codex" if author == "claude" else "claude"
    records = run_dir / ".roles"
    records.mkdir(exist_ok=True)
    for advocate in [*run_dir.glob("advocate*.md"), *run_dir.glob("integrator-advocate*.md")]:
        contrarian = advocate.with_name(advocate.name.replace("advocate", "contrarian", 1))
        for path, runtime in ((advocate, author), (contrarian, reviewer)):
            record = {"run_id": run_dir.name, "artifact": path.name, "runtime": runtime,
                      "session_id": f"fixture-{path.stem}", "body": path.read_text()}
            if path == contrarian:
                record["reviewed_sha256"] = hashlib.sha256(advocate.read_bytes()).hexdigest()
            (records / (path.name + ".json")).write_text(json.dumps(record))
