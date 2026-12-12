import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[2]
_WORKFLOW_DIR = _REPO_ROOT / "studio" / "workflows"


class TestReviewerConcernsWiring:
    def test_surfaced_in_return_with_safe_guard(self):
        src = (_REPO_ROOT / "studio/forge_loop.mjs").read_text()
        assert "collectReviewerConcerns" in src
        assert "Array.isArray(editor.unresolved_concerns)" in src
        assert re.search(r"return\s*\{[\s\S]*?reviewerConcerns[\s\S]*?\}", src), (
            "reviewerConcerns must be in the workflow's return object"
        )


class TestWriterEscalationChannel:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_stuck_is_optional_and_required_is_unchanged(self):
        src = self._loop_source()
        handoff = src[src.index("const WRITER_HANDOFF"):src.index("const EDITOR_HANDOFF")]
        assert "stuck:" in handoff, "the writer has no way to report what blocked it"
        top_level_required = re.search(r"required: \[([^\]]*)\]", handoff).group(1)
        declared = re.findall(r"'([^']+)'", top_level_required)
        assert declared == [
            "unit_id",
            "base_sha",
            "writer_sha",
            "files_touched",
            "tests",
            "mvi_claimed",
            "mutation_check",
            "stage",
        ], f"the writer handoff's required fields changed: {declared}"

    def test_writer_prompt_carries_the_escalation_licence(self):
        src = self._loop_source()
        prompt = src[src.index("function writerPrompt"):src.index("function editorPrompt")]
        assert "always OK to stop" in prompt, (
            "the writer prompt no longer says stopping is allowed — without the "
            "licence, a blocked writer's only options are faking green or dying"
        )
        assert "--allow-empty" in prompt, (
            "the escalation commit lost --allow-empty; on a clean tree it creates "
            "no commit and writer_sha becomes a lie"
        )

    def test_the_entry_gate_is_computed_after_the_missing_writer_abort(self):
        src = self._loop_source()
        abort = src.index("log('Writer agent failed to return a handoff")
        gate = src.index("const entryGate = passesEntryGate(")
        assert gate > abort, (
            "the entry gate is computed before the missing-writer abort again — either move it "
            "back below, or restore the null guard it was relying on"
        )
        signature = src[src.index("function passesEntryGate("):]
        signature = signature[:signature.index("\n}")]
        assert "writer &&" not in signature

    def test_escalating_does_not_ask_the_writer_to_misreport_its_tests(self):
        prompt = self._loop_source()
        prompt = prompt[prompt.index("function writerPrompt"):prompt.index("function editorPrompt")]
        assert "passed=false" not in prompt, (
            "the writer prompt is asking for a fabricated test result again"
        )
        assert "the real exit code" in prompt


class TestAcceptanceCriteriaWiring:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_criteria_verdicts_declared_but_not_required(self):
        src = self._loop_source()
        handoff = src[src.index("const EDITOR_HANDOFF"):src.index("function writerPrompt")]
        assert "criteria_verdicts" in handoff, "the editor has no way to return per-criterion grades"
        top_level_required = re.search(r"required: \[([^\]]*)\]", handoff).group(1)
        assert "criteria_verdicts" not in top_level_required
        assert "unresolved_concerns" not in top_level_required
        assert "required: ['criterion', 'verdict', 'evidence']" in handoff
        assert "enum: ['pass', 'fail', 'unverifiable']" in handoff

    def test_verdicts_surfaced_in_log_and_return_with_safe_guard(self):
        src = self._loop_source()
        assert "Array.isArray(editor.criteria_verdicts)" in src
        log_lines = [
            line for line in src.splitlines()
            if "unconfirmed.join" in line and line.strip().startswith("log(")
        ]
        assert log_lines, "the unconfirmed criteria must be named in the run log"
        assert re.search(r"return\s*\{[\s\S]*?criteriaVerdicts[\s\S]*?\}", src), (
            "criteriaVerdicts must be in the workflow's return object"
        )

    def test_mandate_off_still_flags_a_unit_that_carried_criteria(self):
        src = self._loop_source()
        branch = src[src.index("if (unit.editor_enabled === false)"):]
        branch = branch[:branch.index("\n}")]
        assert "flagged: false" not in branch, (
            "the mandate-off path reports a clean unit again, even when criteria went ungraded"
        )
        assert "unitCriteria(unit)" in branch, "the branch does not consult the unit's criteria"

    def test_the_exit_gate_is_a_function_the_js_tests_can_reach(self):
        src = self._loop_source()
        gate = next(line for line in src.splitlines() if line.lstrip().startswith("const exitGate"))
        assert "passesExitGate(" in gate, "the gate is inline again — the JS tests cannot reach it"
        assert "function passesExitGate(" in src
        assert "function unconfirmedCriteria(" in src


class TestWorkDirPinning:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_every_reset_hard_is_pinned_to_the_work_dir(self):
        src = self._loop_source()
        prefixes = re.findall(r"(.{0,24})reset --hard", src)
        assert len(prefixes) == 2, (
            f"expected the editor's revert and the fallback revert, found {len(prefixes)} "
            "`reset --hard` occurrence(s) — a new one needs pinning too, and a vanished one "
            "means this guard is now scanning for nothing"
        )
        unpinned = [p for p in prefixes if not re.search(r"\$\{gitIn\((?:u|unit)\)\}\s$", p)]
        assert not unpinned, (
            f"unpinned `reset --hard` in forge_loop.mjs: {unpinned} — from the wrong "
            "directory this moves the main checkout, because worktrees share one object store"
        )

    def test_both_fallback_agents_pin_git(self):
        src = self._loop_source()
        revert = src[src.index("Editor left red code without reverting"):src.index("label: `revert:")]
        commit = src[src.index("Editor kept edits but did not commit"):src.index("label: `commit:")]
        for name, block in (("revert", revert), ("commit", commit)):
            assert "${gitIn(unit)}" in block, f"the fallback {name} agent runs bare git"
            assert "workDirPreamble(unit)" in block, (
                f"the fallback {name} agent is not told to cd into the work dir"
            )


class TestMutationGateTeeth:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_hand_mutation_targets_production_code_not_assertions(self):
        src = self._loop_source()
        fallback = src[src.index("If mutmut isn't installed"):]
        fallback = fallback[: fallback.index("\n")]

        assert "PRODUCTION code" in fallback, "the fallback does not say what to mutate"
        assert "never the assertions" in fallback, (
            "the fallback does not rule out the thing it used to ask for"
        )
        assert "break 2-3 critical assertions" not in src

    def test_mutation_check_counts_production_changes(self):
        src = self._loop_source()
        block = src[src.index("mutation_check: {") : src.index("load_bearing:")]

        assert "mutations_introduced" in block
        assert "assertions_broken" not in src, "the old field name still teaches the wrong check"

    def test_editor_must_not_report_a_noisy_suite_as_clean(self):
        src = self._loop_source()
        editor = src[src.index("function editorPrompt") : src.index("function wasLaunched")]

        assert "TEST OUTPUT PRISTINE" in editor
        assert "warnings" in editor
        assert "Reviewer Concern" in editor


class TestStaticOkAbsentIsReported:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_an_unreported_static_check_is_logged_only_when_the_gate_opened(self):
        src = self._loop_source()
        call = "if (entryGate && staticOkUnreported(writer, staticRequired)) {"
        assert call in src
        assert src.index("const entryGate = passesEntryGate(") < src.index(call)
        guard = src.split(call, 1)[1].split("\n}", 1)[0]
        assert "static_ok" in guard and "not as clean" in guard


class TestMutationSkipReasonRecorded:
    def _loop_source(self):
        return (_REPO_ROOT / "studio/forge_loop.mjs").read_text()

    def test_a_skipped_check_with_no_reason_is_caught_after_the_handoff_lands(self):
        src = self._loop_source()
        call = "if (skippedMutationCheckWithoutReason(writer)) {"
        assert call in src
        assert src.index("if (!writer) {") < src.index(call)
        guard = src.split(call, 1)[1][:400]
        for value in ("not_configured", "nothing_to_mutate", "not_reached"):
            assert value in guard

    def _writer_prompt(self, src):
        return src[src.index("function writerPrompt"):src.index("function editorPrompt")]

    def _mutation_clause_arms(self, src):
        prompt = self._writer_prompt(src)
        line = next(ln for ln in prompt.splitlines() if "Hold AI-TDD" in ln)
        _, branch, rest = line.partition("u.require_mutation_check === false ? ")
        assert branch, "the require_mutation_check branch in writerPrompt is gone"
        disabled, sep, enabled = rest.partition(" : ")
        assert sep, "the ternary's two arms are no longer separable"
        return disabled, enabled

    def test_mutation_check_requires_performed_and_exactly_three_reasons(self):
        src = self._loop_source()
        handoff = src[src.index("const WRITER_HANDOFF"):src.index("const EDITOR_HANDOFF")]
        block = handoff[handoff.index("mutation_check: {"):handoff.index("load_bearing:")]
        assert "required: ['performed']" in block, (
            "mutation_check no longer requires `performed`, so the object can be present and empty"
        )
        enum = re.search(r"reason: \{[^}]*enum: \[([^\]]*)\]", block)
        assert enum, "mutation_check has no `reason` enum"
        assert re.findall(r"'([^']+)'", enum.group(1)) == [
            "not_configured",
            "nothing_to_mutate",
            "not_reached",
        ], "the skip reasons are not exactly the three the spec fixed"

    def test_disabled_arm_dictates_the_record_and_never_names_the_tool(self):
        src = self._loop_source()
        disabled, _ = self._mutation_clause_arms(src)
        assert '{"performed": false, "reason": "not_configured"}' in disabled, (
            "a writer whose mutation check is disabled by config is not told what to record"
        )
        assert "even if you escalate" in disabled, (
            "a disabled-check writer that escalates has two plausible reasons and no tie-break"
        )
        assert "mutmut" not in disabled
        elsewhere = "\n".join(
            ln for ln in self._writer_prompt(src).splitlines() if "Hold AI-TDD" not in ln
        )
        assert "mutmut" not in elsewhere and "mutation_command" not in elsewhere, (
            "the disabled path now names a mutation tool the repo never configured"
        )

    def test_enabled_arm_names_the_other_two_reasons_and_keeps_its_guidance(self):
        src = self._loop_source()
        _, enabled = self._mutation_clause_arms(src)
        prompt = self._writer_prompt(src)
        assert "nothing_to_mutate" in enabled, (
            "a unit with no production code to mutate has no honest value to record"
        )
        assert "not_reached" in prompt, (
            "a writer that escalates before the check still has nothing to record"
        )
        for kept in (
            "scope + runner live in studio/setup.cfg",
            "If mutmut isn't installed, fall back to hand-mutating",
            "Mutate the code, never the assertions",
        ):
            assert kept in enabled, f"the enabled arm lost existing guidance: {kept!r}"

    def test_the_loop_spec_example_handoff_shows_reason_and_its_values(self):
        doc = (_REPO_ROOT / "studio" / "docs" / "IMPLEMENTATION_LOOP_SPEC.md").read_text()
        example = doc[doc.index('"unit_id": "unit_01"'):doc.index('"stage": "writer"')]
        assert '"reason"' in example, "the documented handoff still shows no skip reason"
        for value in ("not_configured", "nothing_to_mutate", "not_reached"):
            assert value in example, f"the example handoff does not say {value!r} exists"


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_js_shell_unit_tests():
    test_files = sorted((_WORKFLOW_DIR / "tests").glob("*.test.mjs"))
    assert test_files, "expected at least one workflow node:test file"
    result = subprocess.run(
        ["node", "--test", *(str(p) for p in test_files)],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHON": sys.executable},
    )
    assert result.returncode == 0, result.stdout + result.stderr
