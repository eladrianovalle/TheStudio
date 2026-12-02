import ast
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import tempfile
import tokenize

import pytest

from code_comments import INTERPRETER, language, marked_lines, syntax_nodes

REPO_ROOT = Path(__file__).resolve().parents[2]
PROOF_PATH = "studio/tests/test_comment_purge_proof.py"
PURGE_UNITS = {"purge_test_comments", "purge_source_comments"}
CODE_LANGUAGES = {"python", "javascript", "bash"}
PURGED_DIRECTORIES = ("studio/tests/", ".claude/workflows/tests/")
DIRECTIVE = re.compile(r"#.*(?:noqa|type: ignore).*")
MISSING_BASE = (
    "No base commit to compare the purge against.\n"
    "  Fix: set COMMENT_PURGE_BASE to the commit the purge started from, or run inside a "
    "/forge purge unit."
)


def resolve_base(environment, git_dir):
    named = environment.get("COMMENT_PURGE_BASE", "").strip()
    if named:
        return named, None
    record_path = Path(git_dir) / "studio-forge.json"
    if record_path.is_file():
        record = json.loads(record_path.read_text(encoding="utf-8"))
        if record.get("unit_id") in PURGE_UNITS and record.get("base_sha"):
            return record["base_sha"], record["unit_id"]
    raise LookupError(MISSING_BASE)


def git(*arguments):
    return subprocess.check_output(["git", "-C", str(REPO_ROOT), *arguments])


@pytest.fixture(scope="module")
def purge_base():
    git_dir = git("rev-parse", "--path-format=absolute", "--git-dir").decode().strip()
    try:
        return resolve_base(os.environ, git_dir)
    except LookupError as error:
        pytest.fail(str(error))


def code_language(path, data):
    try:
        name = language(path, data)
    except ValueError:
        return None
    return name if name in CODE_LANGUAGES else None


def first_line(data):
    return data.split(b"\n", 1)[0]


def has_shebang(data):
    return INTERPRETER.match(first_line(data).decode("ascii", errors="replace")) is not None


def shebang_problems(old, new):
    if has_shebang(old):
        if first_line(new) != first_line(old):
            return ["line 1: the shebang changed or was removed"]
        return []
    if first_line(new).startswith(b"#!"):
        return ["line 1: a shebang was added"]
    return []


class DropStringsAndPass(ast.NodeTransformer):
    def generic_visit(self, node):
        super().generic_visit(node)
        for field, value in ast.iter_fields(node):
            if isinstance(value, list) and value and isinstance(value[0], ast.stmt):
                kept = [statement for statement in value if not self.is_dropped(statement)]
                setattr(node, field, kept)
        return node

    @staticmethod
    def is_dropped(statement):
        if isinstance(statement, ast.Pass):
            return True
        if isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant):
            return isinstance(statement.value.value, str)
        return False


def python_behaviour(data):
    tree = DropStringsAndPass().visit(ast.parse(data))
    return ast.dump(tree, include_attributes=False)


def python_directives(data):
    lines = io.BytesIO(data).readlines()
    directives = []
    readline = io.BytesIO(data).readline
    for token in tokenize.tokenize(readline):
        if token.type != tokenize.COMMENT:
            continue
        row = token.start[0]
        if row == 1 and has_shebang(data):
            continue
        directives.append((token.string, lines[row - 1]))
    return directives


def python_problems(old, new):
    problems = []
    try:
        if python_behaviour(old) != python_behaviour(new):
            problems.append("the code changed beyond removed docstrings and comments")
    except SyntaxError as error:
        return [f"does not parse: {error}"]
    kept = [
        (text, line) for text, line in python_directives(old)
        if "noqa" in text or "type: ignore" in text
    ]
    remaining = python_directives(new)
    if [text for text, _ in remaining] != [text for text, _ in kept]:
        problems.append("the tool directives are not exactly the old noqa and type: ignore comments")
    elif [line for _, line in remaining] != [line for _, line in kept]:
        problems.append("a line holding a tool directive is not byte-identical")
    return problems


def comment_spans(data, name):
    source = data.decode("utf-8")
    spans = []
    for node in syntax_nodes(source, name, "comment"):
        offsets = node["range"]["byteOffset"]
        if offsets["start"] == 0 and node["range"]["start"]["line"] == 0 and has_shebang(data):
            continue
        spans.append((offsets["start"], offsets["end"]))
    return spans


def line_starts(data):
    starts = [0]
    for index, byte in enumerate(data):
        if byte == ord("\n"):
            starts.append(index + 1)
    return starts


def line_number_at(starts, offset):
    number = 0
    while number + 1 < len(starts) and starts[number + 1] <= offset:
        number += 1
    return number


def single_line_pattern(line, spans_in_line):
    segments = []
    previous_end = 0
    for start, end in spans_in_line:
        segments.append(line[previous_end:start])
        previous_end = end
    segments.append(line[previous_end:])
    code_positions = [index for index, segment in enumerate(segments) if segment.strip()]
    if not code_positions:
        return None
    if code_positions[0] != 0:
        return re.escape(line)
    last_segment = len(segments) - 1
    pieces = []
    for index in code_positions:
        piece = segments[index]
        if index > 0:
            piece = piece.lstrip()
        if index < last_segment:
            piece = piece.rstrip()
        pieces.append(re.escape(piece))
    return rb"[ \t]+".join(pieces)


def expected_lines(data, spans, name):
    lines = data.split(b"\n") if data else []
    starts = line_starts(data)
    expected = [("exact", re.escape(line)) for line in lines]
    locked = set()
    spans_by_line = {}
    for start, end in spans:
        first = line_number_at(starts, start)
        last = line_number_at(starts, end - 1)
        if first == last:
            spans_by_line.setdefault(first, []).append((start - starts[first], end - starts[first]))
            continue
        if lines[last][end - starts[last]:].strip():
            locked.update(range(first, last + 1))
            continue
        for number in range(first + 1, last + 1):
            expected[number] = ("deleted", None)
        spans_by_line.setdefault(first, []).append((start - starts[first], len(lines[first])))
    for number, spans_in_line in spans_by_line.items():
        if number in locked:
            continue
        pattern = single_line_pattern(lines[number], sorted(spans_in_line))
        expected[number] = ("deleted", None) if pattern is None else ("pattern", pattern)
    if name == "bash":
        keep_continued_command_boundaries(lines, expected)
    mark_optional_blank_runs(lines, expected)
    return expected


def ends_with_continuation(line):
    trailing_backslashes = len(line) - len(line.rstrip(b"\\"))
    return trailing_backslashes % 2 == 1


def keep_continued_command_boundaries(lines, expected):
    for number in range(1, len(lines)):
        if expected[number][0] == "deleted" and ends_with_continuation(lines[number - 1]):
            expected[number] = ("pattern", rb"[ \t]*")


def mark_optional_blank_runs(lines, expected):
    number = 0
    while number < len(lines):
        if expected[number][0] != "exact" or lines[number].strip():
            number += 1
            continue
        run_end = number
        while run_end < len(lines) and expected[run_end][0] == "exact" and not lines[run_end].strip():
            run_end += 1
        touches_deleted = (
            (number > 0 and expected[number - 1][0] == "deleted")
            or (run_end < len(lines) and expected[run_end][0] == "deleted")
        )
        if touches_deleted:
            for blank in range(number, run_end):
                expected[blank] = ("optional", expected[blank][1])
        number = run_end


def without_final_newline(data):
    return data[:-1] if data.endswith(b"\n") else data


def line_by_line_problems(old, new, name):
    problems = []
    for side, data in (("old", old), ("new", new)):
        errors = syntax_nodes(data.decode("utf-8"), name, "ERROR")
        if errors:
            problems.append(f"{side} side has unparsed {name} syntax at line {errors[0]['range']['start']['line'] + 1}")
    old = without_final_newline(old)
    new_body = without_final_newline(new)
    new_lines = new_body.split(b"\n") if new_body else []
    expected = expected_lines(old, comment_spans(old, name), name)
    position = 0
    for number, (kind, pattern) in enumerate(expected, 1):
        if kind == "deleted":
            continue
        matches = position < len(new_lines) and re.fullmatch(pattern, new_lines[position])
        if kind == "optional":
            if matches:
                position += 1
            continue
        if not matches:
            problems.append(f"old line {number} changed beyond comment removal")
            return problems
        position += 1
    if position < len(new_lines):
        problems.append(f"new line {position + 1} has no counterpart in the old file")
    return problems


def comparison_problems(old, new, name, old_mode="100644", new_mode="100644", status="M"):
    problems = []
    if status != "M":
        problems.append(f"status {status}: a purge may only modify a code file")
    if old_mode != new_mode:
        problems.append(f"mode changed from {old_mode} to {new_mode}")
    problems.extend(shebang_problems(old, new))
    if name == "python":
        problems.extend(python_problems(old, new))
    else:
        problems.extend(line_by_line_problems(old, new, name))
    return problems


def syntax_problems(path, data, name):
    with tempfile.TemporaryDirectory() as directory:
        if name == "bash":
            target = Path(directory) / "script.sh"
            target.write_bytes(data)
            command = ["bash", "-n", str(target)]
        elif path.startswith(".claude/workflows/") and path.endswith(".js") and "/tests/" not in path:
            target = Path(directory) / "workflow.js"
            target.write_bytes(data)
            compiler = (
                "const source = require('fs').readFileSync(process.argv[1], 'utf8');"
                "const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;"
                "new AsyncFunction('args', 'agent', 'phase', 'log', source.replace('export const meta', 'const meta'));"
            )
            command = ["node", "-e", compiler, str(target)]
        elif name == "javascript":
            target = Path(directory) / Path(path).name
            target.write_bytes(data)
            command = ["node", "--check", str(target)]
        else:
            return []
        result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode:
        return [f"syntax check failed: {(result.stderr or result.stdout).strip()}"]
    return []


def changed_code_files(base):
    raw = git("diff", "--raw", "-z", "--no-renames", "--no-abbrev", base).split(b"\0")
    changes = []
    index = 0
    while index + 1 < len(raw) and raw[index]:
        old_mode, new_mode, old_id, _, status = raw[index][1:].decode().split()
        path = os.fsdecode(raw[index + 1])
        changes.append((path, status, old_mode, new_mode, old_id))
        index += 2
    untracked = git("ls-files", "--others", "--exclude-standard", "-z").split(b"\0")
    for entry in untracked:
        if entry:
            changes.append((os.fsdecode(entry), "?", "000000", "100644", None))
    code_changes = []
    for path, status, old_mode, new_mode, old_id in changes:
        new_path = REPO_ROOT / path
        new = new_path.read_bytes() if new_path.is_file() else b""
        old = git("cat-file", "blob", old_id) if old_id and set(old_id) != {"0"} else b""
        name = (code_language(path, old) if old else None) or code_language(path, new)
        if name:
            code_changes.append((path, status, old_mode, new_mode, old, new, name))
    return code_changes


def test_every_changed_code_file_lost_only_comments(purge_base):
    base, _ = purge_base
    findings = []
    for path, status, old_mode, new_mode, old, new, name in changed_code_files(base):
        if path == PROOF_PATH and status in ("?", "A"):
            continue
        problems = comparison_problems(old, new, name, old_mode, new_mode, status)
        if status == "M":
            problems.extend(syntax_problems(path, new, name))
        findings.extend(f"{path}: {problem}" for problem in problems)
    assert not findings, "\n".join(findings)


def leftover_comments(path, data):
    name = code_language(path, data)
    if not name:
        return []
    leftovers = []
    for number, (_, parts) in enumerate(marked_lines(data, name), 1):
        for part in parts:
            if name == "python" and DIRECTIVE.fullmatch(part):
                continue
            leftovers.append(f"{path}:{number}: comment left after the purge")
    return leftovers


def held_paths(base, unit_id):
    listed = git("ls-files", "--cached", "--others", "--exclude-standard", "-z").split(b"\0")
    paths = [os.fsdecode(entry) for entry in listed if entry]
    changed_outside = [
        path for path, *_ in changed_code_files(base)
        if not path.startswith(PURGED_DIRECTORIES)
    ]
    if unit_id == "purge_source_comments" or changed_outside:
        return paths
    return [path for path in paths if path.startswith(PURGED_DIRECTORIES)]


def test_the_purged_code_holds_only_tool_directives(purge_base):
    base, unit_id = purge_base
    leftovers = []
    for path in held_paths(base, unit_id):
        file_path = REPO_ROOT / path
        if file_path.is_file():
            leftovers.extend(leftover_comments(path, file_path.read_bytes()))
    assert not leftovers, "\n".join(leftovers)


def studio_outputs(studio_directory):
    environment = {**os.environ, "COLUMNS": "100"}
    outputs = []
    for arguments in (["finish_check_tally.py", "--help"], ["editor_measure.py", "fingerprint"]):
        result = subprocess.run(
            [sys.executable, *arguments], cwd=studio_directory, env=environment,
            capture_output=True, check=True,
        )
        outputs.append(result.stdout)
    return outputs


def test_help_and_fingerprint_match_the_base(purge_base, tmp_path):
    base, _ = purge_base
    archive = git("archive", "--format=tar", base)
    with tarfile.open(fileobj=io.BytesIO(archive)) as extracted:
        extracted.extractall(tmp_path, filter="data")
    assert studio_outputs(REPO_ROOT / "studio") == studio_outputs(tmp_path / "studio")


def test_node_suites_pass(purge_base):
    suites = sorted(str(path) for path in (REPO_ROOT / ".claude" / "workflows" / "tests").glob("*.test.mjs"))
    result = subprocess.run(["node", "--test", *suites], cwd=REPO_ROOT, capture_output=True, text=True, timeout=600)
    assert result.returncode == 0, result.stdout[-4000:] + result.stderr[-4000:]


def test_the_base_comes_from_the_environment_first(tmp_path):
    record = {"unit_id": "purge_test_comments", "base_sha": "recorded"}
    (tmp_path / "studio-forge.json").write_text(json.dumps(record))
    assert resolve_base({"COMMENT_PURGE_BASE": "named"}, tmp_path) == ("named", None)


@pytest.mark.parametrize("unit_id", sorted(PURGE_UNITS))
def test_the_base_comes_from_a_purge_units_forge_record(tmp_path, unit_id):
    (tmp_path / "studio-forge.json").write_text(json.dumps({"unit_id": unit_id, "base_sha": "recorded"}))
    assert resolve_base({}, tmp_path) == ("recorded", unit_id)


@pytest.mark.parametrize("record", [None, {"unit_id": "another_unit", "base_sha": "recorded"}])
def test_a_missing_base_fails_with_a_fix_line(tmp_path, record):
    if record:
        (tmp_path / "studio-forge.json").write_text(json.dumps(record))
    with pytest.raises(LookupError) as failure:
        resolve_base({"COMMENT_PURGE_BASE": " "}, tmp_path)
    assert "  Fix: set COMMENT_PURGE_BASE" in str(failure.value)


LAUNCHER_BEFORE = b"""#!/bin/bash
# Studio launcher.
# Runs the CLI.
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"  # resolve the home
exec python3 "$DIR/run_phase.py" "$@"
"""

LAUNCHER_AFTER = b"""#!/bin/bash
set -e

DIR="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$DIR/run_phase.py" "$@"
"""

HEADING_BEFORE = b"""const a = 1

// ------
// Heading
// ------

const b = 2
"""

ACCEPTED = {
    "a docstring-only body becomes pass": (
        b'def f():\n    """Explain f."""\n', b"def f():\n    pass\n", "python",
    ),
    "a module becomes empty": (b'"""Only a docstring."""\n# and a note\n', b"", "python"),
    "the bash launcher is purged": (LAUNCHER_BEFORE, LAUNCHER_AFTER, "bash"),
    "an inline block comment leaves a space": (
        b"try { f() } catch { /* x */ }\n", b"try { f() } catch { }\n", "javascript",
    ),
    "a heading goes and its blank neighbours stay": (
        HEADING_BEFORE, b"const a = 1\n\n\nconst b = 2\n", "javascript",
    ),
    "a heading goes with its blank neighbours": (HEADING_BEFORE, b"const a = 1\nconst b = 2\n", "javascript"),
    "a JSDoc block goes": (
        b"/**\n * Adds.\n * @param {number} a\n */\nfunction add(a) {\n  return a + 1\n}\n",
        b"function add(a) {\n  return a + 1\n}\n",
        "javascript",
    ),
    "a final comment without a newline goes": (b"run()\n// done", b"run()\n", "javascript"),
    "an otherwise empty file loses its final newline": (b"\n", b"", "javascript"),
    "a comment after a continued line leaves a blank line": (
        b"#!/bin/bash\necho a \\\n# c\necho b\n", b"#!/bin/bash\necho a \\\n\necho b\n", "bash",
    ),
    "a template literal holding // text stays": (
        b"const url = `http://example.org\n\n// path`  // trailing\n",
        b"const url = `http://example.org\n\n// path`\n",
        "javascript",
    ),
}

SHEBANG_CHANGED = "line 1: the shebang changed or was removed"
CODE_CHANGED = "the code changed beyond removed docstrings and comments"
DIRECTIVES_CHANGED = "the tool directives are not exactly the old noqa and type: ignore comments"

REJECTED = {
    "a removed Python shebang": (
        b"#!/usr/bin/env python3\nx = 1\n", b"x = 1\n", "python", "100644", "100644", SHEBANG_CHANGED,
    ),
    "a removed bash shebang": (
        LAUNCHER_BEFORE, LAUNCHER_AFTER.split(b"\n", 1)[1], "bash", "100755", "100755", SHEBANG_CHANGED,
    ),
    "a mode change from 100755 to 100644": (
        LAUNCHER_BEFORE, LAUNCHER_AFTER, "bash", "100755", "100644", "mode changed from 100755 to 100644",
    ),
    "a dropped noqa": (
        b"import sys\nfrom install import X  # noqa: E402\n", b"import sys\nfrom install import X\n",
        "python", "100644", "100644", DIRECTIVES_CHANGED,
    ),
    "a changed Python string": (
        b'def f():\n    """Doc."""\n    return "a"\n', b'def f():\n    return "b"\n',
        "python", "100644", "100644", CODE_CHANGED,
    ),
    "a trailing comment that takes its code": (
        b"x(); // c\n", b"", "javascript", "100644", "100644", "old line 1 changed beyond comment removal",
    ),
    "two identifiers joined": (
        b"a/* x */b\n", b"ab\n", "javascript", "100644", "100644", "old line 1 changed beyond comment removal",
    ),
    "two operators joined": (
        b"a +/* c */++b\n", b"a +++b\n", "javascript", "100644", "100644",
        "old line 1 changed beyond comment removal",
    ),
    "a leading block comment stripped from a code line": (
        b"/* c */ run()\n", b"run()\n", "javascript", "100644", "100644",
        "old line 1 changed beyond comment removal",
    ),
    "a return that swallows its line break": (
        b"function f() {\n  return /* r\n */ 1\n}\n", b"function f() {\n  return 1\n}\n",
        "javascript", "100644", "100644", "old line 2 changed beyond comment removal",
    ),
    "a blank line removed inside a template literal": (
        b"// note\nconst t = `a\n\nb`\n", b"const t = `a\nb`\n", "javascript", "100644", "100644",
        "old line 3 changed beyond comment removal",
    ),
    "a comment after a continued line deleted": (
        b"#!/bin/bash\necho a \\\n# c\necho b\n", b"#!/bin/bash\necho a \\\necho b\n",
        "bash", "100644", "100644", "old line 3 changed beyond comment removal",
    ),
    "a changed heredoc line": (
        b"#!/bin/bash\n# note\ncat <<EOF\nhello\nEOF\n", b"#!/bin/bash\ncat <<EOF\nhullo\nEOF\n",
        "bash", "100644", "100644", "old line 4 changed beyond comment removal",
    ),
}


@pytest.mark.parametrize("old, new, name", list(ACCEPTED.values()), ids=list(ACCEPTED))
def test_a_planted_purge_is_accepted(old, new, name):
    assert comparison_problems(old, new, name) == []


@pytest.mark.parametrize(
    "old, new, name, old_mode, new_mode, reason", list(REJECTED.values()), ids=list(REJECTED),
)
def test_a_planted_change_is_rejected(old, new, name, old_mode, new_mode, reason):
    assert reason in comparison_problems(old, new, name, old_mode, new_mode)


@pytest.mark.parametrize("status", ["A", "D", "?"])
def test_a_purge_may_only_modify_a_code_file(status):
    problems = comparison_problems(b"x = 1\n", b"x = 1\n", "python", status=status)
    assert problems == [f"status {status}: a purge may only modify a code file"]


def test_a_shebang_may_not_be_gained():
    assert comparison_problems(b"x = 1\n", b"#!/usr/bin/env python3\nx = 1\n", "python") == [
        "line 1: a shebang was added",
    ]


def test_a_newly_recognized_code_file_is_checked(tmp_path, monkeypatch):
    old, new = b"placeholder\n", b"#!/bin/bash\ntrue\n"
    (tmp_path / "launcher").write_bytes(new)
    old_id = "a" * 40
    results = {
        ("diff", "--raw", "-z", "--no-renames", "--no-abbrev", "base"):
            f":100644 100644 {old_id} {'0' * 40} M\0launcher\0".encode(),
        ("ls-files", "--others", "--exclude-standard", "-z"): b"",
        ("cat-file", "blob", old_id): old,
    }
    monkeypatch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
    monkeypatch.setattr(sys.modules[__name__], "git", lambda *arguments: results[arguments])
    assert changed_code_files("base") == [("launcher", "M", "100644", "100644", old, new, "bash")]


@pytest.mark.parametrize("new", [
    b"from install import  X  # noqa: E402\n",
    b"from install import X  # noqa: E402",
])
def test_a_kept_directive_line_must_stay_byte_identical(new):
    old = b"from install import X  # noqa: E402\n"
    assert comparison_problems(old, new, "python") == [
        "a line holding a tool directive is not byte-identical",
    ]


def test_a_comment_left_in_a_test_file_is_reported():
    data = b"#!/usr/bin/env python3\nx = 1  # noqa: F401\ny = 2  # reason\n"
    assert leftover_comments("studio/tests/example.py", data) == [
        "studio/tests/example.py:3: comment left after the purge",
    ]


def test_a_comment_left_in_javascript_is_reported():
    assert leftover_comments("a.mjs", b"run()\n// done\n") == ["a.mjs:2: comment left after the purge"]


def test_a_broken_bash_script_fails_the_syntax_check():
    assert syntax_problems("studio/studio", b"if true; then\n", "bash") != []
    assert syntax_problems("studio/studio", b"if true; then echo; fi\n", "bash") == []


def test_a_workflow_compiles_as_an_async_function_body():
    workflow = b"export const meta = {}\nawait agent()\n"
    assert syntax_problems(".claude/workflows/flow.js", workflow, "javascript") == []
    assert syntax_problems("studio/flow.mjs", b"const = 1\n", "javascript") != []
