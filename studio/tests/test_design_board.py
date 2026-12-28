import re
from pathlib import Path
from urllib.parse import urlsplit

import pytest

_DOCS = Path(__file__).resolve().parent.parent / "docs"
_ROOT = _DOCS.parents[1]
_DESIGN_LEDGER = _DOCS / "DESIGN_LEDGER.md"
_DOCS_INDEX = _DOCS / "INDEX.md"

_BOARD_COMMAND = Path(__file__).resolve().parents[2] / "studio" / "commands" / "board.md"

_VENDOR_UI_NOUNS = ("sticky", "stickies", "frame", "frames", "widget", "widgets", "canvas")

_PROPER_NOUN = re.compile(r"^[A-Z][A-Za-z]{2,}$")
_NAME_PARTS = re.compile(r"['‘’\-—–/._+]")
_LEADING_MARKUP = re.compile(r"^[#>\-*\s0-9.)]+")
_HEADING = re.compile(r"^#{1,6}\s")
_BLOCK_START = re.compile(r"^([-*>]\s|\d+[.)]\s)")
_SENTENCE_SPLIT = re.compile(r"(?<=[.:!?|])\**\s+")
_TABLE_DELIMITER = re.compile(r"^\|?(\s*:?-+:?\s*\|)+\s*(:?-+:?)?\s*$")

_ALLOWED_CAPITALIZED = {"Studio", "JSON"}

_LEDGER_FIELD_NAME = re.compile(r'[`"]frames[`"]')


_CODE_SPAN = re.compile(r"`[^`]*`")


def _without_code_spans(text: str) -> str:
    return _CODE_SPAN.sub(" ", text)


def _code_span_names(text: str) -> list[str]:
    found = []
    for span in _CODE_SPAN.findall(text):
        bare = span.strip("`").strip()
        if _PROPER_NOUN.match(bare) and bare not in _ALLOWED_CAPITALIZED:
            found.append(bare)
    return found


def _table_cell_names(text: str) -> list[str]:
    found = []
    lines = [line.strip() for line in text.splitlines()]
    past_header = False
    for i, line in enumerate(lines):
        if not line.startswith("|"):
            past_header = False
            continue
        if not past_header:
            if _TABLE_DELIMITER.match(line):
                past_header = True
                continue
            if i + 1 < len(lines) and _TABLE_DELIMITER.match(lines[i + 1]):
                continue
        for cell in line.strip("|").split("|"):
            words = cell.split()
            if len(words) != 1:
                continue
            bare = words[0].strip("*_`\"'“”‘’(),.:;!?—–-")
            for part in _NAME_PARTS.split(bare):
                if _PROPER_NOUN.match(part) and part not in _ALLOWED_CAPITALIZED:
                    found.append(part)
    return found


def _prose_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    block: list[str] = []

    def flush() -> None:
        if block:
            blocks.append(" ".join(block))
            block.clear()

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            flush()
        elif _HEADING.match(stripped):
            flush()
            block.append(stripped)
        elif _BLOCK_START.match(stripped):
            flush()
            block.append(stripped)
        else:
            block.append(stripped)
    flush()
    return blocks


def _mid_sentence_capitalized_words(text: str) -> list[str]:
    found = _code_span_names(text)
    for block in _prose_blocks(_without_code_spans(text)):
        line = _LEADING_MARKUP.sub("", block)
        for sentence in _SENTENCE_SPLIT.split(line):
            words = sentence.split()
            for word in words[1:]:
                bare = word.strip("*_`\"'“”‘’(),.:;!?—–-")
                for part in _NAME_PARTS.split(bare):
                    if _PROPER_NOUN.match(part) and part not in _ALLOWED_CAPITALIZED:
                        found.append(part)
    found.extend(_table_cell_names(_without_code_spans(text)))
    return found


class TestDesignBoardDiscipline:
    def test_the_guard_sees_a_vendor_name_at_the_start_of_a_wrapped_line(self):
        wrapped = (
            "Working against a design board\n"
            "\n"
            "Every turn that touches the board opens with the structural listing, which\n"
            "Vendorname returns for free, before any content read is made.\n"
        )
        assert _mid_sentence_capitalized_words(wrapped) == ["Vendorname"]

    def test_the_guard_sees_a_vendor_name_in_a_wrapped_bullet(self):
        bullet = (
            "- Every turn that touches the board opens with the structural listing,\n"
            "  which Vendorname returns for free, before any content read.\n"
            "\n"
            "The listing is the cheap call and one read costs more than ten listings,\n"
            "10 of which Othername still returns for free.\n"
        )
        assert _mid_sentence_capitalized_words(bullet) == ["Vendorname", "Othername"]

    def test_the_guard_sees_a_name_that_is_not_plainly_capitalized(self):
        text = (
            "The board is the only place that says what the game is, which is why\n"
            "VendorName and VENDORNAME both have to be seen here.\n"
        )
        assert _mid_sentence_capitalized_words(text) == ["VendorName", "VENDORNAME"]

    def test_the_guard_sees_a_name_carrying_a_possessive_or_heading_a_compound(self):
        text = (
            "The listing is the cheap call, which is what Vendorname's model returns,\n"
            "and no Othername-style board changes that.\n"
        )
        assert _mid_sentence_capitalized_words(text) == ["Vendorname", "Othername"]

    def test_the_guard_sees_a_backticked_name_but_not_a_backticked_path(self):
        assert _mid_sentence_capitalized_words(
            "The discipline lives in `DESIGN_BOARD.md` here"
        ) == []
        assert _mid_sentence_capitalized_words(
            "The tool is `Vendorname` here"
        ) == ["Vendorname"]

    def test_the_guard_sees_a_name_joined_by_a_dot_underscore_or_plus(self):
        assert _mid_sentence_capitalized_words(
            "The board tool Vendorname.com is named here"
        ) == ["Vendorname"]
        assert _mid_sentence_capitalized_words(
            "A Vendorname_board sits here"
        ) == ["Vendorname"]
        assert _mid_sentence_capitalized_words(
            "Use Vendorname+Othername here"
        ) == ["Vendorname", "Othername"]

    def test_the_guard_sees_a_name_anywhere_in_a_compound(self):
        text = (
            "The listing is the cheap call and no cross-Vendorname board changes that,\n"
            "which is what Othername/Thirdname boards and a Fourthname—style one share.\n"
        )
        assert _mid_sentence_capitalized_words(text) == [
            "Vendorname",
            "Othername",
            "Thirdname",
            "Fourthname",
        ]

    def test_the_guard_sees_a_vendor_name_after_a_bold_sentence_or_in_a_table_cell(self):
        text = (
            "1. **The board says it.** The listing that Vendorname returns is free.\n"
            "\n"
            "| Field | Meaning |\n"
            "|---|---|\n"
            "| `kind` | How Othername reads the call. |\n"
        )
        assert _mid_sentence_capitalized_words(text) == ["Vendorname", "Othername"]

    def test_the_guard_sees_a_vendor_name_that_is_a_whole_table_cell(self):
        text = (
            "| Field | Tool |\n"
            "|:---|---:|\n"
            "| `kind` | Vendorname |\n"
            "| `built` | yes |\n"
        )
        assert _mid_sentence_capitalized_words(text) == ["Vendorname"]

    def test_a_hyphen_body_row_does_not_turn_the_row_above_into_a_header(self):
        text = (
            "| Field | Tool |\n"
            "|---|---|\n"
            "| `b` | Vendorname |\n"
            "| - | - |\n"
        )
        assert _mid_sentence_capitalized_words(text) == ["Vendorname"]

    def test_the_guard_sees_a_vendor_name_in_a_wrapped_heading(self):
        heading = (
            "## Every turn opens with the structural listing that\n"
            "Vendorname returns for free\n"
        )
        assert _mid_sentence_capitalized_words(heading) == ["Vendorname"]


def _private_names(root):
    path = root / ".private" / "public-scan-names.txt"
    if not path.exists():
        return []
    return [line.strip().casefold() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _privacy_violations(text, names):
    urls = re.findall(r"""(?:\b[a-z][a-z0-9+.-]*:|(?<![\\/\w]))//[^\s/?#<>"'`)]+""", text, re.I)
    if any(urlsplit(url).hostname != "example.invalid" for url in urls):
        yield "external URL"
    if re.search(r"\d{10,}", text):
        yield "long digit run"
    folded = text.casefold()
    if any(name in folded for name in names):
        yield "listed private name"


class TestPublicBoardFiles:
    def test_public_text(self):
        names = _private_names(_ROOT)
        paths = [_BOARD_COMMAND, *(_ROOT / "specs").glob("board-build-path*.md")]
        for path in paths:
            issues = list(_privacy_violations(path.read_text(encoding="utf-8"), names))
            assert not issues, f"{path.relative_to(_ROOT)}: {', '.join(issues)}"

    def test_private_list_is_optional_and_case_insensitive(self, tmp_path):
        assert _private_names(tmp_path) == []
        private = tmp_path / ".private"
        private.mkdir()
        (private / "public-scan-names.txt").write_text(" Invented Name \n\n", encoding="utf-8")
        assert list(_privacy_violations("An INVENTED NAME.", _private_names(tmp_path))) == ["listed private name"]

    @pytest.mark.parametrize(("text", "expected"), [
        ("<https://example.invalid/board>", []),
        ("[board](https://example.invalid.other/)", ["external URL"]),
        ("https://example.invalid@other.invalid/board", ["external URL"]),
        ("//other.invalid/board", ["external URL"]),
        ("m-1234567890-x", ["long digit run"]),
    ])
    def test_public_text_boundaries(self, text, expected):
        assert list(_privacy_violations(text, [])) == expected


class TestDesignLedgerDoc:
    def test_names_no_board_vendor(self):
        text = _DESIGN_LEDGER.read_text(encoding="utf-8")
        lowered = _LEDGER_FIELD_NAME.sub(" ", text).lower()
        for noun in _VENDOR_UI_NOUNS:
            assert not re.search(rf"\b{noun}\b", lowered), (
                f"DESIGN_LEDGER.md uses {noun!r}, a noun from one board product's model"
            )
        assert not _mid_sentence_capitalized_words(text), (
            "DESIGN_LEDGER.md carries a proper noun mid-sentence, which is how a "
            f"product name gets in: {_mid_sentence_capitalized_words(text)}"
        )

    def test_is_listed_in_the_docs_index(self):
        assert "DESIGN_LEDGER.md" in _DOCS_INDEX.read_text(encoding="utf-8")
