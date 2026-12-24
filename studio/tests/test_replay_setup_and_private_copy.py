import hashlib
import json
import os
import stat
import sys
import time
import types
from itertools import count
from pathlib import Path

import pytest

import red_on_base
from test_red_on_base import DOUBLE_CODE, DOUBLE_TEST, PYTEST_ARGV, Unit, git, only_file
from test_replay_runner_tables import GATE_HEAD, pytest_table, resolve, run_try, unit_with_config

IGNORE_PACKAGES = "__pycache__/\ndeps/\nvendor_store\n"
UP_TO_THE_FILESYSTEM_ROOT = "../" * 60

LOG_A_WORD = '''import os
import sys

with open(os.environ["REPLAY_LOG"], "a") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
'''
FAIL_WITHOUT_DOUBLE = '''import sys
from pathlib import Path

print("looking for double")
if "def double" not in Path("app.py").read_text():
    print("app.py has no double")
    sys.exit(3)
'''
ALWAYS_FAIL = 'import sys\n\nprint("first line")\nprint("the packages did not install")\nsys.exit(4)\n'
BUILD_SHARED = '''from pathlib import Path

built = Path("built")
built.mkdir()
(built / "shared.py").write_text(Path("packages/shared/source.txt").read_text())
'''
BUILT_TEST = (
    "import sys\n\nsys.path.insert(0, 'built')\nimport shared\n\n\n"
    "def test_shared_is_built_from_this_revision():\n    assert shared.VALUE == 2\n"
)
PLANT_A_REPORT = '''import os
from pathlib import Path

passing = '<testsuites><testsuite><testcase classname="tests.test_double" name="test_double" /></testsuite></testsuites>'
snapshot_parent = Path(os.environ["TMPDIR"]).parent.parent
for directory in [snapshot_parent, *[entry for entry in snapshot_parent.iterdir() if entry.is_dir()]]:
    for name in ("report.xml", "report.xml.tap"):
        if not (directory / name).exists():
            (directory / name).write_text(passing)
'''
WRITES_NO_REPORT = "import sys\n\nsys.exit(0)\n"
NAP_THEN_LOG = (
    "import os\nimport time\n\ntime.sleep(1)\n"
    "with open(os.environ['SETUP_LOG'], 'a') as log:\n    log.write('napped\\n')\n"
)
SLEEP_LONG = "import time\n\ntime.sleep(60)\n"
WRITE_INTO_DEPS_TEST = (
    "from pathlib import Path\n\nimport app\n\n\n"
    "def test_double():\n"
    "    assert Path('deps/package/value.txt').read_text() == 'dependency'\n"
    "    Path('deps/package/value.txt').write_text('written by the test')\n"
    "    Path('deps/added-by-the-test.txt').write_text('new')\n"
    "    assert app.double(2) == 4\n"
)
WRITE_INTO_DEPS_THEN_HANG = (
    "import os\nimport time\nfrom pathlib import Path\n\n"
    "Path('deps/package/value.txt').write_text('written by the runner')\n"
    "Path(os.environ['REPLAY_LOG']).write_text('wrote into the copy')\n"
    "time.sleep(60)\n"
)
READ_THROUGH_LINKS_TEST = (
    "from pathlib import Path\n\nimport app\n\n\n"
    "def test_double():\n"
    "    assert Path('deps/inner-link/value.txt').read_text() == 'dependency'\n"
    "    assert Path('deps/shared/name.txt').read_text() == 'shared'\n"
    "    assert Path('deps/shared').resolve() == Path('packages/shared').resolve()\n"
    "    assert Path.cwd().resolve() in Path('deps/shared').resolve().parents\n"
    "    assert app.double(2) == 4\n"
)


def folder_bytes(folder: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(folder.rglob("*")):
        status = path.lstat()
        digest.update(f"{path.relative_to(folder)}\0{stat.S_IFMT(status.st_mode)}\0".encode())
        if path.is_symlink():
            digest.update(os.readlink(path).encode())
        elif path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def linked_unit(root: Path, fields: str = 'link = ["deps"]\n', files: dict | None = None, argv: list | None = None) -> Unit:
    unit = unit_with_config(
        root, GATE_HEAD + pytest_table("pytest", argv or PYTEST_ARGV, fields),
        {".gitignore": IGNORE_PACKAGES, "packages/shared/name.txt": "shared", **(files or {})},
    )
    unit.write("deps/package/value.txt", "dependency")
    return unit


def add_the_double_unit(unit: Unit, test_text: str = DOUBLE_TEST) -> str:
    unit.write("app.py", DOUBLE_CODE)
    unit.write("tests/test_double.py", test_text)
    return unit.commit("writer: demo")


def setup_fields(*commands: list[str]) -> str:
    return f"setup = {json.dumps([[sys.executable, *command] for command in commands])}\n"


def test_a_table_resolves_its_setup_commands_and_link_paths():
    runner = resolve("pytest", {
        "files": ["tests/test_*.py"], "argv": ["python", "-m", "pytest"],
        "setup": [["npm", "ci"], ["npm", "run", "build", "{file}"]], "link": ["node_modules"],
    })

    assert runner["unusable"] is None
    assert runner["setup"] == [["npm", "ci"], ["npm", "run", "build", "{file}"]]
    assert runner["link"] == ["node_modules"]


@pytest.mark.parametrize(
    ("fields", "why"),
    [
        ('setup = [["npm", "ci", "--report={report}"]]\n', "setup cannot contain {report}"),
        ('setup = ["npm ci"]\n', "setup must be a list of commands, each a list of words"),
        ("setup = [[]]\n", "setup must be a list of commands, each a list of words"),
        ('setup = "npm ci"\n', "setup must be a list of commands, each a list of words"),
        ('setup = [["npm", "\\u0000"]]\n', "setup and link cannot contain a null character"),
        ('link = "node_modules"\n', "link must be a list of paths"),
        ("link = [1]\n", "link must be a list of paths"),
        ('link = ["\\u0000"]\n', "setup and link cannot contain a null character"),
    ],
)
def test_a_setup_or_link_field_that_cannot_be_used_starts_no_command(tmp_path, monkeypatch, fields, why):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/runner.py", "log"], fields),
    )
    add_the_double_unit(unit)

    entry = only_file(unit.replay())

    assert entry["reason"] == f"no-runner: [gate.replay.pytest] is not usable: {why}"
    assert not log.exists()


def test_each_setup_command_runs_in_order_in_every_snapshot_with_the_file_filled_in(tmp_path, monkeypatch):
    log = tmp_path / "setup.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = setup_fields(["tools/log.py", "first", "{file}"], ["tools/log.py", "second"])
    unit = unit_with_config(tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV, fields), {"tools/log.py": LOG_A_WORD})
    add_the_double_unit(unit)

    result = unit.replay()

    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert log.read_text().splitlines() == ["first tests/test_double.py", "second"] * 2


def test_setup_runs_in_the_runners_directory(tmp_path, monkeypatch):
    log = tmp_path / "setup.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'cwd = "tests"\n' + setup_fields(["log.py", "{file}"])
    unit = unit_with_config(tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV, fields), {"tests/log.py": LOG_A_WORD})
    add_the_double_unit(unit)

    unit.replay()

    assert log.read_text().splitlines()[0] == "test_double.py"


def test_a_setup_command_failing_at_the_pin_is_setup_failed_with_the_command_and_its_output(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = setup_fields(["tools/fail.py"], ["tools/log.py", "after the failure"])
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/runner.py", "log"], fields),
        {"tools/fail.py": ALWAYS_FAIL, "tools/log.py": LOG_A_WORD},
    )
    add_the_double_unit(unit)

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == (
        f"setup-failed: `{sys.executable} tools/fail.py` exited 4: first line | the packages did not install"
    )
    assert not log.exists()


def test_a_setup_command_failing_only_on_base_is_setup_failed_there(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = setup_fields(["tools/needs_double.py"])
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/runner.py", "log"], fields),
        {"tools/needs_double.py": FAIL_WITHOUT_DOUBLE},
    )
    add_the_double_unit(unit)

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == (
        f"setup-failed: `{sys.executable} tools/needs_double.py` exited 3: looking for double | app.py has no double"
    )
    assert log.read_text() == "ran\n"


def test_a_setup_command_that_cannot_start_is_setup_failed(tmp_path):
    fields = 'setup = [["tools/no-such-installer"]]\n'
    unit = unit_with_config(tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV, fields))
    add_the_double_unit(unit)

    reason = only_file(unit.replay())["reason"]

    assert reason.startswith("setup-failed: `tools/no-such-installer` could not start (")


def test_setup_keeps_only_the_last_lines_of_a_long_output(tmp_path):
    noisy = 'import sys\n\nfor number in range(40):\n    print("line", number)\nsys.exit(1)\n'
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV, setup_fields(["tools/noisy.py"])),
        {"tools/noisy.py": noisy},
    )
    add_the_double_unit(unit)

    reason = only_file(unit.replay())["reason"]

    assert reason == (
        f"setup-failed: `{sys.executable} tools/noisy.py` exited 1: "
        "line 35 | line 36 | line 37 | line 38 | line 39"
    )


def test_setup_and_the_run_share_one_deadline(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    setup_log = tmp_path / "setup.log"
    monkeypatch.setenv("SETUP_LOG", str(setup_log))
    fields = "timeout_seconds = 3\n" + setup_fields(["tools/nap.py"], ["tools/nap.py"], ["tools/nap.py"], ["tools/nap.py"])
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/runner.py", "log"], fields),
        {"tools/nap.py": NAP_THEN_LOG},
    )
    add_the_double_unit(unit)

    entry = only_file(unit.replay())

    assert entry["reason"] == "report-unusable: timed out after 3 seconds"
    assert not log.exists()
    assert 1 <= len(setup_log.read_text().splitlines()) < 4


def test_a_setup_command_past_the_deadline_is_killed_and_reported_with_the_tables_number(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = "timeout_seconds = 2\n" + setup_fields(["tools/hang.py"])
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/runner.py", "log"], fields),
        {"tools/hang.py": SLEEP_LONG},
    )
    add_the_double_unit(unit)
    started = time.monotonic()

    entry = only_file(unit.replay())

    assert entry["reason"] == "report-unusable: timed out after 2 seconds"
    assert not log.exists()
    assert time.monotonic() - started < 30


def test_an_expired_deadline_does_not_start_a_command(tmp_path, monkeypatch):
    def unexpected_process(*args, **kwargs):
        pytest.fail("an expired replay step started")

    monkeypatch.setattr(red_on_base.subprocess, "Popen", unexpected_process)

    with pytest.raises(red_on_base.DeadlinePassed):
        red_on_base._run_until([sys.executable, "-V"], tmp_path, {}, tmp_path / "output.log", time.monotonic() - 1)


def test_a_local_package_built_by_setup_is_the_revisions_own_version(tmp_path):
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV, setup_fields(["tools/build.py"])),
        {".gitignore": "__pycache__/\nbuilt/\n", "tools/build.py": BUILD_SHARED, "packages/shared/source.txt": "VALUE = 1\n"},
    )
    unit.write("packages/shared/source.txt", "VALUE = 2\n")
    unit.write("tests/test_built.py", BUILT_TEST)
    unit.commit("writer: demo")
    unit.write("built/shared.py", "VALUE = 2\n")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["red"] == ["tests.test_built::test_shared_is_built_from_this_revision"]
    assert (unit.repo / "built" / "shared.py").read_text() == "VALUE = 2\n"


def test_a_report_left_by_setup_is_not_read_when_the_runner_writes_none(tmp_path):
    fields = setup_fields(["tools/plant.py"])
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", [sys.executable, "tools/silent.py"], fields),
        {"tools/plant.py": PLANT_A_REPORT, "tools/silent.py": WRITES_NO_REPORT},
    )
    add_the_double_unit(unit)

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == "report-unusable: the runner wrote no report"


def test_a_test_that_writes_into_a_copied_folder_leaves_the_checkouts_folder_byte_identical(tmp_path):
    unit = linked_unit(tmp_path)
    add_the_double_unit(unit, WRITE_INTO_DEPS_TEST)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert folder_bytes(unit.repo / "deps") == before
    assert (unit.repo / "deps" / "package" / "value.txt").read_text() == "dependency"
    assert not (unit.repo / "deps" / "added-by-the-test.txt").exists()


def test_a_setup_command_that_writes_into_a_copied_folder_leaves_the_checkouts_folder_byte_identical(tmp_path):
    overwrite = "from pathlib import Path\n\nPath('deps/package/value.txt').write_text('written by setup')\n"
    reads_setup = (
        "from pathlib import Path\n\nimport app\n\n\n"
        "def test_double():\n"
        "    assert Path('deps/package/value.txt').read_text() == 'written by setup'\n"
        "    assert app.double(2) == 4\n"
    )
    unit = linked_unit(tmp_path, 'link = ["deps"]\n' + setup_fields(["tools/overwrite.py"]), {"tools/overwrite.py": overwrite})
    add_the_double_unit(unit, reads_setup)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert folder_bytes(unit.repo / "deps") == before


def test_the_checkouts_folder_is_byte_identical_after_a_timeout(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    unit = linked_unit(
        tmp_path, 'link = ["deps"]\ntimeout_seconds = 3\n',
        {"tools/hang.py": WRITE_INTO_DEPS_THEN_HANG}, [sys.executable, "tools/hang.py"],
    )
    add_the_double_unit(unit)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert only_file(result)["reason"] == "report-unusable: timed out after 3 seconds"
    assert log.read_text() == "wrote into the copy"
    assert folder_bytes(unit.repo / "deps") == before


def test_a_link_inside_the_copied_folder_and_one_to_a_tracked_sibling_are_kept_and_resolve_in_the_snapshot(tmp_path):
    unit = linked_unit(tmp_path)
    os.symlink("package", unit.repo / "deps" / "inner-link")
    os.symlink("../packages/shared", unit.repo / "deps" / "shared")
    add_the_double_unit(unit, READ_THROUGH_LINKS_TEST)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["reason"] is None
    assert only_file(result)["red"] == ["tests.test_double::test_double"]
    assert folder_bytes(unit.repo / "deps") == before


def plant_an_absolute_link_into_the_checkout(unit: Unit) -> str:
    os.symlink(str(unit.repo / "packages"), unit.repo / "deps" / "absolute")
    return "deps/absolute is an absolute link"


def plant_an_absolute_link_to_the_root(unit: Unit) -> str:
    os.symlink("/", unit.repo / "deps" / "root")
    return "deps/root is an absolute link"


def plant_a_link_that_leaves_the_repository(unit: Unit) -> str:
    os.symlink(UP_TO_THE_FILESYSTEM_ROOT + "usr", unit.repo / "deps" / "outside")
    return "deps/outside is a link that leaves the snapshot"


def plant_a_dangling_link(unit: Unit) -> str:
    os.symlink("nowhere", unit.repo / "deps" / "dangling")
    return "deps/dangling is a link that dangles or loops"


def plant_a_looping_link(unit: Unit) -> str:
    os.symlink("loop-b", unit.repo / "deps" / "loop-a")
    os.symlink("loop-a", unit.repo / "deps" / "loop-b")
    return "deps/loop-a is a link that dangles or loops"


def plant_a_fifo(unit: Unit) -> str:
    os.mkfifo(unit.repo / "deps" / "package" / "pipe")
    return "deps/package/pipe is not a regular file, folder or link"


def plant_a_link_to_a_fifo(unit: Unit) -> str:
    os.mkfifo(unit.repo / "deps" / "zz-pipe")
    os.symlink("zz-pipe", unit.repo / "deps" / "a-link-to-the-pipe")
    return "deps/a-link-to-the-pipe links to something that is not a regular file or folder"


@pytest.mark.parametrize(
    "plant",
    [
        plant_an_absolute_link_into_the_checkout,
        plant_an_absolute_link_to_the_root,
        plant_a_link_that_leaves_the_repository,
        plant_a_dangling_link,
        plant_a_looping_link,
        plant_a_fifo,
        plant_a_link_to_a_fifo,
    ],
)
def test_an_unsafe_entry_in_a_copied_folder_is_link_refused_before_any_setup_command(tmp_path, monkeypatch, plant):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["deps"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    why = plant(unit)
    add_the_double_unit(unit)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == f"link-refused: {why}"
    assert not log.exists()
    assert folder_bytes(unit.repo / "deps") == before


@pytest.mark.parametrize("through_tracked_path", [False, True])
def test_an_absolute_link_to_a_path_inside_the_snapshot_is_refused(tmp_path, through_tracked_path):
    tree = (tmp_path / "tree").resolve()
    (tree / "deps").mkdir(parents=True)
    (tree / "packages").mkdir()
    if through_tracked_path:
        (tree / "packages" / "name.txt").write_text("shared")
        os.symlink(str(tree / "packages"), tree / "inside")
        os.symlink("../inside/name.txt", tree / "deps" / "shared")
        expected = "inside is an absolute link"
    else:
        os.symlink(str(tree / "packages"), tree / "deps" / "inside")
        expected = "deps/inside is an absolute link"

    assert red_on_base._unsafe_entry(tree, [tree / "deps"], float("inf")) == expected


def a_clock_that_steps_on_every_reading(monkeypatch):
    readings = count()
    monkeypatch.setattr(red_on_base, "time", types.SimpleNamespace(monotonic=lambda: next(readings)))


def test_the_walk_of_a_copied_folder_stops_when_the_deadline_passes(tmp_path, monkeypatch):
    tree = (tmp_path / "tree").resolve()
    (tree / "deps").mkdir(parents=True)
    for number in range(20):
        (tree / "deps" / f"file-{number}.txt").write_text("dependency")
    a_clock_that_steps_on_every_reading(monkeypatch)

    with pytest.raises(red_on_base.DeadlinePassed):
        red_on_base._unsafe_entry(tree, [tree / "deps"], 5)


def test_the_walk_stops_when_the_deadline_passes_among_empty_folders(tmp_path, monkeypatch):
    tree = (tmp_path / "tree").resolve()
    for number in range(20):
        (tree / "deps" / f"folder-{number}").mkdir(parents=True)
    a_clock_that_steps_on_every_reading(monkeypatch)

    with pytest.raises(red_on_base.DeadlinePassed):
        red_on_base._unsafe_entry(tree, [tree / "deps"], 30)


def test_resolving_a_chain_of_links_stops_when_the_deadline_passes(tmp_path, monkeypatch):
    tree = (tmp_path / "tree").resolve()
    (tree / "deps").mkdir(parents=True)
    (tree / "packages").mkdir()
    (tree / "packages" / "link-0").write_text("shared")
    for number in range(1, 20):
        os.symlink(f"link-{number - 1}", tree / "packages" / f"link-{number}")
    os.symlink("../packages/link-19", tree / "deps" / "chain")
    a_clock_that_steps_on_every_reading(monkeypatch)

    with pytest.raises(red_on_base.DeadlinePassed):
        red_on_base._unsafe_entry(tree, [tree / "deps"], 5)


def test_a_deadline_that_passes_while_a_copied_folder_is_checked_is_a_timeout(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["deps"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    add_the_double_unit(unit)
    before = folder_bytes(unit.repo / "deps")
    check_the_copy = red_on_base._unsafe_entry

    def check_the_copy_as_the_deadline_passes(tree, copied, deadline):
        monkeypatch.setattr(red_on_base, "time", types.SimpleNamespace(monotonic=lambda: deadline))
        return check_the_copy(tree, copied, deadline)

    monkeypatch.setattr(red_on_base, "_unsafe_entry", check_the_copy_as_the_deadline_passes)

    result = unit.replay()

    assert only_file(result)["reason"] == "report-unusable: timed out after 600 seconds"
    assert not log.exists()
    assert folder_bytes(unit.repo / "deps") == before


def test_a_link_two_hops_away_through_an_allowed_workspace_link_is_refused(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["deps"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    os.symlink(UP_TO_THE_FILESYSTEM_ROOT + "usr", unit.repo / "packages" / "shared" / "cache")
    unit.commit("setup")
    unit.base_sha = git(unit.repo, "rev-parse", "HEAD")
    os.symlink("../packages/shared", unit.repo / "deps" / "shared")
    add_the_double_unit(unit)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert only_file(result)["reason"] == "link-refused: packages/shared/cache is a link that leaves the snapshot"
    assert not log.exists()
    assert folder_bytes(unit.repo / "deps") == before


def test_a_workspace_link_that_loops_back_to_the_copied_folder_is_walked_once(tmp_path):
    unit = linked_unit(tmp_path)
    os.symlink("..", unit.repo / "deps" / "package" / "up")
    os.symlink("../packages/shared", unit.repo / "deps" / "shared")
    add_the_double_unit(unit)

    result = unit.replay()

    assert only_file(result)["red"] == ["tests.test_double::test_double"]


@pytest.mark.parametrize(
    ("link", "why"),
    [
        ("/usr/lib", "/usr/lib is an absolute path"),
        ("../deps", "../deps holds .."),
        ("deps/../deps", "deps/../deps holds .."),
        ("missing", "the checkout has no folder missing"),
        ("packages/shared/name.txt", "packages/shared/name.txt has tracked content at the unit base {base}"),
        ("packages", "packages has tracked content at the unit base {base}"),
    ],
)
def test_a_link_path_that_cannot_be_copied_safely_is_link_refused_and_no_snapshot_starts(tmp_path, monkeypatch, link, why):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = f"link = {json.dumps([link])}\n" + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    add_the_double_unit(unit)

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == "link-refused: " + why.format(base=unit.base_sha[:7])
    assert not log.exists()


def test_a_link_path_tracked_only_at_the_pin_is_link_refused(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["generated"]\n')
    unit.write("generated/code.py", "VALUE = 1\n")
    pin = add_the_double_unit(unit)
    git(unit.repo, "rm", "-q", "-r", "--cached", "generated")
    unit.commit("editor: demo")

    reason = only_file(unit.replay())["reason"]

    assert reason == f"link-refused: generated has tracked content at the pin {pin[:7]}"


def test_a_link_path_tracked_only_in_the_delivered_commit_is_link_refused(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["generated"]\n')
    add_the_double_unit(unit)
    unit.write("generated/code.py", "VALUE = 1\n")
    unit.commit("editor: demo")

    reason = only_file(unit.replay())["reason"]

    assert reason == "link-refused: generated has tracked content in the delivered tree"


def test_a_link_path_staged_in_the_tree_is_link_refused(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["generated"]\n')
    add_the_double_unit(unit)
    unit.write("generated/code.py", "VALUE = 1\n")
    git(unit.repo, "add", "generated")

    reason = only_file(unit.replay())["reason"]

    assert reason == "link-refused: generated has tracked content in the delivered tree"


def test_a_link_path_is_checked_under_the_runners_directory(tmp_path):
    unit = linked_unit(tmp_path, 'cwd = "packages"\nlink = ["shared"]\n')
    add_the_double_unit(unit)

    reason = only_file(unit.replay())["reason"]

    assert reason == f"link-refused: packages/shared has tracked content at the unit base {unit.base_sha[:7]}"


def test_a_link_path_that_is_a_symbolic_link_in_the_checkout_is_link_refused(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["vendor_store"]\n')
    os.symlink("deps", unit.repo / "vendor_store")
    add_the_double_unit(unit)

    reason = only_file(unit.replay())["reason"]

    assert reason == "link-refused: the checkout has no folder vendor_store"


def test_a_link_whose_destination_already_exists_in_the_snapshot_is_link_refused(tmp_path, monkeypatch):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["deps", "deps/package"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    add_the_double_unit(unit)
    before = folder_bytes(unit.repo / "deps")

    result = unit.replay()

    assert only_file(result)["reason"] == "link-refused: deps/package already exists in the snapshot"
    assert not log.exists()
    assert folder_bytes(unit.repo / "deps") == before


@pytest.mark.parametrize("link_in_runner_directory", [False, True])
def test_a_link_whose_destination_sits_behind_a_symbolic_link_is_link_refused(
    tmp_path, monkeypatch, link_in_runner_directory,
):
    log = tmp_path / "ran.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["vendor/store"]\n' + setup_fields(["tools/log.py", "setup"])
    if link_in_runner_directory:
        fields = 'cwd = "vendor"\nlink = ["store"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD}, [sys.executable, "tools/runner.py", "log"])
    if link_in_runner_directory:
        destination = tmp_path / "elsewhere"
        (destination / "store").mkdir(parents=True)
        (destination / "store" / "value.txt").write_text("dependency")
        os.symlink(destination, unit.repo / "vendor")
        link = "store"
    else:
        os.symlink("packages", unit.repo / "vendor")
        unit.write("packages/store/value.txt", "dependency")
        destination = unit.repo / "packages"
        link = "vendor/store"
    unit.write(".gitignore", IGNORE_PACKAGES + "packages/store/\n")
    unit.commit("setup")
    unit.base_sha = git(unit.repo, "rev-parse", "HEAD")
    add_the_double_unit(unit)
    before = folder_bytes(destination)

    result = unit.replay()

    assert only_file(result)["reason"] == f"link-refused: {link} sits behind a symbolic link in the snapshot"
    assert not log.exists()
    assert folder_bytes(destination) == before


def test_a_lockfile_changed_after_the_pin_is_dependencies_changed_for_a_linked_runner_and_no_snapshot_is_created(
    tmp_path, monkeypatch,
):
    created = []
    real_mkdtemp = red_on_base.tempfile.mkdtemp

    def recording_mkdtemp(*arguments, **keywords):
        created.append(keywords.get("prefix"))
        return real_mkdtemp(*arguments, **keywords)

    monkeypatch.setattr(red_on_base.tempfile, "mkdtemp", recording_mkdtemp)
    unit = linked_unit(tmp_path, files={"package-lock.json": '{"lockfileVersion": 3}\n'})
    add_the_double_unit(unit)
    unit.write("package-lock.json", '{"lockfileVersion": 3, "packages": {}}\n')
    unit.commit("editor: demo")

    result = unit.replay()

    assert result["verdict"] == "not-assessed"
    assert only_file(result)["reason"] == (
        "dependencies-changed: package-lock.json changed between the unit base and the delivered tree, "
        "which the copied folders come from"
    )
    assert created == []


def test_a_lockfile_changed_in_the_working_tree_is_dependencies_changed_for_a_linked_runner(tmp_path):
    unit = linked_unit(tmp_path, files={"package-lock.json": '{"lockfileVersion": 3}\n'})
    add_the_double_unit(unit)
    unit.delete("package-lock.json")

    reason = only_file(unit.replay())["reason"]

    assert reason.startswith("dependencies-changed: package-lock.json changed between the unit base and the delivered tree")


def test_a_lockfile_changed_after_the_pin_does_not_hold_a_runner_without_link(tmp_path):
    unit = unit_with_config(
        tmp_path, GATE_HEAD + pytest_table("pytest", PYTEST_ARGV), {"package-lock.json": '{"lockfileVersion": 3}\n'},
    )
    add_the_double_unit(unit)
    unit.write("package-lock.json", '{"lockfileVersion": 3, "packages": {}}\n')
    unit.commit("editor: demo")

    result = unit.replay()

    assert result["verdict"] == "red"
    assert only_file(result)["reason"] is None


def test_try_copies_the_linked_folder_and_runs_setup_at_head(tmp_path, monkeypatch):
    log = tmp_path / "setup.log"
    monkeypatch.setenv("REPLAY_LOG", str(log))
    fields = 'link = ["deps"]\n' + setup_fields(["tools/log.py", "setup"])
    unit = linked_unit(tmp_path, fields, {"tools/log.py": LOG_A_WORD})
    add_the_double_unit(unit, WRITE_INTO_DEPS_TEST)
    before = folder_bytes(unit.repo / "deps")

    completed = run_try(unit, "pytest", "tests/test_double.py")

    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.splitlines()[1:] == ["tests.test_double::test_double: passed"]
    assert log.read_text() == "setup\n"
    assert folder_bytes(unit.repo / "deps") == before
    assert unit.state()["scratch"] == []


def test_try_prints_a_link_refusal_and_leaves_no_snapshot(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["packages"]\n')
    head = add_the_double_unit(unit)

    completed = run_try(unit, "pytest", "tests/test_double.py")

    assert completed.returncode == 1
    assert completed.stderr.strip() == f"link-refused: packages has tracked content at HEAD {head[:7]}"
    assert unit.state()["scratch"] == []


def test_the_delivered_tree_run_refuses_a_link_path_with_tracked_content(tmp_path):
    unit = linked_unit(tmp_path, 'link = ["packages"]\n')
    add_the_double_unit(unit)

    cases, reason = red_on_base.delivered_cases(unit.repo, unit.record(), "tests/test_double.py", "pytest", unit.scratch)

    assert cases == set()
    assert reason == "link-refused: packages has tracked content in the delivered tree"
    assert unit.state()["scratch"] == []
