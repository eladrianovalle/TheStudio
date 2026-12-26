import json
import re
import subprocess
from pathlib import Path
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest

_DOCS = Path(__file__).resolve().parent.parent / "docs"
_DESIGN_BOARD = _DOCS / "DESIGN_BOARD.md"
_BOARD_BUILD = _DOCS / "BOARD_BUILD.md"
_ROOT = _DOCS.parents[1]
_BOARD = _DOCS.parent / "board"
_FIXTURES = _BOARD / "tests" / "fixtures"
_DESIGN_LEDGER = _DOCS / "DESIGN_LEDGER.md"
_CODING_PRINCIPLES = _DOCS / "CODING_PRINCIPLES.md"
_DOCS_INDEX = _DOCS / "INDEX.md"

_SPEC_COMMAND = Path(__file__).resolve().parents[2] / "studio" / "commands" / "spec.md"
_BOARD_COMMAND = Path(__file__).resolve().parents[2] / "studio" / "commands" / "board.md"
_BOARD_COMMAND_HOST_SENTENCE = (
    "This command runs only in Claude Code, where the capture hook Studio installs saves each board tool result for the board tool to check."
)
_BOARD_COMMAND_DRAWN_HEADING = "\n## A drawn board\n"

_BOARD_CLAUSE_LABEL = "**Scoping against a design board:**"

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


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _spec_command_paragraph(label: str) -> str:
    paragraphs = [
        block
        for block in _SPEC_COMMAND.read_text(encoding="utf-8").split("\n\n")
        if block.lstrip().startswith(label)
    ]
    assert len(paragraphs) == 1, (
        f"expected exactly one paragraph opening with {label!r} in spec.md, "
        f"found {len(paragraphs)}"
    )
    return paragraphs[0].strip()


def _pointer_lines() -> list[str]:
    lines = _CODING_PRINCIPLES.read_text(encoding="utf-8").splitlines()
    heading_index = next(
        i for i, line in enumerate(lines) if line.strip().lower() == "## design board"
    )
    body = []
    for line in lines[heading_index + 1:]:
        if line.startswith("#") or line.startswith("---"):
            break
        if line.strip():
            body.append(line)
    return body


class TestDesignBoardDiscipline:
    def test_ships_the_six_rules_in_order(self):
        text = _flat(_DESIGN_BOARD.read_text(encoding="utf-8"))
        rules = [
            "Locate before you read",
            "Structure gives addresses, never content",
            "Every claim about the game is sourced to a region read this turn",
            "Re-read the destination region in the same turn, before any write",
            "Propose the exact item and the exact destination before writing",
            "Say so plainly when something cannot be sourced",
        ]
        positions = []
        for rule in rules:
            assert rule in text, f"DESIGN_BOARD.md is missing the rule {rule!r}"
            positions.append(text.index(rule))
        assert positions == sorted(positions), (
            "the six rules are present but out of order — the discipline reads as a "
            "sequence, not a checklist"
        )

    def test_locating_is_the_cheap_call_and_returns_only_addresses(self):
        text = _flat(_DESIGN_BOARD.read_text(encoding="utf-8"))
        assert "structural listing" in text
        assert "region names, ids and types" in text
        assert "cheap call" in text and "content read is the expensive one" in text

    def test_is_conditional_on_the_repo_naming_a_board(self):
        opening = _flat(_DESIGN_BOARD.read_text(encoding="utf-8").split("\n\n")[1])
        assert "applies only if this repository declares a design board in `.studio/board.json`" in opening
        assert "inert" in opening

    def test_batch_approval_requires_a_fresh_read_for_each_write(self):
        text = _DESIGN_BOARD.read_text(encoding="utf-8")
        rule = _flat(text.split("\n### 4. ")[1].split("\n### 5. ")[0])
        assert (
            "When one yes approves several writes, re-read each destination after the yes and "
            "after the previous write is confirmed, just before its own write; drop any whose "
            "destination changed and propose it again."
        ) in rule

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

    @pytest.mark.parametrize("doc", [_DESIGN_BOARD, _BOARD_BUILD], ids=lambda path: path.name)
    def test_names_no_board_vendor(self, doc):
        text = doc.read_text(encoding="utf-8")
        lowered = text.lower()
        for noun in _VENDOR_UI_NOUNS:
            assert not re.search(rf"\b{noun}\b", lowered), (
                f"{doc.name} uses {noun!r}, a noun from one board product's model"
            )
        assert not _mid_sentence_capitalized_words(text), (
            f"{doc.name} carries a proper noun mid-sentence, which is how a "
            f"product name gets in: {_mid_sentence_capitalized_words(text)}"
        )

    def test_the_board_command_names_no_vendor_beyond_its_one_host_sentence(self):
        text = _BOARD_COMMAND.read_text(encoding="utf-8")
        assert text.count(_BOARD_COMMAND_HOST_SENTENCE) == 1
        body = text.split("\n---\n", 1)[1].replace(_BOARD_COMMAND_HOST_SENTENCE, "")
        assert body.count(_BOARD_COMMAND_DRAWN_HEADING) == 1
        older, drawn = body.split(_BOARD_COMMAND_DRAWN_HEADING)
        lowered = older.lower()
        for noun in _VENDOR_UI_NOUNS:
            assert not re.search(rf"\b{noun}\b", lowered), f"board.md uses {noun!r}"
        assert not _mid_sentence_capitalized_words(older), _mid_sentence_capitalized_words(older)
        assert not _mid_sentence_capitalized_words(drawn), _mid_sentence_capitalized_words(drawn)
        assert not re.search(r"mcp__[a-z0-9]", text), "board.md names one board product's tools"

    def test_is_listed_in_the_docs_index(self):
        assert "DESIGN_BOARD.md" in _DOCS_INDEX.read_text(encoding="utf-8")

    def test_writes_land_where_the_repo_designates(self):
        body = _DESIGN_BOARD.read_text(encoding="utf-8").split("## Where writes land\n")[1]
        text = _flat(body.split("\n## ")[0])
        assert "`destinations` in `.studio/board.json`" in text
        assert "further destinations by purpose" in text
        assert "names only one destination, everything falls to that one" in text

    def test_open_questions_are_a_reading_not_a_status(self):
        text = _flat(_DESIGN_BOARD.read_text(encoding="utf-8"))
        assert "how it marks something undecided, use that marker" in text
        assert "label it as a reading of what you found, not a status you looked up" in text
        assert "Never keep your own list of open questions" in text

    def test_asks_which_area_when_there_are_too_many_regions(self):
        text = _flat(_DESIGN_BOARD.read_text(encoding="utf-8"))
        assert "ask the designer which area" in text

    @pytest.mark.parametrize("doc", [_DOCS_INDEX, _DESIGN_BOARD], ids=lambda path: path.name)
    def test_links_to_the_build_guide(self, doc):
        assert re.search(r"\[[^\]]+\]\((?:\./)?BOARD_BUILD\.md\)", doc.read_text(encoding="utf-8"))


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


def _fixture_ids(value):
    if isinstance(value, list):
        for entry in value:
            yield from _fixture_ids(entry)
    elif isinstance(value, dict):
        for key, entry in value.items():
            if key in {"id", "start", "end"} or (key in {"regionId", "parent"} and entry is not None):
                yield entry
            elif key == "svg":
                for element in ElementTree.fromstring(entry).iter():
                    for attr, identifier in element.attrib.items():
                        if attr == "data-miro-id":
                            yield identifier
                        elif attr in {"id", "data-start", "data-end"}:
                            yield identifier.removeprefix("local-")
            else:
                yield from _fixture_ids(entry)


class TestPublicBoardFiles:
    def test_public_text(self):
        names = _private_names(_ROOT)
        paths = [*_BOARD.rglob("*"), _BOARD_BUILD, _BOARD_COMMAND, *(_ROOT / "specs").glob("board-build-path*.md")]
        for path in paths:
            if not path.is_dir():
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

    @pytest.mark.parametrize("path", sorted(_FIXTURES.rglob("*.json")), ids=lambda path: path.name)
    def test_file_fixture_ids_are_invented(self, path):
        self.check_ids(_fixture_ids(json.loads(path.read_text(encoding="utf-8"))))

    @pytest.mark.parametrize("path", sorted(_FIXTURES.rglob("*.mjs")), ids=lambda path: path.name)
    def test_capture_fixture_ids_are_invented(self, path):
        script = """
            const fixture = await import(process.argv[1])
            const hits = fixture.response({tool: fixture.search, input: {result_mode: 'matches'}})
            console.log(JSON.stringify([Object.keys(fixture.captures), fixture, hits]))
        """
        keys, fixture, hits = json.loads(subprocess.check_output(
            ["node", "--input-type=module", "-e", script, path.as_uri()], text=True,
        ))
        self.check_ids([*keys, *_fixture_ids(fixture), *_fixture_ids(hits)])

    @staticmethod
    def check_ids(identifiers):
        for identifier in identifiers:
            assert isinstance(identifier, str) and re.fullmatch(r"[rimlc]-[a-z]+(?:-[a-z]+)*", identifier)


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

    def test_the_board_doc_points_at_it(self):
        assert "`DESIGN_LEDGER.md`" in _DESIGN_BOARD.read_text(encoding="utf-8")


class TestCodingPrinciplesPointer:
    def test_pointer_is_three_lines_or_fewer(self):
        assert 0 < len(_pointer_lines()) <= 3, (
            "the design-board pointer has grown past three lines; the discipline "
            "belongs in DESIGN_BOARD.md, not in the coding principles"
        )

    def test_pointer_names_the_doc_and_no_vendor(self):
        body = _flat("\n".join(_pointer_lines()))
        assert "DESIGN_BOARD.md" in body
        assert "If this repository keeps a design board" in body
        for noun in _VENDOR_UI_NOUNS:
            assert not re.search(rf"\b{noun}\b", body.lower())
        assert not _mid_sentence_capitalized_words(body)

    def test_pointer_is_additive_and_not_a_numbered_principle(self):
        text = _CODING_PRINCIPLES.read_text(encoding="utf-8")
        assert text.index("## 7. Spec Before Build") < text.index("## Design board")
        assert not re.search(r"^## \d+\. Design board", text, re.M)


class TestSpecBoardCitationClause:
    def test_names_the_region_and_never_copies_what_it_could_cite(self):
        clause = _flat(_spec_command_paragraph(_BOARD_CLAUSE_LABEL))
        assert "name the board region you scoped the feature against" in clause
        assert "never copy board content the spec could cite instead" in clause
        assert "a citation stays true" in clause

    def test_says_spec_never_writes_to_the_board(self):
        clause = _flat(_spec_command_paragraph(_BOARD_CLAUSE_LABEL))
        assert "`/motora:spec` never writes to the board" in clause
        assert "read-only" in clause

    def test_is_conditional_on_the_repo_having_a_board(self):
        clause = _flat(_spec_command_paragraph(_BOARD_CLAUSE_LABEL))
        assert clause.startswith(f"{_BOARD_CLAUSE_LABEL} if this repo names a design board,"), (
            "the board clause reads as an unconditional instruction; a repo with no "
            "board would follow it anyway"
        )

    def test_names_no_board_vendor(self):
        clause = _spec_command_paragraph(_BOARD_CLAUSE_LABEL)
        lowered = clause.lower()
        for noun in _VENDOR_UI_NOUNS:
            assert not re.search(rf"\b{noun}\b", lowered), (
                f"the /motora:spec board clause uses {noun!r}, a noun from one board "
                "product's model"
            )
        assert not _mid_sentence_capitalized_words(clause), (
            "the /motora:spec board clause carries a proper noun mid-sentence, which is how "
            f"a product name gets in: {_mid_sentence_capitalized_words(clause)}"
        )

    def test_points_at_the_discipline_instead_of_restating_it(self):
        clause = _spec_command_paragraph(_BOARD_CLAUSE_LABEL)
        assert '`"$(motora where --engine-dir)/docs/DESIGN_BOARD.md"`' in clause
        assert len(clause.split()) <= 110, (
            f"the /motora:spec board clause is {len(clause.split())} words; the discipline "
            "belongs in DESIGN_BOARD.md, not in the command"
        )
