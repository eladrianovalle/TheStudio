import json

import pytest

from pinned_engine_support import LIVE_PROOFS, SECTION_CHECKS, live_proof_problems


COMMIT = "0123456789abcdef0123456789abcdef01234567"


def _sample() -> dict:
    return {
        "schema": 1,
        "u1": {
            "candidate_commit": COMMIT,
            "recorded_on": "2026-12-10",
            "claude_code_version": "2.1.0 (Claude Code)",
            "engine_commit": COMMIT,
            "attempt_record": ".studio/output/impl_loop/live_u1/attempt-0a1b2c3d-0000-4000-8000-000000000000.json",
            "checks": {name: True for name in SECTION_CHECKS["u1"]},
        },
        "u2": {
            "candidate_commit": COMMIT,
            "recorded_on": "2026-12-11",
            "claude_code_version": "2.1.0 (Claude Code)",
            "command_form": "bang-line",
            "checks": {name: True for name in SECTION_CHECKS["u2"]},
        },
        "u3": {
            "candidate_commit": COMMIT,
            "recorded_on": "2026-12-11",
            "claude_code_version": "2.1.0 (Claude Code)",
            "checks": {name: True for name in SECTION_CHECKS["u3"]},
        },
    }


def test_committed_live_proofs_pass_the_validator():
    if not LIVE_PROOFS.exists():
        pytest.skip("no live proof record has been committed yet")
    document = json.loads(LIVE_PROOFS.read_text(encoding="utf-8"))
    assert live_proof_problems(document) == []


def test_a_complete_sample_passes():
    sample = _sample()

    assert set(sample) == {"schema", *SECTION_CHECKS}
    assert live_proof_problems(sample) == []


@pytest.mark.parametrize("name, edit, expected", [
    ("false check", lambda d: d["u1"]["checks"].update(writer_probe_denied=False),
     "u1.checks.writer_probe_denied is not true"),
    ("missing check", lambda d: d["u2"]["checks"].pop("literal_arguments"),
     "u2.checks.literal_arguments is missing"),
    ("false u3 check", lambda d: d["u3"]["checks"].update(hook_runs_in_entered_worktree=False),
     "u3.checks.hook_runs_in_entered_worktree is not true"),
    ("missing u3 check", lambda d: d["u3"]["checks"].pop("forge_writer_runs_no_studio_hook"),
     "u3.checks.forge_writer_runs_no_studio_hook is missing"),
    ("u3 without a version", lambda d: d["u3"].pop("claude_code_version"),
     "u3.claude_code_version is missing"),
    ("absolute path", lambda d: d["u1"].update(claude_code_version="2.1.0 at /Users/someone/bin/claude"),
     "absolute or home-relative path"),
    ("home-relative path", lambda d: d["u2"].update(command_form="fallback", note="~/repo"),
     "absolute or home-relative path"),
    ("absolute attempt record", lambda d: d["u1"].update(attempt_record="/tmp/x/attempt.json"),
     "u1.attempt_record is not under .studio/output/impl_loop/"),
    ("short commit", lambda d: d["u1"].update(candidate_commit="abc123"),
     "u1.candidate_commit is not a 40-hex commit"),
    ("bad date", lambda d: d["u2"].update(recorded_on="2026-13-40"),
     "u2.recorded_on is not an ISO date"),
    ("wrong schema", lambda d: d.update(schema=2), "schema is not 1"),
    ("noninteger schema", lambda d: d.update(schema=1.0), "schema is not 1"),
    ("false extra check", lambda d: d["u1"]["checks"].update(extra=False), "u1.checks.extra is not true"),
    ("UNC path", lambda d: d["u1"].update(note=r"\\server\share"), "absolute or home-relative path"),
    ("home variable", lambda d: d["u1"].update(note="${HOME}/repo"), "absolute or home-relative path"),
    ("unknown command form", lambda d: d["u2"].update(command_form="inline"),
     "u2.command_form is neither bang-line nor fallback"),
    ("nonstring command form", lambda d: d["u2"].update(command_form=[]),
     "u2.command_form is neither bang-line nor fallback"),
])
def test_the_validator_rejects_a_broken_record(name, edit, expected):
    document = _sample()
    edit(document)
    problems = live_proof_problems(document)
    assert any(expected in problem for problem in problems), problems
