from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import run_phase
from stats import _parse_usage_log
from tests.conftest import make_prepare_args

SHIPPED_SCOPES = Path(__file__).resolve().parents[1] / "config" / "scopes.toml"


@pytest.fixture
def scoped_root(studio_root, monkeypatch):
    shutil.copyfile(SHIPPED_SCOPES, studio_root / "config" / "scopes.toml")
    clock = [datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)]

    def advancing_clock():
        clock[0] += timedelta(seconds=1)
        return clock[0]

    monkeypatch.setattr(run_phase, "utc_now", advancing_clock)
    return studio_root


def _prepare(root: Path, **overrides) -> Path:
    arguments = {"no_scopes": False, "max_iterations": 3}
    arguments.update(overrides)
    args = make_prepare_args(**arguments)
    run_id = run_phase.prepare_run(args)
    return root / "output" / args.phase / run_id


def _run_meta(run_dir: Path) -> dict:
    return json.loads((run_dir / "run.json").read_text(encoding="utf-8"))


def _run_cli(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["run_phase.py", *argv])
    try:
        run_phase.main()
    except SystemExit as exit_signal:
        return exit_signal.code or 0
    return 0


def test_lite_keeps_only_the_first_scope_with_the_smaller_cap(scoped_root):
    run_dir = _prepare(scoped_root, depth="lite", max_iterations=3)
    meta = _run_meta(run_dir)
    assert meta["depth"] == "lite"
    scopes = meta["scopes"]["scopes"]
    assert [scope["name"] for scope in scopes] == ["alignment"]
    assert scopes[0]["allocated_iterations"] == 2
    assert scopes[0]["debate_mode"] == "all_roles"
    assert meta["scopes"]["total_iterations"] == 2


def test_lite_takes_the_cli_cap_when_it_is_smaller(scoped_root):
    run_dir = _prepare(scoped_root, depth="lite", max_iterations=1)
    scopes = _run_meta(run_dir)["scopes"]["scopes"]
    assert [(scope["name"], scope["allocated_iterations"]) for scope in scopes] == [("alignment", 1)]


def test_omitting_depth_keeps_every_scope_and_records_full(scoped_root):
    args = run_phase.parse_cli_args(["prepare", "--phase", "market", "--text", "An idea"])
    assert args.depth == "full"
    run_dir = _prepare(scoped_root, max_iterations=6)
    meta = _run_meta(run_dir)
    assert meta["depth"] == "full"
    allocations = [(scope["name"], scope["allocated_iterations"]) for scope in meta["scopes"]["scopes"]]
    assert allocations == [("alignment", 2), ("depth", 3), ("polish", 1)]


def test_lite_with_no_scopes_exits_non_zero_naming_both_flags(scoped_root, monkeypatch, capsys):
    exit_code = _run_cli(monkeypatch, [
        "prepare", "--phase", "market", "--text", "An idea", "--depth", "lite", "--no-scopes", "--skip-cleanup",
    ])
    assert exit_code != 0
    error = capsys.readouterr().err
    assert "--depth lite" in error
    assert "--no-scopes" in error
    assert not list((scoped_root / "output").glob("market/run_*"))


def test_lite_requires_a_scopes_configuration(studio_root, monkeypatch, capsys):
    (studio_root / "config" / "scopes.toml").unlink(missing_ok=True)
    exit_code = _run_cli(monkeypatch, [
        "prepare", "--phase", "market", "--text", "An idea", "--depth", "lite", "--skip-cleanup",
    ])
    assert exit_code != 0
    assert "--depth lite needs a scopes configuration" in capsys.readouterr().err
    assert not list((studio_root / "output").glob("market/run_*"))


def test_inject_context_refuses_a_scope_not_in_run_json(scoped_root, monkeypatch, capsys):
    run_dir = _prepare(scoped_root, phase="studio", depth="lite")
    capsys.readouterr()
    exit_code = _run_cli(monkeypatch, [
        "inject-context", "--run-dir", str(run_dir), "--scope", "depth",
        "--role", "design", "--stance", "advocate",
    ])
    assert exit_code != 0
    assert "depth" in capsys.readouterr().err
    assert not (run_dir / "context--design--depth--advocate.md").exists()

    run_phase.inject_context(argparse.Namespace(
        run_dir=run_dir, scope="alignment", role="design", stance="advocate", artifact_root=scoped_root,
    ))
    assert (run_dir / "context--design--alignment--advocate.md").exists()


@pytest.mark.parametrize("phase", ["market", "design", "tech"])
def test_lite_single_discipline_ends_on_contrarian_held_decisions_and_summary(scoped_root, phase):
    instructions = (_prepare(scoped_root, phase=phase, depth="lite") / "instructions.md").read_text()
    assert "Implementer" not in instructions
    assert "implementation.md" not in instructions
    assert "then run implementation" not in instructions
    assert "then implement to pass tests" not in instructions
    assert "integrator.md" not in instructions
    assert "- **Max iterations:** 3" not in instructions
    assert "**Total iteration budget**: 2" in instructions
    loop = instructions.split("## Iteration Loop", 1)[1].split("## Decision Point Protocol", 1)[0]
    assert "closing contrarian" in loop
    assert loop.index("closing contrarian") < loop.index("held-decisions") < loop.index("summary.md")


def test_full_single_discipline_runs_held_decisions_before_the_implementer(scoped_root):
    instructions = (_prepare(scoped_root, phase="tech") / "instructions.md").read_text()
    assert "implementation.md" in instructions
    assert "Implementer" in instructions
    loop = instructions.split("## Iteration Loop", 1)[1].split("**Notes:**", 1)[0]
    assert loop.index("held-decisions") < loop.index("Implementer")


def test_lite_studio_gives_both_integrators_the_s1_files(scoped_root):
    instructions = (_prepare(scoped_root, phase="studio", depth="lite") / "instructions.md").read_text()
    loop = instructions.split("## Iteration Loop", 1)[1].split("## Decision Point Protocol", 1)[0]
    assert "--output advocate--<role>--S1-<nn>.md" in loop
    assert "--output contrarian--<role>--S1-<nn>.md" in loop
    assert "alignment round closes" in loop
    duel = instructions.split("## Integrator Duel", 1)[1]
    inputs = next(line for line in duel.splitlines() if "Give both" in line)
    assert "`integrator-advocate_<n>.md` and `integrator-contrarian_<n>.md` every S1 file" in inputs
    assert "advocate--<role>--S1-" in inputs
    assert "contrarian--<role>--S1-" in inputs
    assert "S2-brief.md" not in instructions
    assert "polish" not in instructions.lower()


def test_full_studio_still_names_the_polish_scope(scoped_root):
    instructions = (_prepare(scoped_root, phase="studio") / "instructions.md").read_text()
    assert "polish" in instructions.lower()
    assert "Lite run" not in instructions


def test_usage_line_carries_depth_as_seventh_field(scoped_root):
    _prepare(scoped_root, depth="lite")
    _prepare(scoped_root)
    lines = (scoped_root / ".studio" / "usage.log").read_text().splitlines()
    fields = [[part.strip() for part in line.split("|")] for line in lines]
    assert [len(parts) for parts in fields] == [7, 7]
    assert [parts[6] for parts in fields] == ["depth=lite", "depth=full"]


def test_usage_parser_counts_lines_with_and_without_depth():
    log_text = (
        "2026-12-01T00:00:00+00:00 | prepare | design | deliverables | roles= | scoped=true\n"
        "2026-12-02T00:00:00+00:00 | prepare | design | deliverables | roles= | scoped=true | depth=lite\n"
    )
    usage = _parse_usage_log(log_text)
    assert usage["total"] == 2
    assert usage["by_phase"] == {"design": 2}
    assert usage["scoped"]["true"] == 2


def test_text_output_reports_the_depth(scoped_root, capsys):
    _prepare(scoped_root, depth="lite")
    assert "- Depth: lite (alignment only; pass --depth full for depth and polish)" in capsys.readouterr().out
    _prepare(scoped_root)
    assert "- Depth: full" in capsys.readouterr().out


def test_json_output_reports_the_depth(scoped_root, capsys):
    _prepare(scoped_root, depth="lite", json=True)
    lite_report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert lite_report["depth"] == "lite"
    _prepare(scoped_root, json=True)
    full_report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert full_report["depth"] == "full"
