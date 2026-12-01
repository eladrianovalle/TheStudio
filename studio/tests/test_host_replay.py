from pathlib import Path
import os
import shutil
import subprocess
import sys

import pytest


NODE = shutil.which("node")
TESTS = Path(__file__).resolve().parent / "host_replay.test.mjs"


@pytest.mark.skipif(NODE is None, reason="portable Forge requires Node")
def test_host_replays_editor():
    result = subprocess.run([NODE, "--test", str(TESTS)], capture_output=True, text=True, timeout=300,
                            env={**os.environ, "STUDIO_FORGE_PYTHON": sys.executable})
    assert result.returncode == 0, result.stdout + result.stderr
