from __future__ import annotations

import re

TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<string>"[^"\n]*"|'[^'\n]*')
  | (?P<number>0[xXoObB][\da-fA-F_]+n?|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d[\d_]*)(?:[eE][+-]?\d[\d_]*)?n?)
  | (?P<word>(?:[^\W\d]|\$)[\w$]*)
  | (?P<punctuation>=>|\.\.\.|[<>,|&?:=.()\[\]{};+-])
    """,
    re.VERBOSE,
)
STRING = "string"
NUMBER = "number"
WORD = "word"
TEMPLATE = "template"
PUNCTUATION = "punctuation"
OPENING = {"(": ")", "[": "]", "{": "}"}
NEVER_A_TYPE_NAME = frozenset({
    "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete", "do", "else",
    "enum", "export", "extends", "finally", "for", "function", "if", "in", "instanceof", "new", "return",
    "super", "switch", "throw", "try", "var", "while", "with",
})
TYPE_OPERATORS = frozenset({"keyof", "readonly", "unique"})
TYPE_PARAMETER_MODIFIERS = frozenset({"const", "in", "out"})
ACCESSORS = frozenset({"get", "set"})
ENDS_A_PROPERTY_NAME = frozenset({":", "?", "(", "<", ",", ";", "}"})


class NotAType(Exception):
    pass


def _closing_brace(text: str, opening: int) -> int | None:
    depth = 0
    for index in range(opening, len(text)):
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return None


def _template_end(text: str, start: int) -> int | None:
    index = start + 1
    while index < len(text):
        if text[index] == "`":
            return index + 1
        if text.startswith("${", index):
            closing = _closing_brace(text, index + 1)
            if closing is None or not _parses(text[index + 2:closing], _TypeParser.type):
                return None
            index = closing + 1
        else:
            index += 1
    return None


def _tokens(text: str) -> list[tuple[str, str, bool]] | None:
    tokens = []
    index = 0
    starts_a_line = False
    while index < len(text):
        if text[index] == "`":
            end = _template_end(text, index)
            if end is None:
                return None
            tokens.append((TEMPLATE, text[index:end], starts_a_line))
            starts_a_line = False
            index = end
            continue
        match = TOKEN.match(text, index)
        if match is None:
            return None
        if match.lastgroup == "space":
            starts_a_line = starts_a_line or "\n" in match[0]
        else:
            tokens.append((match.lastgroup, match[0], starts_a_line))
            starts_a_line = False
        index = match.end()
    return tokens


class _TypeParser:
    def __init__(self, tokens: list[tuple[str, str, bool]]):
        self.tokens = tokens
        self.position = 0
        self.inside_an_extends_clause = False
        self.end_of_the_type_at = {}

    def kind(self, ahead: int = 0) -> str | None:
        index = self.position + ahead
        return self.tokens[index][0] if index < len(self.tokens) else None

    def value(self, ahead: int = 0) -> str | None:
        index = self.position + ahead
        if index >= len(self.tokens) or self.tokens[index][0] in (STRING, TEMPLATE):
            return None
        return self.tokens[index][1]

    def at_end(self) -> bool:
        return self.position >= len(self.tokens)

    def starts_a_line(self) -> bool:
        return not self.at_end() and self.tokens[self.position][2]

    def take(self, value: str) -> bool:
        if self.value() == value:
            self.position += 1
            return True
        return False

    def expect(self, value: str) -> None:
        if not self.take(value):
            raise NotAType

    def expect_word(self) -> None:
        if self.kind() != WORD:
            raise NotAType
        self.position += 1

    def skip_group(self) -> None:
        closings = []
        while True:
            value = self.value()
            if self.at_end():
                raise NotAType
            if value in OPENING:
                closings.append(OPENING[value])
            elif closings and value == closings[-1]:
                closings.pop()
            elif value in OPENING.values():
                raise NotAType
            self.position += 1
            if not closings:
                return

    def type_list(self) -> None:
        self.type()
        while self.take(","):
            if self.at_end():
                return
            self.type()

    def type(self) -> None:
        start = self.position
        if start in self.end_of_the_type_at:
            end = self.end_of_the_type_at[start]
            if end is None:
                raise NotAType
            self.position = end
            return
        was_inside_an_extends_clause = self.inside_an_extends_clause
        self.inside_an_extends_clause = False
        self.end_of_the_type_at[start] = None
        try:
            self.union()
            if self.take("extends"):
                self.inside_an_extends_clause = True
                self.union()
                self.inside_an_extends_clause = False
                self.expect("?")
                self.type()
                self.expect(":")
                self.type()
            self.end_of_the_type_at[start] = self.position
        finally:
            self.inside_an_extends_clause = was_inside_an_extends_clause

    def union(self) -> None:
        self.take("|")
        self.intersection()
        while self.take("|"):
            self.intersection()

    def intersection(self) -> None:
        self.take("&")
        self.operand()
        while self.take("&"):
            self.operand()

    def starts_a_function_type(self) -> bool:
        return self.value() in ("<", "new") or (self.value() == "abstract" and self.value(1) == "new")

    def function_type_in_parentheses(self) -> bool:
        start = self.position
        try:
            self.function_type()
            return True
        except NotAType:
            self.position = start
            return False

    def operand(self) -> None:
        if self.starts_a_function_type():
            self.function_type()
        elif self.value() == "(" and self.function_type_in_parentheses():
            return
        elif self.value() in TYPE_OPERATORS:
            self.position += 1
            self.operand()
        elif self.value() == "infer" and self.kind(1) == WORD:
            self.position += 2
            self.constraint_of_an_inferred_type()
        else:
            self.postfix()

    def constraint_of_an_inferred_type(self) -> None:
        start = self.position
        if not self.take("extends"):
            return
        try:
            self.union()
        except NotAType:
            self.position = start
            return
        if self.value() == "?" and not self.inside_an_extends_clause:
            self.position = start

    def function_type(self) -> None:
        self.take("abstract")
        self.take("new")
        if self.value() == "<":
            self.type_parameters()
        self.parameters()
        self.expect("=>")
        self.return_type()

    def return_type(self) -> None:
        if self.value() == "asserts" and self.kind(1) == WORD and self.value(1) != "is":
            self.position += 2
            if self.take("is"):
                self.type()
        elif self.kind() == WORD and self.value(1) == "is":
            self.position += 2
            self.type()
        else:
            self.type()

    def parameters(self) -> None:
        self.expect("(")
        while not self.take(")"):
            self.take("...")
            if self.value() in ("{", "["):
                self.skip_group()
            else:
                self.expect_word()
            self.take("?")
            if self.take(":"):
                self.type()
            if not self.take(","):
                self.expect(")")
                return

    def type_parameters(self) -> None:
        self.expect("<")
        while True:
            while self.value() in TYPE_PARAMETER_MODIFIERS and self.kind(1) == WORD:
                self.position += 1
            self.expect_word()
            if self.take("extends"):
                self.type()
            if self.take("="):
                self.type()
            if not self.take(","):
                self.expect(">")
                return
            if self.take(">"):
                return

    def type_arguments(self) -> None:
        self.expect("<")
        self.type()
        while self.take(","):
            if self.value() == ">":
                break
            self.type()
        self.expect(">")

    def postfix(self) -> None:
        self.primary()
        while self.take("["):
            if not self.take("]"):
                self.type()
                self.expect("]")

    def primary(self) -> None:
        kind, value = self.kind(), self.value()
        if value == "(":
            self.position += 1
            self.type()
            self.expect(")")
        elif value == "[":
            self.tuple()
        elif value == "{":
            self.object_type()
        elif kind in (STRING, TEMPLATE, NUMBER):
            self.position += 1
        elif value == "-" and self.kind(1) == NUMBER:
            self.position += 2
        elif value == "typeof":
            self.position += 1
            if self.value() == "import":
                self.imported_type()
            else:
                self.expect_word()
                self.rest_of_a_name()
        elif value == "import":
            self.imported_type()
        elif kind == WORD and value not in NEVER_A_TYPE_NAME:
            self.position += 1
            self.rest_of_a_name()
        else:
            raise NotAType

    def imported_type(self) -> None:
        self.expect("import")
        if self.value() != "(":
            raise NotAType
        self.skip_group()
        self.rest_of_a_name()

    def rest_of_a_name(self) -> None:
        while self.take("."):
            self.expect_word()
        if self.value() == "<":
            self.type_arguments()

    def tuple(self) -> None:
        self.expect("[")
        while not self.take("]"):
            self.take("...")
            named = self.kind() == WORD and (
                self.value(1) == ":" or (self.value(1) == "?" and self.value(2) == ":")
            )
            if named:
                self.position += 1
                self.take("?")
                self.expect(":")
                self.type()
            else:
                self.type()
                self.take("?")
            if not self.take(","):
                self.expect("]")
                return

    def object_type(self) -> None:
        self.expect("{")
        while not self.take("}"):
            self.member()
            separated = self.take(";") or self.take(",")
            if not separated and self.value() != "}" and not self.starts_a_line():
                raise NotAType

    def signature(self) -> None:
        if self.value() == "<":
            self.type_parameters()
        self.parameters()
        if self.take(":"):
            self.return_type()

    def member(self) -> None:
        if self.value() in ("+", "-") and self.value(1) == "readonly":
            self.position += 1
        if self.value() == "readonly" and self.value(1) not in ENDS_A_PROPERTY_NAME:
            self.position += 1
        if self.value() in ACCESSORS and self.value(1) not in ENDS_A_PROPERTY_NAME:
            self.position += 1
        if self.value() == "new" and self.value(1) in ("(", "<"):
            self.position += 1
            self.signature()
            return
        if self.value() in ("(", "<"):
            self.signature()
            return
        if self.value() == "[":
            self.bracketed_member_name()
        elif self.kind() in (WORD, STRING, NUMBER):
            self.position += 1
        else:
            raise NotAType
        if self.value() in ("+", "-") and self.value(1) == "?":
            self.position += 1
        self.take("?")
        if self.value() in ("(", "<"):
            self.signature()
        elif self.take(":"):
            self.type()

    def bracketed_member_name(self) -> None:
        if self.kind(1) == WORD and self.value(2) == ":":
            self.position += 3
            self.type()
            self.expect("]")
        elif self.kind(1) == WORD and self.value(2) == "in":
            self.position += 3
            self.type()
            if self.take("as"):
                self.type()
            self.expect("]")
        else:
            self.skip_group()


def _parses(text: str, rule) -> bool:
    tokens = _tokens(text)
    if not tokens:
        return False
    parser = _TypeParser(tokens)
    try:
        rule(parser)
    except (NotAType, RecursionError):
        return False
    return parser.at_end()


def is_a_type_argument_list(text: str) -> bool:
    return _parses(text, _TypeParser.type_list)
