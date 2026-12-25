import json
import os
import shutil
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

import red_on_base
from impl_loop import STUDIO_ROOT
from pinned_engine_support import copy_engine
from test_red_on_base import only_file
from test_replay_runner_tables import GATE_HEAD, resolve, unit_with_config

PROJECTS = Path(__file__).resolve().parent / "fixtures" / "playwright_projects"
RECORDED_VERSIONS = ("1.57.0", "1.62.0", "1.66.1")
RECORDED_VERSION = RECORDED_VERSIONS[0]
VERSION_FILES = ("package.json", "package-lock.json")
INSTALLED = {}
SHARED_FILES = ("playwright.config.js", "server.mjs")
REPORTER = STUDIO_ROOT / "replay_reporters" / "playwright.mjs"
TARGET = "e2e/door.spec.js"
NEIGHBOUR = "nested/e2e/door.spec.js"
NOT_INSTALLED = "no-runner: playwright is not installed in the snapshot"
E2E_TABLE = (
    "[gate.replay.e2e]\n"
    'files = ["e2e/*.spec.js"]\n'
    'preset = "playwright"\n'
    'setup = [["npm", "ci"]]\n'
)

OLD_PAGE = """<!doctype html>
<title>A door</title>
<main data-testid="door">A door</main>
"""
NEW_PAGE = """<!doctype html>
<title>A door</title>
<main data-testid="door">A door</main>
<button data-testid="new-element">Knock</button>
"""
OUTCOMES_SPEC = """import { expect, test } from '@playwright/test'

test.describe('door', () => {
  test('opens', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByTestId('door')).toBeVisible()
  })
  test('is labelled', async ({ page }) => {
    await page.goto('/')
    expect(await page.title()).toBe('A locked door')
  })
  test('shows the new element', async ({ page }) => {
    await page.goto('/')
    await expect(page.getByTestId('new-element')).toBeVisible()
  })
  test('has a handle to click', async ({ page }) => {
    await page.goto('/')
    await page.getByTestId('handle').click({ timeout: 500 })
  })
  test('waits too long', async () => {
    test.setTimeout(500)
    await new Promise(resolve => setTimeout(resolve, 5000))
  })
  test.skip('creaks', async () => {})
  test.fail('stays shut', async () => {
    expect(1).toBe(2)
  })
  test.describe('hinge', () => {
    test.beforeEach(async () => {
      throw new Error('the hinge is missing')
    })
    test('swings', async () => {})
    test.fail('sticks', async () => {
      expect(1).toBe(2)
    })
  })
})
"""
NEW_ELEMENT_SPEC = """import { expect, test } from '@playwright/test'

test('shows the new element', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId('new-element')).toBeVisible()
})
"""
ORIGINS_SPEC = """import { expect, test as base } from '@playwright/test'

const wait = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds))

async function checkedAbove () {
  await wait(10)
  expect(1).toBe(2)
}

base.describe('setup throws later', () => {
  base.beforeEach(() => {
    setTimeout(() => {
      throw new Error('the setup broke later')
    }, 50)
  })
  base('waits', async () => {
    await wait(300)
  })
})

base.describe('setup asserts later', () => {
  base.beforeEach(() => {
    wait(50).then(() => {
      expect(1).toBe(2)
    })
  })
  base('waits', async () => {
    await wait(300)
  })
})

base.describe('hook below the test', () => {
  base('waits', async () => {
    await wait(300)
  })
  base.beforeEach(() => {
    wait(50).then(() => {
      expect(1).toBe(2)
    })
  })
})

base.describe('helper below the test', () => {
  base('waits', async () => {
    await wait(300)
  })
  async function later () {
    await wait(50)
    expect(1).toBe(2)
  }
  base.beforeEach(() => {
    later()
  })
})

base.describe('setup starts a helper below the test', () => {
  base.beforeEach(() => {
    startSetup()
  })
  base('waits', async () => {
    await wait(300)
  })
  function startSetup () {
    wait(50).then(() => {
      expect(1).toBe(2)
    })
  }
})

const withDoor = base.extend({
  door: async ({}, use) => {
    wait(50).then(() => {
      expect(1).toBe(2)
    })
    await use('door')
  },
})

withDoor.describe('fixture asserts later', () => {
  withDoor('waits', async ({ door }) => {
    await wait(300)
  })
})

base.describe('body', () => {
  base('throws', async () => {
    throw new Error('thrown by the test')
  })
  base('asserts after waiting', async () => {
    await wait(20)
    expect(1).toBe(2)
  })
  base('asserts in a helper it awaits', async () => {
    await wait(10)
    await checkedAbove()
  })
  base('asserts in a step', async () => {
    await base.step('inner', async () => {
      await wait(10)
      expect(1).toBe(2)
    })
  })
  base('is a named function', async function named () {
    expect(1).toBe(2)
  })
})
"""
LATE_SETUP_SPEC = """import { expect, test } from '@playwright/test'

test.beforeEach(async ({ page }) => {
  await page.goto('/')
  page.getByTestId('new-element').count().then(found => {
    expect(found).toBe(1)
  })
})

test('waits', async () => {
  await new Promise(resolve => setTimeout(resolve, 500))
})
"""
NO_TEST_SPEC = "import { test } from '@playwright/test'\n\nexport const registered = typeof test\n"
HELPER = "export const newElement = 'new-element'\n"
HELPER_SPEC = """import { expect, test } from '@playwright/test'
import { newElement } from './helper.js'

test('shows the new element', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByTestId(newElement)).toBeVisible()
})
"""
LOG_A_START = """#!/bin/sh
echo "started $0" >> "$REPLAY_LOG"
"""
FAKE_RUN = """import Reporter from %(reporter)s

const scenario = JSON.parse(process.env.SCENARIO)
const reporter = new Reporter()
const root = { type: 'root', title: '' }
const project = { type: 'project', title: scenario.project, parent: root }
const file = { type: 'file', title: 'e2e/door.spec.js', parent: project }
const anonymous = { type: 'describe', title: '', parent: file }
const door = { type: 'describe', title: 'door', parent: anonymous }
const hinge = { type: 'describe', title: 'hinge', parent: door }
const located = (step, file) => ({
  ...step,
  location: step.location ? { ...step.location, file } : undefined,
  steps: step.steps.map(child => located(child, file)),
})
const tests = scenario.tests.map(test => {
  const file = `${process.cwd()}/${test.file}`
  const insideTheTest = `${file}:${test.line + 1}:3`
  return {
    title: test.title,
    parent: test.nested ? hinge : door,
    location: { file, line: test.line, column: test.column },
    expectedStatus: test.expected,
    results: test.results.map(result => ({
      ...result,
      errors: result.errors.map(error => ({
        ...error,
        stack: (error.stack ?? `${error.message}\n    at ${insideTheTest}`)
          .replaceAll('FILE', file)
          .replaceAll('CWD', process.cwd()),
      })),
      steps: result.steps.map(step => located(step, file)),
    })),
  }
})
root.allTests = () => tests
for (const message of scenario.early_errors) {
  reporter.onError({ message })
}
if (scenario.version !== null) {
  reporter.onBegin({ version: scenario.version }, root)
}
for (const message of scenario.errors) {
  reporter.onError({ message })
}
await reporter.onEnd({ status: 'failed' })
"""

ASSERTION = "Error: expect(received).toBe(expected)"
EXPECT_TIMEOUT = "Error: expect(locator).toBeVisible() failed\n\nTimeout: 1000ms\nError: element(s) not found"
POLL_TIMEOUT = "Error: Timeout 1000ms exceeded while waiting on the predicate"
ACTION_TIMEOUT = "TimeoutError: locator.click: Timeout 500ms exceeded.\nCall log:\n  - waiting for getByTestId('handle')"
WRAPPED_ACTION_TIMEOUT = "Error: the handle never came\nlocator.click: Timeout 500ms exceeded."


def step(
    title: str, category: str, error: str | None = None, steps: list | None = None, line: int | None = None,
) -> dict:
    entry = {"title": title, "category": category, "steps": steps or []}
    if error is not None:
        entry["error"] = {"message": error}
    if line is not None:
        entry["location"] = {"line": line, "column": 3}
    return entry


def thrown_at(message: str, *frames: str) -> dict:
    return {"message": message, "stack": message + "".join(f"\n    at {frame}" for frame in frames)}


def before_hooks(*steps: dict) -> dict:
    return step("Before Hooks", "hook", steps=list(steps))


def after_hooks(*steps: dict) -> dict:
    return step("After Hooks", "hook", steps=list(steps))


def result(status: str, errors: list, steps: list) -> dict:
    return {
        "status": status,
        "errors": [{"message": error} if isinstance(error, str) else error for error in errors],
        "steps": steps,
    }


def body_failure(message: str = ASSERTION, category: str = "expect") -> dict:
    return result("failed", [message], [before_hooks(), step("the failing step", category, message), after_hooks()])


def broken_before_each() -> dict:
    message = "Error: the hinge is missing"
    return result("failed", [message], [before_hooks(step("beforeEach hook", "hook", message)), after_hooks()])


def fake_test(
    results: list, expected: str = "passed", title: str = "opens", nested: bool = False, file: str = TARGET,
    line: int = 10, column: int = 1, declared: list | None = None,
) -> dict:
    return {
        "title": title, "expected": expected, "results": results, "nested": nested, "file": file, "line": line,
        "column": column,
        "declared": [f"test('{title}', async () => {{", "", "", "", "})"] if declared is None else declared,
    }


def write_sources(root: Path, tests: list) -> None:
    lines_of = {}
    for test in tests:
        for offset, text in enumerate(test["declared"]):
            lines_of.setdefault(test["file"], {})[test["line"] + offset] = text
    for file, declared in lines_of.items():
        text = [declared.get(number, "") for number in range(1, max(declared) + 1)]
        (root / file).parent.mkdir(parents=True, exist_ok=True)
        (root / file).write_text("\n".join(text) + "\n")


def fake_run(
    tmp_path: Path, tests: list, version: str | None = RECORDED_VERSION, project: str = "chromium",
    errors: list | None = None, early_errors: list | None = None, report: bool = True,
) -> subprocess.CompletedProcess:
    scenario = {
        "tests": tests, "version": version, "project": project, "errors": errors or [],
        "early_errors": early_errors or [],
    }
    write_sources(tmp_path, tests)
    if not (tmp_path / "node_modules").exists():
        (tmp_path / "node_modules").symlink_to(INSTALLED[RECORDED_VERSION] / "node_modules")
    environment = {name: value for name, value in os.environ.items() if name != "STUDIO_REPLAY_REPORT"}
    environment["SCENARIO"] = json.dumps(scenario)
    if report:
        environment["STUDIO_REPLAY_REPORT"] = str(tmp_path / "report.json")
    script = FAKE_RUN % {"reporter": json.dumps(REPORTER.as_uri())}
    return subprocess.run(
        ["node", "--input-type=module", "-e", script], cwd=str(tmp_path), env=environment, capture_output=True,
        text=True,
    )


def fake_report(tmp_path: Path, tests: list, **options) -> dict:
    completed = fake_run(tmp_path, tests, **options)
    assert completed.returncode == 0, completed.stderr
    return json.loads((tmp_path / "report.json").read_text())


def fake_case(tmp_path: Path, test: dict, **options) -> dict:
    document = fake_report(tmp_path, [test], **options)
    assert [entry["path"] for entry in document["files"]] == [TARGET]
    assert document["files"][0]["load_error"] is None
    (only_case,) = document["files"][0]["cases"]
    return only_case


def case(classname: str, name: str, outcome: str, phase: str | None = None) -> dict:
    return {"classname": classname, "name": name, "outcome": outcome, "phase": phase}


def without_messages(entries: list) -> list:
    return [
        {**entry, "cases": [{name: value for name, value in case.items() if name != "message"} for case in entry["cases"]]}
        for entry in entries
    ]


def messages(entries: list) -> dict:
    return {case["name"]: case["message"] for entry in entries for case in entry["cases"]}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


@pytest.fixture(scope="module", autouse=True)
def fixture_environment():
    with pytest.MonkeyPatch.context() as environment:
        environment.setenv("npm_config_audit", "false")
        environment.delenv("npm_config_http_proxy", raising=False)
        environment.delenv("NPM_CONFIG_HTTP_PROXY", raising=False)
        environment.setenv("STUDIO_FIXTURE_PORT", str(free_port()))
        environment.delenv("STUDIO_FIXTURE_BROWSERS", raising=False)
        environment.delenv("STUDIO_FIXTURE_SERVER_LOG", raising=False)
        yield


def project_files(version: str) -> dict:
    files = {name: PROJECTS / version / name for name in VERSION_FILES}
    files.update({name: PROJECTS / name for name in SHARED_FILES})
    return files


def installed_project(tmp_path_factory, version: str) -> Path:
    destination = tmp_path_factory.mktemp("playwright") / "project"
    destination.mkdir()
    for name, source in project_files(version).items():
        shutil.copy2(source, destination / name)
    subprocess.run(["npm", "ci"], cwd=str(destination), check=True, capture_output=True, text=True)
    (destination / "index.html").write_text(OLD_PAGE)
    return destination


@pytest.fixture(scope="module", autouse=True)
def projects(tmp_path_factory) -> dict:
    for version in RECORDED_VERSIONS:
        INSTALLED[version] = installed_project(tmp_path_factory, version)
    return INSTALLED


@pytest.fixture(params=RECORDED_VERSIONS)
def project(request, projects) -> Path:
    return projects[request.param]


@pytest.fixture
def two_browser_project(projects) -> Path:
    return projects[RECORDED_VERSION]


def run_playwright(project: Path, target: str, tmp_path: Path, files: dict, browsers: str = "chromium") -> dict:
    for path, text in files.items():
        (project / path).parent.mkdir(parents=True, exist_ok=True)
        (project / path).write_text(text)
    report = tmp_path / "report.json"
    runner = resolve("e2e", {"files": ["e2e/*.spec.js"], "preset": "playwright"})
    try:
        subprocess.run(
            red_on_base.runner_command(runner, target, report), cwd=str(project), capture_output=True, text=True,
            env={**os.environ, "STUDIO_FIXTURE_BROWSERS": browsers},
        )
        return json.loads(report.read_text())
    finally:
        for path in files:
            (project / path).unlink()


def test_the_fixture_installs_the_recorded_version_of_playwright(project):
    installed = json.loads((project / "node_modules" / "@playwright" / "test" / "package.json").read_text())["version"]
    wanted = json.loads((project / "package.json").read_text())["devDependencies"]["@playwright/test"]

    assert installed == wanted
    assert installed in RECORDED_VERSIONS


def test_the_reporter_writes_file_phase_and_outcome_for_each_kind_of_result(project, tmp_path):
    document = run_playwright(project, TARGET, tmp_path, {TARGET: OUTCOMES_SPEC})

    assert document["errors"] == []
    assert without_messages(document["files"]) == [{
        "path": TARGET,
        "load_error": None,
        "cases": [
            case("door", "opens [chromium]", "passed"),
            case("door", "is labelled [chromium]", "failed", "body"),
            case("door", "shows the new element [chromium]", "failed", "body"),
            case("door", "has a handle to click [chromium]", "failed", "timeout"),
            case("door", "waits too long [chromium]", "failed", "timeout"),
            case("door", "creaks [chromium]", "skipped"),
            case("door", "stays shut [chromium]", "passed"),
            case("door > hinge", "swings [chromium]", "failed", "hook"),
            case("door > hinge", "sticks [chromium]", "failed", "hook"),
        ],
    }]
    assert "the hinge is missing" in messages(document["files"])["swings [chromium]"]
    assert "toBeVisible" in messages(document["files"])["shows the new element [chromium]"]
    assert messages(document["files"])["opens [chromium]"] == ""


def test_a_failure_is_a_body_failure_only_when_it_came_from_inside_the_test(project, tmp_path):
    document = run_playwright(project, TARGET, tmp_path, {TARGET: ORIGINS_SPEC})

    assert document["errors"] == []
    assert without_messages(document["files"])[0]["cases"] == [
        case("setup throws later", "waits [chromium]", "failed", "unknown"),
        case("setup asserts later", "waits [chromium]", "failed", "unknown"),
        case("hook below the test", "waits [chromium]", "failed", "unknown"),
        case("helper below the test", "waits [chromium]", "failed", "unknown"),
        case("setup starts a helper below the test", "waits [chromium]", "failed", "unknown"),
        case("fixture asserts later", "waits [chromium]", "failed", "unknown"),
        case("body", "throws [chromium]", "failed", "body"),
        case("body", "asserts after waiting [chromium]", "failed", "body"),
        case("body", "asserts in a helper it awaits [chromium]", "failed", "body"),
        case("body", "asserts in a step [chromium]", "failed", "body"),
        case("body", "is a named function [chromium]", "failed", "body"),
    ]


def test_two_browser_projects_give_one_case_each_with_distinct_identities(two_browser_project, tmp_path):
    document = run_playwright(two_browser_project, TARGET, tmp_path, {TARGET: NEW_ELEMENT_SPEC}, browsers="chromium,firefox")

    assert without_messages(document["files"]) == [{
        "path": TARGET,
        "load_error": None,
        "cases": [
            case("", "shows the new element [chromium]", "failed", "body"),
            case("", "shows the new element [firefox]", "failed", "body"),
        ],
    }]


def test_the_file_filter_also_runs_a_neighbour_and_each_case_is_reported_under_its_own_file(project, tmp_path):
    document = run_playwright(project, TARGET, tmp_path, {TARGET: NO_TEST_SPEC, NEIGHBOUR: NEW_ELEMENT_SPEC})

    assert without_messages(document["files"]) == [{
        "path": NEIGHBOUR,
        "load_error": None,
        "cases": [case("", "shows the new element [chromium]", "failed", "body")],
    }]


def test_a_spec_that_cannot_load_is_a_run_error_and_never_a_load_error(project, tmp_path):
    document = run_playwright(project, TARGET, tmp_path, {TARGET: HELPER_SPEC})

    assert all(entry["load_error"] is None for entry in document["files"])
    assert [entry for entry in document["files"] if entry["path"] == TARGET] == []
    assert any("Cannot find module" in error for error in document["errors"])


@pytest.mark.parametrize(
    ("failed", "phase"),
    [
        (body_failure(), "body"),
        (body_failure(EXPECT_TIMEOUT), "body"),
        (body_failure(POLL_TIMEOUT), "body"),
        (result("failed", ["Error: thrown by the test"], [before_hooks(), after_hooks()]), "body"),
        (body_failure(ACTION_TIMEOUT, "pw:api"), "timeout"),
        (result("failed", [ACTION_TIMEOUT], [before_hooks(), after_hooks()]), "timeout"),
        (
            result("failed", [WRAPPED_ACTION_TIMEOUT], [
                before_hooks(),
                step("open the door", "test.step", steps=[step("locator.click", "pw:api", WRAPPED_ACTION_TIMEOUT)]),
                after_hooks(),
            ]),
            "timeout",
        ),
        (result("timedOut", ["Test timeout of 500ms exceeded."], [before_hooks(), after_hooks()]), "timeout"),
        (
            result("failed", ["Error: the hinge is missing"], [
                before_hooks(step("beforeEach hook", "hook", "Error: the hinge is missing")), after_hooks(),
            ]),
            "hook",
        ),
        (
            result("failed", [ASSERTION, "Error: the teardown broke"], [
                before_hooks(),
                step("expect.toBe", "expect", ASSERTION),
                after_hooks(step("fixture: door", "fixture", "Error: the teardown broke")),
            ]),
            "hook",
        ),
        (
            result("failed", ["Error: the worker cleanup broke"], [
                before_hooks(), after_hooks(), step("Worker Cleanup", "hook", "Error: the worker cleanup broke"),
            ]),
            "hook",
        ),
        (
            result("failed", ["Error: the fixture broke"], [
                before_hooks(), step("fixture: door", "fixture", "Error: the fixture broke"), after_hooks(),
            ]),
            "hook",
        ),
        (result("failed", [thrown_at(ASSERTION, "checked (FILE:3:5)", "FILE:11:3")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "async FILE:11:3")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "file://FILE:11:3")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "Timeout._onTimeout (FILE:11:3)")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "FILE:10:27")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "FILE:14:1")], [before_hooks(), after_hooks()]), "body"),
        (result("failed", [thrown_at(ASSERTION, "FILE:10:13")], [before_hooks(), after_hooks()]), "unknown"),
        (result("failed", [thrown_at(ASSERTION, "FILE:14:2")], [before_hooks(), after_hooks()]), "unknown"),
        (result("failed", [thrown_at(ASSERTION, "FILE:5:3")], [before_hooks(), after_hooks()]), "unknown"),
        (result("failed", [thrown_at(ASSERTION, "FILE:15:5")], [before_hooks(), after_hooks()]), "unknown"),
        (result("failed", [thrown_at(ASSERTION, "FILE:11:3", "startSetup (FILE:16:3)")], [before_hooks(), after_hooks()]), "unknown"),
        (
            result("failed", [thrown_at(ASSERTION, "CWD/e2e/helpers.js:11:3")], [before_hooks(), after_hooks()]),
            "unknown",
        ),
        (result("failed", [thrown_at(ASSERTION)], [before_hooks(), after_hooks()]), "unknown"),
        (
            result("failed", [ASSERTION, thrown_at("Error: the setup broke later", "FILE:5:3")], [
                before_hooks(), after_hooks(),
            ]),
            "unknown",
        ),
        (result("failed", [ASSERTION], [step("expect.toBe", "expect", ASSERTION)]), "unknown"),
        (result("failed", [ASSERTION], [step("Before Hooks", "test.step"), after_hooks()]), "unknown"),
        (result("failed", [], [before_hooks(), after_hooks()]), "unknown"),
        (result("interrupted", [ASSERTION], [before_hooks(), after_hooks()]), "unknown"),
    ],
    ids=[
        "assertion", "expect-timeout", "poll-timeout", "thrown", "action-timeout-step", "action-timeout-error",
        "action-timeout-nested", "test-timeout", "before-each", "body-and-teardown", "worker-cleanup",
        "fixture-at-the-top", "helper-awaited-by-the-test", "async-frame", "frame-as-a-file-url",
        "timer-started-by-the-test", "first-character-of-the-function", "last-character-of-the-function",
        "thrown-in-the-title", "thrown-past-the-function", "thrown-above-the-test", "thrown-below-the-test",
        "called-from-below-the-test", "outermost-frame-in-another-file", "no-frames", "one-error-from-elsewhere",
        "no-hook-steps", "before-hooks-of-another-category", "no-error", "interrupted",
    ],
)
def test_a_failure_is_a_body_failure_only_when_every_step_around_the_body_is_clean(tmp_path, failed, phase):
    written = fake_case(tmp_path, fake_test([failed]))

    assert (written["classname"], written["name"], written["outcome"]) == ("door", "opens [chromium]", "failed")
    assert written["phase"] == phase


@pytest.mark.parametrize(
    ("column", "declared", "phase"),
    [
        (1, ["test('opens', async () => {", "", "})"], "body"),
        (5, ["test('opens', async () => {", "", "})"], "body"),
        (6, ["test.fail('opens', async () => {", "", "})"], "body"),
        (1, ["test(`opens`, async () => {", "", "})"], "body"),
        (1, ["test(", "  'opens',", "  async () => {},", ")"], "unknown"),
        (1, ["test('opens', { tag: '@slow' }, async function named () {", "", "})"], "body"),
        (3, ["test('opens', async () => {", "", "})"], "unknown"),
        (1, ["const unrelated = 1", "", ""], "unknown"),
        (1, [""], "unknown"),
        (1, ["test('closes', async () => {", "", "})"], "unknown"),
        (1, ["test(`opens ${1}`, async () => {", "", "})"], "unknown"),
        (1, ["test(title, async () => {", "", "})"], "unknown"),
        (1, ["test('opens', body)", "", ""], "unknown"),
    ],
    ids=[
        "at-the-callee", "after-the-callee", "at-the-property", "template-title", "function-on-another-line",
        "named-function-with-details", "inside-the-callee", "no-call-on-the-line", "past-the-end-of-the-file",
        "another-title", "title-with-a-value", "title-in-a-variable", "function-in-a-variable",
    ],
)
def test_a_failure_is_a_body_failure_only_when_the_tests_own_function_is_found(tmp_path, column, declared, phase):
    written = fake_case(tmp_path, fake_test([body_failure()], column=column, declared=declared))

    assert (written["outcome"], written["phase"]) == ("failed", phase)


@pytest.mark.parametrize(
    ("version", "phase"),
    [("1.57.0", "body"), ("1.57.3", "body"), ("1.62.0", "body"), ("1.66.1", "body"), ("1.56.1", "unknown"),
     ("1.58.0", "unknown"), ("1.67.0", "unknown"), ("2.57.0", "unknown"), ("1.5", "unknown")],
)
def test_a_failure_under_a_version_that_was_not_recorded_has_an_unknown_phase(tmp_path, version, phase):
    written = fake_case(tmp_path, fake_test([body_failure()]), version=version)

    assert written == {**case("door", "opens [chromium]", "failed", phase), "message": ASSERTION}


@pytest.mark.parametrize(
    ("results", "expected", "outcome", "phase"),
    [
        ([result("passed", [], [])], "passed", "passed", None),
        ([result("skipped", [], [])], "skipped", "skipped", None),
        ([body_failure()], "failed", "passed", None),
        ([broken_before_each()], "failed", "failed", "hook"),
        ([result("failed", [ASSERTION], [after_hooks()])], "failed", "failed", "unknown"),
        ([result("passed", [], [before_hooks(), after_hooks()])], "failed", "failed", "unknown"),
        ([result("skipped", [], [])], "passed", "failed", "unknown"),
        ([], "passed", "failed", "unknown"),
        ([body_failure(), result("passed", [], [])], "passed", "passed", None),
        ([result("passed", [], []), body_failure()], "passed", "failed", "body"),
    ],
    ids=[
        "passed", "skipped", "failed-as-expected", "expected-to-fail-and-a-hook-failed",
        "expected-to-fail-and-the-phase-is-unknown", "passed-against-expectation", "did-not-run", "no-result",
        "last-result-passed", "last-result-failed",
    ],
)
def test_the_outcome_compares_the_last_result_with_what_the_test_expected(tmp_path, results, expected, outcome, phase):
    written = fake_case(tmp_path, fake_test(results, expected=expected))

    assert (written["outcome"], written["phase"]) == (outcome, phase)
    assert written["message"] if outcome == "failed" else written["message"] == ""


def test_cases_are_grouped_by_their_own_file_and_named_with_their_suites_and_project(tmp_path):
    document = fake_report(tmp_path, [
        fake_test([result("passed", [], [])], title="opens"),
        fake_test([result("passed", [], [])], title="drops", file=NEIGHBOUR),
        fake_test([result("passed", [], [])], title="swings", nested=True),
    ], project="firefox")

    assert without_messages(document["files"]) == [
        {"path": TARGET, "load_error": None, "cases": [
            case("door", "opens [firefox]", "passed"), case("door > hinge", "swings [firefox]", "passed"),
        ]},
        {"path": NEIGHBOUR, "load_error": None, "cases": [case("door", "drops [firefox]", "passed")]},
    ]


def test_a_config_without_a_named_project_leaves_the_name_alone(tmp_path):
    written = fake_case(tmp_path, fake_test([result("passed", [], [])]), project="")

    assert written["name"] == "opens"


def test_run_errors_are_written_without_colour_codes_whether_or_not_the_run_began(tmp_path):
    started = fake_report(tmp_path, [], errors=["\u001b[31mError: the worker died\u001b[39m"])
    never_started = fake_report(
        tmp_path, [fake_test([result("passed", [], [])])], version=None,
        early_errors=["Error: http://127.0.0.1:4173 is already used"],
    )

    assert started == {"files": [], "errors": ["Error: the worker died"]}
    assert never_started == {"files": [], "errors": ["Error: http://127.0.0.1:4173 is already used"]}


def test_the_reporter_fails_without_a_report_path(tmp_path):
    completed = fake_run(tmp_path, [], report=False)

    assert completed.returncode != 0
    assert "the Studio replay reporter needs STUDIO_REPLAY_REPORT=<path>" in completed.stderr
    assert not (tmp_path / "report.json").exists()


def test_the_playwright_preset_runs_the_snapshots_own_playwright_with_studios_reporter():
    runner = resolve("e2e", {"files": ["e2e/*.spec.js"], "preset": "playwright"})

    assert runner["unusable"] is None
    assert runner["report"] == "studio-phases"
    assert red_on_base.snapshot_tool(runner) == "node_modules/.bin/playwright"
    assert red_on_base.runner_command(runner, TARGET, Path("/scratch/report.xml")) == [
        "env", "CI=1", "STUDIO_REPLAY_REPORT=/scratch/report.xml", "node_modules/.bin/playwright",
        "test", TARGET, f"--reporter={REPORTER}", "--retries=0",
    ]


def test_the_reporter_ships_in_an_installed_studio(tmp_path):
    installed = copy_engine(tmp_path / "engine")

    assert (installed / "replay_reporters" / "playwright.mjs").read_text() == REPORTER.read_text()


def e2e_unit(root: Path, monkeypatch, files: dict | None = None):
    monkeypatch.setenv("STUDIO_FIXTURE_SERVER_LOG", str(root / "server.log"))
    fixture_files = {name: source.read_text() for name, source in project_files(RECORDED_VERSION).items()}
    return unit_with_config(root, GATE_HEAD + E2E_TABLE, {**fixture_files, "index.html": OLD_PAGE, **(files or {})})


def served_from(root: Path) -> list[Path]:
    lines = (root / "server.log").read_text().splitlines()
    roots = []
    for line in lines:
        directory = Path(json.loads(line)["served_from"])
        if directory not in roots:
            roots.append(directory)
    return roots


def test_a_spec_for_an_element_the_unit_adds_is_red_on_base_and_each_page_came_from_its_snapshot(tmp_path, monkeypatch):
    unit = e2e_unit(tmp_path, monkeypatch)
    unit.write("index.html", NEW_PAGE)
    unit.write(TARGET, NEW_ELEMENT_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["reason"] is None
    assert result["verdict"] == "red"
    assert entry["red"] == ["shows the new element [chromium]"]
    assert entry["red_on_load"] == []
    assert entry["cases"] == [{"classname": "", "name": "shows the new element [chromium]", "outcome": "red"}]
    pin_snapshot, base_snapshot = served_from(tmp_path)
    assert pin_snapshot != base_snapshot
    for snapshot in (pin_snapshot, base_snapshot):
        assert snapshot.name == "tree"
        assert snapshot.parent.name.startswith("studio-replay-")
        assert snapshot.parent.parent == unit.scratch.resolve()
        assert snapshot != unit.repo.resolve()


def test_a_setup_failure_that_arrives_while_the_test_waits_is_a_base_error_not_red(tmp_path, monkeypatch):
    unit = e2e_unit(tmp_path, monkeypatch)
    unit.write("index.html", NEW_PAGE)
    unit.write(TARGET, LATE_SETUP_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] != "red"
    assert entry["reason"] == "base-error: unknown in waits [chromium]"
    assert entry["red"] == []


def test_two_browser_projects_are_two_red_cases(tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_FIXTURE_BROWSERS", "chromium,firefox")
    unit = e2e_unit(tmp_path, monkeypatch)
    unit.write("index.html", NEW_PAGE)
    unit.write(TARGET, NEW_ELEMENT_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["cases"] == [
        {"classname": "", "name": "shows the new element [chromium]", "outcome": "red"},
        {"classname": "", "name": "shows the new element [firefox]", "outcome": "red"},
    ]


def test_a_target_that_registers_no_test_beside_a_matching_neighbour_is_held_not_red(tmp_path, monkeypatch):
    unit = e2e_unit(tmp_path, monkeypatch, {NEIGHBOUR: NEW_ELEMENT_SPEC})
    unit.write("index.html", NEW_PAGE)
    unit.write(TARGET, NO_TEST_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert entry["path"] == TARGET
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == "control-not-green: at the pin, no case ran"
    assert entry["red"] == []
    assert served_from(tmp_path) != []


class BusyPort(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"another server")

    def log_message(self, *arguments):
        return


def test_a_server_already_on_the_port_holds_the_file_and_names_the_failed_start(tmp_path, monkeypatch):
    port = int(os.environ["STUDIO_FIXTURE_PORT"])
    unit = e2e_unit(tmp_path, monkeypatch)
    unit.write("index.html", NEW_PAGE)
    unit.write(TARGET, NEW_ELEMENT_SPEC)
    unit.commit("writer: demo")
    other_server = ThreadingHTTPServer(("127.0.0.1", port), BusyPort)
    threading.Thread(target=other_server.serve_forever, daemon=True).start()

    try:
        result = unit.replay()
    finally:
        other_server.shutdown()
        other_server.server_close()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"].startswith("control-not-green: at the pin, run error (")
    assert f"http://127.0.0.1:{port} is already used" in entry["reason"]
    assert entry["red"] == []
    assert not (tmp_path / "server.log").exists()


def test_a_spec_that_cannot_load_on_base_is_held_not_red_on_load(tmp_path, monkeypatch):
    unit = e2e_unit(tmp_path, monkeypatch)
    unit.write("index.html", NEW_PAGE)
    unit.write("e2e/helper.js", HELPER)
    unit.write(TARGET, HELPER_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"].startswith("base-error: run error (")
    assert "Cannot find module" in entry["reason"]
    assert entry["red_on_load"] == []
    assert entry["red"] == []
    assert entry["load_failure"] is None


def test_a_snapshot_without_playwright_is_no_runner_and_starts_no_command_with_one_installed_globally(tmp_path, monkeypatch):
    log = tmp_path / "replay.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    global_bin = tmp_path / "global" / "bin"
    global_bin.mkdir(parents=True)
    for name in ("playwright", "npx"):
        (global_bin / name).write_text(LOG_A_START)
        (global_bin / name).chmod(0o755)
    monkeypatch.setenv("npm_config_prefix", str(tmp_path / "global"))
    monkeypatch.setenv("PATH", f"{global_bin}{os.pathsep}{os.environ['PATH']}")
    assert shutil.which("playwright") == str(global_bin / "playwright")
    started = []
    run_until = red_on_base._run_until

    def recording_run_until(argv, *arguments):
        started.append(argv)
        return run_until(argv, *arguments)

    monkeypatch.setattr(red_on_base, "_run_until", recording_run_until)
    table = E2E_TABLE.replace('setup = [["npm", "ci"]]\n', "")
    unit = unit_with_config(tmp_path, GATE_HEAD + table)
    unit.write(TARGET, NEW_ELEMENT_SPEC)
    unit.commit("writer: demo")

    result = unit.replay()

    entry = only_file(result)
    assert result["verdict"] == "not-assessed"
    assert entry["reason"] == NOT_INSTALLED
    assert started == []
    assert not log.exists()
