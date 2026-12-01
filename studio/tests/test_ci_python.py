import re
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
