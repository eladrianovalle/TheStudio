import argparse
import dataclasses
import inspect
import re
from pathlib import Path

import pytest

from impl_loop import LoopConfig, project_root
from run_phase import build_parser
from scopes import ScopeConfig

_DOCS = Path(__file__).resolve().parent.parent / "docs"


def _cli_command_names() -> set[str]:
    parser = build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    return set(subparsers.choices)


def _table_first_column(doc_name: str, header: str) -> set[str]:
    names: set[str] = set()
    in_table = False
    for line in (_DOCS / doc_name).read_text(encoding="utf-8").splitlines():
        if line.strip().startswith(header):
            in_table = True
            continue
        if in_table:
            if not line.strip().startswith("|"):
                break
            match = re.match(r"\|\s*`([^`]+)`\s*\|", line)
            if match:
                names.add(match.group(1))
    return names


def _toml_assigned_keys(doc_name: str) -> set[str]:
    text = (_DOCS / doc_name).read_text(encoding="utf-8")
    return set(re.findall(r"(?m)^\s*([a-z_]+)\s*=", text))


class TestCliCommandParity:
    def test_commands_and_api_md_table_match(self):
        code = _cli_command_names()
        docs = _table_first_column("API.md", "| Command | Description |")
        assert docs, "no `Command | Description` table found in API.md"
        undocumented = code - docs
        stale = docs - code
        assert not undocumented, (
            f"CLI commands missing from API.md's command table: {sorted(undocumented)}"
        )
        assert not stale, (
            f"API.md documents commands that no longer exist: {sorted(stale)}"
        )


def _finalize_parser_flags() -> set[str]:
    parser = build_parser()
    subparsers = next(
        action
        for action in parser._actions
        if isinstance(action, argparse._SubParsersAction)
    )
    flags = set()
    for action in subparsers.choices["finalize"]._actions:
        flags.update(option for option in action.option_strings if option.startswith("--"))
    return flags - {"--help"}


def _documented_finalize_flags() -> set[str]:
    section = _doc_section("API.md", "### 1.2 `finalize` arguments")
    cells = re.findall(r"(?m)^\|\s*`(--[^`]+)`\s*\|", section)
    return {cell.split()[0] for cell in cells}


class TestFinalizeFlagParity:
    def test_flags_and_api_md_table_match(self):
        code = _finalize_parser_flags()
        docs = _documented_finalize_flags()
        assert docs, "no finalize argument table found under API.md section 1.2"
        assert not code - docs, (
            f"finalize flags missing from API.md's table: {sorted(code - docs)}"
        )
        assert not docs - code, (
            "API.md documents finalize flags that no longer exist: "
            f"{sorted(docs - code)}"
        )


class TestScopeConfigParity:
    def test_fields_documented(self):
        fields = {f.name for f in dataclasses.fields(ScopeConfig)} - {"name"}
        documented = _table_first_column(
            "SCOPES_GUIDE.md", "| Field | Required | Description |"
        )
        assert documented, "no Scope Fields table found in SCOPES_GUIDE.md"
        missing = fields - documented
        assert not missing, (
            "ScopeConfig fields missing a row in the Scope Fields table of "
            f"SCOPES_GUIDE.md: {sorted(missing)}"
        )


class TestLoopConfigParity:
    def test_fields_documented(self):
        fields = {f.name for f in dataclasses.fields(LoopConfig)}
        documented = _toml_assigned_keys("IMPLEMENTATION_LOOP_SPEC.md")
        assert documented, "no TOML assignments found in IMPLEMENTATION_LOOP_SPEC.md"
        missing = fields - documented
        assert not missing, (
            "LoopConfig fields not defined in the TOML config block of "
            f"IMPLEMENTATION_LOOP_SPEC.md: {sorted(missing)}"
        )


_REPO_ROOT = Path(__file__).resolve().parents[2]

_WORK_DIR_DOCS = (
    "CHANGELOG.md",
    ".claude/commands/forge.md",
    "studio/docs/IMPLEMENTATION_LOOP_SPEC.md",
    "studio/docs/CLAUDE_CODE_USAGE.md",
)

_WORK_DIR_OVERCLAIMS = (
    "worktree-safe",
    "worktree safe",
    "prevents the accident",
    "exists to prevent",
    "cannot move main",
)

_HOW_TO_RUN_DOCS = (
    *_WORK_DIR_DOCS,
    "README.md",
    "CLAUDE.md",
    ".claude/workflows/implementation-loop.js",
)


class TestWorkDirIsDocumentedHonestly:
    def test_reference_docs_document_the_flag_and_its_up_front_validation(self):
        for doc_name in ("IMPLEMENTATION_LOOP_SPEC.md", "CLAUDE_CODE_USAGE.md"):
            text = (_DOCS / doc_name).read_text(encoding="utf-8")
            assert "--work-dir" in text, f"{doc_name} does not document --work-dir"
            assert "validated before the loop starts" in text, (
                f"{doc_name} does not say the work dir is validated before the loop starts"
            )
            for reason in ("missing", "not-a-worktree", "different-repo", "unquotable"):
                assert f"`{reason}`" in text, (
                    f"{doc_name} does not name the `{reason}` refusal reason"
                )

    def test_no_doc_repeats_a_known_overclaim(self):
        for rel_path in _WORK_DIR_DOCS:
            text = (_REPO_ROOT / rel_path).read_text(encoding="utf-8").lower()
            for claim in _WORK_DIR_OVERCLAIMS:
                assert claim not in text, (
                    f"{rel_path} claims {claim!r}; --work-dir reduces the blast radius "
                    "of a run in the wrong directory, it cannot make one impossible"
                )

    def test_every_doc_states_the_limit(self):
        for rel_path in _WORK_DIR_DOCS:
            text = (_REPO_ROOT / rel_path).read_text(encoding="utf-8")
            assert "blast radius" in text, (
                f"{rel_path} describes --work-dir without stating what it does not do"
            )

    def test_no_doc_still_tells_you_to_run_the_retired_pin_script(self):
        runs_the_script = re.compile(r"(python|\./|bash)\s*\S*pin_loop_to_worktree")
        for rel_path in _HOW_TO_RUN_DOCS:
            text = (_REPO_ROOT / rel_path).read_text(encoding="utf-8")
            assert not runs_the_script.search(text), (
                f"{rel_path} still instructs the reader to run pin_loop_to_worktree.py, "
                "which was deleted when --work-dir replaced it"
            )


def _doc_section(doc_name: str, heading: str) -> str:
    lines = (_DOCS / doc_name).read_text(encoding="utf-8").splitlines()
    section: list[str] = []
    for line in lines:
        if section and line.startswith("#"):
            break
        if section or line.strip() == heading:
            section.append(line)
    return "\n".join(section)


_ARTIFACT_ROOT_BRANCHES = [
    (
        "configured = os.environ.get(PROJECT_ROOT_ENV)",
        "**`STUDIO_PROJECT_ROOT` is set**",
    ),
    (
        "if cwd.is_relative_to(studio_root):",
        "**cwd is inside `studio/` itself**",
    ),
    (
        "if snapshot_repo is None and cwd.is_relative_to(studio_root.parent):",
        "**cwd is elsewhere in the source repo**",
    ),
    (
        "for directory in [cwd, *cwd.parents]:",
        "**A `.studio/VERSION` above cwd**",
    ),
    (
        'if (cwd / ".studio").is_dir():',
        "**A bare `.studio/` in cwd**",
    ),
]


class TestArtifactRootChainParity:
    def test_doc_lists_every_branch_in_code_order(self):
        code = inspect.getsource(project_root)
        doc = _doc_section("ARCHITECTURE.md", "### Where Artifacts Land")
        assert doc, "no 'Where Artifacts Land' section found in ARCHITECTURE.md"

        code_positions = []
        doc_positions = []
        for code_line, doc_phrase in _ARTIFACT_ROOT_BRANCHES:
            assert code_line in code, (
                f"project_root() no longer contains this branch: {code_line}"
            )
            assert doc_phrase in doc, (
                "ARCHITECTURE.md's artifact-root section never describes the branch "
                f"{doc_phrase}"
            )
            code_positions.append(code.index(code_line))
            doc_positions.append(doc.index(doc_phrase))

        assert code_positions == sorted(code_positions), (
            "project_root() runs its branches in a different order than this "
            "test lists them; fix the list, then the doc"
        )
        assert doc_positions == sorted(doc_positions), (
            "ARCHITECTURE.md describes the artifact-root branches out of the order "
            "project_root() actually tries them"
        )


def _principle_lines(text: str) -> list[str]:
    lines: list[str] = []
    inside_a_principle = False
    for raw in text.splitlines():
        line = raw.rstrip()
        heading = re.match(r"^#{2,3} (\d+\. .+)$", line)
        if heading:
            inside_a_principle = True
            lines.append(heading.group(1))
            continue
        if line.startswith("#") or line.startswith("---"):
            inside_a_principle = False
        elif inside_a_principle and line:
            lines.append(line)
    return lines


class TestCodingPrinciplesMirror:
    def test_claude_md_matches_the_shipped_principles(self):
        shipped = _principle_lines(
            (_DOCS / "CODING_PRINCIPLES.md").read_text(encoding="utf-8")
        )
        own = _principle_lines(
            (_DOCS.parent.parent / "CLAUDE.md").read_text(encoding="utf-8")
        )
        assert shipped, "no numbered principles found in CODING_PRINCIPLES.md"

        only_in_claude_md = [line for line in own if line not in shipped]
        only_in_shipped = [line for line in shipped if line not in own]
        assert own == shipped, (
            "CLAUDE.md and docs/CODING_PRINCIPLES.md disagree.\n"
            f"Only in CLAUDE.md: {only_in_claude_md}\n"
            f"Only in CODING_PRINCIPLES.md: {only_in_shipped}"
        )


class TestFinishCheckIsDocumented:
    FINISH_CHECK_NAMES = ["--no-finish-check", "finish-check.off", "finish-check.txt"]

    @pytest.mark.parametrize("doc", [
        "../../README.md", "CLAUDE_CODE_USAGE.md", "API.md", "ARCHITECTURE.md",
    ])
    def test_doc_names_the_flag_the_sentinel_and_the_override(self, doc):
        text = (_DOCS / doc).read_text(encoding="utf-8")
        missing = [name for name in self.FINISH_CHECK_NAMES if name not in text]
        assert not missing, f"{doc} documents no {missing}"

    def test_the_cut_points_at_the_reversal(self):
        spec = (_DOCS.parent.parent / "specs" / "obligation-queue.md").read_text(
            encoding="utf-8"
        )
        cut = spec.index("**No Stop hook.**")
        next_non_goal = spec.index("**No `docs_untouched` obligation.**")
        assert "specs/shipped-finish-check.md" in spec[cut:next_non_goal]
