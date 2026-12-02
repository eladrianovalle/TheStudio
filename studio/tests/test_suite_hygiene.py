from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parent

TEST_FILES = sorted(path for path in TESTS_DIR.glob("test_*.py"))


def _main_guard_line(tree: ast.Module) -> int | None:
    for node in tree.body:
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if (
            isinstance(test, ast.Compare)
            and isinstance(test.left, ast.Name)
            and test.left.id == "__name__"
        ):
            return node.lineno
    return None


@pytest.mark.parametrize("path", TEST_FILES, ids=lambda p: p.name)
def test_nothing_is_stranded_after_the_main_guard(path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    guard_line = _main_guard_line(tree)
    if guard_line is None:
        return

    stranded = [
        node.name
        for node in tree.body
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.lineno > guard_line
    ]
    assert not stranded, (
        f"{path.name} defines {stranded} after its `if __name__ == \"__main__\"` block. "
        f"pytest runs them; `python tests/{path.name}` does not, and says OK anyway. "
        f"Move the block to the end of the file."
    )
