#!/usr/bin/env python3
import pytest

from verdict import extract_verdict


def test_approved_verdict():
    text = "After careful review:\n\nVERDICT: APPROVED\n\nThe proposal is solid."
    assert extract_verdict(text) == "APPROVED"


def test_rejected_verdict():
    text = "Several critical issues found.\n\nVERDICT: REJECTED\n\n1. Missing data."
    assert extract_verdict(text) == "REJECTED"


def test_mixed_case_verdict_approved():
    text = "Verdict: Approved"
    assert extract_verdict(text) == "APPROVED"


def test_mixed_case_verdict_rejected():
    text = "verdict: rejected"
    assert extract_verdict(text) == "REJECTED"


def test_no_verdict_returns_unknown():
    text = "This is a regular document with no decision rendered."
    assert extract_verdict(text) == "UNKNOWN"


def test_two_conflicting_verdict_lines_give_unknown():
    text = (
        "Round 1:\nVERDICT: REJECTED\n\n"
        "Round 2:\nVERDICT: APPROVED\n"
    )
    assert extract_verdict(text) == "UNKNOWN"


def test_a_mid_sentence_mention_is_ignored():
    text = "The plan got a verdict: approved by the team last week, but the numbers moved."
    assert extract_verdict(text) == "UNKNOWN"


def test_the_verdict_line_wins_over_an_earlier_mention():
    text = (
        "Last week's draft had a verdict: approved by the team.\n\n"
        "This one does not hold up.\n\n"
        "VERDICT: REJECTED\n\n1. The budget is missing.\n"
    )
    assert extract_verdict(text) == "REJECTED"


def test_repeated_agreeing_verdict_lines_give_that_verdict():
    text = "VERDICT: REJECTED\n\n1. Missing data.\n\nVERDICT: REJECTED\n"
    assert extract_verdict(text) == "REJECTED"


def test_a_verdict_inside_a_code_fence_is_ignored():
    text = (
        "End your reply like this:\n\n```\nVERDICT: APPROVED\n```\n\n"
        "VERDICT: REJECTED\n"
    )
    assert extract_verdict(text) == "REJECTED"


def test_a_verdict_in_a_quoted_example_is_ignored():
    text = "The advocate wrote:\n\n> VERDICT: APPROVED\n\nVERDICT: REJECTED\n"
    assert extract_verdict(text) == "REJECTED"


def test_a_code_fence_only_closes_on_a_matching_fence():
    text = "````\n```\nVERDICT: APPROVED\n```\n````\nVERDICT: REJECTED\n"
    assert extract_verdict(text) == "REJECTED"


def test_a_fence_line_with_an_info_string_does_not_close_a_code_block():
    text = "```markdown\n```text\nVERDICT: APPROVED\n```\n\nVERDICT: REJECTED\n"
    assert extract_verdict(text) == "REJECTED"


@pytest.mark.parametrize(
    ("line", "verdict"),
    [
        ("**VERDICT: REJECTED**", "REJECTED"),
        ("## VERDICT: APPROVED", "APPROVED"),
        ("**VERDICT:** APPROVED", "APPROVED"),
        ("VERDICT: APPROVED (cuts folded in).", "APPROVED"),
        ("  VERDICT: REJECTED", "REJECTED"),
    ],
)
def test_a_marked_up_verdict_line_is_read(line, verdict):
    assert extract_verdict(f"Review.\n\n{line}\n") == verdict


def test_verdict_buried_in_markdown():
    text = """# Contrarian Response — Tech Phase

## Analysis

The architecture has several concerning aspects that need attention.

### Scalability

The proposed monolith will not scale past 10k concurrent users.

### Security

No mention of authentication or authorization.

## Decision

After weighing all factors:

VERDICT: REJECTED

### Reasons for Rejection

1. Missing horizontal scaling strategy
2. No auth layer defined
3. Unrealistic timeline
"""
    assert extract_verdict(text) == "REJECTED"


def test_empty_string_returns_unknown():
    assert extract_verdict("") == "UNKNOWN"


def test_verdict_with_extra_whitespace():
    text = "VERDICT:   APPROVED"
    assert extract_verdict(text) == "APPROVED"


def test_verdict_with_tab_whitespace():
    text = "VERDICT:\tREJECTED"
    assert extract_verdict(text) == "REJECTED"


def test_verdict_word_without_colon_ignored():
    text = "The proposal was APPROVED by the committee in the last meeting."
    assert extract_verdict(text) == "UNKNOWN"
