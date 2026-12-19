import subprocess
import sys
from pathlib import Path

import red_on_base
from config_loading import tomllib
from impl_loop import STUDIO_ROOT

LIVE = STUDIO_ROOT / "tests" / "live"
GATE_CONFIG = STUDIO_ROOT / ".studio" / "implementation_loop.toml"


def live_probes() -> list[Path]:
    probes = sorted(LIVE.glob("*.py"))
    assert probes, "studio/tests/live/ holds no probe"
    return probes


def collect(*paths: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", *paths, "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=STUDIO_ROOT, capture_output=True, text=True,
    )


def test_the_normal_run_collects_nothing_from_the_live_folder():
    live_probes()

    result = collect("tests/")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "tests/live/" not in result.stdout


def test_the_base_replay_does_not_recognize_a_live_probe():
    with open(GATE_CONFIG, "rb") as handle:
        runners, test_files = red_on_base.parse_replay_tables(tomllib.load(handle))
    config = {"runners": runners, "test_files": test_files}

    for probe in live_probes():
        path = probe.relative_to(STUDIO_ROOT.parent).as_posix()
        assert red_on_base.recognize(path, config) is None, path


def test_a_live_probe_named_by_hand_is_collected():
    for probe in live_probes():
        relative = probe.relative_to(STUDIO_ROOT).as_posix()

        result = collect(relative)

        assert result.returncode == 0, result.stdout + result.stderr
        assert f"{relative}::" in result.stdout
