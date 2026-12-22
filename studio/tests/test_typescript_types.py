from __future__ import annotations

import pytest

import typescript_types


@pytest.mark.parametrize(
    "text",
    [
        "Fixture",
        "Array<number,>",
        "Map<string, Array<Door,>,>, Key,",
        "{ door: Door; keys: Map<string, Key> }",
        "() => void",
        "Door | Gate, Key & Lock",
        "| Door | Gate",
        "Record<-1, boolean>",
        "1 | - 1, [-2, Key]",
        "Record<-.5, boolean>",
        "1e-3 | 2E-4",
        "5, -1n, 0x1F",
        "\"    \" | '    '",
        "`     ${Kind}`",
        "keyof typeof doors, readonly Key[]",
        "abstract new () => Door, unique symbol",
        "new <Kind>(door: Kind) => Kind",
        "(door: unknown) => asserts door is Door",
        "(this: Window, count?: number) => count is number",
        "(door) => asserts door",
        "({ door, gate }: Pair, [key]: Keys, ...rest: Lock[]) => void",
        "<Kind>(door: Kind) => Kind",
        "<const Kind>(door: Kind) => Kind",
        "<const Kind extends Door = Gate, Key = string>(door: Kind) => Key",
        "Door extends Gate ? Key : Lock extends Bolt ? Pin : never",
        "Door extends Gate ? -1 : 1.5",
        "Door extends infer Kind extends string ? Kind : never",
        "Door extends (infer Kind extends string)[] ? Kind : never",
        "Door extends Array<infer Kind> ? Kind : never",
        "(door: Door) => void, typeof gate",
        "Door[number]['key'][]",
        "[first: Door, second?: Gate, ...rest: Key[]]",
        "[Door?, ...Gate[]]",
        "{ [key: string]: Door }",
        "{ readonly [Kind in keyof Doors]?: Doors[Kind] }",
        "{ -readonly [Kind in keyof Doors as `x${Kind}`]-?: Doors[Kind] }",
        "{ open(): void; turn<Kind>(key: Kind): Kind; new (door: Door): Gate; (key: Key): Lock; get size(): number }",
        "{ door, gate }",
        "{ door: 1\n gate: 2 }",
        "{ door: 1, gate: 2, }",
        "import('doors').Door<Key>",
        "typeof import('doors')",
        "typeof doors.front<Key>",
        "this",
        "Doors.Front.Panel<Key>",
        "Door | (() => void)",
        "(Door | Gate)[]",
        "{}",
        "[]",
        "void",
    ],
)
def test_a_list_of_types_is_recognised(text):
    assert typescript_types.is_a_type_argument_list(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        " limit; const higher = value ",
        " limit\nconst higher = value ",
        " limit && value ",
        " limit || value ",
        " limit + value ",
        " limit - value ",
        " limit - 1 ",
        " (limit) - 1 ",
        " (limit + 1) ",
        " limit ** 2 ",
        " limit / 2 ",
        " !limit ",
        " -limit ",
        " limit ? -1 : higher ",
        " limit ? low : higher ",
        " limit : higher ",
        " limit >= higher ",
        " limit ?? other ",
        " limit?.max ",
        " limit.max() ",
        " read(limit) ",
        " limit instanceof Gate ",
        " key in doors ",
        " limit as number ",
        " await limit ",
        " void 0 ",
        " new Gate ",
        " delete limit ",
        " limit, higher = value ",
        " lower < upper, picked = higher > limit ",
        " { door: limit + 1 } ",
        " { ...rest } ",
        " { open() {} } ",
        " { door: 1 gate: 2 } ",
        " [limit + 1] ",
        " `door-${limit + 1}` ",
        " (door) => { return 1 } ",
        " door => gate ",
        " function ",
        " typeof ",
        " doors.front. ",
        " <Kind> ",
        " (door, gate) ",
    ],
)
def test_an_expression_is_not_a_list_of_types(text):
    assert not typescript_types.is_a_type_argument_list(text)


def nested_callbacks(depth: int) -> str:
    text = "void"
    for _ in range(depth):
        text = f"(callback: {text}) => void"
    return text


def test_callbacks_nested_forty_deep_are_parsed_once_each():
    assert typescript_types.is_a_type_argument_list(nested_callbacks(40))


def test_parenthesised_types_nested_forty_deep_are_parsed_once_each():
    assert typescript_types.is_a_type_argument_list("(" * 40 + "(door: Door) => void" + ")" * 40)


def test_inferred_constraints_nested_forty_deep_are_parsed_once_each():
    text = "never"
    for _ in range(40):
        text = f"infer Kind extends ({text}) ? 1 : 2"
    assert typescript_types.is_a_type_argument_list(text)


def test_a_type_nested_too_deep_to_parse_is_refused_without_an_error():
    assert not typescript_types.is_a_type_argument_list(nested_callbacks(2000))
