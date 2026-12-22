from __future__ import annotations

import ast
import builtins
import re
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

import red_on_base

NO_ASSERTION = "no-assertion"
MOCK_ONLY = "mock-only"
NOT_ASSESSED = "not-assessed"

FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
DISPLAYS = (ast.Tuple, ast.List)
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
MOCK_CALL_RECORD = "call"
OWN_INSTANCE_NAMES = ("self", "cls")

HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)
BLOCK_COMMENT_TOKEN = re.compile(r"/\*|\*/")
REGEX_MAY_FOLLOW = frozenset("(,=:[!&|?{};<>+-*%~^")
REGEX_MAY_FOLLOW_KEYWORDS = frozenset({
    "await", "case", "delete", "do", "else", "in", "instanceof", "of", "new", "return", "throw", "typeof",
    "void", "yield",
})
CONDITION_KEYWORDS = frozenset({"for", "if", "while", "with"})
WORD_CHARACTER = re.compile(r"[\w$]")
OPENING_BRACKETS = "([{"
CLOSING_BRACKETS = ")]}"
TEST_CALL_NAMES = frozenset({"describe", "it", "suite", "test"})
RUNNER_SETUP_NAMES = frozenset({"configure", "extend", "use"})
TYPE_ARGUMENT_TEXT = re.compile(r"""[\w$\s.,|&<>?:=()"'`-]*""")
STARTS_A_NUMBER = re.compile(r"\s*\.?\d")
EXPONENT_START = re.compile(r"\d[eE]$")
EXTENDS_KEYWORD = re.compile(r"\bextends\b")
ADJACENT_WORDS = re.compile(r"(?P<first>[\w$]+)\s+(?=(?P<second>[\w$]+))")
TYPE_OPERATOR_WORDS = frozenset({
    "abstract", "asserts", "const", "extends", "infer", "is", "keyof", "readonly", "typeof", "unique",
})
WORDS_BETWEEN_TYPES = frozenset({"extends", "is"})
BRACKETED_TYPE = "()"
RUNNER_NAMES = TEST_CALL_NAMES | {"extend"}
ASYNC_LOOP_KEYWORDS = ("for", "await")
PREPROCESSOR_LINE = re.compile(r"^[ \t]*#[^\n]*", re.MULTILINE)
ATTRIBUTE_LIST_MAY_FOLLOW = "{};"
ATTRIBUTE_NAME = re.compile(r"\s*(?:\w+\s*:\s*)?(?:\w+\s*\.\s*)*(?P<name>\w+)\b")
ATTRIBUTE_SUFFIX = "Attribute"
SKIP_ARGUMENT = re.compile(r"\b(?P<marker>Skip)\s*=")


@dataclass(frozen=True)
class StringSyntax:
    opening: str
    closing: str
    escape: str | None
    spans_lines: bool
    interpolation: str | None = None


@dataclass(frozen=True)
class Language:
    strings: tuple[StringSyntax, ...]
    markers: tuple[tuple[str, re.Pattern], ...]
    test_call_options: tuple[tuple[str, re.Pattern], ...] = ()
    attribute_markers: tuple[str, ...] = ()
    skip_argument_attributes: tuple[str, ...] = ()
    regex_literals: bool = False
    type_arguments: bool = False
    nested_block_comments: bool = False


SINGLE_QUOTED = StringSyntax("'", "'", "\\", False)
DOUBLE_QUOTED = StringSyntax('"', '"', "\\", False)


def _call_marker(name: str) -> tuple[str, re.Pattern]:
    return f"{name}(", re.compile(rf"(?<![\w$.]){re.escape(name)}\s*\(")


def _method_marker(name: str) -> tuple[str, re.Pattern]:
    return f".{name}(", re.compile(rf"\.{name}\s*\(")


def _option_marker(name: str) -> tuple[str, re.Pattern]:
    return f"{name} option", re.compile(rf"(?<![\w$.]){name}\s*:\s*(?:true\b|['\"`])")


JAVASCRIPT = Language(
    strings=(SINGLE_QUOTED, DOUBLE_QUOTED, StringSyntax("`", "`", "\\", True, "${")),
    markers=(
        *(_method_marker(name) for name in ("only", "skip", "todo")),
        *(_call_marker(name) for name in ("fdescribe", "fit", "xdescribe", "xit", "xtest")),
    ),
    test_call_options=tuple(_option_marker(name) for name in ("only", "skip", "todo")),
    regex_literals=True,
)

TYPESCRIPT = replace(JAVASCRIPT, type_arguments=True)

CSHARP = Language(
    strings=(
        StringSyntax('"""', '"""', None, True),
        StringSyntax('@"', '"', '""', True),
        DOUBLE_QUOTED,
        SINGLE_QUOTED,
    ),
    markers=(
        _call_marker("Assert.Ignore"),
        _call_marker("Assert.Inconclusive"),
    ),
    attribute_markers=("Ignore", "Explicit"),
    skip_argument_attributes=("Fact", "Theory"),
)

GO = Language(
    strings=(DOUBLE_QUOTED, SINGLE_QUOTED, StringSyntax("`", "`", None, True)),
    markers=tuple(_call_marker(name) for name in ("t.Skip", "t.Skipf", "t.SkipNow")),
)

JAVA = Language(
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
    ".ts": TYPESCRIPT,
    ".tsx": TYPESCRIPT,
    ".mts": TYPESCRIPT,
    ".cts": TYPESCRIPT,
    ".cs": CSHARP,
    ".go": GO,
    ".java": JAVA,
    ".kt": replace(JAVA, nested_block_comments=True),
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


def _block_comment_end(text: str, start: int, nested: bool) -> int:
    if not nested:
        end = text.find("*/", start)
        return len(text) if end == -1 else end + 2
    depth = 1
    for match in BLOCK_COMMENT_TOKEN.finditer(text, start):
        if match[0] == "*/":
            depth -= 1
            if depth == 0:
                return match.end()
        else:
            depth += 1
    return len(text)


def _blank_interpolated_string(text: str, start: int, syntax: StringSyntax, language: Language) -> tuple[str, int]:
    pieces = [syntax.opening]
    position = start + len(syntax.opening)
    while position < len(text):
        if syntax.escape is not None and text.startswith(syntax.escape, position):
            pieces.append(_blanked(text[position:position + 2]))
            position += 2
        elif text.startswith(syntax.closing, position):
            pieces.append(syntax.closing)
            return "".join(pieces), position + len(syntax.closing)
        elif text.startswith(syntax.interpolation, position):
            expression_start = position + len(syntax.interpolation)
            expression, expression_end = _blank_code(text, expression_start, language, ends_at_closing_brace=True)
            pieces.append(syntax.interpolation + expression + text[expression_end:expression_end + 1])
            position = expression_end + 1
        else:
            pieces.append(_blanked(text[position]))
            position += 1
    return "".join(pieces), len(text)


def _blank_code(text: str, start: int, language: Language, ends_at_closing_brace: bool) -> tuple[str, int]:
    pieces = []
    last_code_character = None
    last_word = ""
    word_before_last = ""
    inside_a_word = False
    open_parentheses_are_conditions = []
    closed_a_condition = False
    open_braces = 0
    position = start
    while position < len(text):
        if text.startswith("//", position):
            end = text.find("\n", position)
            end = len(text) if end == -1 else end
            pieces.append(" " * (end - position))
            inside_a_word = False
            position = end
            continue
        if text.startswith("/*", position):
            end = _block_comment_end(text, position + 2, language.nested_block_comments)
            pieces.append(_blanked(text[position:end]))
            inside_a_word = False
            position = end
            continue
        syntax = next((entry for entry in language.strings if text.startswith(entry.opening, position)), None)
        if syntax is not None:
            if syntax.interpolation is None:
                content_start = position + len(syntax.opening)
                content_end, end = _string_end(text, content_start, syntax)
                pieces.append(syntax.opening + _blanked(text[content_start:content_end]) + text[content_end:end])
            else:
                blanked, end = _blank_interpolated_string(text, position, syntax, language)
                pieces.append(blanked)
            last_code_character = syntax.closing[-1]
            last_word = ""
            inside_a_word = False
            closed_a_condition = False
            position = end
            continue
        character = text[position]
        if character == "/" and language.regex_literals:
            regex_may_follow = (
                last_code_character is None
                or last_code_character in REGEX_MAY_FOLLOW
                or last_word in REGEX_MAY_FOLLOW_KEYWORDS
                or closed_a_condition
            )
            regex_end = _regex_end(text, position + 1) if regex_may_follow else None
            if regex_end is not None:
                pieces.append("/" + " " * (regex_end - position - 1) + "/")
                last_code_character = "/"
                last_word = ""
                inside_a_word = False
                closed_a_condition = False
                position = regex_end + 1
                continue
        if character == "}" and ends_at_closing_brace:
            if open_braces == 0:
                return "".join(pieces), position
            open_braces -= 1
        elif character == "{":
            open_braces += 1
        pieces.append(character)
        position += 1
        if character.isspace():
            inside_a_word = False
            continue
        if character == "(":
            opens_a_condition = last_word in CONDITION_KEYWORDS or (word_before_last, last_word) == ASYNC_LOOP_KEYWORDS
            open_parentheses_are_conditions.append(opens_a_condition)
        closed_a_condition = (
            character == ")" and bool(open_parentheses_are_conditions) and open_parentheses_are_conditions.pop()
        )
        if WORD_CHARACTER.match(character):
            if inside_a_word:
                last_word += character
            else:
                word_before_last = last_word
                last_word = character
            inside_a_word = True
        else:
            last_word = ""
            inside_a_word = False
        last_code_character = character
    return "".join(pieces), len(text)


def blank_comments_and_strings(text: str, language: Language) -> str:
    return _blank_code(text, 0, language, ends_at_closing_brace=False)[0]


def _enclosing_opening_bracket(code: str, position: int) -> int | None:
    unmatched_closings = 0
    for index in range(position - 1, -1, -1):
        if code[index] in CLOSING_BRACKETS:
            unmatched_closings += 1
        elif code[index] in OPENING_BRACKETS:
            if unmatched_closings == 0:
                return index
            unmatched_closings -= 1
    return None


def _without_bracketed_groups(text: str) -> str | None:
    kept = []
    depth = 0
    for character in text:
        if character in OPENING_BRACKETS:
            if depth == 0:
                kept.append(BRACKETED_TYPE)
            depth += 1
        elif character in CLOSING_BRACKETS:
            depth -= 1
            if depth < 0:
                return None
        elif depth == 0:
            kept.append(character)
    return "".join(kept) if depth == 0 else None


def _signs_a_number(types: str, minus: int) -> bool:
    if EXPONENT_START.search(types, 0, minus) is not None:
        return types[minus + 1:minus + 2].isdigit()
    last_before = types[:minus].rstrip()[-1:]
    follows_a_value = last_before == ")" or WORD_CHARACTER.match(last_before) is not None
    return not follows_a_value and STARTS_A_NUMBER.match(types, minus + 1) is not None


def _could_be_type_arguments(text: str) -> bool:
    if "&&" in text or "||" in text:
        return False
    types = _without_bracketed_groups(text)
    if types is None:
        return False
    types = types.replace("=>", "|")
    if TYPE_ARGUMENT_TEXT.fullmatch(types) is None:
        return False
    for pair in ADJACENT_WORDS.finditer(types):
        if pair["first"] not in TYPE_OPERATOR_WORDS and pair["second"] not in WORDS_BETWEEN_TYPES:
            return False
    for index, character in enumerate(types):
        if character == "-" and not _signs_a_number(types, index):
            return False
        if character == "?" and EXTENDS_KEYWORD.search(types, 0, index) is None:
            return False
        if character == ":" and "?" not in types[:index]:
            return False
        if character == "=" and types.count("<", 0, index) <= types.count(">", 0, index):
            return False
    return True


def _opening_angle_bracket(code: str, closing: int) -> int | None:
    unmatched_closings = 0
    index = closing - 1
    while index >= 0:
        character = code[index]
        if character in CLOSING_BRACKETS:
            opening = _enclosing_opening_bracket(code, index)
            if opening is None:
                return None
            index = opening
        elif character in OPENING_BRACKETS or character == ";":
            return None
        elif code[index - 1:index + 1] == "=>":
            index -= 1
        elif character == ">":
            unmatched_closings += 1
        elif character == "<":
            if unmatched_closings == 0:
                return index if _could_be_type_arguments(code[index + 1:closing]) else None
            unmatched_closings -= 1
        index -= 1
    return None


def _end_of_code_before(code: str, position: int) -> int:
    while position > 0 and code[position - 1].isspace():
        position -= 1
    return position


def _names_in_the_called_expression(
    code: str, opening_parenthesis: int, language: Language,
) -> tuple[list[str], str | None]:
    names = []
    called_name = None
    passed_an_earlier_call = False
    position = _end_of_code_before(code, opening_parenthesis)
    while position > 0:
        last = code[position - 1]
        if last in CLOSING_BRACKETS:
            start = _enclosing_opening_bracket(code, position - 1)
            passed_an_earlier_call = True
        elif last == ">" and language.type_arguments and code[position - 2:position] != "=>":
            start = _opening_angle_bracket(code, position - 1)
        elif last == "`":
            start = code.rfind("`", 0, position - 1)
            start = None if start == -1 else start
            passed_an_earlier_call = True
        elif WORD_CHARACTER.match(last):
            start = position - 1
            while start > 0 and WORD_CHARACTER.match(code[start - 1]):
                start -= 1
            if not names and not passed_an_earlier_call:
                called_name = code[start:position]
            names.append(code[start:position])
            before_name = _end_of_code_before(code, start)
            if code[before_name - 1:before_name] != ".":
                return names, called_name
            start = before_name - 1
            if code[start - 1:start] == "?":
                start -= 1
        elif code[position - 2:position] == "?.":
            start = position - 2
        elif last == "!":
            start = position - 1
        else:
            return names, called_name
        if start is None:
            return names, called_name
        position = _end_of_code_before(code, start)
    return names, called_name


def _is_an_option_of_a_test_call(code: str, position: int, language: Language) -> bool:
    options_object = _enclosing_opening_bracket(code, position)
    if options_object is None or code[options_object] != "{":
        return False
    call = _enclosing_opening_bracket(code, options_object)
    if call is None or code[call] != "(":
        return False
    names, called_name = _names_in_the_called_expression(code, call, language)
    if called_name in RUNNER_SETUP_NAMES:
        return False
    return not RUNNER_NAMES.isdisjoint(names)


def _attribute_list_items(code: str, opening: int) -> list[tuple[int, int]]:
    items = []
    item_start = opening + 1
    open_parentheses = 0
    open_brackets = 0
    for position in range(opening + 1, len(code)):
        character = code[position]
        if character == "(":
            open_parentheses += 1
        elif character == ")":
            open_parentheses -= 1
        elif character == "[":
            open_brackets += 1
        elif character == "]":
            if open_brackets == 0:
                return [*items, (item_start, position)]
            open_brackets -= 1
        elif open_parentheses == 0 and open_brackets == 0:
            if character == ",":
                items.append((item_start, position))
                item_start = position + 1
            elif character in ";{}":
                return []
    return []


def _attribute_list_markers(text: str, language: Language) -> list[tuple[int, str]]:
    code = PREPROCESSOR_LINE.sub(lambda line: " " * len(line[0]), text)
    found = []
    attribute_list_closings = set()
    for opening in (match.start() for match in re.finditer(r"\[", code)):
        before = _end_of_code_before(code, opening) - 1
        starts_a_declaration = before < 0 or code[before] in ATTRIBUTE_LIST_MAY_FOLLOW
        if not starts_a_declaration and before not in attribute_list_closings:
            continue
        items = _attribute_list_items(code, opening)
        if not items:
            continue
        attribute_list_closings.add(items[-1][1])
        for item_start, item_end in items:
            attribute = ATTRIBUTE_NAME.match(code, item_start, item_end)
            if attribute is None:
                continue
            name = attribute["name"].removesuffix(ATTRIBUTE_SUFFIX)
            if name in language.attribute_markers:
                found.append((attribute.start("name"), f"[{name}"))
            elif name in language.skip_argument_attributes:
                skip = SKIP_ARGUMENT.search(code, attribute.end(), item_end)
                if skip is not None:
                    found.append((skip.start("marker"), "Skip ="))
    return found


def lexed_markers(text: str, suffix: str) -> list[tuple[int, str]]:
    language = LANGUAGE_FOR_SUFFIX.get(suffix)
    if language is None:
        return []
    code = blank_comments_and_strings(text, language)
    positions = []
    for kind, pattern in language.markers:
        positions.extend((match.start(match.lastgroup or 0), kind) for match in pattern.finditer(code))
    for kind, pattern in language.test_call_options:
        positions.extend(
            (match.start(), kind) for match in pattern.finditer(code)
            if _is_an_option_of_a_test_call(code, match.start(), language)
        )
    if language.attribute_markers or language.skip_argument_attributes:
        positions.extend(_attribute_list_markers(code, language))
    return sorted((code.count("\n", 0, position) + 1, kind) for position, kind in positions)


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


def _python_marker(node: ast.AST, aliases: dict) -> tuple[ast.AST, str] | None:
    if isinstance(node, ast.Raise) and node.exc is not None:
        raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
        name = _dotted_name(raised, aliases)
        if name is not None and name.split(".")[-1] == PYTHON_SKIP_EXCEPTION:
            return raised, PYTHON_SKIP_EXCEPTION_KIND
        return None
    if isinstance(node, ast.Call):
        name = _dotted_name(node.func, aliases)
        if name in PYTHON_CALL_MARKERS:
            return node.func, f"{name}("
        return None
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = _dotted_name(node, aliases)
        if name is None:
            return None
        if name in PYTHON_REFERENCE_MARKERS or name.startswith(PYTHON_REFERENCE_MARKER_PREFIX):
            return node, name
    return None


def python_marker_spans(tree: ast.AST) -> list[tuple[int, int, str]]:
    aliases = _import_aliases(tree)
    found = []
    for node in ast.walk(tree):
        marker = _python_marker(node, aliases)
        if marker is not None:
            named_by, kind = marker
            found.append((named_by.lineno, named_by.end_lineno, kind))
    return found


def python_markers(tree: ast.AST) -> list[tuple[int, str]]:
    return sorted((last_line, kind) for _, last_line, kind in python_marker_spans(tree))


def _own_nodes(function: ast.AST):
    pending = list(ast.iter_child_nodes(function))
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (*FUNCTIONS, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _assertion_kind(node: ast.AST, aliases: dict) -> str | None:
    if isinstance(node, ast.Assert):
        return MOCK_ASSERTION if _reads_only_mock_calls(node.test) else REAL_ASSERTION
    if not isinstance(node, ast.Call):
        return None
    name = _called_name(node)
    if name is None:
        return None
    if isinstance(node.func, ast.Attribute) and name in MOCK_CALL_ASSERTIONS:
        return MOCK_ASSERTION
    if name.startswith("assert"):
        compared = ast.Tuple(elts=node.args, ctx=ast.Load())
        if len(node.args) >= 2 and _compares_something_else(node.args[0], node.args[1]):
            return REAL_ASSERTION
        return MOCK_ASSERTION if _reads_only_mock_calls(compared) else REAL_ASSERTION
    if name == "fail":
        return REAL_ASSERTION
    if _dotted_name(node.func, aliases) in RAISING_CHECKS:
        return REAL_ASSERTION
    return None


def _reads_only_mock_calls(expression: ast.AST) -> bool:
    if isinstance(expression, ast.BoolOp):
        return all(_reads_only_mock_calls(value) for value in expression.values)
    if isinstance(expression, ast.UnaryOp):
        return _reads_only_mock_calls(expression.operand)
    if isinstance(expression, ast.Compare):
        compared = [expression.left, *expression.comparators]
        if any(_compares_something_else(left, right) for left, right in zip(compared, compared[1:])):
            return False
    return _reads_mock_calls(expression) and not any(_calls_other_code(part) for part in ast.walk(expression))


def _reads_a_name(expression: ast.AST) -> bool:
    return any(isinstance(part, (ast.Name, ast.Attribute, ast.Call)) for part in ast.walk(expression))


def _compares_something_else(left: ast.AST, right: ast.AST) -> bool:
    left_parts = left.elts if isinstance(left, DISPLAYS) else None
    right_parts = right.elts if isinstance(right, DISPLAYS) else None
    if left_parts is not None and right_parts is not None and len(left_parts) == len(right_parts):
        return any(_compares_something_else(*pair) for pair in zip(left_parts, right_parts))
    if _reads_mock_calls(left) and _reads_mock_calls(right):
        return False
    for parts, other_side in ((left_parts, right), (right_parts, left)):
        if parts is not None and not _reads_mock_calls(other_side):
            return any(_reads_a_name(part) and not _reads_mock_calls(part) for part in parts)
    if _reads_mock_calls(left) or _reads_mock_calls(right):
        return False
    return _reads_a_name(left) or _reads_a_name(right)


def _reads_mock_calls(expression: ast.AST) -> bool:
    return any(
        isinstance(part, ast.Attribute) and part.attr in MOCK_CALL_ATTRIBUTES for part in ast.walk(expression)
    )


def _calls_other_code(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or _called_name(node) == MOCK_CALL_RECORD:
        return False
    if isinstance(node.func, ast.Name) and hasattr(builtins, node.func.id):
        return False
    return not _reads_mock_calls(node)


def _method_of(owner: ast.ClassDef, name: str, classes: dict) -> ast.AST | None:
    pending = [owner]
    seen = set()
    while pending:
        candidate = pending.pop(0)
        if candidate in seen:
            continue
        seen.add(candidate)
        for node in candidate.body:
            if isinstance(node, FUNCTIONS) and node.name == name:
                return node
        pending.extend(classes[base.id] for base in candidate.bases if isinstance(base, ast.Name) and base.id in classes)
    return None


def _receiver_name(call: ast.Call) -> str | None:
    receiver = call.func.value if isinstance(call.func, ast.Attribute) else None
    return receiver.id if isinstance(receiver, ast.Name) else None


def _finding(
    test: ast.AST, owner: ast.ClassDef | None, functions: dict, methods: dict, classes: dict, aliases: dict,
) -> str | None:
    saw_mock_assertion = False
    seen = set()
    pending = [(test, (), owner)]
    while pending:
        function, enclosing, function_owner = pending.pop()
        if function in seen:
            continue
        seen.add(function)
        nodes = list(_own_nodes(function))
        local = {node.name: node for node in nodes if isinstance(node, FUNCTIONS)}
        scopes = (local, *enclosing)
        for node in nodes:
            kind = _assertion_kind(node, aliases)
            if kind == REAL_ASSERTION:
                return None
            if kind == MOCK_ASSERTION:
                saw_mock_assertion = True
            if not isinstance(node, ast.Call):
                continue
            name = _called_name(node)
            visible = ()
            if isinstance(node.func, ast.Name):
                visible = next((scopes[index:] for index, scope in enumerate(scopes) if name in scope), ())
            receiver = _receiver_name(node)
            receiver_class = function_owner if receiver in OWN_INSTANCE_NAMES else classes.get(receiver)
            if visible:
                pending.append((visible[0][name], visible, function_owner))
            elif isinstance(node.func, ast.Name):
                pending.extend((helper, (), None) for helper in functions.get(name, ()))
            elif receiver_class is not None:
                method = _method_of(receiver_class, name, classes)
                if method is not None:
                    pending.append((method, (), receiver_class))
            else:
                pending.extend((helper, (), None) for helper in (*functions.get(name, ()), *methods.get(name, ())))
    return MOCK_ONLY if saw_mock_assertion else NO_ASSERTION


def _tests(body: list, prefix: str = "", owner: ast.ClassDef | None = None):
    for node in body:
        if isinstance(node, FUNCTIONS) and node.name.startswith("test"):
            yield f"{prefix}{node.name}", node, owner
        elif isinstance(node, ast.ClassDef):
            yield from _tests(node.body, f"{prefix}{node.name}::", node)


def hollow_tests(tree: ast.Module, base_tree: ast.Module | None) -> list[tuple[str, str]]:
    on_base = {}
    if base_tree is not None:
        on_base = {name: ast.dump(test) for name, test, _ in _tests(base_tree.body)}
    aliases = _import_aliases(tree)
    functions = {}
    methods = {}
    classes = {}
    pending = [tree]
    while pending:
        scope = pending.pop()
        named_here = methods if isinstance(scope, ast.ClassDef) else functions
        for node in _own_nodes(scope):
            if isinstance(node, FUNCTIONS):
                named_here.setdefault(node.name, []).append(node)
            elif isinstance(node, ast.ClassDef):
                classes[node.name] = node
                pending.append(node)
    found = []
    for name, test, owner in _tests(tree.body):
        if on_base.get(name) == ast.dump(test):
            continue
        finding = _finding(test, owner, functions, methods, classes, aliases)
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
        root, "--literal-pathspecs", "diff", "-U0", "--inter-hunk-context=0", "--no-renames",
        "--no-ext-diff", "--no-textconv", "--no-color", unit_base, "--", entry["path"],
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
    suffix = PurePosixPath(path).suffix
    assertions = [(None, NOT_ASSESSED)]
    if suffix == PYTHON_SUFFIX:
        tree = _parsed(source)
        if tree is None:
            return [], assertions
        base_source = None
        if entry["kind"] == red_on_base.EDITED:
            base_source = red_on_base._git_bytes(root, "cat-file", "blob", f"{unit_base}:{path}")
        spans = python_marker_spans(tree)
        assertions = hollow_tests(tree, _parsed(base_source))
    else:
        lexed = lexed_markers(source.decode("utf-8", errors="replace"), suffix)
        spans = [(line, line, kind) for line, kind in lexed]
    added = _added_lines(root, unit_base, entry, source)
    markers = sorted(
        (last_line, kind) for first_line, last_line, kind in spans
        if not added.isdisjoint(range(first_line, last_line + 1))
    )
    return markers, assertions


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
