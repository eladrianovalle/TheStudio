import json
import shutil
import subprocess
from pathlib import Path

import pytest

import red_on_base
from impl_loop import STUDIO_ROOT
from pinned_engine_support import copy_engine
from test_red_on_base import only_file
from test_replay_runner_tables import GATE_HEAD, resolve, unit_with_config

PROJECTS = Path(__file__).resolve().parent / "fixtures" / "vitest_projects"
RECORDED_VERSIONS = ("4.1.12", "5.1.2")
REPLAYED_VERSION = "5.1.2"
REPORTER = STUDIO_ROOT / "replay_reporters" / "vitest.mjs"
REPORTER_RUNNER = STUDIO_ROOT / "replay_reporters" / "vitest_runner.mjs"
TARGET = "src/door.test.js"
NEIGHBOUR = "nested/src/door.test.js"
WEB_TABLE = (
    "[gate.replay.web]\n"
    'files = ["src/*.test.js"]\n'
    'preset = "vitest"\n'
    'setup = [["npm", "ci"]]\n'
)

DOOR_OPEN = "export function open () {\n  return 'open'\n}\n\nexport const mode = 'ready'\n"
DOOR_SHUT = "export function open () {\n  return 'shut'\n}\n"
DOOR_TEST = """import { describe, expect, it } from 'vitest'
import { open } from './door.js'

describe('door', () => {
  it('opens', () => {
    expect(open()).toBe('open')
  })
})
"""
OUTCOMES_TEST = """import { beforeEach, describe, expect, it, test } from 'vitest'
import { open } from './door.js'

describe('door', () => {
  it('opens', () => {
    expect(open()).toBe('open')
  })
  it('locks', () => {
    expect(open()).toBe('locked')
  })
  it.skip('creaks', () => {})
  describe('hinge', () => {
    beforeEach(() => {
      throw new Error('the hinge is missing')
    })
    it('swings', () => {
      expect(open()).toBe('open')
    })
  })
})

test('stands alone', () => {})
"""
LOCK_TEST = """import { expect, it } from 'vitest'
import { lock } from './lock.js'

it('locks', () => {
  expect(lock()).toBe('locked')
})
"""
LOCK = "export function lock () {\n  return 'locked'\n}\n"
MISSING_PACKAGE_TEST = """import { expect, it } from 'vitest'
import hinge from 'no-such-hinge-package'

it('swings', () => {
  expect(hinge).toBe(1)
})
"""
PASSING_HOOKS_TEST = """import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { open } from './door.js'

describe('door', () => {
  beforeEach(() => {})
  afterEach(() => {})
  it('locks', () => {
    expect(open()).toBe('locked')
  })
  it('opens', () => {
    expect(open()).toBe('open')
  })
})
"""
SUITE_HOOKS_TEST = """import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'

describe('before all', () => {
  beforeAll(() => {
    throw new Error('beforeAll broke')
  })
  it('one', () => {})
})

describe('after all', () => {
  afterAll(() => {
    throw new Error('afterAll broke')
  })
  it('two', () => {})
})

describe('after each', () => {
  afterEach(() => {
    throw new Error('afterEach broke')
  })
  it('three', () => {
    expect(1).toBe(2)
  })
})

describe('second hook', () => {
  beforeEach(() => {})
  beforeEach(() => {
    throw new Error('the second hook broke')
  })
  afterEach(() => {})
  it('four', () => {})
})

describe('slow hook', () => {
  beforeEach(async () => {
    await new Promise(resolve => setTimeout(resolve, 2000))
  }, 50)
  it('five', () => {})
})
"""
FILE_HOOK_TEST = """import { beforeAll, it } from 'vitest'

beforeAll(() => {
  throw new Error('the file hook broke')
})

it('one', () => {})
"""
TIMEOUT_TEST = """import { it } from 'vitest'

it('waits', async () => {
  await new Promise(resolve => setTimeout(resolve, 2000))
}, 50)
"""
KILLED_TEST = """import { it } from 'vitest'

process.kill(process.pid, 'SIGKILL')

it('never runs', () => {})
"""
THROWING_TEST = """import { it } from 'vitest'

it('registered', () => {})

throw new Error('thrown while loading')
"""
LEAKING_TEST = """import { it } from 'vitest'

it('leaks', () => {
  Promise.reject(new Error('leaked'))
})
"""
ALWAYS_FAILING_TEST = """import { expect, it } from 'vitest'

it('drops', () => {
  expect(1).toBe(2)
})
"""
KILLED_UNLESS_READY_TEST = """import { expect, it } from 'vitest'
import * as door from './door.js'

if (door.mode !== 'ready') {
  process.kill(process.pid, 'SIGKILL')
}

it('opens', () => {
  expect(door.open()).toBe('open')
})
"""
HOOK_TEST = """import { %(hook)s, describe, expect, it } from 'vitest'
import { open } from './door.js'

describe('door', () => {
  %(hook)s(() => {
    if (open() !== 'open') {
      throw new Error('the door is not ready')
    }
  })
  it('opens', () => {
    expect(open()).toBe('open')
  })
})
"""
LIFECYCLE_TEST = """import { aroundEach, beforeEach, describe, it, onTestFinished } from 'vitest'

describe('cleanup', () => {
  beforeEach(() => () => {
    throw new Error('the cleanup broke')
  })
  it('one', () => {})
})

describe('late cleanup', () => {
  beforeEach(() => async () => {
    await new Promise(resolve => setTimeout(resolve, 5))
    throw new Error('the late cleanup broke')
  })
  it('two', () => {})
})

describe('around before', () => {
  aroundEach(async () => {
    throw new Error('aroundEach broke before the test')
  })
  it('three', () => {})
})

describe('around after', () => {
  aroundEach(async (runTest) => {
    await runTest()
    throw new Error('aroundEach broke after the test')
  })
  it('four', () => {})
})

it('five', () => {
  onTestFinished(() => {
    throw new Error('the finished callback broke')
  })
})

it('six', async () => {
  await new Promise(resolve => setTimeout(resolve, 5))
  throw new Error('the late body broke')
})
"""
FIXTURES_TEST = """import { expect, test } from 'vitest'

const brokenSetup = test.extend({
  door: async ({}, use) => {
    await new Promise(resolve => setTimeout(resolve, 5))
    throw new Error('the fixture setup broke')
  },
})
brokenSetup('setup', ({ door }) => {})

const brokenTeardown = test.extend({
  door: async ({}, use) => {
    await use(1)
    throw new Error('the fixture teardown broke')
  },
})
brokenTeardown('teardown', ({ door }) => {})

const working = test.extend({
  door: async ({}, use) => {
    await use(1)
  },
})
working('body with a fixture', ({ door }) => {
  expect(door).toBe(2)
})

test('body beside fixtures', () => {
  expect(1).toBe(2)
})
"""
SHARED_FIXTURES = """import { test as base } from 'vitest'

export const test = base.extend({
  door: async ({}, use) => {
    throw new Error('the shared fixture broke')
  },
})
"""
IMPORTED_FIXTURE_TEST = """import { test } from './shared-fixtures.js'

test('enters', ({ door }) => {})
"""
FIXTURE_ON_A_CHAINED_TEST = """import { test } from 'vitest'

const chained = test.concurrent.extend({
  door: async ({}, use) => {
    throw new Error('the fixture setup broke')
  },
})
chained('enters', ({ door }) => {})
"""
FIXTURE_FROM_OVERRIDE = """import { describe, test } from 'vitest'

describe('door', () => {
  test.override({
    door: async ({}, use) => {
      throw new Error('the fixture setup broke')
    },
  })
  test('enters', ({ door }) => {})
})
"""
FIXTURE_FROM_SCOPED = """import { describe, test } from 'vitest'

describe('door', () => {
  test.scoped({
    door: async ({}, use) => {
      throw new Error('the fixture setup broke')
    },
  })
  test('enters', ({ door }) => {})
})
"""
MIXED_FAILURES_TEST = """import { beforeEach, describe, expect, it } from 'vitest'

describe('body and cleanup', () => {
  beforeEach(() => () => {
    throw new Error('the cleanup broke')
  })
  it('one', () => {
    expect(1).toBe(2)
  })
})

describe('retried', () => {
  let attempts = 0
  beforeEach(() => () => {
    if (attempts > 1) {
      throw new Error('the cleanup broke on the retry')
    }
  })
  it('two', { retry: 1 }, () => {
    attempts += 1
    expect(attempts).toBe(2)
  })
})

describe('cleanup first', () => {
  let attempts = 0
  beforeEach(() => () => {
    if (attempts === 1) {
      throw new Error('the cleanup broke on the first attempt')
    }
  })
  it('three', { retry: 1 }, () => {
    attempts += 1
    expect(attempts).toBe(1)
  })
})

describe('body twice', () => {
  it('four', { retry: 1 }, () => {
    expect(1).toBe(2)
  })
})
"""
AGGREGATE_ERRORS_TEST = """import { beforeEach, describe, it } from 'vitest'

describe('empty aggregate and cleanup', () => {
  beforeEach(() => () => {
    throw new Error('the cleanup broke')
  })
  it('one', () => {
    throw new AggregateError([], 'the body aggregate')
  })
})

it('two', () => {
  throw new AggregateError([new Error('first'), new Error('second')], 'the body aggregate')
})
"""
VITEST_WITHOUT_A_FIXTURE_REGISTRY = """export function test () {}

export class TestRunner {
  static getTestFn (testCase) {
    return testCase.callback
  }
}
"""
RUN_A_FAILING_TASK = """import Runner from './vitest_runner.mjs'

const testCase = {
  meta: {},
  result: { errors: [] },
  callback: async () => {
    throw new Error('still shut')
  },
}
const runner = new Runner()
let thrown = null
try {
  await runner.runTask(testCase)
} catch (error) {
  thrown = error.message
  testCase.result.errors.push(error)
}
await runner.onTaskFinished(testCase)
console.log(JSON.stringify({ thrown, meta: testCase.meta }))
"""
CLEANUP_NEEDS_THE_DOOR_TEST = """import { beforeEach, it } from 'vitest'
import { open } from './door.js'

beforeEach(() => () => {
  if (open() !== 'open') {
    throw new Error('cleanup broke')
  }
})

it('opens', () => {})
"""
FAKE_RUN = """import Reporter from %(reporter)s

const reporter = new Reporter()
const testModule = {
  type: 'module',
  id: 'module',
  moduleId: process.cwd() + '/src/door.test.js',
  errors: () => [],
  state: () => 'failed',
}
const testCase = {
  type: 'test',
  id: 'case',
  name: 'opens',
  parent: testModule,
  meta: () => ({ studioReplayBodyErrors: 1 }),
  result: () => ({ state: 'failed', errors: [{ name: 'AssertionError', message: 'still shut' }] }),
}
testModule.children = { allTests: () => [testCase] }
reporter.onInit({ version: %(version)s, projects: [], config: { root: process.cwd(), outputFile: 'report.json' } })
reporter.onTestRunEnd([testModule], [])
"""


def install(version: str, destination: Path) -> Path:
    destination.mkdir()
    for name in ("package.json", "package-lock.json"):
        shutil.copy2(PROJECTS / version / name, destination / name)
    subprocess.run(["npm", "ci"], cwd=str(destination), check=True, capture_output=True, text=True)
    (destination / "src").mkdir()
    (destination / "src" / "door.js").write_text(DOOR_OPEN)
    return destination


@pytest.fixture(scope="module", autouse=True)
def npm_environment():
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("npm_config_audit", "false")
        environment.delenv("npm_config_http_proxy", raising=False)
        environment.delenv("NPM_CONFIG_HTTP_PROXY", raising=False)
        yield


@pytest.fixture(scope="module", params=RECORDED_VERSIONS)
def project(request, tmp_path_factory) -> Path:
    return install(request.param, tmp_path_factory.mktemp("vitest") / "project")


def run_vitest(project: Path, target: str, tmp_path: Path, files: dict) -> list:
    for path, text in files.items():
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_text(text)
    report = tmp_path / "report.json"
    runner = resolve("web", {"files": ["src/*.test.js"], "preset": "vitest"})
    try:
        subprocess.run(
            red_on_base.runner_command(runner, target, report), cwd=str(project), capture_output=True, text=True,
        )
        return json.loads(report.read_text())["files"]
    finally:
        for path in files:
            (project / path).unlink()


def without_messages(entries: list) -> list:
    return [
        {**entry, "cases": [{name: value for name, value in case.items() if name != "message"} for case in entry["cases"]]}
        for entry in entries
    ]


def messages(entries: list) -> dict:
    return {case["name"]: case["message"] for entry in entries for case in entry["cases"]}


def case(classname: str, name: str, outcome: str, phase: str | None = None) -> dict:
    return {"classname": classname, "name": name, "outcome": outcome, "phase": phase}


def test_the_fixture_installs_the_recorded_version_of_vitest(project):
    installed = json.loads((project / "node_modules" / "vitest" / "package.json").read_text())["version"]
    wanted = json.loads((project / "package.json").read_text())["devDependencies"]["vitest"]

    assert installed == wanted
    assert installed in RECORDED_VERSIONS


def test_the_reporter_writes_file_phase_and_outcome_for_pass_body_failure_skip_and_failing_before_each(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: OUTCOMES_TEST})

    assert without_messages(entries) == [{
        "path": TARGET,
        "load_error": None,
        "cases": [
            case("door", "opens", "passed"),
            case("door", "locks", "failed", "body"),
            case("door", "creaks", "skipped"),
            case("door > hinge", "swings", "failed", "hook"),
            case("", "stands alone", "passed"),
        ],
    }]
    assert "expected 'open' to be 'locked'" in messages(entries)["locks"]
    assert messages(entries)["swings"] == "the hinge is missing"
    assert messages(entries)["opens"] == ""


@pytest.mark.parametrize(
    ("text", "diagnostic"),
    [
        (LOCK_TEST, "Cannot find module './lock.js'"),
        (MISSING_PACKAGE_TEST, "Cannot find package 'no-such-hinge-package'"),
    ],
)
def test_the_reporter_writes_a_load_error_and_no_case_for_a_file_importing_a_missing_module(
    project, tmp_path, text, diagnostic,
):
    entries = run_vitest(project, "src/lock.test.js", tmp_path, {"src/lock.test.js": text})

    assert [entry["path"] for entry in entries] == ["src/lock.test.js"]
    assert entries[0]["cases"] == []
    assert entries[0]["load_error"].startswith(diagnostic)


def test_a_body_failure_between_hooks_that_pass_is_a_body_failure(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: PASSING_HOOKS_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("door", "locks", "failed", "body"),
        case("door", "opens", "passed"),
    ]


def test_every_failing_hook_marks_its_cases_as_failed_in_a_hook(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: SUITE_HOOKS_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("before all", "one", "failed", "hook"),
        case("after all", "two", "failed", "hook"),
        case("after each", "three", "failed", "hook"),
        case("second hook", "four", "failed", "hook"),
        case("slow hook", "five", "failed", "hook"),
    ]
    assert messages(entries)["one"] == "beforeAll broke"
    assert messages(entries)["two"] == "afterAll broke"
    assert messages(entries)["three"].endswith("\nafterEach broke")


def test_a_failing_before_all_at_the_top_of_the_file_is_a_hook_failure_not_a_load_error(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: FILE_HOOK_TEST})

    assert without_messages(entries) == [
        {"path": TARGET, "load_error": None, "cases": [case("", "one", "failed", "hook")]},
    ]


def test_a_failure_outside_the_test_body_and_outside_a_hook_has_an_unknown_phase(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: LIFECYCLE_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("cleanup", "one", "failed", "unknown"),
        case("late cleanup", "two", "failed", "unknown"),
        case("around before", "three", "failed", "unknown"),
        case("around after", "four", "failed", "unknown"),
        case("", "five", "failed", "unknown"),
        case("", "six", "failed", "body"),
    ]
    assert messages(entries)["one"] == "the cleanup broke"
    assert messages(entries)["five"] == "the finished callback broke"


def test_a_failure_in_a_file_that_defines_fixtures_has_an_unknown_phase(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: FIXTURES_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("", "setup", "failed", "unknown"),
        case("", "teardown", "failed", "unknown"),
        case("", "body with a fixture", "failed", "unknown"),
        case("", "body beside fixtures", "failed", "unknown"),
    ]


def test_a_failure_under_a_fixture_defined_in_an_imported_file_has_an_unknown_phase(project, tmp_path):
    entries = run_vitest(
        project, TARGET, tmp_path, {TARGET: IMPORTED_FIXTURE_TEST, "src/shared-fixtures.js": SHARED_FIXTURES},
    )

    assert without_messages(entries)[0]["cases"] == [case("", "enters", "failed", "unknown")]
    assert messages(entries)["enters"] == "the shared fixture broke"


@pytest.mark.parametrize(
    "text",
    [FIXTURE_ON_A_CHAINED_TEST, FIXTURE_FROM_OVERRIDE, FIXTURE_FROM_SCOPED],
    ids=["chained", "override", "scoped"],
)
def test_a_fixture_defined_through_any_test_api_gives_an_unknown_phase(project, tmp_path, text):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: text})

    assert [(entry["name"], entry["outcome"], entry["phase"]) for entry in entries[0]["cases"]] == [
        ("enters", "failed", "unknown"),
    ]


def test_a_body_failure_beside_any_other_failure_has_an_unknown_phase(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: MIXED_FAILURES_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("body and cleanup", "one", "failed", "unknown"),
        case("retried", "two", "failed", "unknown"),
        case("cleanup first", "three", "failed", "unknown"),
        case("body twice", "four", "failed", "body"),
    ]


def test_an_aggregate_error_from_the_body_is_counted_the_way_vitest_records_it(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: AGGREGATE_ERRORS_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("empty aggregate and cleanup", "one", "failed", "unknown"),
        case("", "two", "failed", "body"),
    ]


def test_a_test_that_runs_out_of_time_is_a_timeout(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: TIMEOUT_TEST})

    assert without_messages(entries)[0]["cases"] == [case("", "waits", "failed", "timeout")]


def test_a_worker_killed_at_top_level_is_reported_as_unknown_failures_not_a_load_error(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: KILLED_TEST})

    assert [entry["path"] for entry in entries] == [TARGET]
    assert entries[0]["load_error"] is None
    assert without_messages(entries)[0]["cases"] == [
        case("", TARGET, "failed", "unknown"),
        case("", "unhandled error", "failed", "unknown"),
    ]


def test_an_error_thrown_while_the_file_loads_is_an_unknown_failure_not_a_load_error(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: THROWING_TEST})

    assert without_messages(entries) == [
        {"path": TARGET, "load_error": None, "cases": [case("", TARGET, "failed", "unknown")]},
    ]
    assert messages(entries)[TARGET] == "thrown while loading"


def test_an_unhandled_error_beside_a_passing_case_is_an_unknown_failure(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: LEAKING_TEST})

    assert without_messages(entries)[0]["cases"] == [
        case("", "leaks", "passed"),
        case("", "unhandled error", "failed", "unknown"),
    ]
    assert messages(entries)["unhandled error"] == "leaked"


def test_the_file_filter_also_runs_a_neighbour_and_each_case_is_reported_under_its_own_file(project, tmp_path):
    entries = run_vitest(project, TARGET, tmp_path, {TARGET: DOOR_TEST, NEIGHBOUR: ALWAYS_FAILING_TEST})

    by_path = {entry["path"]: entry["cases"] for entry in without_messages(entries)}
    assert by_path == {
        TARGET: [case("door", "opens", "passed")],
        NEIGHBOUR: [case("", "drops", "failed", "body")],
    }


@pytest.mark.parametrize(("version", "phase"), [("3.2.4", "unknown"), ("6.0.0", "unknown"), ("5.1.2", "body")])
def test_a_failure_under_a_version_that_was_not_recorded_has_an_unknown_phase(tmp_path, version, phase):
    script = FAKE_RUN % {"reporter": json.dumps(REPORTER.as_uri()), "version": json.dumps(version)}

    subprocess.run(["node", "--input-type=module", "-e", script], cwd=str(tmp_path), check=True)

    assert json.loads((tmp_path / "report.json").read_text()) == {"files": [{
        "path": TARGET,
        "load_error": None,
        "cases": [{**case("door", "opens", "failed", phase), "classname": "", "message": "still shut"}],
    }]}


def test_the_vitest_preset_runs_the_snapshots_own_vitest_with_studios_reporter():
    runner = resolve("web", {"files": ["src/*.test.js"], "preset": "vitest"})

    assert runner["unusable"] is None
    assert runner["report"] == "studio-phases"
    assert red_on_base.snapshot_tool(runner) == "node_modules/.bin/vitest"
    assert red_on_base.runner_command(runner, TARGET, Path("/scratch/report.xml")) == [
        "node_modules/.bin/vitest", "run", TARGET, f"--reporter={REPORTER}", "--outputFile=/scratch/report.xml",
    ]


def test_the_reporter_ships_in_an_installed_studio(tmp_path):
    installed = copy_engine(tmp_path / "engine")

    assert (installed / "replay_reporters" / "vitest.mjs").read_text() == REPORTER.read_text()
    assert (installed / "replay_reporters" / "vitest_runner.mjs").read_text() == REPORTER_RUNNER.read_text()


def test_the_runner_marks_nothing_when_it_cannot_watch_fixture_registration(tmp_path):
    package = tmp_path / "node_modules" / "vitest"
    package.mkdir(parents=True)
    (package / "package.json").write_text('{"name": "vitest", "type": "module", "exports": "./index.js"}')
    (package / "index.js").write_text(VITEST_WITHOUT_A_FIXTURE_REGISTRY)
    shutil.copy2(REPORTER_RUNNER, tmp_path / "vitest_runner.mjs")

    completed = subprocess.run(
        ["node", "--input-type=module", "-e", RUN_A_FAILING_TASK], cwd=str(tmp_path), capture_output=True, text=True,
    )

    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == {"thrown": "still shut", "meta": {}}


def web_unit(root: Path, files: dict | None = None):
    project_files = {
        name: (PROJECTS / REPLAYED_VERSION / name).read_text() for name in ("package.json", "package-lock.json")
    }
    return unit_with_config(root, GATE_HEAD + WEB_TABLE, {**project_files, "src/door.js": DOOR_SHUT, **(files or {})})


def test_a_test_that_fails_in_its_body_on_base_is_red(tmp_path):
    unit = web_unit(tmp_path)
    unit.write("src/door.js", DOOR_OPEN)
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] is None
    assert result["verdict"] == "red"
    assert entry["red"] == ["door::opens"]
    assert entry["red_on_load"] == []
    assert entry["cases"] == [{"classname": "door", "name": "opens", "outcome": "red"}]


def test_a_test_importing_a_module_the_unit_adds_is_red_on_load(tmp_path):
    unit = web_unit(tmp_path)
    unit.write("src/lock.js", LOCK)
    unit.write("src/lock.test.js", LOCK_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] is None
    assert result["verdict"] == "red"
    assert entry["red"] == []
    assert entry["red_on_load"] == [{"classname": "", "name": "locks"}]
    assert entry["load_failure"]["phase"] == "load"
    assert entry["load_failure"]["diagnostic"].startswith("Cannot find module './lock.js'")


def test_a_worker_killed_at_top_level_on_base_is_a_base_error_not_red_on_load(tmp_path):
    unit = web_unit(tmp_path)
    unit.write("src/door.js", DOOR_OPEN)
    unit.write(TARGET, KILLED_UNLESS_READY_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == f"base-error: unknown in {TARGET}; unknown in unhandled error"
    assert entry["red_on_load"] == []
    assert entry["red"] == []
    assert entry["load_failure"] is None


@pytest.mark.parametrize("hook", ["beforeAll", "beforeEach"])
def test_a_hook_that_fails_on_base_is_a_base_error_not_red(tmp_path, hook):
    unit = web_unit(tmp_path)
    unit.write("src/door.js", DOOR_OPEN)
    unit.write(TARGET, HOOK_TEST % {"hook": hook})
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == "base-error: hook in door::opens"
    assert entry["red"] == []


def test_a_cleanup_that_fails_on_base_under_an_empty_test_is_a_base_error_not_red(tmp_path):
    unit = web_unit(tmp_path)
    unit.write("src/door.js", DOOR_OPEN)
    unit.write(TARGET, CLEANUP_NEEDS_THE_DOOR_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == "base-error: unknown in opens"
    assert entry["red"] == []


@pytest.mark.parametrize("neighbour", [ALWAYS_FAILING_TEST, LEAKING_TEST, KILLED_TEST], ids=["body", "leak", "killed"])
def test_a_neighbour_whose_path_contains_the_targets_contributes_no_case(tmp_path, neighbour):
    unit = web_unit(tmp_path, {NEIGHBOUR: neighbour})
    unit.write("src/door.js", DOOR_OPEN)
    unit.write(TARGET, DOOR_TEST)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["path"] == TARGET
    assert entry["reason"] is None
    assert entry["cases"] == [{"classname": "door", "name": "opens", "outcome": "red"}]
    assert result["verdict"] == "red"
