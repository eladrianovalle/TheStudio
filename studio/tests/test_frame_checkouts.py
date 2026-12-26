import pytest

import frame_commands
import frame_state
from frame_support import CRITERION, Desk, changed, cli, clone_of, new_game, with_spare_parts
from test_frames import git


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)


def in_another_process(root, *arguments):
    done = cli(root, *arguments)
    assert done.returncode == 0, done.stderr


def on_the_nth_head_read(monkeypatch, nth, act):
    read_head = frame_commands.checkout_head
    calls = []

    def reading(checkout):
        calls.append(checkout)
        if len(calls) == nth:
            act()
        return read_head(checkout)

    monkeypatch.setattr(frame_commands, "checkout_head", reading)
    return calls


def test_a_build_that_took_the_frame_holds_it_in_the_design_checkout(desk, tmp_path):
    mark = desk.wrote("ready", "H")
    build = clone_of(desk.root, tmp_path / "build")
    desk.wrote("take", "H", mark["id"], root=build)
    build_head = desk.head(build)
    covering = f"H={build}"
    assert desk.states("H") == ["ready"] and desk.state("H", root=build) == "in_progress"

    dropped = desk.refusal("drop", "H", "Changed my mind.", "--build", covering)
    above = desk.refusal("drop", "G", "Changed my mind.", "--build", covering)
    edited = desk.save_refusal(changed(with_spare_parts(), "h1", text="A cloud"), "--build", covering)
    change = desk.wrote("change", "H", "--build", covering)
    desk.saved(changed(with_spare_parts(), "h1", text="A cloud"), "--build", covering)

    assert "being built: a build that has not merged covers H, so H cannot be dropped" in dropped
    assert "being built: a build that has not merged covers H, so G cannot be dropped" in above
    assert 'H: item h1 edited (was "A puff of dust", now "A cloud")' in edited
    assert change["drops"] == [] and change["baseline"] == mark["snapshot"]
    assert [entry["standing"] for entry in desk.shown("H")["conversation"] if entry["id"] == mark["id"]] == [True]
    assert desk.shown("H")["open_changes"] == [change["id"]]
    assert desk.head(build) == build_head


def test_without_the_build_input_change_takes_the_mark_back(desk):
    mark = desk.wrote("ready", "H")

    assert desk.wrote("change", "H")["drops"] == [mark["id"]]


def a_build_with_a_delivered_unit(desk, tmp_path):
    build = clone_of(desk.root, tmp_path / "build")
    desk.spec("H", [("wall", [CRITERION])], root=build)
    desk.deliver("wall", root=build)
    return build


@pytest.mark.parametrize("ended", [None, "send"])
def test_in_the_build_checkout_a_frames_own_approval_waits_for_the_design_checkouts_change(desk, tmp_path, ended):
    build = a_build_with_a_delivered_unit(desk, tmp_path)
    change = desk.wrote("change", "H", "--build", f"H={build}")
    named = change["id"]
    if ended is not None:
        desk.saved(changed(with_spare_parts(), "h1", text="A cloud"), "--build", f"H={build}")
        named = desk.wrote(ended, "H", "--build", f"H={build}")["id"]
    design_head = desk.head()
    before = desk.head(build)

    approved = desk.decide("unit.wall", "approve", "--design", desk.root, who="Cy", root=build)
    said = desk.decide_refusal("H", "approve", "--design", desk.root, who="Cy", root=build)

    assert git(build, "log", "--format=%s", f"{before}..HEAD").splitlines() == ["frames: approved unit.wall"]
    assert approved["then"]["committed"] is False and approved["then"]["frame"] == "H"
    assert "waits for its change in the design checkout" in approved["then"]["refused"]
    assert named in approved["then"]["refused"] and named in said
    assert "Nothing was written" not in approved["then"]["refused"]
    assert desk.states("unit.wall", "H", root=build) == ["approved", "delivered"]
    assert desk.head() == design_head
    text = frame_commands.format_written(approved)
    assert "H was not approved with it and reads delivered: waiting change" in text


def test_with_no_change_in_the_design_checkout_the_last_unit_approves_the_frame_too(desk, tmp_path):
    build = a_build_with_a_delivered_unit(desk, tmp_path)

    approved = desk.decide("unit.wall", "approve", "--design", desk.root, who="Cy", root=build)

    assert approved["then"]["committed"] is True
    assert desk.states("unit.wall", "H", root=build) == ["approved", "approved"]


def test_a_build_on_a_container_covers_its_ready_part_and_a_build_on_the_part_leaves_the_container_free(
    desk, tmp_path,
):
    desk.wrote("drop", "K", "Not this sprint.")
    desk.wrote("ready", "H")
    build = clone_of(desk.root, tmp_path / "build")
    assert desk.head(build) == desk.head()
    assert [(desk.rows()[a]["state"], desk.rows()[a]["held"]) for a in ("G", "H")] == [("ready", False), ("ready", True)]
    container_edit = changed(with_spare_parts(), "g1", text="Jump twice")
    part_edit = changed(with_spare_parts(), "h1", text="A cloud")

    on_the_container = [desk.save_refusal(edit, "--build", f"G={build}") for edit in (container_edit, part_edit)]
    on_the_part = desk.save_refusal(part_edit, "--build", f"H={build}")
    with_no_input = desk.save_refusal(part_edit)
    unreadable = desk.save_refusal(container_edit, "--build", f"G={tmp_path / 'nowhere'}")
    lacking = desk.save_refusal(container_edit, "--build", f"Z={build}")
    both = desk.save_refusal(container_edit, "--build", f"G={build}", "--build", f"H={build}")
    itself = desk.save_refusal(container_edit, "--build", f"G={desk.root}")
    desk.saved(container_edit, "--build", f"H={build}")

    assert 'G: item g1 edited (was "Jump off a wall", now "Jump twice")' in on_the_container[0]
    assert 'H: item h1 edited (was "A puff of dust", now "A cloud")' in on_the_container[1]
    assert "H: item h1 edited" in on_the_part and "H: item h1 edited" in with_no_input
    assert "unreadable checkout: `--build G=" in unreadable and "nowhere" in unreadable
    assert "no such frame: the drawing in the checkout of `--build Z=" in lacking
    assert "overlapping builds" in both and "--build G=" in both and "--build H=" in both
    assert "unreadable checkout" in itself and "the checkout this command writes in" in itself
    assert [entry["text"] for entry in desk.shown("G")["intent"]] == ["Jump twice"]


def test_with_no_build_input_the_container_is_free_in_one_checkout(desk):
    desk.wrote("drop", "K", "Not this sprint.")
    desk.wrote("ready", "H")

    desk.saved(changed(with_spare_parts(), "g1", text="Jump twice"))

    assert [entry["text"] for entry in desk.shown("G")["intent"]] == ["Jump twice"]


def two_builds(desk, tmp_path):
    first = clone_of(desk.root, tmp_path / "build-on-g")
    second = clone_of(desk.root, tmp_path / "build-on-q")
    return first, second, ["--build", f"G={first}", "--build", f"Q={second}"]


def test_one_save_editing_the_frames_of_two_builds_is_refused_whole_when_one_of_them_is_held(desk, tmp_path):
    first, second, builds = two_builds(desk, tmp_path)
    assert [(desk.rows()[a]["state"], desk.rows()[a]["held"]) for a in ("G", "Q")] == [("draft", False)] * 2
    change = desk.wrote("change", "G", *builds)
    only_g = changed(with_spare_parts(), "g1", text="Jump twice")

    refused = desk.save_refusal(changed(only_g, "q1", text="A boom"), *builds)
    desk.saved(only_g, *builds)

    assert change["drops"] == [] and change["baseline"]["intent"] == [{"id": "g1", "text": "Jump off a wall"}]
    assert [line.strip() for line in refused.splitlines()[1:-1]] == ['Q: item q1 edited (was "A thud", now "A boom")']
    assert [entry["text"] for entry in desk.shown("G")["intent"]] == ["Jump twice"]
    assert [entry["text"] for entry in desk.shown("Q")["intent"]] == ["A thud"]


@pytest.mark.parametrize("moving", ["first", "second"])
def test_a_build_whose_head_moves_while_the_save_is_checked_makes_the_save_start_over(
    desk, tmp_path, monkeypatch, moving,
):
    first, second, builds = two_builds(desk, tmp_path)
    moved = first if moving == "first" else second
    checks = []
    check_the_hold = frame_state.held_changes
    monkeypatch.setattr(frame_state, "held_changes", lambda *arguments: checks.append(1) or check_the_hold(*arguments))
    calls = on_the_nth_head_read(monkeypatch, 1, lambda: in_another_process(moved, "say", "F", "The build goes on."))

    desk.saved(changed(with_spare_parts(), "k1", text="Land hard"), *builds)

    assert len(checks) == 2 and len(calls) >= 3
    assert [entry["text"] for entry in desk.shown("K")["intent"]] == ["Land hard"]


def test_a_save_that_starts_over_is_judged_against_the_builds_new_head(desk, tmp_path, monkeypatch):
    first, second, builds = two_builds(desk, tmp_path)
    on_the_nth_head_read(monkeypatch, 1, lambda: in_another_process(first, "ready", "K"))

    refused = desk.save_refusal(changed(with_spare_parts(), "k1", text="Land hard"), *builds)

    assert [line.strip() for line in refused.splitlines()[1:-1]] == [
        'K: item k1 edited (was "Land softly", now "Land hard")']


def test_a_save_retries_a_refusal_when_the_build_releases_the_frame(desk, tmp_path, monkeypatch):
    first, _, builds = two_builds(desk, tmp_path)
    desk.wrote("ready", "K", root=first)
    on_the_nth_head_read(monkeypatch, 1, lambda: in_another_process(first, "drop", "K", "Leave it for later."))

    desk.saved(changed(with_spare_parts(), "k1", text="Land hard"), *builds)

    assert [entry["text"] for entry in desk.shown("K")["intent"]] == ["Land hard"]


def test_a_checkout_that_moves_at_every_check_is_refused_and_nothing_is_saved(desk, tmp_path, monkeypatch):
    first, second, builds = two_builds(desk, tmp_path)
    read_head = frame_commands.checkout_head

    def always_moving(checkout):
        in_another_process(first, "say", "F", "The build goes on.")
        return read_head(checkout)

    monkeypatch.setattr(frame_commands, "checkout_head", always_moving)

    assert "moving checkouts" in desk.save_refusal(changed(with_spare_parts(), "k1", text="Land hard"), *builds)


def test_a_change_committed_while_a_direct_approval_is_checked_makes_it_start_over_and_be_refused(
    desk, tmp_path, monkeypatch,
):
    build = clone_of(desk.root, tmp_path / "build")
    mark = desk.wrote("ready", "H", "--mode", "hand", root=build)
    desk.wrote("take", "H", mark["id"], root=build)
    desk.wrote("handin", "H", "Done by hand.", root=build)
    calls = on_the_nth_head_read(
        monkeypatch, 1, lambda: in_another_process(desk.root, "change", "H", "--build", f"H={build}"))

    refused = desk.decide_refusal("H", "approve", "--design", desk.root, who="Cy", root=build)

    assert len(calls) == 1
    assert "waiting change: H waits for its change in the design checkout" in refused
    assert desk.shown("H")["open_changes"] != [] and desk.state("H", root=build) == "delivered"


def test_a_change_committed_after_the_last_units_approval_leaves_that_approval_and_refuses_the_frames(
    desk, tmp_path, monkeypatch,
):
    build = a_build_with_a_delivered_unit(desk, tmp_path)
    before = desk.head(build)
    calls = on_the_nth_head_read(
        monkeypatch, 2, lambda: in_another_process(desk.root, "change", "H", "--build", f"H={build}"))

    approved = desk.decide("unit.wall", "approve", "--design", desk.root, who="Cy", root=build)

    assert len(calls) == 2
    assert git(build, "log", "--format=%s", f"{before}..HEAD").splitlines() == ["frames: approved unit.wall"]
    assert approved["then"]["committed"] is False
    assert "waits for its change in the design checkout" in approved["then"]["refused"]
    assert desk.states("unit.wall", "H", root=build) == ["approved", "delivered"]


def test_a_hand_in_given_the_design_checkout_waits_for_its_open_change_and_answers_its_sent_one(desk, tmp_path):
    mark = desk.wrote("ready", "H", "--mode", "hand")
    desk.wrote("take", "H", mark["id"])
    desk.wrote("handin", "H", "Done by hand.")
    build = clone_of(desk.root, tmp_path / "build")
    desk.wrote("change", "H", "--build", f"H={build}")

    while_open = desk.refusal("handin", "H", "Done again.", "--design", desk.root, root=build)
    desk.saved(changed(with_spare_parts(), "h1", text="A cloud"), "--build", f"H={build}")
    sent = desk.wrote("send", "H", "--build", f"H={build}")
    unseeing = desk.wrote("handin", "H", "Done again, unseen.", root=build)
    seeing = desk.wrote("handin", "H", "Done as a cloud.", "--design", desk.root, root=build)

    assert "open change: a change is open on H in the design checkout" in while_open
    assert unseeing["answers"] == []
    assert seeing["answers"] == [sent["id"]]

    git(desk.root, "pull", "-q", "--no-rebase", "--no-edit", str(build), "main")
    assert desk.shown("H")["changes"] == []
    assert desk.shown("H")["basis"] == seeing["id"]


def test_a_design_checkout_that_became_unreadable_after_the_last_units_approval_leaves_that_approval_written(
    desk, tmp_path, monkeypatch,
):
    build = a_build_with_a_delivered_unit(desk, tmp_path)
    before = desk.head(build)
    open_world = frame_commands.open_world
    reads = []

    def reading(root, build_options=(), design_option=None):
        reads.append(root)
        if len(reads) == 2:
            desk.root.rename(tmp_path / "moved-away")
        return open_world(root, build_options, design_option)

    monkeypatch.setattr(frame_commands, "open_world", reading)

    approved = desk.decide("unit.wall", "approve", "--design", desk.root, who="Cy", root=build)

    assert len(reads) == 2
    assert approved["committed"] is True and approved["event"]["frame"] == "unit.wall"
    assert git(build, "log", "--format=%s", f"{before}..HEAD").splitlines() == ["frames: approved unit.wall"]
    assert approved["then"]["committed"] is False and approved["then"]["frame"] is None
    assert "unreadable checkout: `--design" in approved["then"]["refused"]
    assert "Nothing was written" not in approved["then"]["refused"]
    assert desk.states("unit.wall", "H", root=build) == ["approved", "delivered"]
    text = frame_commands.format_written(approved)
    assert text.splitlines()[0].startswith(f"wrote approved {approved['event']['id']} on unit.wall in commit ")
    assert "the frame unit.wall sits in was not read again, so it was not approved with it: unreadable checkout" in text
