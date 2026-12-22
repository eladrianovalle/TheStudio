import ast
import json
import subprocess
from pathlib import Path

import pytest

import marker_scan
from impl_loop import STUDIO_ROOT
from test_red_on_base import DOUBLE_CODE, DOUBLE_TEST, GATE_CONFIG, Unit, git, record_file, run_impl_loop

ENTRY = STUDIO_ROOT / "impl_loop.py"
MARKER_PROBLEM = "test-markers-added"
GUARDED_TEST = (
    'import pytest\n\npytest.importorskip("json")\nimport app\n\n\n'
    "def test_double():\n    assert app.double(2) == 4\n"
)
GUARD_KIND = "pytest.importorskip("
HOLLOW_TESTS = (
    "from unittest import mock\n\nimport app\n\n\n"
    "def test_double():\n    assert app.double(2) == 4\n\n\n"
    "def test_calls():\n    listener = mock.Mock()\n    listener(app.double(1))\n"
    "    listener.assert_called_once_with(2)\n\n\n"
    "def test_nothing():\n    app.double(1)\n"
)


def markers_in(suffix: str, text: str) -> list[tuple[int, str]]:
    if suffix == ".py":
        return marker_scan.python_markers(ast.parse(text))
    return marker_scan.lexed_markers(text, suffix)


def hollow(text: str, base_text: str | None = None) -> list[tuple[str, str]]:
    base_tree = None if base_text is None else ast.parse(base_text)
    return marker_scan.hollow_tests(ast.parse(text), base_tree)


def launch(unit: Unit) -> None:
    launched = run_impl_loop(ENTRY, unit.repo, str(unit.repo / GATE_CONFIG), "--branch", "impl/demo", "--unit", "demo")
    assert launched.returncode == 0, launched.stderr


def check(unit: Unit) -> tuple[subprocess.CompletedProcess, dict]:
    completed = run_impl_loop(ENTRY, unit.repo, "--check")
    return completed, json.loads(completed.stdout)


def marker_details(report: dict) -> list[str]:
    return [problem["detail"] for problem in report["problems"] if problem["name"] == MARKER_PROBLEM]


def commit_a_red_unit(unit: Unit) -> None:
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", DOUBLE_TEST)
    unit.commit("writer: demo")


def deliver_committed(unit: Unit) -> str:
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", GUARDED_TEST)
    unit.commit("writer: demo")
    return "tests/test_double.py"


def deliver_staged(unit: Unit) -> str:
    commit_a_red_unit(unit)
    unit.write("tests/test_guarded.py", GUARDED_TEST)
    git(unit.repo, "add", "tests/test_guarded.py")
    return "tests/test_guarded.py"


def deliver_unstaged(unit: Unit) -> str:
    commit_a_red_unit(unit)
    unit.write("tests/test_double.py", GUARDED_TEST)
    return "tests/test_double.py"


def deliver_untracked(unit: Unit) -> str:
    commit_a_red_unit(unit)
    unit.write("tests/test_guarded.py", GUARDED_TEST)
    return "tests/test_guarded.py"


@pytest.fixture
def unit(tmp_path):
    return Unit(tmp_path)


@pytest.mark.parametrize(
    ("suffix", "text", "kind"),
    [
        (".py", "import pytest\n\n\n@pytest.mark.skip\ndef test_door():\n    assert True\n", "pytest.mark.skip"),
        (".py", "import pytest\n\n\npytestmark = pytest.mark.skipif(True, reason='x')\n", "pytest.mark.skipif"),
        (".py", "from pytest import mark\n\n\n@mark.xfail(strict=True)\ndef test_door():\n    assert True\n", "pytest.mark.xfail"),
        (".py", "import pytest\n\ndef test_door():\n    pytest.skip('later')\n", "pytest.skip("),
        (".py", "import pytest\n\ndef test_door():\n    pytest.xfail('later')\n", "pytest.xfail("),
        (".py", "import pytest\n\n\nnumpy = pytest.importorskip('numpy')\n", "pytest.importorskip("),
        (".py", "import unittest\n\n\n@unittest.skip('later')\ndef test_door():\n    assert True\n", "unittest.skip"),
        (".py", "import unittest\n\n\n@unittest.skipIf(True, 'later')\ndef test_door():\n    assert True\n", "unittest.skipIf"),
        (".py", "from unittest import skipUnless\n\n\n@skipUnless(False, 'x')\ndef test_door():\n    assert True\n", "unittest.skipUnless"),
        (".py", "import unittest\n\n\n@unittest.expectedFailure\ndef test_door():\n    assert False\n", "unittest.expectedFailure"),
        (".py", "import unittest\n\ndef test_door():\n    raise unittest.SkipTest('later')\n", "raise SkipTest"),
        (".py", "from unittest import SkipTest\n\ndef test_door():\n    raise SkipTest\n", "raise SkipTest"),
        (".mjs", 'import test from "node:test";\n\n\ntest.only("opens", () => {});\n', ".only("),
        (".ts", 'describe("door", () => {\n\n\n  it.skip("opens", () => {});\n});\n', ".skip("),
        (".js", '\n\n\ntest.todo("opens");\n', ".todo("),
        (".tsx", '\n\n\nfdescribe("door", () => {});\n', "fdescribe("),
        (".jsx", '\n\n\nfit("opens", () => {});\n', "fit("),
        (".cjs", '\n\n\nxdescribe("door", () => {});\n', "xdescribe("),
        (".ts", '\n\n\nxit("opens", () => {});\n', "xit("),
        (".ts", '\n\n\nxtest("opens", () => {});\n', "xtest("),
        (".mjs", '\n\n\ntest("opens", { only: true }, () => {});\n', "only option"),
        (".mjs", '\n\n\ntest("opens", { skip: "the hinge is broken" }, () => {});\n', "skip option"),
        (".mjs", '\n\n\ntest("opens", { todo: true }, () => {});\n', "todo option"),
        (".cs", 'class DoorTests {\n\n\n    [Ignore("later")]\n    public void Opens() {}\n}\n', "[Ignore"),
        (".cs", "class DoorTests {\n\n\n    [Explicit]\n    public void Opens() {}\n}\n", "[Explicit"),
        (".cs", 'class DoorTests {\n\n\n    [Fact(Skip = "later")]\n    public void Opens() {}\n}\n', "Skip ="),
        (".cs", 'class DoorTests {\n\n\n    [Theory(DisplayName = "a", Skip = "later")]\n    public void Opens() {}\n}\n', "Skip ="),
        (".cs", 'class DoorTests {\n    public void Opens() {\n\n        Assert.Ignore("later");\n    }\n}\n', "Assert.Ignore("),
        (".cs", "class DoorTests {\n    public void Opens() {\n\n        Assert.Inconclusive();\n    }\n}\n", "Assert.Inconclusive("),
        (".go", 'package door\n\nfunc TestOpens(t *testing.T) {\n\tt.Skip("later")\n}\n', "t.Skip("),
        (".go", 'package door\n\nfunc TestOpens(t *testing.T) {\n\tt.Skipf("later %d", 1)\n}\n', "t.Skipf("),
        (".go", "package door\n\nfunc TestOpens(t *testing.T) {\n\tt.SkipNow()\n}\n", "t.SkipNow("),
        (".java", 'class DoorTest {\n\n\n    @Disabled("later")\n    void opens() {}\n}\n', "@Disabled"),
        (".java", "class DoorTest {\n\n\n    @Ignore\n    void opens() {}\n}\n", "@Ignore"),
        (".kt", "class DoorTest {\n\n\n    @Disabled\n    fun opens() {}\n}\n", "@Disabled"),
        (".kt", 'class DoorTest {\n\n\n    @Ignore("later")\n    fun opens() {}\n}\n', "@Ignore"),
    ],
)
def test_each_listed_marker_is_found_on_its_line_under_its_kind(suffix, text, kind):
    assert markers_in(suffix, text) == [(4, kind)]


@pytest.mark.parametrize(
    ("suffix", "text"),
    [
        (".py", "import pytest\n\n# @pytest.mark.skip\ndef test_door():\n    assert True\n"),
        (".py", "import pytest\n\nNOTE = '@pytest.mark.skip and pytest.skip(1) and raise SkipTest'\n"),
        (".py", "import pytest\n\ndef test_door():\n    '''pytest.importorskip(\"numpy\")'''\n    assert True\n"),
        (".py", "import pytest\n\n\n@pytest.mark.parametrize('skip', [1])\ndef test_door(skip):\n    assert skip\n"),
        (".mjs", '// test.only("opens", () => {});\n/* it.skip("x")\n xit("y") */\n'),
        (".mjs", 'const note = "test.only(1)";\nconst other = \'fit(2)\';\nconst third = `xit(3)\n.skip(4)`;\n'),
        (".mjs", 'test("opens", { only: false }, () => {});\ntest("shuts", { skip: false, todo: false }, () => {});\n'),
        (".ts", "const quoted = /it's .only(/;\nconst after = 1;\n"),
        (".ts", 'const half = total / 2; const note = "/ .skip(";\n'),
        (".ts", "benefit(1);\nobject.fit;\nconst xitems = profit(2);\n"),
        (".cs", '// [Ignore("later")]\n/* [Explicit] */\nvar note = "[Ignore] Assert.Ignore(";\n'),
        (".cs", 'var path = @"C:\\tests\\";\nvar note = @"say ""[Explicit]"" twice";\n'),
        (".cs", '[Fact(DisplayName = "Skip = later")]\npublic void Opens() {}\n'),
        (".go", '// t.Skip("later")\nvar note = "t.SkipNow()"\nvar raw = `t.Skipf(\n"x")`\n'),
        (".go", "func TestOpens(t *testing.T) {\n\tcount.Skip(1)\n}\n"),
        (".java", '// @Disabled\n/* @Ignore */\nString note = "@Disabled";\n'),
        (".kt", 'val note = """\n@Disabled\n@Ignore\n"""\n'),
        (".kt", "/* outer\n/* inner */\n@Ignore\n*/\n"),
        (".java", "class DoorTest {\n    @DisabledOnOs(OS.WINDOWS)\n    void opens() {}\n}\n"),
    ],
)
def test_marker_text_in_a_comment_a_string_or_a_false_option_gives_nothing(suffix, text):
    assert markers_in(suffix, text) == []


def test_code_after_a_string_or_a_regex_is_still_read():
    text = 'const quoted = /it\'s/;\nconst note = "a";\ntest.only("opens", () => {});\n'

    assert markers_in(".mjs", text) == [(3, ".only(")]


@pytest.mark.parametrize(
    ("suffix", "text", "kind"),
    [
        (".py", "import pytest\npytest.skip('first'); pytest.skip('second')\n", "pytest.skip("),
        (".mjs", '\nit.only("first", check); it.only("second", check);\n', ".only("),
    ],
)
def test_two_markers_of_the_same_kind_on_one_line_are_both_reported(suffix, text, kind):
    assert markers_in(suffix, text) == [(2, kind), (2, kind)]


@pytest.mark.parametrize(
    "text",
    [
        'test("serializes", () => {\n  const expected = { skip: true };\n  assert.deepEqual(read(), expected);\n});\n',
        'test("serializes", () => {\n  assert.deepEqual(read(), { only: true, todo: "later" });\n});\n',
        "function pattern() {\n  return /test.only(foo)/;\n}\n",
        "if (ready) /it.skip(later)/.test(line);\n",
        "while (more) /describe.only(x)/.exec(next());\n",
        "async function patterns(lines) {\n  for await (const line of lines) /test.only(foo)/.test(line);\n}\n",
        'expect(test).toHaveBeenCalledWith("door", { skip: true });\n',
        'const build = () => ({ only: true });\nrun(test, [{ todo: "later" }]);\n',
        "const custom = test.extend({ only: true });\n",
        'test.use({ skip: "later" });\ntest.describe.configure({\n  only: true,\n});\n',
        'const custom = base.test.extend({ todo: "later" }, extra);\n',
        'const custom = test.extend?.({ only: true });\ntest?.use\n  ({ skip: "later" });\n',
    ],
)
def test_an_option_outside_a_test_call_and_a_regex_after_a_keyword_or_a_condition_give_nothing(text):
    assert markers_in(".mjs", text) == []


@pytest.mark.parametrize("suffix", [".mjs", ".js", ".jsx", ".ts", ".tsx", ".mts", ".cts"])
@pytest.mark.parametrize(
    "text",
    [
        "const lower = test < limit; const higher = value > ({ skip: true });\n",
        "const lower = test < limit\nconst higher = value > ({ skip: true })\n",
        "const both = test < limit && value > ({ skip: true });\n",
        "const either = test < limit || value > ({ only: true });\n",
        "const sum = test < limit + value > ({ todo: true });\n",
        "const gap = test < limit - value > ({ todo: true });\n",
        "const gap = test < limit - 1 > ({ todo: true });\n",
        "const gap = test < (limit) - 1 > ({ only: true });\n",
        "const gap = test < limit ? -1 : higher > ({ skip: true });\n",
        "const gap = test < limit ? low : higher > ({ todo: true });\n",
        "const pick = ready ? test < limit : higher > ({ only: true });\n",
        "const gap = test < limit >= higher > ({ skip: true });\n",
        "const gap = test < -limit > ({ skip: true });\n",
        "const kind = test < limit instanceof Gate > ({ skip: true });\n",
        "const kind = test < key in doors > ({ only: true });\n",
        "const kind = test < limit as number > ({ todo: true });\n",
        "const kind = test < await limit > ({ skip: true });\n",
        "const kind = test < void 0 > ({ skip: true });\n",
        "const kind = test < new Gate > ({ skip: true });\n",
        "const kind = test < limit ?? other > ({ skip: true });\n",
        "const kind = test << 2 > ({ skip: true });\n",
        "const kind = test >> 2 > ({ skip: true });\n",
        "let higher; const pick = (test < limit, higher = value > ({ skip: true }));\n",
        "let picked; const value = (test < lower < upper, picked = higher > limit > ({ skip: true }));\n",
        "if (test < limit) {}\nvalue > ({ skip: true });\n",
    ],
)
def test_a_comparison_before_a_parenthesised_object_is_not_a_test_call(suffix, text):
    assert markers_in(suffix, text) == []


@pytest.mark.parametrize(
    "text",
    [
        "check(test < limit, value > ({ skip: true }));\n",
        'const custom = test < Flags > ("door", { only: true });\n',
    ],
)
def test_javascript_has_no_type_arguments_so_angle_brackets_there_are_comparisons(text):
    assert markers_in(".mjs", text) == []


@pytest.mark.parametrize(
    "text",
    [
        "type Flags = { only: boolean };\nconst custom = test.extend<Flags>({ only: true });\n",
        "const custom = test.extend<{ only: boolean; names: Array<string> }>({ only: true });\n",
        "const custom = test.extend!({ only: true });\n",
        'test?.use\n  <Options>({ skip: "later" });\n',
    ],
)
def test_a_typescript_runner_setup_call_gives_nothing(text):
    assert markers_in(".ts", text) == []


@pytest.mark.parametrize("suffix", [".ts", ".tsx", ".mts", ".cts"])
@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('test<Fixture>("door", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('test.extend<Flags>({ fixture: true })("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<{ door: Door; keys: Map<string, Key> }>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('it!("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test<() => void>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<Record<-1, boolean>>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<Array<number,>>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<Record<-.5, boolean>>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<1e-3 | 2E-4>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<"door" | \'gate\'>("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test<`door-${Kind}`>("door", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('test<keyof typeof doors, readonly Key[]>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<abstract new () => Door, unique symbol>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<(door: unknown) => asserts door is Door>("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test<<Kind>(door: Kind) => Kind>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<<const Kind>(door: Kind) => Kind>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<<const Kind extends Door = Gate, Key = string>(door: Kind) => Key>("door", { only: true }, () => {});\n',
         [(1, "only option")]),
        ('test<Door extends Gate ? Key : Lock extends Bolt ? Pin : never>("door", { skip: true }, () => {});\n',
         [(1, "skip option")]),
        ('test<Door extends Gate ? Key : Lock>("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test<Door extends Gate ? -1 : 1.5>("door", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('test<(door: Door) => void, typeof gate>("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test<1 | - 1, [-2, Key]>("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test<Door | Gate, Key & Lock>("door", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('const count = 1;\ntest<{ door: Door; key: Key }>("door", { only: true }, () => {});\n', [(2, "only option")]),
    ],
)
def test_a_typescript_test_call_with_type_arguments_has_its_options_read(suffix, text, found):
    assert markers_in(suffix, text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('test("door",\n  { skip: true },\n  () => {});\n', [(2, "skip option")]),
        ('t.test("door", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('describe("doors", { only: true }, () => {\n  it("opens", { skip: "later" }, () => {});\n});\n',
         [(1, "only option"), (2, "skip option")]),
        ("const total = count / 2;\ntest.skip('later', () => {});\nconst half = total / 2;\n", [(2, ".skip(")]),
        ("const ratio = (width) / 2; it.only('first', check); const other = 4 / 2;\n", [(1, ".only(")]),
        ('test.concurrent("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test.each([1, 2])("door %i", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('describe.each`\n  kind\n  ${"oak"}\n`("door $kind", { only: true }, () => {});\n', [(4, "only option")]),
        ('test?.("door",\n  { skip: "later" });\n', [(2, "skip option")]),
        ("test({ skip: true }, () => {});\n", [(1, "skip option")]),
        ('test.extend({ fixture: true })("door", { skip: true }, () => {});\n', [(1, "skip option")]),
        ('test.extend?.({ fixture: true })?.("door", { only: true }, () => {});\n', [(1, "only option")]),
        ('test?.each(doors)("door %s", { todo: "later" }, () => {});\n', [(1, "todo option")]),
        ('base.extend({\n  only: true,\n})("door", { todo: "later" }, () => {});\n', [(3, "todo option")]),
        ('test({ skip: true });\ntest({ todo: "later" });\ndescribe({\n  only: true,\n});\n',
         [(1, "skip option"), (2, "todo option"), (4, "only option")]),
        ('custom.test({ only: true },\n  () => {},\n);\nit("door", { todo: true },);\n',
         [(1, "only option"), (4, "todo option")]),
        ("for (const door of doors) count(door) / 2; xit('later', check); total / 2;\n", [(1, "xit(")]),
    ],
)
def test_an_option_of_a_test_call_and_code_after_a_division_are_still_read(text, found):
    assert markers_in(".mjs", text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('const label = `${test.skip("later", () => {})}`;\n', [(1, ".skip(")]),
        ('const label = `first\n${ready ? `${it.only("inner", check)}` : "no"}\nlast`;\n', [(2, ".only(")]),
        ('const label = `${"}"}${xit("later", check)}`;\n', [(1, "xit(")]),
        ("const label = `it.only(${name}) and test.skip(later)`;\nxtest('later', check);\n", [(2, "xtest(")]),
    ],
)
def test_code_inside_a_template_literals_interpolation_is_read_and_its_text_is_not(text, found):
    assert markers_in(".mjs", text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("import pytest\n@(\n    pytest.mark\n    .skip(reason='later')\n)\ndef test_door():\n    assert True\n",
         [(4, "pytest.mark.skip")]),
        ("import pytest\n\ndef test_door():\n    (pytest\n        .skip('later'))\n", [(5, "pytest.skip(")]),
        ("import unittest\n\ndef test_door():\n    raise (\n        unittest.SkipTest('later'))\n", [(5, "raise SkipTest")]),
    ],
)
def test_a_python_marker_spread_over_lines_is_reported_on_the_line_that_names_it(text, found):
    assert markers_in(".py", text) == found


def test_a_marker_made_by_changing_the_line_above_its_last_name_holds_the_unit(unit):
    decorated = (
        "import pytest\n\nimport app\n\n\n@(\n    {owner}.mark\n    .skip(reason='later')\n)\n"
        "def test_double():\n    assert app.double(2) == 4\n"
    )
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", decorated.format(owner="app"))
    base_sha = unit.commit("more base")
    unit.write("tests/test_double.py", decorated.format(owner="pytest"))

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["markers"] == [{"path": "tests/test_double.py", "line": 8, "kind": "pytest.mark.skip"}]


def test_a_skip_added_to_a_decorator_that_already_spans_lines_holds_the_unit(unit):
    decorated = (
        "import pytest\n\nimport app\n\n\n@(\n    pytest.mark\n    {call}\n)\n"
        "def test_double(number=2):\n    assert app.double(number) == 4\n"
    )
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", decorated.format(call=".parametrize('number', [2])"))
    base_sha = unit.commit("more base")
    unit.write("tests/test_double.py", decorated.format(call=".skip(reason='later')"))

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["markers"] == [{"path": "tests/test_double.py", "line": 8, "kind": "pytest.mark.skip"}]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ('[Test, Ignore("later")]\npublic void Opens() {}\n', [(1, "[Ignore")]),
        ("[Test, Explicit]\npublic void Opens() {}\n", [(1, "[Explicit")]),
        ('[Test,\n Category("slow"),\n Ignore("later")]\npublic void Opens() {}\n', [(3, "[Ignore")]),
        ('[TestCase(1, 2), Explicit("by hand")]\npublic void Opens(int a, int b) {}\n', [(1, "[Explicit")]),
        ('[Trait("kind", "door"), Fact(Skip = "later")]\npublic void Opens() {}\n', [(1, "Skip =")]),
        ('[Test][Ignore("later")]\npublic void Opens() {}\n', [(1, "[Ignore")]),
        ('#if (DEBUG)\n[method: NUnit.Framework.Ignore("later")]\n#endif\npublic void Opens() {}\n', [(2, "[Ignore")]),
        ('[Test, IgnoreAttribute("later")]\npublic void Opens() {}\n', [(1, "[Ignore")]),
        ('[FactAttribute(Skip = "later")]\npublic void Opens() {}\n', [(1, "Skip =")]),
        ('using NUnit.Framework;\n\n[TestFixture] [Explicit]\npublic class Doors {\n    int count;\n    [Test] // slow\n'
         '    [Ignore("later")]\n    public void Opens() {}\n    #region more\n    [Test, Ignore("later")]\n'
         "    public void Closes() {}\n}\n",
         [(3, "[Explicit"), (7, "[Ignore"), (10, "[Ignore")]),
    ],
)
def test_a_csharp_skip_attribute_later_in_an_attribute_list_is_found(text, found):
    assert markers_in(".cs", text) == found


@pytest.mark.parametrize(
    "text",
    [
        '[TestCase("Ignore", "Explicit")]\npublic void Opens(string a, string b) {}\n',
        "[Test]\npublic void Opens() { Check(first, Ignore); Check(Explicit, second); }\n",
        '[Category("slow"), Fact(DisplayName = "Skip")]\npublic void Opens() {}\n',
        "[Test]\npublic void Opens() { var door = doors[index, Ignore]; var kinds = new[] { Explicit }; }\n",
        "[Test]\npublic void Opens() { var door = Doors()[Ignore] ?? doors?[Explicit]; }\n",
        "[Test]\npublic void Opens() { const int Ignore = 0; var value = matrix [row, Ignore]; }\n",
        "[Test]\npublic void Opens() { var value = rows [0] [Explicit]\n    [Ignore]; Check(first, [Ignore, Explicit]); }\n",
    ],
)
def test_a_csharp_argument_named_like_a_skip_attribute_gives_nothing(text):
    assert markers_in(".cs", text) == []


def test_studios_own_scanner_tests_pass_the_scan():
    own_tests = ast.parse(Path(__file__).read_bytes())

    assert marker_scan.python_markers(own_tests) == []


@pytest.mark.parametrize("deliver", [deliver_committed, deliver_staged, deliver_unstaged, deliver_untracked])
def test_a_marker_on_an_added_test_line_holds_the_unit_however_it_is_delivered(unit, deliver):
    launch(unit)
    path = deliver(unit)

    completed, report = check(unit)

    assert completed.returncode == 1
    assert report["clean"] is False
    assert marker_details(report) == [f"{path}:3 {GUARD_KIND}"]
    assert report["scan"]["markers"] == [{"path": path, "line": 3, "kind": GUARD_KIND}]
    assert record_file(unit.repo).exists()


def test_an_added_marker_is_the_units_only_problem_and_says_how_to_fix_it(unit):
    launch(unit)
    deliver_committed(unit)

    completed, report = check(unit)

    assert completed.returncode == 1
    assert [problem["name"] for problem in report["problems"]] == [MARKER_PROBLEM]
    assert (
        "test-markers-added: tests/test_double.py:3 pytest.importorskip(\n"
        "  Fix: remove the marker so the test runs, and check again. This unit added that line to a test file, "
        "and it skips a test or runs only some of them.\n"
        "  See studio/commands/forge.md (`motora prompt forge` prints it)"
    ) in completed.stderr
    assert "test-markers-added: tests/test_double.py:3" in json.loads(record_file(unit.repo).read_text())["problems"][0]


def test_markers_in_other_languages_are_found_in_the_delivered_tree(unit):
    commit_a_red_unit(unit)
    unit.write("web/door.test.ts", 'import { it } from "vitest";\n// it.only("x")\nit.only("opens", () => {});\n')
    unit.write("Assets/Tests/DoorTests.cs", 'class DoorTests {\n    [Ignore("later")]\n    public void Opens() {}\n}\n')
    unit.write("door_test.go", 'package door\n\nfunc TestOpens(t *testing.T) {\n\tt.Skip("later")\n}\n')
    unit.write("src/DoorTest.kt", "class DoorTest {\n    @Disabled\n    fun opens() {}\n}\n")

    found = marker_scan.scan(unit.repo, unit.record())

    assert found["markers"] == [
        {"path": "Assets/Tests/DoorTests.cs", "line": 2, "kind": "[Ignore"},
        {"path": "door_test.go", "line": 4, "kind": "t.Skip("},
        {"path": "src/DoorTest.kt", "line": 2, "kind": "@Disabled"},
        {"path": "web/door.test.ts", "line": 3, "kind": ".only("},
    ]


def test_a_removed_marker_an_untouched_marker_and_a_non_test_file_give_nothing(unit):
    skipped = "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert True\n"
    unit.write("tests/test_removed.py", skipped)
    unit.write("tests/test_untouched.py", skipped)
    unit.write("web/door.test.ts", 'it.only("opens", () => {});\n')
    base_sha = unit.commit("more base")
    unit.write("web/door.test.ts", 'it.only("opens", () => {});\nit("shuts", () => {});\n')
    unit.write("tests/test_removed.py", "import pytest\n\n\n\ndef test_later():\n    assert True\n")
    unit.write("tests/test_untouched.py", skipped + "\n\ndef test_now():\n    assert 1 + 1 == 2\n")
    unit.write("tools/helper.py", "import pytest\n\n\ndef guard():\n    pytest.skip('later')\n")
    unit.write("web/door.ts", 'it.only("opens", () => {});\n')
    unit.commit("writer: demo")

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["markers"] == []


def test_a_marker_added_to_a_file_that_already_had_one_is_named_alone(unit):
    skipped = "import pytest\n\n\n@pytest.mark.skip(reason='later')\ndef test_later():\n    assert True\n"
    unit.write("tests/test_door.py", skipped)
    base_sha = unit.commit("more base")
    git(unit.repo, "config", "diff.interHunkContext", "20")
    delivered = "import app\n" + skipped + "\n\n@pytest.mark.xfail\ndef test_now():\n    assert 1 + 1 == 3\n"
    unit.write("tests/test_door.py", delivered)

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["markers"] == [{"path": "tests/test_door.py", "line": 10, "kind": "pytest.mark.xfail"}]


def test_an_added_csharp_skip_argument_is_reported_on_its_own_line(unit):
    path = "Assets/Tests/DoorTests.cs"
    unit.write(path, '[Fact(\n    DisplayName = "Door")]\npublic void Opens() {}\n')
    base_sha = unit.commit("more base")
    unit.write(path, '[Fact(\n    Skip = "later",\n    DisplayName = "Door")]\npublic void Opens() {}\n')

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["markers"] == [{"path": path, "line": 2, "kind": "Skip ="}]


def test_a_test_with_no_assertion_is_no_assertion():
    assert hollow("import app\n\n\ndef test_door():\n    app.open()\n") == [("test_door", "no-assertion")]


@pytest.mark.parametrize(
    "body",
    [
        "    listener.assert_called_once_with(2)\n",
        "    listener.assert_not_called()\n    listener.assert_any_call(1)\n",
        "    assert listener.called\n",
        "    assert listener.call_count == 1\n",
        "    self.assertEqual(listener.call_count, 1)\n",
        "    assert listener.call_count == len(expected)\n",
        "    assert listener.call_args == mock.call(str(path), 2)\n",
        "    assert len(listener.call_args_list) == 2\n",
        "    assert listener.call_args == (path, mode)\n",
        "    assert (listener.call_count, listener.call_args) == (1, expected)\n",
        "    self.assertEqual(listener.call_args_list, [first, second])\n",
        "    assert 0 < listener.call_count <= limit\n",
    ],
)
def test_a_test_with_only_mock_call_assertions_is_mock_only(body):
    text = "def test_door(self, listener):\n    listener(2)\n" + body

    assert hollow(text) == [("test_door", "mock-only")]


@pytest.mark.parametrize(
    "body",
    [
        "    assert app.open() is True\n",
        "    listener.assert_called_once_with(2)\n    assert app.open() is True\n",
        "    assert listener.called and app.open() is True\n",
        "    with pytest.raises(ValueError):\n        app.open()\n",
        "    self.assertEqual(app.open(), True)\n",
        "    pytest.fail('never')\n",
    ],
)
def test_a_test_with_a_real_assertion_is_not_listed_even_beside_a_mock_one(body):
    text = "import pytest\n\nimport app\n\n\ndef test_door(self, listener):\n" + body

    assert hollow(text) == []


@pytest.mark.parametrize(
    "body",
    [
        "    assert (listener.call_count, app.open()) == (1, True)\n",
        "    assert listener.call_count == app.expected_calls()\n",
        "    self.assertEqual((listener.call_count, app.open()), (1, True))\n",
        "    assert listener.call_count == len(app.doors())\n",
        '    assert (listener.call_count, app.state) == (1, "open")\n',
        '    self.assertEqual((listener.call_count, app.state), (1, "open"))\n',
        "    assert [listener.called, door.is_open] == expected\n",
        '    assert (listener.call_count, app.state) == (1, "open") != (0, "closed")\n',
        '    assert (0, "closed") != (listener.call_count, app.state) == (1, "open")\n',
    ],
)
def test_an_assertion_that_reads_a_mock_and_the_code_under_test_is_a_real_assertion(body):
    text = "def test_door(self, listener):\n    listener(2)\n" + body

    assert hollow(text) == []


def test_a_helper_method_of_another_class_does_not_count():
    text = (
        "class TestFirst:\n    def check(self):\n        assert app.open() is True\n"
        "    def test_door(self):\n        self.check()\n"
        "class TestSecond:\n    def check(self):\n        app.open()\n"
        "    def test_door(self):\n        self.check()\n"
    )

    assert hollow(text) == [("TestSecond::test_door", "no-assertion")]


def test_a_bare_helper_call_is_not_followed_into_a_method_of_the_same_name():
    text = (
        "def check():\n    app.open()\n"
        "class Other:\n    def check(self):\n        assert app.open() is True\n"
        "def test_door():\n    check()\n"
        "class TestDoor:\n    def test_door(self):\n        check()\n"
    )

    assert hollow(text) == [("test_door", "no-assertion"), ("TestDoor::test_door", "no-assertion")]


def test_a_helper_called_on_a_class_of_the_file_is_followed_into_that_class():
    text = (
        "class Checks:\n    @staticmethod\n    def check():\n        assert app.open() is True\n"
        "class Other:\n    @staticmethod\n    def check():\n        app.open()\n"
        "def test_first():\n    Checks.check()\n"
        "def test_second():\n    Other.check()\n"
    )

    assert hollow(text) == [("test_second", "no-assertion")]


def test_a_helper_method_inherited_from_a_base_class_in_the_file_counts():
    text = (
        "class Checks:\n    def check(self):\n        assert app.open() is True\n"
        "class TestDoor(Checks):\n    def test_door(self):\n        self.check()\n"
        "class TestWindow:\n    def test_window(self):\n        self.check()\n"
    )

    assert hollow(text) == [("TestWindow::test_window", "no-assertion")]


def test_an_assertion_in_a_nested_helper_counts_only_when_the_test_calls_it():
    helper = "    def opened():\n        assert app.open() is True\n"
    called = "import app\n\n\ndef test_door():\n" + helper + "    opened()\n"
    never_called = "import app\n\n\ndef test_door():\n" + helper + "    app.open()\n"

    assert hollow(called) == []
    assert hollow(never_called) == [("test_door", "no-assertion")]


def test_nested_helpers_of_another_test_do_not_count():
    text = (
        "def test_first():\n    def opened():\n        assert app.open() is True\n    opened()\n"
        "def test_second():\n    def opened():\n        app.open()\n    opened()\n"
    )

    assert hollow(text) == [("test_second", "no-assertion")]


def test_an_assertion_in_a_helper_the_test_calls_through_another_helper_counts():
    text = (
        "import app\n\n\n"
        "def opened():\n    assert app.open() is True\n\n\n"
        "def checked():\n    opened()\n\n\n"
        "class TestDoor:\n    def test_door(self):\n        checked()\n\n"
        "    def test_latch(self):\n        app.latch()\n"
    )

    assert hollow(text) == [("TestDoor::test_latch", "no-assertion")]


def test_only_new_and_changed_tests_are_listed():
    base = (
        "import app\n\n\n"
        "def test_kept():\n    app.open()\n\n\n"
        "def test_weakened():\n    assert app.open() is True\n"
    )
    delivered = (
        "import app\n\n\n"
        "def test_new():\n    app.shut()\n\n\n"
        "def test_kept():\n    app.open()\n\n\n"
        "def test_weakened():\n    app.open()\n"
    )

    assert hollow(delivered, base) == [("test_new", "no-assertion"), ("test_weakened", "no-assertion")]


def test_hollow_tests_are_listed_by_path_and_test_and_leave_the_unit_clean(unit):
    launch(unit)
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", HOLLOW_TESTS)
    unit.commit("writer: demo")

    completed, report = check(unit)

    assert completed.returncode == 0, completed.stderr
    assert report["clean"] is True
    assert report["problems"] == []
    assert report["scan"]["assertions"] == [
        {"path": "tests/test_double.py", "test": "test_calls", "finding": "mock-only"},
        {"path": "tests/test_double.py", "test": "test_nothing", "finding": "no-assertion"},
    ]
    assert (
        "  mock-only: tests/test_double.py::test_calls\n"
        "  no-assertion: tests/test_double.py::test_nothing"
    ) in completed.stderr
    assert not record_file(unit.repo).exists()


def test_an_unchanged_hollow_test_in_an_edited_file_is_not_listed(unit):
    unit.write("tests/test_old.py", "import app\n\n\ndef test_old():\n    app.VALUE\n")
    base_sha = unit.commit("more base")
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_old.py", "import app\n\n\ndef test_old():\n    app.VALUE\n\n\n" + DOUBLE_TEST)
    unit.commit("writer: demo")

    found = marker_scan.scan(unit.repo, unit.record(base_sha=base_sha))

    assert found["assertions"] == []


def test_a_non_python_test_file_is_not_assessed_for_assertions_and_adds_no_problem(unit):
    launch(unit)
    commit_a_red_unit(unit)
    unit.write("Assets/Tests/DoorTests.cs", "class DoorTests {\n    public void Opens() {}\n}\n")
    unit.write("web/door.test.ts", 'import { it } from "vitest";\nit("opens", () => {});\n')

    completed, report = check(unit)

    assert report["scan"] == {
        "markers": [],
        "assertions": [
            {"path": "Assets/Tests/DoorTests.cs", "test": None, "finding": "not-assessed"},
            {"path": "web/door.test.ts", "test": None, "finding": "not-assessed"},
        ],
    }
    assert [problem["name"] for problem in report["problems"]] == ["tests-not-replayed"]
    assert "assert nothing" not in completed.stderr


def test_no_test_file_is_scanned_when_a_git_check_fails(unit):
    launch(unit)
    unit.write("tests/test_guarded.py", GUARDED_TEST)

    completed, report = check(unit)

    assert completed.returncode == 1
    assert [problem["name"] for problem in report["problems"]] == ["no-writer-commit"]
    assert report["scan"] == {
        "markers": [],
        "assertions": [],
        "reason": "a git check failed, so no test file was scanned",
    }
