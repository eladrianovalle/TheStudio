import os
import re
import subprocess
from datetime import date, timedelta
from pathlib import Path

import pytest

from code_comments import INTERPRETER, language, marked_lines

REPO_ROOT = Path(__file__).resolve().parents[2]

CODE_LANGUAGES = {"python", "javascript", "bash"}
NON_CODE_SUFFIXES = {".patch", ".toml", ".yml", ".yaml"}
DIRECTIVE_DATE = (date.today() + timedelta(days=30)).isoformat()

KEEP_LIST = re.compile(
    r"# (?:noqa(?:: [A-Z]+\d+(?:, ?[A-Z]+\d+)*)?(?: until=\d{4}-\d{2}-\d{2} \S.*)?"
    r"|type: ignore(?:\[[a-z-]+(?:, ?[a-z-]+)*\])?)"
)

FIX_AND_SEE = (
    "  Fix: delete the comment and put any reasoning worth keeping in the project documentation.\n"
    "  See CLAUDE.md"
)


def comments_outside_keep_list(files: list[tuple[str, bytes]]) -> list[str]:
    findings: list[str] = []
    for path, data in files:
        file_path = Path(path)
        if file_path.suffix in NON_CODE_SUFFIXES or file_path.name == ".gitignore":
            continue
        try:
            name = language(path, data)
        except ValueError:
            first_line = data.partition(b"\n")[0].decode("ascii", errors="replace")
            if INTERPRETER.match(first_line):
                findings.append(f"{path}:1: shebang names an interpreter the comment checker cannot read")
            continue
        if name not in CODE_LANGUAGES:
            continue
        for line_number, (_, parts) in enumerate(marked_lines(data, name), start=1):
            for part in parts:
                if name == "python" and KEEP_LIST.fullmatch(part):
                    continue
                findings.append(f"{path}:{line_number}: comment outside the keep-list")
    if findings:
        findings.append(FIX_AND_SEE)
    return findings


def tracked_files(root: Path) -> list[tuple[str, bytes]]:
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        check=True,
        capture_output=True,
    ).stdout
    files: list[tuple[str, bytes]] = []
    for relative_path in os.fsdecode(listed).split("\0"):
        path = root / relative_path
        if relative_path and path.is_file():
            files.append((relative_path, path.read_bytes()))
    return files


def test_only_existing_tracked_files_are_read(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "kept.py").write_text("x = 1\n")
    (tmp_path / "gone.py").write_text("y = 2\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "kept.py", "gone.py"], check=True)
    (tmp_path / "gone.py").unlink()
    (tmp_path / "untracked.py").write_text("z = 3\n")

    assert tracked_files(tmp_path) == [("kept.py", b"x = 1\n")]


def test_tracked_code_has_no_comments():
    files = tracked_files(REPO_ROOT)
    paths = {path for path, _ in files}
    findings = comments_outside_keep_list(files)

    assert ".claude/workflows/implementation-loop.js" in paths
    assert "studio/studio" in paths
    assert findings == [], "\n".join(findings)


PLANTED_COMMENTS = {
    "the original mixed directive": (
        "studio/config_loading.py",
        "try:\n    import tomllib\nexcept ModuleNotFoundError:\n"
        "    import tomli as tomllib  # type: ignore[no-redefine]  # Python 3.10 fallback\n",
        4,
    ),
    "a module docstring": ("studio/module.py", '"""Explains the module."""\nx = 1\n', 1),
    "a directive with a reason after it": ("studio/module.py", "import os  # noqa: E402  # why\n", 1),
    "a JS line comment": ("studio/module.mjs", "const x = 1;\n// explains x\n", 2),
    "a JS block comment": ("studio/module.mjs", "const x = 1;\n/* explains x */\n", 2),
    "a bash noqa": ("studio/task.sh", "#!/bin/bash\necho hi  # noqa: F401\n", 2),
    "a bash prose comment": ("studio/task.sh", "#!/bin/bash\n# says hello\necho hi\n", 2),
    "a dated type ignore": (
        "studio/module.py",
        f"x = f(1)  # type: ignore[arg-type] until={DIRECTIVE_DATE} waits on the typed loader\n",
        1,
    ),
}


@pytest.mark.parametrize(
    "path, source, line_number", PLANTED_COMMENTS.values(), ids=list(PLANTED_COMMENTS)
)
def test_a_planted_comment_fails_with_fix_and_see(path, source, line_number):
    findings = comments_outside_keep_list([(path, source.encode("utf-8"))])

    assert findings == [
        f"{path}:{line_number}: comment outside the keep-list",
        "  Fix: delete the comment and put any reasoning worth keeping in the project documentation.\n"
        "  See CLAUDE.md",
    ]


def test_a_script_whose_interpreter_the_checker_cannot_read_fails_with_fix_and_see():
    findings = comments_outside_keep_list([("task.sh", b"#!/bin/zsh\necho hi\n")])

    assert findings == [
        "task.sh:1: shebang names an interpreter the comment checker cannot read",
        FIX_AND_SEE,
    ]


ALLOWED_FILES = {
    "a noqa F401": ("studio/module.py", "import os  # noqa: F401\n"),
    "a noqa E402": ("studio/module.py", "import os  # noqa: E402\n"),
    "a type ignore with a code": ("studio/module.py", "x = f(1)  # type: ignore[arg-type]\n"),
    "a bare type ignore": ("studio/module.py", "x = f(1)  # type: ignore\n"),
    "a dated noqa": (
        "studio/module.py",
        f"x = 1  # noqa: E501 until={DIRECTIVE_DATE} waits on the formatter\n",
    ),
    "a Python shebang": ("studio/script.py", "#!/usr/bin/env python3\nx = 1\n"),
    "a bash shebang": ("studio/studio", "#!/bin/bash\necho hi\n"),
    "a patch": ("studio/fix.patch", "#!/bin/zsh\n# a patch header\n--- a/x\n+++ b/x\n"),
    "a toml file": ("studio/config.toml", "#!/bin/bash\n# explains the table\n[table]\nkey = 1  # explains key\n"),
    "a yml file": ("ci.yml", "#!/bin/bash\n# explains the job\njob: 1  # explains the value\n"),
    "a gitignore": (".gitignore", "#!/bin/bash\n# explains the ignore\n.scratch/\n"),
}


@pytest.mark.parametrize("path, source", ALLOWED_FILES.values(), ids=list(ALLOWED_FILES))
def test_a_kept_directive_shebang_or_config_comment_produces_no_finding(path, source):
    assert comments_outside_keep_list([(path, source.encode("utf-8"))]) == []
