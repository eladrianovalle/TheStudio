import json
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

import frames

STUDIO = Path(__file__).resolve().parents[1]
RUN_PHASE = STUDIO / "run_phase.py"
DRAWING_PATH = "design/board.excalidraw"
SEATS = {"design": ["Ana"], "qa": ["Ben"], "art": ["Cy"]}
REFUSED_ADAPTER = (
    '.studio/board.json declares the adapter "{adapter}". Studio reads only a board drawn in this repository, '
    'whose adapter is "scene". The "miro" and "file" adapters were removed. Read this board with its own tool.'
)


def git(root, *arguments):
    return subprocess.run(
        ["git", "-C", str(root), *arguments], check=True, capture_output=True, text=True,
    ).stdout.strip()


def frame_element(frame_id, name, parent=None, owners=None, deleted=False):
    studio = {"v": 1, "parent": parent}
    if owners is not None:
        studio["owners"] = owners
    return {"id": frame_id, "type": "frame", "name": name, "isDeleted": deleted, "customData": {"studio": studio}}


def item(item_id, kind, frame_id, text=None, container=None, deleted=False):
    element = {"id": item_id, "type": kind, "frameId": frame_id, "isDeleted": deleted}
    if text is not None:
        element["text"] = text
        element["originalText"] = text
    if container is not None:
        element["containerId"] = container
    return element


def fixture_elements():
    return [
        frame_element("F", "Movement", owners={"intent": ["design"], "signoff": ["qa"]}),
        frame_element("G", "Wall jump", parent="F", owners={"signoff": ["art"]}),
        frame_element("H", "Dust puff", parent="G"),
        frame_element("X", "Removed idea", parent="F", deleted=True),
        item("r1", "rectangle", "G"),
        item("t1", "text", "G", text="Jump off a wall", container="r1"),
        item("t2", "text", "G", text="Feels floaty"),
        item("t3", "text", "G", text="Old thought", deleted=True),
        item("r2", "ellipse", "F"),
    ]


def scene(elements):
    return json.dumps({"type": "excalidraw", "version": 2, "elements": elements}, indent=1)


class Game:
    def __init__(self, root, elements=None, declaration=None, drawing_path=DRAWING_PATH, ignore=None):
        self.root = root
        self.drawing_path = drawing_path
        root.mkdir(parents=True, exist_ok=True)
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "ana@example.com")
        git(root, "config", "user.name", "Ana")
        if ignore is not None:
            self.write(".gitignore", ignore)
        self.write(".studio/board.json", json.dumps(
            declaration or {"adapter": "scene", "board": drawing_path, "seats": SEATS}))
        if elements is not None:
            self.write(drawing_path, scene(elements))
            git(root, "add", "-f", drawing_path)
        git(root, "add", "-f", ".studio/board.json")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "start the board")

    def write(self, path, text):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def commit_all(self, subject):
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "-m", subject)

    def head(self):
        return git(self.root, "rev-parse", "HEAD")

    def blob(self):
        return git(self.root, "rev-parse", f"HEAD:{self.drawing_path}")

    def frames(self, *arguments, stdin=None):
        return subprocess.run(
            [sys.executable, str(RUN_PHASE), "frames", *arguments],
            cwd=str(self.root), capture_output=True, text=True, input=stdin,
        )

    def json(self, *arguments):
        result = self.frames(*arguments, "--json")
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)

    def versions(self):
        return (
            self.blob(),
            frames.staged_blob(self.root, self.drawing_path),
            frames.working_blob(self.root, self.drawing_path),
        )

    def git_dir(self):
        return Path(git(self.root, "rev-parse", "--absolute-git-dir"))


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path / "game", fixture_elements())


def rows_by_id(listing):
    return {row["id"]: row for row in listing["frames"]}


def edited_scene():
    elements = fixture_elements()
    elements.append(item("t9", "text", "H", text="A new note"))
    return scene(elements)


def test_list_returns_every_live_frame_with_parent_title_and_child_count(game):
    listing = game.json("list")

    assert [(row["id"], row["title"], row["parent"], row["children"]) for row in listing["frames"]] == [
        ("F", "Movement", None, 1),
        ("G", "Wall jump", "F", 1),
        ("H", "Dust puff", "G", 0),
    ]
    assert listing["commit"] == game.head()
    assert listing["branch"] == "main"
    assert listing["drawing"] == {"path": DRAWING_PATH, "blob": game.blob()}
    assert listing["notice"] is None


def test_show_returns_inherited_seats_with_holders_and_intent_items_with_bound_text_once(game):
    shown = game.json("show", "G")["frame"]

    assert shown["owners"] == {
        "intent": {"source": "F", "seats": [{"seat": "design", "holders": ["Ana"]}]},
        "signoff": {"source": "G", "seats": [{"seat": "art", "holders": ["Cy"]}]},
    }
    assert shown["intent"] == [
        {"id": "r1", "type": "rectangle", "text": "Jump off a wall"},
        {"id": "t2", "type": "text", "text": "Feels floaty"},
    ]
    assert shown["parent"] == "F"
    assert shown["children"] == ["H"]


def test_show_reads_a_frame_nobody_marked_ready_and_one_with_no_owner_of_its_own(game):
    shown = game.json("show", "H")["frame"]

    assert shown["owners"]["intent"]["source"] == "F"
    assert shown["owners"]["signoff"] == {"source": "G", "seats": [{"seat": "art", "holders": ["Cy"]}]}
    assert shown["intent"] == []
    assert game.json("show", "F")["frame"]["intent"] == [{"id": "r2", "type": "ellipse", "text": ""}]


def test_item_ids_and_text_do_not_move_when_the_drawing_is_rearranged(tmp_path):
    rearranged = list(reversed(fixture_elements()))
    first = Game(tmp_path / "first", fixture_elements()).json("show", "G")["frame"]["intent"]
    second = Game(tmp_path / "second", rearranged).json("show", "G")["frame"]["intent"]

    assert sorted(first, key=lambda entry: entry["id"]) == sorted(second, key=lambda entry: entry["id"])


def test_a_frame_with_no_owner_anywhere_shows_both_roles_empty(tmp_path):
    game = Game(tmp_path / "game", [frame_element("solo", "Alone")])

    assert game.json("show", "solo")["frame"]["owners"] == {"intent": None, "signoff": None}


def test_the_text_output_names_the_commit_the_frames_and_the_owners(game):
    listed = game.frames("list")
    shown = game.frames("show", "G")

    assert listed.returncode == 0
    assert listed.stdout.splitlines()[0] == f"commit {game.head()} on main"
    assert 'G  "Wall jump"  parent F  children 1  draft (1 of 1 draft)  free' in listed.stdout.splitlines()
    assert 'F  "Movement"  parent none  children 1  draft (1 of 1 draft)  free' in listed.stdout.splitlines()
    assert "  intent: design (Ana), from F" in shown.stdout.splitlines()
    assert "  signoff: art (Cy), from G" in shown.stdout.splitlines()
    assert '  r1  rectangle  "Jump off a wall"' in shown.stdout.splitlines()
    assert "children: H" in shown.stdout.splitlines()


def test_a_missing_parent_makes_a_root_with_a_diagnostic_and_the_rest_stays_readable(tmp_path):
    elements = fixture_elements() + [frame_element("orphan", "Lost", parent="nowhere")]
    game = Game(tmp_path / "game", elements)

    rows = rows_by_id(game.json("list"))

    assert rows["orphan"]["parent"] is None
    assert any("nowhere" in line and "root" in line for line in rows["orphan"]["diagnostics"])
    assert (rows["G"]["title"], rows["G"]["parent"], rows["G"]["children"], rows["G"]["diagnostics"]) == (
        "Wall jump", "F", 1, [])
    assert game.json("show", "orphan")["frame"]["owners"] == {"intent": None, "signoff": None}


def test_a_cycle_is_named_on_each_frame_in_it_and_the_rest_stays_readable(tmp_path):
    elements = fixture_elements() + [
        frame_element("A", "Loop one", parent="B", owners={"intent": ["design"]}),
        frame_element("B", "Loop two", parent="A"),
        frame_element("C", "Under the loop", parent="B"),
    ]
    game = Game(tmp_path / "game", elements)

    rows = rows_by_id(game.json("list"))

    assert any("cycle (A -> B -> A)" in line and "held at draft" in line for line in rows["A"]["diagnostics"])
    assert any("cycle (B -> A -> B)" in line and "held at draft" in line for line in rows["B"]["diagnostics"])
    assert rows["C"]["diagnostics"] == []
    assert rows["F"]["diagnostics"] == []
    assert rows["F"]["children"] == 1
    assert game.json("show", "C")["frame"]["owners"]["intent"]["source"] == "A"
    assert game.json("show", "B")["frame"]["owners"]["intent"]["source"] == "A"


def test_a_frame_that_is_its_own_parent_is_a_cycle(tmp_path):
    game = Game(tmp_path / "game", [frame_element("S", "Self", parent="S")])

    row = rows_by_id(game.json("list"))["S"]

    assert any("cycle (S -> S)" in line for line in row["diagnostics"])


def test_a_duplicate_id_is_named_on_both_frames_and_the_rest_stays_readable(tmp_path):
    elements = fixture_elements() + [frame_element("H", "Second H", parent="F")]
    game = Game(tmp_path / "game", elements)

    listing = game.json("list")
    twins = [row for row in listing["frames"] if row["id"] == "H"]

    assert [row["title"] for row in twins] == ["Dust puff", "Second H"]
    for row in twins:
        assert any("2 live frames share the id H" in line and "held at draft" in line for line in row["diagnostics"])
    assert rows_by_id(listing)["G"]["diagnostics"] == []
    assert game.json("show", "G")["frame"]["title"] == "Wall jump"


def test_a_deleted_frame_is_not_listed_cannot_be_shown_and_orphans_its_children(tmp_path):
    elements = fixture_elements() + [
        frame_element("child-of-x", "Under the removed idea", parent="X"),
        item("lost", "text", "X", text="Inside the removed idea"),
    ]
    game = Game(tmp_path / "game", elements)

    rows = rows_by_id(game.json("list"))
    shown = game.frames("show", "X")

    assert "X" not in rows
    assert rows["child-of-x"]["parent"] is None
    assert any('"X"' in line and "not a live frame" in line for line in rows["child-of-x"]["diagnostics"])
    assert rows["F"]["children"] == 1
    assert shown.returncode == 1
    assert "no live frame X" in shown.stderr


def test_a_frame_id_a_file_board_would_refuse_is_skipped_by_name(tmp_path):
    elements = fixture_elements() + [frame_element("unit.wall", "Dotted")]
    game = Game(tmp_path / "game", elements)

    listing = game.json("list")

    assert "unit.wall" not in rows_by_id(listing)
    assert any("unit.wall" in line for line in listing["diagnostics"])
    assert len(listing["frames"]) == 3


def test_uncommitted_edits_change_nothing_but_a_one_line_notice(game):
    before_list = game.json("list")
    before_show = game.json("show", "G")
    before_text = game.frames("list").stdout.splitlines()

    game.write(DRAWING_PATH, scene([frame_element("Z", "Unsaved")]))
    game.write(".studio/board.json", json.dumps(
        {"adapter": "scene", "board": DRAWING_PATH, "seats": {"design": ["Zed"]}}))
    after_list = game.json("list")
    after_show = game.json("show", "G")
    after_text = game.frames("list").stdout.splitlines()

    notice = after_list.pop("notice")
    assert before_list.pop("notice") is None
    assert after_list == before_list
    assert after_show["frame"] == before_show["frame"]
    assert ".studio/board.json" in notice and DRAWING_PATH in notice and "\n" not in notice
    assert [line for line in after_text if line not in before_text] == [notice]
    assert len(after_text) == len(before_text) + 1


def test_a_staged_edit_is_ignored_with_the_same_notice(game):
    game.write(DRAWING_PATH, scene([frame_element("Z", "Staged")]))
    git(game.root, "add", DRAWING_PATH)

    listing = game.json("list")

    assert [row["id"] for row in listing["frames"]] == ["F", "G", "H"]
    assert DRAWING_PATH in listing["notice"]
    assert ".studio/board.json" not in listing["notice"]


def test_save_commits_only_the_drawing_and_keeps_unrelated_staged_work(game, tmp_path):
    loaded = game.json("list")
    game.write("notes.md", "staged, not saved\n")
    git(game.root, "add", "notes.md")
    game.write("loose.md", "not even staged\n")
    new_drawing = tmp_path / "new.excalidraw"
    new_drawing.write_text(edited_scene(), encoding="utf-8")

    result = game.frames(
        "save", str(new_drawing), "--from", loaded["drawing"]["blob"],
        "--tip", loaded["commit"], "--branch", loaded["branch"], "--json",
    )

    assert result.returncode == 0, result.stderr
    saved = json.loads(result.stdout)
    assert saved["commit"] == game.head()
    assert saved["blob"] == game.blob()
    assert saved["committed"] is True
    assert git(game.root, "rev-parse", "HEAD^") == loaded["commit"]
    assert git(game.root, "diff", "--name-only", "HEAD^", "HEAD") == DRAWING_PATH
    assert git(game.root, "show", f"HEAD:{DRAWING_PATH}") == edited_scene()
    assert git(game.root, "diff", "--cached", "--name-only") == "notes.md"
    assert git(game.root, "status", "--porcelain") == "A  notes.md\n?? loose.md"
    assert (game.root / DRAWING_PATH).read_text(encoding="utf-8") == edited_scene()
    assert [row["id"] for row in game.json("show", "H")["frame"]["intent"]] == ["t9"]


def test_save_reads_the_new_drawing_from_standard_input(game):
    result = game.frames("save", "-", "--from", game.blob(), stdin=edited_scene())

    assert result.returncode == 0, result.stderr
    assert game.head() in result.stdout
    assert git(game.root, "show", f"HEAD:{DRAWING_PATH}") == edited_scene()


def refused(game, tmp_path, *arguments, loaded_from=None):
    head = game.head()
    versions = game.versions()
    new_drawing = tmp_path / "refused.excalidraw"
    new_drawing.write_text(edited_scene(), encoding="utf-8")
    result = game.frames("save", str(new_drawing), "--from", loaded_from or game.blob(), *arguments)
    assert result.returncode == 1
    assert result.stdout == ""
    assert game.head() == head
    assert game.versions() == versions
    return result.stderr


def test_save_refuses_a_stale_version(game, tmp_path):
    stale = game.blob()
    game.write(DRAWING_PATH, scene(fixture_elements() + [frame_element("N", "Someone else's")]))
    game.commit_all("someone else saved first")

    message = refused(game, tmp_path, loaded_from=stale)

    assert "stale version" in message
    assert stale in message and game.blob() in message


def test_save_refuses_a_switched_branch(game, tmp_path):
    git(game.root, "switch", "-q", "-c", "elsewhere")

    message = refused(game, tmp_path, "--branch", "main")

    assert "switched branch" in message
    assert "elsewhere" in message and "main" in message


def test_save_refuses_a_moved_tip(game, tmp_path):
    loaded_at = game.head()
    game.write("other.md", "another commit\n")
    game.commit_all("the branch moved")

    message = refused(game, tmp_path, "--tip", loaded_at)

    assert "moved tip" in message
    assert loaded_at[:12] in message


def test_save_refuses_a_detached_head(game, tmp_path):
    git(game.root, "switch", "-q", "--detach")

    assert "detached" in refused(game, tmp_path)


def test_commit_one_path_moves_the_branch_only_from_the_expected_tip(game):
    expected_tip = game.head()
    game.write("other.md", "another commit\n")
    game.commit_all("the branch moved")
    moved_tip = game.head()
    versions = game.versions()
    content = edited_scene().encode("utf-8")
    blob = subprocess.run(
        ["git", "-C", str(game.root), "hash-object", "-w", "--stdin"], input=content, check=True, capture_output=True,
    ).stdout.decode("utf-8").strip()

    with pytest.raises(ValueError, match="moved tip"):
        frames.commit_one_path(game.root, "main", expected_tip, DRAWING_PATH, blob, content, "frames: test")

    assert game.head() == moved_tip
    assert game.versions() == versions

    commit = frames.commit_one_path(game.root, "main", moved_tip, DRAWING_PATH, blob, content, "frames: test")

    assert game.head() == commit
    assert git(game.root, "rev-parse", "HEAD^") == moved_tip
    assert git(game.root, "log", "-1", "--format=%s") == "frames: test"
    assert game.versions() == (blob, blob, blob)


def test_save_refuses_a_held_lock_and_names_the_holder(game, tmp_path):
    lock = game.git_dir() / "studio-forge.lock"
    lock.write_text("", encoding="utf-8")

    unnamed = refused(game, tmp_path)
    lock.write_text("motora frames save", encoding="utf-8")
    named = refused(game, tmp_path)

    assert "held lock" in unnamed and "/motora:forge run" in unnamed and str(lock) in unnamed
    assert "held lock: motora frames save holds" in named
    assert lock.exists()


def test_save_leaves_the_drawing_unchanged_when_git_holds_the_index_lock(game, tmp_path):
    lock = game.git_dir() / "index.lock"
    lock.write_bytes(b"pending git operation")

    assert "index.lock" in refused(game, tmp_path)
    assert lock.read_bytes() == b"pending git operation"


def test_first_save_leaves_the_tip_unchanged_when_the_drawing_path_is_a_directory(tmp_path):
    game = Game(tmp_path / "game")
    drawing = game.root / DRAWING_PATH
    drawing.mkdir(parents=True)
    head = game.head()

    result = game.frames("save", "-", "--from", "none", stdin=edited_scene())

    assert result.returncode == 1
    assert game.head() == head
    assert frames.staged_blob(game.root, DRAWING_PATH) is None
    assert drawing.is_dir()


def test_save_releases_its_lock_after_a_save_and_after_a_refusal(game, tmp_path):
    lock = game.git_dir() / "studio-forge.lock"

    refused(game, tmp_path, "--branch", "elsewhere")
    assert not lock.exists()
    assert game.frames("save", "-", "--from", game.blob(), stdin=edited_scene()).returncode == 0
    assert not lock.exists()


def test_save_refuses_an_unchecked_forge_run_and_prints_the_check_command(game, tmp_path):
    record = game.git_dir() / "studio-forge.json"
    record.write_text(json.dumps({"unit_id": "wall", "checked_at": None}), encoding="utf-8")

    message = refused(game, tmp_path)

    assert "unchecked forge run" in message
    assert "impl_loop.py --check --work-dir" in message
    assert not (game.git_dir() / "studio-forge.lock").exists()

    record.write_text(json.dumps({"unit_id": "wall", "checked_at": "2026-12-25T00:00:00+00:00"}), encoding="utf-8")
    assert game.frames("save", "-", "--from", game.blob(), stdin=edited_scene()).returncode == 0


def test_save_refuses_an_unreadable_forge_record(game, tmp_path):
    (game.git_dir() / "studio-forge.json").write_text("{", encoding="utf-8")

    assert "cannot be read" in refused(game, tmp_path)


def test_save_refuses_a_file_that_is_not_a_drawing(game, tmp_path):
    head = game.head()
    not_a_drawing = tmp_path / "notes.json"
    not_a_drawing.write_text(json.dumps({"hello": "there"}), encoding="utf-8")

    result = game.frames("save", str(not_a_drawing), "--from", game.blob())

    assert result.returncode == 1
    assert "elements" in result.stderr
    assert game.head() == head


def test_a_drawing_that_differs_only_in_its_staged_version_is_refused_with_all_three_unchanged(game, tmp_path):
    committed_text = (game.root / DRAWING_PATH).read_text(encoding="utf-8")
    game.write(DRAWING_PATH, scene([frame_element("Z", "Staged only")]))
    git(game.root, "add", DRAWING_PATH)
    game.write(DRAWING_PATH, committed_text)
    committed, staged, working = game.versions()
    assert committed == working and staged != committed

    message = refused(game, tmp_path, loaded_from=committed)

    assert "stale version" in message
    assert f"staged {staged}" in message


def test_a_drawing_that_differs_only_in_its_working_version_is_refused(game, tmp_path):
    game.write(DRAWING_PATH, scene([frame_element("Z", "Unsaved")]))
    committed, staged, working = game.versions()
    assert committed == staged and working != committed

    assert f"working {working}" in refused(game, tmp_path, loaded_from=committed)


def test_repeating_a_save_whose_bytes_are_committed_succeeds_without_a_new_commit(game):
    loaded = game.blob()
    first = game.frames("save", "-", "--from", loaded, "--json", stdin=edited_scene())
    after_first = game.head()
    count = git(game.root, "rev-list", "--count", "HEAD")
    game.write("later.md", "a later commit\n")
    game.commit_all("work goes on")
    later = game.head()

    second = game.frames("save", "-", "--from", loaded, "--json", stdin=edited_scene())

    assert first.returncode == 0 and second.returncode == 0, second.stderr
    assert json.loads(second.stdout) == {**json.loads(first.stdout), "committed": False}
    assert json.loads(second.stdout)["commit"] == after_first
    assert game.head() == later
    assert int(git(game.root, "rev-list", "--count", "HEAD")) == int(count) + 1


def test_the_declaration_accepts_the_scene_adapter_with_only_a_board_path(tmp_path):
    game = Game(tmp_path / "game", fixture_elements(), declaration={"adapter": "scene", "board": DRAWING_PATH})

    assert [row["id"] for row in game.json("list")["frames"]] == ["F", "G", "H"]
    assert frames.parse_declaration(json.dumps({"adapter": "scene", "board": "b.excalidraw"})) == {
        "board": "b.excalidraw", "seats": {},
    }


@pytest.mark.parametrize("declaration, named", [
    ({"adapter": "scene"}, "`board`"),
    ({"adapter": "scene", "board": "../outside.excalidraw"}, "inside this repository"),
    ({"adapter": "scene", "board": "/tmp/board.excalidraw"}, "inside this repository"),
    ({"adapter": "scene", "board": "b", "marker_tag": "ready"}, "unknown key `marker_tag`"),
    ({"adapter": "scene", "board": "b", "seats": {"design": "Ana"}}, "seat `design`"),
    ({"adapter": "scene", "board": "b", "seats": ["design"]}, "`seats`"),
    ({"adapter": "other", "board": "b"}, REFUSED_ADAPTER.format(adapter="other")),
    ({"board": "b"}, "declares the adapter null. Studio reads only"),
    (["scene"], "expected an object"),
])
def test_the_declaration_refuses_what_a_drawn_board_cannot_use(declaration, named):
    with pytest.raises(ValueError, match=re.escape(named)):
        frames.parse_declaration(json.dumps(declaration))


@pytest.mark.parametrize("adapter", ["miro", "file"])
def test_a_board_that_is_not_a_drawing_is_refused_by_the_command(tmp_path, adapter):
    declaration = {"adapter": adapter, "board": "lantern", "marker_tag": "build-ready", "comment_prefix": "Build:"}
    game = Game(tmp_path / "game", fixture_elements(), declaration=declaration)
    refusal = REFUSED_ADAPTER.format(adapter=adapter)

    listed = game.frames("list")
    checked = game.frames("check", "--base", "HEAD", "--json")

    assert (listed.returncode, listed.stdout, listed.stderr) == (1, "", f"Error: {refusal}\n")
    assert (checked.returncode, checked.stderr) == (1, "")
    report = json.loads(checked.stdout)
    assert report["commit"] == game.head()
    assert any(refusal in problem for problem in report["problems"])


def test_an_owner_entry_naming_an_undeclared_seat_owns_nothing_and_gives_a_diagnostic(tmp_path):
    elements = [
        frame_element("F", "Movement", owners={"intent": ["design", "ghost"], "signoff": ["phantom"]}),
        frame_element("G", "Wall jump", parent="F"),
    ]
    game = Game(tmp_path / "game", elements)

    declaring = game.json("show", "F")["frame"]
    inheriting = game.json("show", "G")["frame"]

    for shown in (declaring, inheriting):
        assert shown["owners"] == {
            "intent": {"source": "F", "seats": [{"seat": "design", "holders": ["Ana"]}]},
            "signoff": {"source": "F", "seats": []},
        }
        assert sorted(shown["diagnostics"]) == [
            "the intent owner entry `ghost` on F names no declared seat, so it owns nothing",
            "the signoff owner entry `phantom` on F names no declared seat, so it owns nothing",
        ]
    listed = rows_by_id(game.json("list"))
    assert len(listed["F"]["diagnostics"]) == 2
    assert listed["G"]["diagnostics"] == []
    assert "  signoff: nobody, from F" in game.frames("show", "G").stdout.splitlines()


def test_changing_a_seats_holders_changes_who_show_names_without_touching_the_drawing(game):
    drawing_before = game.blob()
    assert game.json("show", "G")["frame"]["owners"]["intent"]["seats"] == [{"seat": "design", "holders": ["Ana"]}]

    game.write(".studio/board.json", json.dumps(
        {"adapter": "scene", "board": DRAWING_PATH, "seats": {**SEATS, "design": ["Dee", "Eli"]}}))
    git(game.root, "add", "-f", ".studio/board.json")
    git(game.root, "commit", "-q", "-m", "hand the design seat over")

    shown = game.json("show", "G")
    assert shown["frame"]["owners"]["intent"]["seats"] == [{"seat": "design", "holders": ["Dee", "Eli"]}]
    assert shown["drawing"]["blob"] == drawing_before
    assert game.blob() == drawing_before


@pytest.mark.parametrize("key, value", [("watch", "tick"), ("watch", "manual"), ("notify", "slack"), ("notify", "off")])
def test_watch_and_notify_are_accepted_and_change_no_frames_command(tmp_path, key, value):
    plain = Game(tmp_path / "plain", fixture_elements())
    switched = Game(
        tmp_path / "switched", fixture_elements(),
        declaration={"adapter": "scene", "board": DRAWING_PATH, "seats": SEATS, key: value},
    )

    def without_commit(result):
        return {name: content for name, content in result.items() if name != "commit"}

    assert without_commit(switched.json("list")) == without_commit(plain.json("list"))
    assert without_commit(switched.json("show", "G")) == without_commit(plain.json("show", "G"))
    saves = [
        each.frames("save", "-", "--from", each.blob(), "--json", stdin=edited_scene())
        for each in (plain, switched)
    ]
    assert [save.returncode for save in saves] == [0, 0]
    assert json.loads(saves[0].stdout)["blob"] == json.loads(saves[1].stdout)["blob"]
    assert git(plain.root, "diff", "--name-only", "HEAD^", "HEAD") == git(
        switched.root, "diff", "--name-only", "HEAD^", "HEAD")


@pytest.mark.parametrize("key, value, allowed", [
    ("watch", "hourly", "`tick` or `manual`"),
    ("watch", True, "`tick` or `manual`"),
    ("notify", "email", "`slack` or `off`"),
    ("notify", None, "`slack` or `off`"),
])
def test_any_other_watch_or_notify_value_is_refused_by_name(tmp_path, key, value, allowed):
    game = Game(
        tmp_path / "game", fixture_elements(),
        declaration={"adapter": "scene", "board": DRAWING_PATH, key: value},
    )

    result = game.frames("list")

    assert result.returncode == 1
    assert f"`{key}` must be {allowed}, not {json.dumps(value)}" in result.stderr


IGNORE_EVERYTHING_STUDIO = ".studio/*\n!.studio/VERSION\n!.studio/specs/\n"


@pytest.mark.parametrize("drawing_path", [".studio/board.excalidraw", "design/board.excalidraw"])
def test_a_save_commits_the_drawing_in_a_repository_that_ignores_the_studio_folder(tmp_path, drawing_path):
    game = Game(tmp_path / "game", drawing_path=drawing_path, ignore=IGNORE_EVERYTHING_STUDIO + "design/\n")
    assert git(game.root, "ls-files", drawing_path) == ""

    first = game.frames("save", "-", "--from", "none", "--json", stdin=scene(fixture_elements()))
    assert first.returncode == 0, first.stderr
    second = game.frames("save", "-", "--from", json.loads(first.stdout)["blob"], "--json", stdin=edited_scene())
    assert second.returncode == 0, second.stderr

    assert git(game.root, "show", f"HEAD:{drawing_path}") == edited_scene()
    assert git(game.root, "show", f"HEAD^:{drawing_path}") == scene(fixture_elements())
    assert git(game.root, "diff", "--name-only", "HEAD^", "HEAD") == drawing_path
    assert git(game.root, "status", "--porcelain") == ""
    assert [row["id"] for row in game.json("list")["frames"]] == ["F", "G", "H"]
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(game.root), str(clone)], check=True, capture_output=True)
    assert (clone / drawing_path).read_text(encoding="utf-8") == edited_scene()


def test_a_first_save_is_refused_when_a_drawing_is_already_there(game, tmp_path):
    assert "stale version" in refused(game, tmp_path, loaded_from="none")


def test_the_bridge_templates_ignore_lines_re_include_the_declaration_and_both_record_folders(tmp_path):
    bridge = (STUDIO / "docs" / "STUDIO_BRIDGE_TEMPLATE.md").read_text(encoding="utf-8")
    snippet = re.search(r"```gitignore\n(.*?)```", bridge, re.DOTALL).group(1)
    project = tmp_path / "game"
    project.mkdir()
    git(project, "init", "-q", "-b", "main")
    (project / ".gitignore").write_text(textwrap.dedent(snippet), encoding="utf-8")
    kept = [".studio/board.json", ".studio/frames/F/event.json", ".studio/deliveries/wall/attempt.json"]

    ignored = subprocess.run(
        ["git", "-C", str(project), "check-ignore", "--no-index", *kept, ".studio/output/run.json",
         ".studio/board-state/s/table.json"],
        capture_output=True, text=True,
    ).stdout.split()

    assert ignored == [".studio/output/run.json", ".studio/board-state/s/table.json"]
