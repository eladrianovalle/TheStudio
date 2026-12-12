import json
import re
import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def oldest_supported_python(pyproject_text: str) -> str:
    match = re.search(r'^requires-python\s*=\s*"[^"]*>=\s*(\d+\.\d+)', pyproject_text, re.MULTILINE)
    assert match, "studio/pyproject.toml has no `requires-python = \">=X.Y...\"` line to read the oldest Python from"
    return match.group(1)


def ci_python_versions(workflow_text: str) -> list[str]:
    versions = []
    for line in workflow_text.splitlines():
        line = line.split("#", 1)[0]
        if "python-version" in line:
            versions += re.findall(r"\d+\.\d+", line)
    return versions


def test_ci_runs_the_suite_on_the_oldest_python_studio_supports():
    oldest = oldest_supported_python((REPO_ROOT / "studio/pyproject.toml").read_text())
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
    assert "python -m pytest" in workflow, ".github/workflows/ci.yml no longer runs the test suite"
    assert oldest in ci_python_versions(workflow), (
        f"studio/pyproject.toml says Studio supports Python {oldest} and later, but "
        f".github/workflows/ci.yml runs the suite on {ci_python_versions(workflow)}. "
        f"Fix: set the CI job's python-version to \"{oldest}\", or raise requires-python if "
        f"Studio no longer supports {oldest}. See CLAUDE.md, Important Conventions."
    )


def test_the_engine_requires_python_3_11_and_declares_no_dependency():
    pyproject_text = (REPO_ROOT / "studio/pyproject.toml").read_text()
    assert oldest_supported_python(pyproject_text) == "3.11"
    assert tomllib.loads(pyproject_text)["project"]["dependencies"] == []


def test_ci_runs_on_python_3_11_without_tomli_and_runs_the_node_tests_from_the_source_tree():
    workflow = (REPO_ROOT / ".github/workflows/ci.yml").read_text()
    assert ci_python_versions(workflow) == ["3.11"]
    assert not re.search(r"\btomli\b", workflow)
    assert "node --test studio/workflows/tests/*.test.mjs" in workflow
    assert ".claude/workflows/tests" not in workflow


TOML_READERS_WITHOUT_TOMLI = """
import json, sys
sys.modules["tomli"] = None
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import code_comments, command_guard, config_loading, gate_routes, impl_loop
config = Path(sys.argv[2])
print(json.dumps({
    "config_loading": config_loading.tomllib.loads('value = "read"')["value"],
    "impl_loop": impl_loop.load_loop_config(config).test_command,
    "gate_routes": gate_routes._read_config(config)["test_command"],
    "command_guard": command_guard.read_policy(config)["gate"]["test_command"],
    "code_comments": [text for _line, text in code_comments.toml_comments('value = 1  # noted\\n')],
    "tomli": sys.modules["tomli"],
}))
"""


def test_config_loading_and_the_standalone_readers_read_toml_with_tomli_blocked(tmp_path):
    config = tmp_path / "implementation_loop.toml"
    config.write_text('[gate]\ntest_command = "echo read-without-tomli"\n')

    result = subprocess.run(
        [sys.executable, "-c", TOML_READERS_WITHOUT_TOMLI, str(REPO_ROOT / "studio"), str(config)],
        capture_output=True, text=True,
    )

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {
        "config_loading": "read", "impl_loop": "echo read-without-tomli", "gate_routes": "echo read-without-tomli",
        "command_guard": "echo read-without-tomli", "code_comments": ["# noted"], "tomli": None,
    }


def test_no_engine_module_names_tomli():
    engine = REPO_ROOT / "studio"
    naming = []
    for path in sorted(engine.rglob("*.py")):
        parts = path.relative_to(engine).parts
        if "tests" in parts or ".studio" in parts or "output" in parts:
            continue
        if re.search(r"\btomli\b", path.read_text(encoding="utf-8")):
            naming.append(str(path.relative_to(engine)))
    assert naming == []
