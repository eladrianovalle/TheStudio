from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import finish_check

STUDIO_DIR = Path(finish_check.__file__).resolve().parent
REPO_ROOT = STUDIO_DIR.parent
MODULE_PATH = STUDIO_DIR / "finish_check.py"

STDLIB_IMPORTS = {"hashlib", "json", "os", "stat", "subprocess", "sys", "tempfile", "time"}

MARKER_NAME = re.compile(r"[0-9a-f]{64}\.fired")

HOSTILE_SESSION_IDS = [
    "../../x",
    "/etc/passwd",
    "a/b",
    "..",
    "\\..\\x",
    "nul\x00byte",
    "z" * 4096,
]
HOSTILE_IDS = ["dotdot-slash", "absolute", "subdir", "dotdot", "backslash", "nul", "4kb"]

SENTINEL_BYTES = b"planted by test_finish_check; the hook must never touch this\n"


def _held_open_with(paragraph: str) -> dict:
    return {"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": paragraph}}


HELD_OPEN = _held_open_with(finish_check.DEFAULT_REASON)


def _run_hook(payload, *, tmpdir, script=None, cwd=None) -> subprocess.CompletedProcess:
    if isinstance(payload, dict):
        payload = json.dumps(payload)
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    env = dict(os.environ)
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = str(tmpdir)
    return subprocess.run(
        [sys.executable, str(script or MODULE_PATH)],
        input=payload,
        capture_output=True,
        env=env,
        cwd=str(cwd or tmpdir),
    )


MARKER_DIR_NAME = "studio-finish-check-%d" % os.getuid()


def _expected_marker(tmpdir, session_id: str) -> Path:
    digest = hashlib.sha256(session_id.encode("utf-8", "replace")).hexdigest()
    return Path(tmpdir) / MARKER_DIR_NAME / ("%s.fired" % digest)


def _raw_marker_path(marker_dir, session_id: str) -> str:
    return os.path.join(str(marker_dir), "%s.fired" % session_id)


def _plant_sentinel(marker_dir, session_id: str, inside: Path):
    raw = _raw_marker_path(marker_dir, session_id)
    boundary = str(inside)
    try:
        if os.path.commonpath([os.path.abspath(raw), boundary]) != boundary:
            return None
        os.makedirs(os.path.dirname(raw), exist_ok=True)
        with open(raw, "wb") as handle:
            handle.write(SENTINEL_BYTES)
    except (OSError, ValueError):
        return None
    return Path(raw)


def _files_under(root) -> set:
    return {path for path in Path(root).rglob("*") if path.is_file()}


def _git_status() -> str:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "status", "--porcelain"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.skip("git is not available, so repository cleanliness cannot be checked")
    return result.stdout


def _repo_files() -> list[Path]:
    result = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
        capture_output=True, text=True,
    )
    if result.returncode != 0:
        pytest.skip("git is not available, so the repository cannot be enumerated")
    return [REPO_ROOT / name for name in result.stdout.split("\0") if name]


def _imported_roots(path: Path) -> set:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                roots.add(node.module.split(".")[0])
    return roots


@pytest.fixture
def hook_tmp(tmp_path):
    temp_root = tmp_path / "outer" / "inner" / "tempdir"
    temp_root.mkdir(parents=True)
    return temp_root


@pytest.fixture
def installed_module(tmp_path):
    source_dir = tmp_path / "install" / ".studio" / "source"
    source_dir.mkdir(parents=True)
    copy = source_dir / "finish_check.py"
    shutil.copy2(MODULE_PATH, copy)
    return copy


@pytest.fixture(autouse=True)
def repository_stays_clean():
    before = _git_status()
    yield
    assert _git_status() == before, "a test changed the repository working tree"
    assert not (REPO_ROOT / "finish-check.txt").exists()


def test_the_hook_imports_only_these_standard_library_modules():
    assert _imported_roots(MODULE_PATH) == STDLIB_IMPORTS


def test_the_hook_imports_no_studio_module():
    studio_modules = {path.stem for path in STUDIO_DIR.glob("*.py")}
    studio_packages = {
        entry.name for entry in STUDIO_DIR.iterdir() if (entry / "__init__.py").exists()
    }
    assert _imported_roots(MODULE_PATH) & (studio_modules | studio_packages) == set()


@pytest.mark.parametrize(
    "stop_hook_active",
    [False, "true", 1, "false"],
    ids=["false", "string-true", "one", "string-false"],
)
def test_the_first_stop_is_blocked_and_the_second_is_allowed(stop_hook_active, hook_tmp):
    payload = {"session_id": "ordinary-session", "stop_hook_active": stop_hook_active}
    marker = _expected_marker(hook_tmp, "ordinary-session")

    blocked = _run_hook(payload, tmpdir=hook_tmp)
    assert blocked.returncode == 0
    assert blocked.stderr == b""
    lines = blocked.stdout.decode("utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == HELD_OPEN
    assert marker.exists()

    allowed = _run_hook(payload, tmpdir=hook_tmp)
    assert allowed.returncode == 0
    assert allowed.stdout == b""
    assert allowed.stderr == b""
    assert not marker.exists()


def test_stop_hook_active_allows_the_stop_and_clears_the_marker(hook_tmp):
    marker = _expected_marker(hook_tmp, "retry-session")
    blocked = _run_hook({"session_id": "retry-session"}, tmpdir=hook_tmp)
    assert json.loads(blocked.stdout.decode("utf-8")) == HELD_OPEN
    assert marker.exists()

    allowed = _run_hook(
        {"session_id": "retry-session", "stop_hook_active": True}, tmpdir=hook_tmp
    )
    assert allowed.returncode == 0
    assert allowed.stdout == b""
    assert not marker.exists()


def test_stop_hook_active_alone_prints_nothing_without_a_marker(hook_tmp):
    marker = _expected_marker(hook_tmp, "field-only-session")
    allowed = _run_hook(
        {"session_id": "field-only-session", "stop_hook_active": True}, tmpdir=hook_tmp
    )
    assert allowed.returncode == 0
    assert allowed.stdout == b""
    assert allowed.stderr == b""
    assert not marker.exists()


def test_a_second_session_is_blocked_even_while_another_marker_is_fresh(hook_tmp):
    first = _run_hook({"session_id": "session-one"}, tmpdir=hook_tmp)
    second = _run_hook({"session_id": "session-two"}, tmpdir=hook_tmp)
    assert json.loads(first.stdout.decode("utf-8")) == HELD_OPEN
    assert json.loads(second.stdout.decode("utf-8")) == HELD_OPEN
    assert _expected_marker(hook_tmp, "session-one").exists()
    assert _expected_marker(hook_tmp, "session-two").exists()


SHORT_MESSAGE_CHARS = 600


@pytest.mark.parametrize(
    "message",
    ["", "Done.", "x" * (SHORT_MESSAGE_CHARS - 1), "é" * (SHORT_MESSAGE_CHARS - 1)],
    ids=["empty", "one-word", "one-under-the-cutoff", "one-under-the-cutoff-non-ascii"],
)
def test_a_short_final_message_is_allowed_without_a_block(message, hook_tmp):
    payload = {"session_id": "short-session", "last_assistant_message": message}
    result = _run_hook(payload, tmpdir=hook_tmp)
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""
    assert not _expected_marker(hook_tmp, "short-session").exists()


@pytest.mark.parametrize("character", ["x", "é"], ids=["ascii", "non-ascii"])
def test_a_final_message_at_the_cutoff_is_blocked(character, hook_tmp):
    payload = {"session_id": "long-session", "last_assistant_message": character * SHORT_MESSAGE_CHARS}
    result = _run_hook(payload, tmpdir=hook_tmp)
    assert json.loads(result.stdout.decode("utf-8")) == HELD_OPEN
    assert _expected_marker(hook_tmp, "long-session").exists()


@pytest.mark.parametrize(
    "payload",
    [
        {"session_id": "odd-session"},
        {"session_id": "odd-session", "last_assistant_message": None},
        {"session_id": "odd-session", "last_assistant_message": ["Done."]},
        {"session_id": "odd-session", "last_assistant_message": 5},
    ],
    ids=["missing", "null", "list", "number"],
)
def test_a_final_message_that_is_not_a_string_still_blocks(payload, hook_tmp):
    result = _run_hook(payload, tmpdir=hook_tmp)
    assert result.returncode == 0
    assert result.stderr == b""
    assert json.loads(result.stdout.decode("utf-8")) == HELD_OPEN


@pytest.mark.parametrize(
    "raw",
    ["", "not json", "[]", '"x"', "3"],
    ids=["empty", "not-json", "json-list", "json-string", "json-number"],
)
def test_unusable_stdin_still_blocks_cleanly(raw, hook_tmp):
    result = _run_hook(raw, tmpdir=hook_tmp)
    assert result.returncode == 0
    assert result.stderr == b""
    assert json.loads(result.stdout.decode("utf-8")) == HELD_OPEN


def test_eight_kilobytes_of_binary_noise_exits_zero(hook_tmp):
    noise = bytes(range(256)) * 32
    assert len(noise) == 8192
    result = _run_hook(noise, tmpdir=hook_tmp)
    assert result.returncode == 0
    assert result.stderr == b""


def test_an_exception_raised_inside_main_still_exits_zero(hook_tmp, tmp_path):
    script = tmp_path / "forced_failure.py"
    script.write_text(
        "import sys\n"
        "sys.path.insert(0, %r)\n" % str(STUDIO_DIR)
        + "import finish_check\n"
        "def explode(session_id):\n"
        "    raise RuntimeError('forced failure inside main')\n"
        "finish_check.marker_path = explode\n"
        "finish_check.run()\n",
        encoding="utf-8",
    )
    result = _run_hook({"session_id": "boom"}, tmpdir=hook_tmp, script=script)
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""


@pytest.mark.parametrize("session_id", HOSTILE_SESSION_IDS, ids=HOSTILE_IDS)
def test_every_marker_is_a_direct_child_of_one_directory(session_id):
    path = finish_check.marker_path(session_id)
    parent, name = os.path.split(path)
    assert parent == finish_check.MARKER_DIR
    assert MARKER_NAME.fullmatch(name)


def test_the_hook_survives_a_platform_without_the_posix_names(hook_tmp):
    driver = (
        "import os, runpy, sys;"
        " del os.getuid; del os.O_NOFOLLOW;"
        " runpy.run_path(%r, run_name='__main__')" % str(MODULE_PATH)
    )
    env = dict(os.environ)
    for name in ("TMPDIR", "TEMP", "TMP"):
        env[name] = str(hook_tmp)

    result = subprocess.run(
        [sys.executable, "-c", driver],
        input=b'{"session_id": "no-posix-names"}',
        capture_output=True,
        env=env,
        cwd=str(hook_tmp),
    )

    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == b""


def test_a_symlink_left_at_the_marker_path_is_not_written_through(hook_tmp, tmp_path):
    marker_dir = hook_tmp / MARKER_DIR_NAME
    marker_dir.mkdir(mode=0o700)
    target = tmp_path / "file-the-attacker-wants-created"
    _expected_marker(hook_tmp, "symlinked-session").symlink_to(target)

    result = _run_hook({"session_id": "symlinked-session"}, tmpdir=hook_tmp)

    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == b""
    assert not target.exists()


@pytest.mark.parametrize("mode", [0o755, 0o777])
def test_a_marker_directory_open_to_others_is_not_trusted(hook_tmp, mode):
    marker_dir = hook_tmp / MARKER_DIR_NAME
    marker_dir.mkdir()
    marker_dir.chmod(mode)
    planted = _expected_marker(hook_tmp, "planted-session")
    planted.write_text(str(time.time()))

    result = _run_hook({"session_id": "planted-session"}, tmpdir=hook_tmp)

    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == b""
    assert planted.exists()


def test_a_symlink_at_the_marker_directory_is_not_trusted(hook_tmp, tmp_path):
    elsewhere = tmp_path / "private-looking-directory"
    elsewhere.mkdir(mode=0o700)
    (hook_tmp / MARKER_DIR_NAME).symlink_to(elsewhere)

    result = _run_hook({"session_id": "linked-dir-session"}, tmpdir=hook_tmp)

    assert result.returncode == 0
    assert result.stderr == b""
    assert result.stdout == b""
    assert list(elsewhere.iterdir()) == []


def test_a_stale_dangling_symlink_is_swept(hook_tmp, tmp_path):
    marker_dir = hook_tmp / MARKER_DIR_NAME
    marker_dir.mkdir(mode=0o700)
    link = marker_dir / ("%s.fired" % ("0" * 64))
    link.symlink_to(tmp_path / "does-not-exist")
    old = time.time() - finish_check.MARKER_MAX_AGE_SECONDS - 60
    os.utime(link, (old, old), follow_symlinks=False)

    _run_hook({"session_id": "sweeping-session"}, tmpdir=hook_tmp)

    assert not os.path.lexists(link)


def _block_then_allow_touches_only_the_hashed_marker(session_id, hook_tmp, tmp_path, before):
    blocked = _run_hook({"session_id": session_id}, tmpdir=hook_tmp)
    assert blocked.returncode == 0
    assert json.loads(blocked.stdout.decode("utf-8")) == HELD_OPEN
    assert _files_under(tmp_path) - before == {_expected_marker(hook_tmp, session_id)}

    allowed = _run_hook({"session_id": session_id}, tmpdir=hook_tmp)
    assert allowed.returncode == 0
    assert allowed.stdout == b""
    assert _files_under(tmp_path) == before


@pytest.mark.parametrize(
    "session_id",
    ["../../x", "a/b", "..", "\\..\\x"],
    ids=["dotdot-slash", "subdir", "dotdot", "backslash"],
)
def test_a_hostile_session_id_leaves_a_file_at_its_raw_path_alone(session_id, hook_tmp, tmp_path):
    marker_dir = hook_tmp / MARKER_DIR_NAME
    marker_dir.mkdir(mode=0o700)
    sentinel = _plant_sentinel(marker_dir, session_id, inside=tmp_path)
    assert sentinel is not None
    before = _files_under(tmp_path)

    _block_then_allow_touches_only_the_hashed_marker(session_id, hook_tmp, tmp_path, before)

    assert sentinel.read_bytes() == SENTINEL_BYTES


@pytest.mark.parametrize(
    "session_id",
    ["/etc/passwd", "nul\x00byte", "z" * 4096],
    ids=["absolute", "nul", "4kb"],
)
def test_a_hostile_session_id_creates_nothing_at_its_raw_path(session_id, hook_tmp, tmp_path):
    marker_dir = hook_tmp / MARKER_DIR_NAME
    marker_dir.mkdir(mode=0o700)
    assert _plant_sentinel(marker_dir, session_id, inside=tmp_path) is None
    before = _files_under(tmp_path)

    _block_then_allow_touches_only_the_hashed_marker(session_id, hook_tmp, tmp_path, before)

    assert not os.path.lexists(_raw_marker_path(marker_dir, session_id))


def test_every_marker_resolves_under_the_system_temp_directory():
    system_temp = tempfile.gettempdir()
    path = finish_check.marker_path("any-session")
    assert os.path.commonpath([system_temp, path]) == system_temp


def test_running_the_hook_leaves_the_repository_untouched(hook_tmp):
    _run_hook({"session_id": "repo-cleanliness"}, tmpdir=hook_tmp, cwd=REPO_ROOT)
    _run_hook({"session_id": "repo-cleanliness"}, tmpdir=hook_tmp, cwd=REPO_ROOT)
    assert _files_under(hook_tmp / MARKER_DIR_NAME) == set()


def _reason_printed_by(script, hook_tmp, session_id, cwd) -> str:
    result = _run_hook({"session_id": session_id}, tmpdir=hook_tmp, script=script, cwd=cwd)
    assert result.returncode == 0, result.stderr
    assert result.stderr == b""
    printed = json.loads(result.stdout.decode("utf-8"))
    paragraph = printed["hookSpecificOutput"]["additionalContext"]
    assert printed == _held_open_with(paragraph)
    return paragraph


@pytest.fixture
def unrelated_cwd(tmp_path):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    return elsewhere


def test_a_readable_override_replaces_the_default_paragraph(
    installed_module, hook_tmp, unrelated_cwd
):
    override = installed_module.parents[1] / "finish-check.txt"
    override.write_text("Check the migration notes before you stop.\n", encoding="utf-8")

    reason = _reason_printed_by(installed_module, hook_tmp, "override-present", unrelated_cwd)
    assert reason == "Check the migration notes before you stop.\n"


def test_an_absent_override_falls_back_to_the_default(
    installed_module, hook_tmp, unrelated_cwd
):
    assert not (installed_module.parents[1] / "finish-check.txt").exists()
    reason = _reason_printed_by(installed_module, hook_tmp, "override-absent", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


@pytest.mark.parametrize("content", ["", "   \n\t\n"], ids=["empty", "whitespace"])
def test_an_empty_override_falls_back_to_the_default(
    content, installed_module, hook_tmp, unrelated_cwd
):
    (installed_module.parents[1] / "finish-check.txt").write_text(content, encoding="utf-8")
    reason = _reason_printed_by(installed_module, hook_tmp, "override-empty", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


def test_an_unreadable_override_falls_back_to_the_default(
    installed_module, hook_tmp, unrelated_cwd
):
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pytest.skip("root can read a mode-000 file, so there is nothing to test")
    override = installed_module.parents[1] / "finish-check.txt"
    override.write_text("unreadable paragraph\n", encoding="utf-8")
    override.chmod(0o000)
    try:
        reason = _reason_printed_by(
            installed_module, hook_tmp, "override-unreadable", unrelated_cwd
        )
    finally:
        override.chmod(0o600)
    assert reason == finish_check.DEFAULT_REASON


def test_an_oversized_override_falls_back_to_the_default(
    installed_module, hook_tmp, unrelated_cwd
):
    override = installed_module.parents[1] / "finish-check.txt"
    override.write_text("x" * (finish_check.OVERRIDE_MAX_BYTES + 1), encoding="utf-8")
    reason = _reason_printed_by(installed_module, hook_tmp, "override-oversized", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


def test_an_override_that_is_not_utf8_falls_back_to_the_default(
    installed_module, hook_tmp, unrelated_cwd
):
    override = installed_module.parents[1] / "finish-check.txt"
    override.write_bytes(b"Check the \xff\xfe notes before you stop.\n")
    reason = _reason_printed_by(installed_module, hook_tmp, "override-not-utf8", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


def test_the_override_is_resolved_from_the_module_not_the_working_directory(
    installed_module, hook_tmp, unrelated_cwd
):
    (unrelated_cwd / "finish-check.txt").write_text("decoy paragraph\n", encoding="utf-8")
    reason = _reason_printed_by(installed_module, hook_tmp, "override-decoy", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


def test_creating_the_off_switch_lets_the_next_stop_through_unchecked(
    installed_module, hook_tmp, unrelated_cwd
):
    (installed_module.parents[1] / "finish-check.off").write_text("", encoding="utf-8")
    result = _run_hook(
        {"session_id": "switched-off"}, tmpdir=hook_tmp, script=installed_module, cwd=unrelated_cwd
    )
    assert result.returncode == 0
    assert result.stdout == b""
    assert result.stderr == b""
    assert not _expected_marker(hook_tmp, "switched-off").exists()


def test_an_off_switch_beside_the_working_directory_does_not_count(
    installed_module, hook_tmp, unrelated_cwd
):
    (unrelated_cwd / "finish-check.off").write_text("", encoding="utf-8")
    reason = _reason_printed_by(installed_module, hook_tmp, "off-switch-decoy", unrelated_cwd)
    assert reason == finish_check.DEFAULT_REASON


def test_the_old_hook_file_is_gone():
    assert not (REPO_ROOT / ".claude" / "hooks" / "finish-check.py").exists()


def test_the_hooks_readme_no_longer_says_the_installer_ships_nothing_from_it():
    readme = (REPO_ROOT / ".claude" / "hooks" / "README.md").read_text(encoding="utf-8")
    for stale_claim in (
        "the installer does not ship them",
        "nothing in this directory reaches a consuming repo",
        "does not ship",
        "ships nothing",
    ):
        assert stale_claim not in readme
    assert "studio/finish_check.py" in readme


def test_the_default_paragraph_lives_in_exactly_one_file():
    carriers = set()
    for path in _repo_files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if finish_check.DEFAULT_REASON in text:
            carriers.add(path.relative_to(REPO_ROOT).as_posix())
    assert carriers == {"studio/finish_check.py"}
