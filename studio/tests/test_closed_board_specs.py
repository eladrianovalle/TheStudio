import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from spec_rules import parse_frontmatter
from stats import parse_build_plan
from test_stats import _queue_cli_outputs, _repo_with_commits

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS_DIR = REPO_ROOT / "specs"
CLOSED_SPECS = ("board-build-path", "game-design-board")

BOARD_BUILD_CRITERION = """\
> - **Pass criterion.** This works if and only if both hold:
>   - **(a) Migration.** In the existing repository, a pinned old worktree running the legacy command
>     and an updated candidate worktree are replayed on two separate days on the same frozen inputs:
>     read records, main revision, units record, recorded `gh` responses, mirror source and play
>     settings. Statuses are identical on every row and there are zero duplicate proposals (a
>     proposal for content that is already current). Every other difference is listed and explained:
>     unit printouts, mirror difference, pending destinations and texts, link-only re-proposals
>     counted separately, and display wording. After cutover the installed `/board` is still present.
>   - **(b) Portability.** A second game repository, on its own real Miro board with its own tag and
>     comment prefix, runs `/board` in Claude Code. The table printed equals `cli status` output on
>     that session's reads. No board write and no git side effect happens before its yes. A draft PR
>     exists before `/forge` starts. A second session shows that note as **In PR**. `/forge`'s commits
>     land on that draft.

**Revised 2026-12-21, before anything was measured.** The spec's criterion now reads: "This works
if and only if (a) holds. Part (b) was dropped on 2026-12-21: no second game repository keeps its own
board, so portability goes unproven and is not claimed." Score against (a) alone. (b) stays above as
the criterion first written.
"""

GAME_DESIGN_BOARD_ROWS = {
    "Baseline (feature off)": "145 s, $2.85.",
    "With the feature": "halted with a revised proposal instead of writing",
    "With the feature, (a) reworded": "73 s, $1.17",
    "With the feature, (a) reworded twice": "140 s, $1.92.",
    "With the feature, revised (a)": "116 s, $2.05.",
}


def _spec_text(slug: str) -> str:
    return (SPECS_DIR / f"{slug}.md").read_text(encoding="utf-8")


def _results_text(slug: str) -> str:
    return (SPECS_DIR / f"{slug}-eval-results.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("slug", CLOSED_SPECS)
def test_a_closed_board_spec_opens_by_saying_which_spec_removed_it(slug):
    text = _spec_text(slug)
    assert parse_frontmatter(text)["status"] == "shipped"

    body = text.split("\n---\n", 1)[1]
    lines = [line for line in body.splitlines() if line.strip()]
    assert lines[0].startswith("# ")
    assert "Removed from Studio on 2026-12-27" in lines[1]
    assert "(./remove-miro-board-path.md)" in lines[1]


def test_the_build_path_results_keep_the_criterion_written_before_the_build():
    assert BOARD_BUILD_CRITERION in _results_text("board-build-path")


def test_the_build_path_results_report_the_replay_as_counts_only():
    results = _results_text("board-build-path")
    assert "FILL_ME" not in results
    assert "8 of 8 statuses identical and 0 duplicate proposals" in results
    assert not re.search(r"https?://|#\d+|\b[0-9a-f]{7,40}\b", results)


def test_the_game_design_board_results_keep_every_measured_row():
    rows = {}
    for line in _results_text("game-design-board").splitlines():
        if line.startswith(("| Baseline", "| With the feature")):
            condition = line.split("|")[1].strip()
            rows[condition] = line.replace("**", "")

    assert rows.keys() == GAME_DESIGN_BOARD_ROWS.keys()
    for condition, measured in GAME_DESIGN_BOARD_ROWS.items():
        assert measured in rows[condition]


@pytest.mark.parametrize("slug", CLOSED_SPECS)
def test_a_closed_board_spec_passes_check_specs_and_owes_nothing(tmp_path, slug):
    planned = parse_build_plan(_spec_text(slug), slug, f"specs/{slug}.md")
    assert planned
    target = _repo_with_commits(
        tmp_path / "consumer", *(f"writer: {unit.unit_id}" for unit in planned)
    )
    specs = target / ".studio" / "specs"
    specs.mkdir(parents=True)
    for name in (f"{slug}.md", f"{slug}-eval-results.md"):
        shutil.copy(SPECS_DIR / name, specs / name)

    checked = subprocess.run(
        [sys.executable, str(REPO_ROOT / "studio/run_phase.py"), "check-specs", "--target", str(target)],
        capture_output=True, text=True,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr

    dashboard, brief = _queue_cli_outputs(target)
    assert "Nothing owed" in dashboard
    assert slug not in dashboard
    assert slug not in brief
