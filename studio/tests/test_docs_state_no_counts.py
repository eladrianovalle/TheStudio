import re
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

LIVING_DOCS = ("README.md", "CLAUDE.md", "studio/docs/*.md", ".claude/commands/*.md")
DATED_STUDY_SUFFIX = "_COMPARISON.md"

STATED_COUNT = re.compile(
    r"(?<![-–])\b\d[\d,]* (?:tests|rules|role packs|packs|roles|slash commands|subcommands|commands|modules|specs|skills|personas)\b",
    re.IGNORECASE,
)
FENCE = re.compile(r"^\s*(?:```|~~~)")

FIX_AND_SEE = (
    "  Fix: delete the count, or give the command that produces it. A figure stays only when a test holds it "
    "or it is a dated measurement someone will judge.\n"
    "  See CLAUDE.md"
)


def stated_counts(docs: list[tuple[str, str]]) -> list[str]:
    findings: list[str] = []
    for path, text in docs:
        inside_code_block = False
        for line_number, line in enumerate(text.splitlines(), start=1):
            if FENCE.match(line):
                inside_code_block = not inside_code_block
                continue
            if inside_code_block:
                continue
            for match in STATED_COUNT.finditer(line):
                findings.append(f"{path}:{line_number}: states a count: {match.group(0)!r}")
    if findings:
        findings.append(FIX_AND_SEE)
    return findings


def living_docs(root: Path) -> list[tuple[str, str]]:
    listed = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", *LIVING_DOCS],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    docs: list[tuple[str, str]] = []
    for relative_path in listed.splitlines():
        path = root / relative_path
        if relative_path.endswith(DATED_STUDY_SUFFIX) or not path.is_file():
            continue
        docs.append((relative_path, path.read_text(encoding="utf-8")))
    return docs


def test_the_living_docs_state_no_counts():
    findings = stated_counts(living_docs(REPO_ROOT))
    assert not findings, "\n".join(findings)


def test_a_planted_count_fails_with_fix_and_see():
    findings = stated_counts([("README.md", "Intro.\nThe suite has 992 tests.\n")])

    assert findings[0] == "README.md:2: states a count: '992 tests'"
    assert "Fix: delete the count" in findings[-1]
    assert "See CLAUDE.md" in findings[-1]


@pytest.mark.parametrize(
    "line",
    [
        "The default pack includes 7 roles.",
        "Studio ships 1,204 tests.",
        "There are 12 slash commands and 3 role packs.",
        "The rule table holds 48 rules.",
    ],
)
def test_a_count_of_the_repository_contents_is_found(line):
    assert stated_counts([("doc.md", line)])


@pytest.mark.parametrize(
    "line",
    [
        "The tests cover the prepare and finalize lifecycle.",
        "A final message under 600 characters goes through unchecked.",
        "Write at least 3 unit tests.",
        "Phase 2: run the commands.",
        "After every 2-3 roles complete, update the brief.",
    ],
)
def test_prose_without_a_count_of_the_repository_contents_passes(line):
    assert stated_counts([("doc.md", line)]) == []


def test_a_count_inside_a_code_block_is_sample_output_and_passes():
    text = "Output looks like:\n```\n10 specs at status: shipped\n```\n"

    assert stated_counts([("doc.md", text)]) == []


def test_a_count_after_a_code_block_is_still_found():
    text = "```\nsample\n```\nThere are 9 roles.\n"

    assert stated_counts([("doc.md", text)]) == ["doc.md:4: states a count: '9 roles'", FIX_AND_SEE]


def test_dated_comparison_studies_are_not_living_docs(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "studio" / "docs").mkdir(parents=True)
    (tmp_path / "README.md").write_text("Readme.\n")
    (tmp_path / "studio" / "docs" / "OTHER_COMPARISON.md").write_text("It has 14 skills.\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "."], check=True)

    assert living_docs(tmp_path) == [("README.md", "Readme.\n")]
