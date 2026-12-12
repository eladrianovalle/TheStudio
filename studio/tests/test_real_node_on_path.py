from __future__ import annotations

import os
import shutil
import subprocess
import sys

import pytest

from conftest import real_node_directory

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("node") is None,
    reason="needs a POSIX sh and node",
)

PRINT_FIRST_PATH_ENTRY = "process.stdout.write(process.env.PATH.split(require('path').delimiter)[0])"


def first_path_entry_node_sees():
    return subprocess.run(
        ["node", "-e", PRINT_FIRST_PATH_ENTRY],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def test_node_run_by_name_keeps_the_path_a_test_gave_it(tmp_path, monkeypatch):
    stubs = tmp_path / "stubs"
    stubs.mkdir()
    monkeypatch.setenv("PATH", f"{stubs}{os.pathsep}{os.environ['PATH']}")
    assert first_path_entry_node_sees() == str(stubs)


def test_a_shim_that_puts_its_own_tools_first_is_seen_through(tmp_path, monkeypatch):
    real = real_node_directory()
    shims = tmp_path / "shims"
    tools = tmp_path / "tools"
    shims.mkdir()
    tools.mkdir()
    shim = shims / "node"
    shim.write_text(f'#!/bin/sh\nPATH="{tools}:$PATH" exec "{real / "node"}" "$@"\n')
    shim.chmod(0o755)
    monkeypatch.setenv("PATH", f"{shims}{os.pathsep}{os.environ['PATH']}")
    assert first_path_entry_node_sees() == str(tools)
    assert real_node_directory() == real
    monkeypatch.setenv("PATH", f"{real_node_directory()}{os.pathsep}{os.environ['PATH']}")
    assert first_path_entry_node_sees() == str(real)
