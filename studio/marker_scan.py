from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import red_on_base

NO_ASSERTION = "no-assertion"
MOCK_ONLY = "mock-only"
NOT_ASSESSED = "not-assessed"

REAL_ASSERTION = "real"
MOCK_ASSERTION = "mock"

PYTHON_SUFFIX = ".py"
PYTHON_REFERENCE_MARKERS = (
    "pytest.mark.skip", "pytest.mark.skipif", "pytest.mark.xfail", "unittest.expectedFailure",
)
PYTHON_REFERENCE_MARKER_PREFIX = "unittest.skip"
PYTHON_CALL_MARKERS = ("pytest.skip", "pytest.xfail", "pytest.importorskip")
PYTHON_SKIP_EXCEPTION = "SkipTest"
PYTHON_SKIP_EXCEPTION_KIND = "raise SkipTest"

RAISING_CHECKS = ("pytest.raises", "pytest.warns", "pytest.deprecated_call")
MOCK_CALL_ASSERTIONS = frozenset({
    "assert_called", "assert_called_once", "assert_called_with", "assert_called_once_with",
    "assert_any_call", "assert_has_calls", "assert_not_called",
    "assert_awaited", "assert_awaited_once", "assert_awaited_with", "assert_awaited_once_with",
    "assert_any_await", "assert_has_awaits", "assert_not_awaited",
})
MOCK_CALL_ATTRIBUTES = frozenset({
    "called", "call_count", "call_args", "call_args_list", "mock_calls", "method_calls",
    "awaited", "await_count", "await_args", "await_args_list",
})

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
REGEX_MAY_FOLLOW = frozenset("(,=:[!&|?{};<>+-*%~^")


@dataclass(frozen=True)
class StringSyntax:
    opening: str
    closing: str
    escape: str | None
    spans_lines: bool


@dataclass(frozen=True)
class Language:
    strings: tuple[StringSyntax, ...]
    markers: tuple[tuple[str, re.Pattern], ...]
    regex_literals: bool = False


SINGLE_QUOTED = StringSyntax("'", "'", "\\", False)
DOUBLE_QUOTED = StringSyntax('"', '"', "\\", False)


def _call_marker(name: str) -> tuple[str, re.Pattern]:
    return f"{name}(", re.compile(rf"(?<![\w$.]){re.escape(name)}\s*\(")


def _method_marker(name: str) -> tuple[str, re.Pattern]:
    return f".{name}(", re.compile(rf"\.{name}\s*\(")


def _option_marker(name: str) -> tuple[str, re.Pattern]:
    return f"{name} option", re.compile(rf"(?<![\w$.]){name}\s*:\s*(?:true\b|['\"`])")


JAVASCRIPT = Language(
    strings=(SINGLE_QUOTED, DOUBLE_QUOTED, StringSyntax("`", "`", "\\", True)),
    markers=(
        *(_method_marker(name) for name in ("only", "skip", "todo")),
        *(_call_marker(name) for name in ("fdescribe", "fit", "xdescribe", "xit", "xtest")),
        *(_option_marker(name) for name in ("only", "skip", "todo")),
    ),
    regex_literals=True,
)

CSHARP = Language(
    strings=(
        StringSyntax('"""', '"""', None, True),
        StringSyntax('@"', '"', '""', True),
        DOUBLE_QUOTED,
        SINGLE_QUOTED,
    ),
    markers=(
        ("[Ignore", re.compile(r"\[\s*Ignore\b")),
        ("[Explicit", re.compile(r"\[\s*Explicit\b")),
        ("Skip =", re.compile(r"\[\s*(?:Fact|Theory)\s*\([^\]\n]*\bSkip\s*=")),
        _call_marker("Assert.Ignore"),
        _call_marker("Assert.Inconclusive"),
    ),
)

GO = Language(
    strings=(DOUBLE_QUOTED, SINGLE_QUOTED, StringSyntax("`", "`", None, True)),
    markers=tuple(_call_marker(name) for name in ("t.Skip", "t.Skipf", "t.SkipNow")),
)

JAVA_OR_KOTLIN = Language(
    strings=(StringSyntax('"""', '"""', "\\", True), DOUBLE_QUOTED, SINGLE_QUOTED),
    markers=(
        ("@Disabled", re.compile(r"@Disabled\b")),
        ("@Ignore", re.compile(r"@Ignore\b")),
    ),
)

LANGUAGE_FOR_SUFFIX = {
    ".js": JAVASCRIPT,
    ".mjs": JAVASCRIPT,
    ".cjs": JAVASCRIPT,
    ".jsx": JAVASCRIPT,
    ".ts": JAVASCRIPT,
    ".tsx": JAVASCRIPT,
    ".mts": JAVASCRIPT,
    ".cts": JAVASCRIPT,
    ".cs": CSHARP,
    ".go": GO,
    ".java": JAVA_OR_KOTLIN,
    ".kt": JAVA_OR_KOTLIN,
}


def _blanked(text: str) -> str:
    return re.sub(r"[^\n]", " ", text)


def _string_end(text: str, start: int, syntax: StringSyntax) -> tuple[int, int]:
    position = start
    while position < len(text):
        if syntax.escape is not None and text.startswith(syntax.escape, position):
            position += 2
        elif text.startswith(syntax.closing, position):
            return position, position + len(syntax.closing)
        elif text[position] == "\n" and not syntax.spans_lines:
            return position, position
        else:
            position += 1
    return len(text), len(text)


def _regex_end(text: str, start: int) -> int | None:
    position = start
    in_character_class = False
    while position < len(text) and text[position] != "\n":
        character = text[position]
        if character == "\\":
            position += 2
            continue
        if character == "[":
            in_character_class = True
        elif character == "]":
            in_character_class = False
        elif character == "/" and not in_character_class:
            return position
        position += 1
    return None


def blank_comments_and_strings(text: str, language: Language) -> str:
    pieces = []
    last_code_character = None
    position = 0
    while position < len(text):
        if text.startswith("//", position):
            end = text.find("\n", position)
            end = len(text) if end == -1 else end
            pieces.append(" " * (end - position))
            position = end
            continue
        if text.startswith("/*", position):
            end = text.find("*/", position + 2)
            end = len(text) if end == -1 else end + 2
            pieces.append(_blanked(text[position:end]))
            position = end
            continue
        syntax = next((entry for entry in language.strings if text.startswith(entry.opening, position)), None)
        if syntax is not None:
            content_start = position + len(syntax.opening)
            content_end, end = _string_end(text, content_start, syntax)
            pieces.append(syntax.opening + _blanked(text[content_start:content_end]) + text[content_end:end])
            last_code_character = syntax.closing[-1]
            position = end
            continue
        character = text[position]
        if character == "/" and language.regex_literals:
            regex_end = None
            if last_code_character is None or last_code_character in REGEX_MAY_FOLLOW:
                regex_end = _regex_end(text, position + 1)
            if regex_end is not None:
                pieces.append("/" + " " * (regex_end - position - 1) + "/")
                last_code_character = "/"
                position = regex_end + 1
                continue
        pieces.append(character)
        if not character.isspace():
            last_code_character = character
        position += 1
    return "".join(pieces)


def lexed_markers(text: str, suffix: str) -> list[tuple[int, str]]:
    language = LANGUAGE_FOR_SUFFIX.get(suffix)
    if language is None:
        return []
    code = blank_comments_and_strings(text, language)
    found = set()
    for kind, pattern in language.markers:
        for match in pattern.finditer(code):
            found.add((code.count("\n", 0, match.start()) + 1, kind))
    return sorted(found)


def _import_aliases(tree: ast.AST) -> dict:
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname is not None:
                    aliases[alias.asname] = alias.name
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            for alias in node.names:
                aliases[alias.asname or alias.name] = f"{node.module}.{alias.name}"
    return aliases


def _dotted_name(node: ast.AST, aliases: dict) -> str | None:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        owner = _dotted_name(node.value, aliases)
        return None if owner is None else f"{owner}.{node.attr}"
    return None


def _python_marker_kind(node: ast.AST, aliases: dict) -> str | None:
    if isinstance(node, ast.Raise) and node.exc is not None:
        raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        name = _dotted_name(raised, aliases)
        if name is not None and name.split(".")[-1] == PYTHON_SKIP_EXCEPTION:
            return PYTHON_SKIP_EXCEPTION_KIND
        return None
    if isinstance(node, ast.Call):
        name = _dotted_name(node.func, aliases)
        if name in PYTHON_CALL_MARKERS:
            return f"{name}("
        return None
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = _dotted_name(node, aliases)
        if name is None:
            return None
        if name in PYTHON_REFERENCE_MARKERS or name.startswith(PYTHON_REFERENCE_MARKER_PREFIX):
            return name
    return None


def python_markers(tree: ast.AST) -> list[tuple[int, str]]:
    aliases = _import_aliases(tree)
    found = set()
    for node in ast.walk(tree):
        kind = _python_marker_kind(node, aliases)
        if kind is not None:
            found.add((node.lineno, kind))
    return sorted(found)


def _is_definition(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))


def _is_function(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _own_nodes(function: ast.AST):
    pending = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        yield node
        if not _is_definition(node):
            pending.extend(ast.iter_child_nodes(node))


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _assertion_kind(node: ast.AST, aliases: dict) -> str | None:
    if isinstance(node, ast.Assert):
        reads_mock_calls = any(
            isinstance(part, ast.Attribute) and part.attr in MOCK_CALL_ATTRIBUTES for part in ast.walk(node.test)
        )
        return MOCK_ASSERTION if reads_mock_calls else REAL_ASSERTION
    if not isinstance(node, ast.Call):
        return None
    name = _called_name(node)
    if name is None:
        return None
    if isinstance(node.func, ast.Attribute) and name in MOCK_CALL_ASSERTIONS:
        return MOCK_ASSERTION
    if name.startswith("assert") or name == "fail":
        return REAL_ASSERTION
    if _dotted_name(node.func, aliases) in RAISING_CHECKS:
        return REAL_ASSERTION
    return None


def _finding(test: ast.AST, helpers: dict, aliases: dict) -> str | None:
    kinds = set()
    seen = {id(test)}
    pending = [test]
    while pending:
        function = pending.pop()
        for node in _own_nodes(function):
            kind = _assertion_kind(node, aliases)
            if kind is not None:
                kinds.add(kind)
            if not isinstance(node, ast.Call):
                continue
            for helper in helpers.get(_called_name(node), []):
                if id(helper) not in seen:
                    seen.add(id(helper))
                    pending.append(helper)
    if REAL_ASSERTION in kinds:
        return None
    return MOCK_ONLY if kinds else NO_ASSERTION


def _tests(body: list, prefix: str = ""):
    for node in body:
        if _is_function(node) and node.name.startswith("test"):
            yield f"{prefix}{node.name}", node
        elif isinstance(node, ast.ClassDef):
            yield from _tests(node.body, f"{prefix}{node.name}::")


def hollow_tests(tree: ast.Module, base_tree: ast.Module | None) -> list[tuple[str, str]]:
    on_base = {}
    if base_tree is not None:
        on_base = {name: ast.dump(test) for name, test in _tests(base_tree.body)}
    aliases = _import_aliases(tree)
    helpers = {}
    for node in ast.walk(tree):
        if _is_function(node):
            helpers.setdefault(node.name, []).append(node)
    found = []
    for name, test in _tests(tree.body):
        if on_base.get(name) == ast.dump(test):
            continue
        finding = _finding(test, helpers, aliases)
        if finding is not None:
            found.append((name, finding))
    return found


def _parsed(source: bytes | None) -> ast.Module | None:
    if source is None:
        return None
    try:
        return ast.parse(source)
    except (SyntaxError, ValueError):
        return None


def _added_lines(root: Path, unit_base: str, entry: dict, source: bytes) -> set[int]:
    if entry["kind"] == red_on_base.ADDED:
        return set(range(1, source.count(b"\n") + 2))
    diff = red_on_base._git(
        root, "--literal-pathspecs", "diff", "-U0", "--no-renames", "--no-ext-diff", "--no-textconv", "--no-color",
        unit_base, "--", entry["path"],
    )
    added = set()
    for match in HUNK_HEADER.finditer(diff):
        first = int(match.group(1))
        count = 1 if match.group(2) is None else int(match.group(2))
        added.update(range(first, first + count))
    return added


def _scan_file(root: Path, unit_base: str, entry: dict) -> tuple[list[tuple[int, str]], list[tuple[str | None, str]]]:
    path = entry["path"]
    target = root / path
    if not target.is_file():
        return [], [(None, NOT_ASSESSED)]
    source = target.read_bytes()
    added = _added_lines(root, unit_base, entry, source)
    suffix = PurePosixPath(path).suffix
    if suffix != PYTHON_SUFFIX:
        markers = lexed_markers(source.decode("utf-8", errors="replace"), suffix)
        return [marker for marker in markers if marker[0] in added], [(None, NOT_ASSESSED)]
    tree = _parsed(source)
    if tree is None:
        return [], [(None, NOT_ASSESSED)]
    base_source = None
    if entry["kind"] == red_on_base.EDITED:
        base_source = red_on_base._git_bytes(root, "cat-file", "blob", f"{unit_base}:{path}")
    markers = [marker for marker in python_markers(tree) if marker[0] in added]
    return markers, hollow_tests(tree, _parsed(base_source))


def not_scanned(reason: str) -> dict:
    return {"markers": [], "assertions": [], "reason": reason}


def _scan(root: Path, record: dict) -> dict:
    unit_base = red_on_base.find_unit_base(root, record["base_sha"], record["unit_id"])
    config = red_on_base.read_replay_config(root, record, unit_base)
    markers = []
    assertions = []
    for entry in red_on_base.eligible_files(root, unit_base, config):
        file_markers, file_assertions = _scan_file(root, unit_base, entry)
        markers.extend({"path": entry["path"], "line": line, "kind": kind} for line, kind in file_markers)
        assertions.extend(
            {"path": entry["path"], "test": test, "finding": finding} for test, finding in file_assertions
        )
    return {"markers": markers, "assertions": assertions}


def scan(root: Path, record: dict) -> dict:
    try:
        return _scan(root, record)
    except red_on_base.ReplayError as error:
        return not_scanned(f"the scan could not read git: {error}")
