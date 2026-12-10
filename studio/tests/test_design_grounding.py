import json
import re
from pathlib import Path

import pytest

import run_phase
from conftest import make_prepare_args
from design_mandate import DESIGN_GROUNDING, DESIGN_NOVELTY, GROUNDING_HEADING
from test_debate import prepare, role
from test_design_board import _VENDOR_UI_NOUNS, _mid_sentence_capitalized_words
from test_launch_gate import assert_refused_without_trace, project, provider_calls
from verdict import extract_verdict

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ADVOCATE_TEXT = "\n".join(DESIGN_GROUNDING)
CONTRARIAN_TEXT = "\n".join(DESIGN_NOVELTY)
EVIDENCE = "    Region: inventory. The recipe files list twelve recipes and no workbench tiers."

__all__ = ["project"]


def last_prompt(project_root):
    return json.loads(provider_calls(project_root)[-1])[1]


@pytest.mark.parametrize("grounding", [None, "", "  \n\t\n"])
def test_a_design_role_is_refused_before_the_provider_without_grounding(project, grounding):
    directory = prepare("claude", "design", "--no-scopes")
    if grounding is not None:
        (directory / "grounding.md").write_text(grounding)

    refusal = assert_refused_without_trace(project, directory, "advocate_1.md")

    assert "grounding.md" in refusal
    assert not (directory / ".roles" / "attempts.jsonl").exists()


def test_both_design_stances_receive_the_grounding_under_the_evidence_heading(project):
    directory = prepare("claude", "design", "--no-scopes")
    (directory / "grounding.md").write_text("\n" + EVIDENCE + "\n\n")

    role(directory, "advocate_1.md")
    assert f"## {GROUNDING_HEADING}\n\n{EVIDENCE}" in last_prompt(project)

    role(directory, "contrarian_1.md")
    assert f"## {GROUNDING_HEADING}\n\n{EVIDENCE}" in last_prompt(project)


def test_a_design_question_run_launches_without_grounding(project):
    directory = prepare("claude", "design", "--no-scopes", "--mode", "questions")

    role(directory, "advocate_1.md")

    assert GROUNDING_HEADING not in last_prompt(project)


def test_other_phases_launch_without_grounding_and_ignore_a_stray_file(project):
    directory = prepare("claude", "market", "--no-scopes")
    (directory / "grounding.md").write_text(EVIDENCE)

    role(directory, "advocate_1.md")

    assert GROUNDING_HEADING not in last_prompt(project)


def test_the_advocate_text_allows_nothing_worth_building_and_asks_for_one_outside_comparison():
    lowered = ADVOCATE_TEXT.lower()
    assert '"nothing here is worth building" is a valid conclusion' in lowered
    assert "give the reasons" in lowered
    assert "name a specific outside comparison" in lowered
    assert not re.search(r"\d", ADVOCATE_TEXT)
    assert not re.search(r"\b(one|two|three|four|five|several|at least|multiple)\b", lowered)


def test_the_contrarian_text_puts_novelty_before_the_final_verdict_and_may_approve_nothing_worth_building():
    assert "`Novelty:` line" in CONTRARIAN_TEXT
    assert "immediately before the final `VERDICT:` line" in CONTRARIAN_TEXT
    assert CONTRARIAN_TEXT.index("`Novelty:`") < CONTRARIAN_TEXT.index("`VERDICT:`")
    assert 'a reasoned "nothing worth building" conclusion may be approved' in CONTRARIAN_TEXT.lower()


def test_a_contrarian_ending_in_novelty_then_verdict_yields_its_verdict():
    text = (FIXTURES / "design_contrarian_nothing_worth_building.md").read_text(encoding="utf-8")
    closing = text.strip().splitlines()[-2:]
    assert closing[0].startswith("Novelty:")
    assert closing[1].startswith("VERDICT:")

    assert extract_verdict(text) == "APPROVED"
    assert extract_verdict(text.replace("VERDICT: APPROVED", "VERDICT: REJECTED")) == "REJECTED"


def instructions_for(studio_root, **overrides):
    run_id = run_phase.prepare_run(make_prepare_args(**overrides))
    return (studio_root / "output" / overrides["phase"] / run_id / "instructions.md").read_text()


def test_both_texts_survive_a_design_persona_override(studio_root):
    (studio_root / ".studio").mkdir(exist_ok=True)
    (studio_root / ".studio" / "personas.toml").write_text(
        '[design]\nadvocate = "Cozy farming designer"\ncontrarian = "Cozy farming critic"\n',
        encoding="utf-8",
    )

    instructions = instructions_for(studio_root, phase="design")

    assert "Cozy farming designer" in instructions
    assert "Cozy farming critic" in instructions
    assert "Before launching the first role, write `grounding.md`" in instructions
    assert ADVOCATE_TEXT in instructions
    assert CONTRARIAN_TEXT in instructions


@pytest.mark.parametrize("overrides", [
    {"phase": "market"},
    {"phase": "tech"},
    {"phase": "design", "mode": "questions"},
])
def test_both_texts_are_absent_outside_design_deliverables(studio_root, overrides):
    instructions = instructions_for(studio_root, **overrides)

    assert DESIGN_GROUNDING[0] not in instructions
    assert DESIGN_NOVELTY[0] not in instructions
    assert "`grounding.md`" not in instructions
    assert "`Novelty:`" not in instructions


@pytest.mark.parametrize("text", [ADVOCATE_TEXT, CONTRARIAN_TEXT], ids=["advocate", "contrarian"])
def test_both_texts_name_no_board_vendor(text):
    lowered = text.lower()
    for noun in _VENDOR_UI_NOUNS:
        assert not re.search(rf"\b{noun}\b", lowered), noun
    assert not _mid_sentence_capitalized_words(text)
