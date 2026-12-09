from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import _seed_studio_root
from decision_points import held_decisions, open_questions

RUN_PHASE = str(Path(__file__).resolve().parents[1] / "run_phase.py")


def _block(priority: str, question: str, unblocks: str = "Scope", options: str = "(a) Yes (b) No") -> str:
    return (
        f"> **DECISION [{priority}]:** {question}\n"
        f"> **Unblocks:** {unblocks}\n"
        f"> **Options:** {options}\n"
    )


def _write(run_dir: Path, name: str, *blocks: str) -> None:
    body = "# Output\n\n" + "\n".join(blocks) + "\nVERDICT: APPROVED\n"
    (run_dir / name).write_text(body, encoding="utf-8")


def _rows(run_dir: Path, *rows: dict) -> None:
    (run_dir / "decisions.json").write_text(
        json.dumps([{"unblocks": "", **row} for row in rows]), encoding="utf-8"
    )


def _held_questions(run_dir: Path) -> list[str]:
    return [entry.question for entry in held_decisions(run_dir)]


class TestOnlyAnOwnerAnswerReleases:
    @pytest.mark.parametrize("priority", ["P0", "P1"])
    def test_an_unanswered_block_is_held(self, tmp_path, priority):
        _write(tmp_path, "advocate--design--01.md", _block(priority, "Turn-based or real-time?"))

        assert _held_questions(tmp_path) == ["Turn-based or real-time?"]

    @pytest.mark.parametrize("priority", ["P0", "P1"])
    def test_an_owner_row_with_the_same_question_releases_the_block(self, tmp_path, priority):
        _write(tmp_path, "advocate--design--01.md", _block(priority, "Turn-based or real-time?"))
        _rows(tmp_path, {"priority": priority, "question": "Turn-based or real-time?",
                         "answer": "Turn-based", "answered_by": "user"})

        assert _held_questions(tmp_path) == []

    @pytest.mark.parametrize("answered_by", ["assumption", "orchestrator", None])
    def test_a_row_not_attributed_to_the_owner_leaves_the_block_held(self, tmp_path, answered_by):
        _write(tmp_path, "advocate--design--01.md", _block("P1", "Turn-based or real-time?"))
        row = {"priority": "P1", "question": "Turn-based or real-time?", "answer": "Turn-based"}
        if answered_by is not None:
            row["answered_by"] = answered_by
        _rows(tmp_path, row)

        assert _held_questions(tmp_path) == ["Turn-based or real-time?"]

    @pytest.mark.parametrize("blank_answer", ["", "   ", None])
    def test_an_owner_row_with_a_blank_answer_leaves_the_block_held(self, tmp_path, blank_answer):
        _write(tmp_path, "advocate--design--01.md", _block("P0", "Ship on mobile?"))
        _rows(tmp_path, {"priority": "P0", "question": "Ship on mobile?",
                         "answer": blank_answer, "answered_by": "user"})

        assert _held_questions(tmp_path) == ["Ship on mobile?"]

    def test_an_owner_row_for_a_different_question_does_not_release(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md", _block("P0", "Ship on mobile?"))
        _rows(tmp_path, {"priority": "P0", "question": "Ship on mobile first?",
                         "answer": "Yes", "answered_by": "user"})

        assert _held_questions(tmp_path) == ["Ship on mobile?"]


class TestDecisionsJsonRowsAndOptionalP2s:
    @pytest.mark.parametrize("priority", ["P0", "P1"])
    def test_an_assumed_row_with_no_role_file_behind_it_is_held(self, tmp_path, priority):
        _rows(tmp_path, {"priority": priority, "question": "Target audience?",
                         "answer": "Kids", "answered_by": "assumption",
                         "source_file": "advocate--design--01.md"})

        held = held_decisions(tmp_path)

        assert [entry.question for entry in held] == ["Target audience?"]
        assert held[0].priority == priority
        assert held[0].source_files == ["decisions.json"]

    def test_an_unanswered_row_with_no_role_file_behind_it_is_held(self, tmp_path):
        _rows(tmp_path, {"priority": "P1", "question": "Target audience?"})

        assert _held_questions(tmp_path) == ["Target audience?"]

    def test_p2_blocks_and_rows_are_never_held_and_are_optional(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md", _block("P2", "Pixel or hand-drawn?"))
        _rows(tmp_path, {"priority": "P2", "question": "Font choice?",
                         "answer": "Serif", "answered_by": "assumption"})

        held, optional = open_questions(tmp_path)

        assert held == []
        assert sorted(entry.question for entry in optional) == [
            "Font choice?", "Pixel or hand-drawn?",
        ]

    def test_an_owner_answered_p2_is_not_listed_as_optional(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md", _block("P2", "Pixel or hand-drawn?"))
        _rows(tmp_path, {"priority": "P2", "question": "Pixel or hand-drawn?",
                         "answer": "Pixel", "answered_by": "user"})

        assert open_questions(tmp_path) == ([], [])

    def test_a_p2_raised_elsewhere_as_p1_is_held_not_optional(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md", _block("P2", "Pixel or hand-drawn?"))
        _write(tmp_path, "contrarian--design--01.md", _block("P1", "Pixel or hand-drawn?"))

        held, optional = open_questions(tmp_path)

        assert [entry.question for entry in held] == ["Pixel or hand-drawn?"]
        assert optional == []


class TestWhichFilesAreRead:
    @pytest.mark.parametrize("name", [
        "advocate--design--S1-01.md",
        "contrarian--art--S2-01.md",
        "integrator-advocate_1.md",
        "integrator-contrarian_2.md",
        "polish--consolidated--S3-01.md",
    ])
    def test_a_block_in_a_role_file_is_held(self, tmp_path, name):
        _write(tmp_path, name, _block("P1", "Co-op or solo?"))

        held = held_decisions(tmp_path)

        assert [entry.question for entry in held] == ["Co-op or solo?"]
        assert held[0].source_files == [name]

    def test_a_block_in_the_assembled_integrator_file_is_not_held(self, tmp_path):
        _write(tmp_path, "integrator.md", _block("P0", "Co-op or solo?"))

        assert held_decisions(tmp_path) == []

    @pytest.mark.parametrize("fence", ["```", "~~~", "````"])
    def test_a_block_inside_a_code_fence_is_not_held(self, tmp_path, fence):
        fenced = f"{fence}markdown\n{_block('P0', 'Example question?')}{fence}\n"
        _write(tmp_path, "advocate--design--01.md", fenced, _block("P1", "Real question?"))

        assert _held_questions(tmp_path) == ["Real question?"]

    @pytest.mark.parametrize("fence", ["```", "~~~"])
    def test_a_block_inside_a_blockquoted_code_fence_is_not_held(self, tmp_path, fence):
        fenced = f"> {fence}\n{_block('P0', 'Example question?')}> {fence}\n"
        _write(tmp_path, "advocate--design--01.md", fenced, _block("P1", "Real question?"))

        assert _held_questions(tmp_path) == ["Real question?"]

    @pytest.mark.parametrize("fence", ["```", "~~~"])
    def test_a_blockquoted_fence_line_does_not_close_an_outer_fence(self, tmp_path, fence):
        fenced = f"{fence}markdown\n> {fence}\n{_block('P0', 'Example question?')}> {fence}\n{fence}\n"
        _write(tmp_path, "advocate--design--01.md", fenced, _block("P1", "Real question?"))

        assert _held_questions(tmp_path) == ["Real question?"]

    @pytest.mark.parametrize("inner", ["~~~python", "~~~ text"])
    def test_a_fence_line_with_an_info_string_does_not_close_the_outer_fence(self, tmp_path, inner):
        fenced = f"~~~markdown\n{inner}\n{_block('P0', 'Example question?')}~~~\n"
        _write(tmp_path, "integrator-advocate_1.md", fenced, _block("P1", "Real question?"))

        assert _held_questions(tmp_path) == ["Real question?"]

    def test_other_markdown_files_are_not_read(self, tmp_path):
        _write(tmp_path, "summary.md", _block("P0", "Summary question?"))
        _write(tmp_path, "decisions.md", _block("P0", "Settled table question?"))
        _write(tmp_path, "implementation.md", _block("P0", "Implementer question?"))

        assert held_decisions(tmp_path) == []

    def test_adjacent_questions_including_a_final_header_are_held(self, tmp_path):
        (tmp_path / "advocate_1.md").write_text(
            _block("P0", "First question?") + "> **DECISION [P1]:** Last question?\n",
            encoding="utf-8",
        )

        assert _held_questions(tmp_path) == ["First question?", "Last question?"]


class TestMerging:
    def test_identical_questions_merge_with_every_source_and_the_highest_priority(self, tmp_path):
        _write(tmp_path, "advocate--art--S1-01.md", _block("P1", "Co-op or solo?", unblocks="Art scope"))
        _write(tmp_path, "advocate--design--S1-01.md", _block("P0", "Co-op or solo?"))
        _write(tmp_path, "contrarian--design--S1-01.md", _block("P2", "Co-op or solo?"))
        _rows(tmp_path, {"priority": "P1", "question": "Co-op or solo?",
                         "answer": "Solo", "answered_by": "assumption"})

        held = held_decisions(tmp_path)

        assert len(held) == 1
        assert held[0].priority == "P0"
        assert held[0].unblocks == "Art scope"
        assert held[0].source_files == [
            "advocate--art--S1-01.md",
            "advocate--design--S1-01.md",
            "contrarian--design--S1-01.md",
            "decisions.json",
        ]

    def test_a_question_repeated_in_one_file_lists_that_file_once(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md",
               _block("P1", "Co-op or solo?"), _block("P1", "Co-op or solo?"))

        held = held_decisions(tmp_path)

        assert len(held) == 1
        assert held[0].source_files == ["advocate--design--01.md"]

    def test_reworded_questions_stay_separate(self, tmp_path):
        _write(tmp_path, "advocate--design--01.md", _block("P1", "Co-op or solo?"))
        _write(tmp_path, "contrarian--design--01.md", _block("P1", "Solo or co-op?"))

        assert sorted(_held_questions(tmp_path)) == ["Co-op or solo?", "Solo or co-op?"]


@pytest.fixture
def studio_root(tmp_path):
    root = tmp_path / "studio"
    root.mkdir()
    _seed_studio_root(root)
    return root


def _run_cli(*args: str, studio_root: Path) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["STUDIO_ROOT"] = str(studio_root)
    env["STUDIO_ARTIFACT_ROOT"] = str(studio_root)
    return subprocess.run(
        [sys.executable, RUN_PHASE, *args],
        capture_output=True, text=True, env=env, cwd=str(studio_root),
    )


def _run_dir_with_questions(studio_root: Path, count: int) -> Path:
    run_dir = studio_root / "run with spaces"
    run_dir.mkdir()
    blocks = [_block("P1", f"Question {number}?") for number in range(count)]
    _write(run_dir, "advocate--design--01.md", *blocks)
    _write(run_dir, "contrarian--design--01.md", _block("P0", "Question 0?"), _block("P2", "Optional?"))
    return run_dir


class TestHeldDecisionsCommand:
    def test_a_clear_run_exits_zero_with_empty_held_and_running(self, studio_root):
        run_dir = studio_root / "run"
        run_dir.mkdir()
        _write(run_dir, "advocate--design--01.md", _block("P2", "Optional?"))

        result = _run_cli("held-decisions", "--run-dir", str(run_dir), studio_root=studio_root)

        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        assert report["held"] == []
        assert report["running"] == []
        assert report["too_broad"] is False
        assert [entry["question"] for entry in report["optional"]] == ["Optional?"]

    def test_a_held_run_exits_one_with_the_merged_entries(self, studio_root):
        run_dir = _run_dir_with_questions(studio_root, 2)

        result = _run_cli("held-decisions", "--run-dir", str(run_dir), studio_root=studio_root)

        assert result.returncode == 1
        assert "2 unanswered owner question(s) (P0/P1)" in result.stderr
        assert "record-decisions" in result.stderr
        report = json.loads(result.stdout)
        assert report["too_broad"] is False
        assert report["held"][0] == {
            "priority": "P0",
            "question": "Question 0?",
            "unblocks": "Scope",
            "options": ["Yes", "No"],
            "source_file": "advocate--design--01.md",
            "source_files": ["advocate--design--01.md", "contrarian--design--01.md"],
            "answer": "",
            "answered_by": "user",
        }
        assert [entry["question"] for entry in report["held"]] == ["Question 0?", "Question 1?"]
        assert [entry["question"] for entry in report["optional"]] == ["Optional?"]

    @pytest.mark.parametrize("held_count, too_broad", [(8, False), (9, True), (10, True)])
    def test_too_broad_is_true_exactly_at_nine_held(self, studio_root, held_count, too_broad):
        run_dir = _run_dir_with_questions(studio_root, held_count)

        result = _run_cli("held-decisions", "--run-dir", str(run_dir), studio_root=studio_root)

        report = json.loads(result.stdout)
        assert len(report["held"]) == held_count
        assert report["too_broad"] is too_broad

    def test_the_held_list_with_answers_filled_in_records_and_releases_every_entry(self, studio_root):
        run_dir = _run_dir_with_questions(studio_root, 9)
        _rows(
            run_dir,
            {"priority": "P1", "question": "Question 3?", "answer": "guess", "answered_by": "assumption"},
            {"priority": "P0", "question": "Row-only question?", "answer": "guess", "answered_by": "assumption"},
        )
        first = _run_cli("held-decisions", "--run-dir", str(run_dir), studio_root=studio_root)
        held = json.loads(first.stdout)["held"]
        assert len(held) == 10
        for entry in held:
            entry["answer"] = f"Owner says yes to {entry['question']}"
        answers_file = studio_root / "answers.json"
        answers_file.write_text(json.dumps(held), encoding="utf-8")

        command = shlex.split(first.stderr.splitlines()[-1])
        assert command[:2] == [sys.executable, RUN_PHASE]
        recorded = _run_cli(*command[2:], studio_root=studio_root)
        second = _run_cli("held-decisions", "--run-dir", str(run_dir), studio_root=studio_root)

        assert recorded.returncode == 0, recorded.stderr
        assert second.returncode == 0, second.stderr
        report = json.loads(second.stdout)
        assert report["held"] == []
        assert [entry["question"] for entry in report["optional"]] == ["Optional?"]
        settled = (run_dir / "decisions.md").read_text(encoding="utf-8")
        assert "Owner says yes to Question 3?" in settled
        assert "Owner says yes to Row-only question?" in settled
        assert "guess" not in settled

    def test_a_missing_run_directory_is_an_error(self, studio_root):
        result = _run_cli("held-decisions", "--run-dir", str(studio_root / "missing"),
                          studio_root=studio_root)

        assert result.returncode == 1
        assert "Run directory not found" in result.stderr
