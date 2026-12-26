import json
import os
import re
import subprocess
import sys

import pytest

import frame_events
import frames
from test_frames import (
    DRAWING_PATH,
    IGNORE_EVERYTHING_STUDIO,
    RUN_PHASE,
    SEATS,
    Game,
    fixture_elements,
    frame_element,
    git,
    item,
    scene,
)

AGENT_VARIABLES = ("CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SESSION_ID")
TWIN_VARIABLES = {"claude": "CLAUDECODE", "codex": "CODEX_THREAD_ID"}
OWNERSHIP_PATH_OF_H = [
    {"frame": "H", "owners": None},
    {"frame": "G", "owners": None},
    {"frame": "F", "owners": ["design"], "holders": ["Ana"]},
]
INTENT_OF_H = {"role": "intent", "chain": OWNERSHIP_PATH_OF_H}
FIRST_ID = "00000000-0000-4000-8000-000000000001"
SECOND_ID = "00000000-0000-4000-8000-000000000002"
WRITER_STEPS = ("say", "link", "drop", "ready", "take", "handin", "change", "send", "change", "accept")


@pytest.fixture
def game(tmp_path):
    return Game(tmp_path / "game", fixture_elements())


def act(game, *arguments, who="Ana", twin=None, root=None):
    environment = {name: value for name, value in os.environ.items() if name not in AGENT_VARIABLES}
    environment.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.name", GIT_CONFIG_VALUE_0=who)
    if twin is not None:
        environment[TWIN_VARIABLES[twin]] = "1"
    return subprocess.run(
        [sys.executable, str(RUN_PHASE), "frames", *arguments],
        cwd=str(root or game.root), capture_output=True, text=True, env=environment,
    )


def wrote(game, *arguments, **options):
    result = act(game, *arguments, "--json", **options)
    assert result.returncode == 0, result.stderr
    written = json.loads(result.stdout)
    assert written["committed"] is True
    return written["event"]


def refusal(game, *arguments, **options):
    head = game.head()
    status = git(game.root, "status", "--porcelain", "--untracked-files=all", "--ignored")
    result = act(game, *arguments, **options)
    assert result.returncode == 1, result.stdout
    assert result.stdout == ""
    assert game.head() == head
    assert git(game.root, "status", "--porcelain", "--untracked-files=all", "--ignored") == status
    return result.stderr


def shown(game, address="H", root=None):
    result = act(game, "show", address, "--json", root=root)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["frame"]


def entry(game, event_id, address="H", root=None):
    for line in shown(game, address, root)["conversation"]:
        for candidate in [line] + line.get("answers", []):
            if candidate["id"] == event_id:
                return candidate
    raise AssertionError(f"{event_id} is not in the conversation of {address}")


def committed_event(game, event, root=None):
    path = frame_events.event_path(event["frame"], event["id"])
    return json.loads(git(root or game.root, "show", f"HEAD:{path}"))


def hand_written(game, address, event_id, **fields):
    event = {
        "v": 1, "id": event_id, "frame": address, "at": "2026-12-15T01:02:03Z", "type": "ready", "text": None,
        "re": None, "by": "Ana", "via": None, "authority": INTENT_OF_H, "mode": "build",
    }
    event.update(fields)
    path = frame_events.event_path(address, event_id)
    game.write(path, json.dumps(event))
    git(game.root, "add", "-f", path)
    git(game.root, "commit", "-q", "-m", "an event written by hand")
    return path


def taken_frame(game, mode="build"):
    mark = wrote(game, "ready", "H", "--mode", mode)
    wrote(game, "take", "H", mark["id"])
    return mark


def hand_over_the_seat(game):
    game.write(".studio/board.json", json.dumps(
        {"adapter": "scene", "board": DRAWING_PATH, "seats": dict(SEATS, design=["Dee"])}))
    game.commit_all("Dee takes the design seat")


def hand_over_the_frame(game):
    elements = fixture_elements()
    elements[0] = frame_element("F", "Movement", owners={"intent": ["art"], "signoff": ["qa"]})
    game.write(DRAWING_PATH, scene(elements))
    game.commit_all("art takes the frame's intent")


def squash_merged_fresh_clone(game, tmp_path):
    git(game.root, "switch", "-q", "main")
    git(game.root, "merge", "-q", "--squash", "work")
    git(game.root, "commit", "-q", "-m", "squash the work branch")
    assert git(game.root, "rev-list", "--count", "--merges", "HEAD") == "0"
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(game.root), str(clone)], check=True, capture_output=True)
    return clone


def walk_every_writer(game):
    written = []
    marks = []
    for step in WRITER_STEPS:
        arguments = {
            "say": ["say", "H", "Should the dust be grey?", "--question"],
            "link": ["link", "H", "--kind", "pr", "--ref", "https://example.com/pr/7"],
            "drop": ["drop", "H", "Not this sprint."],
            "ready": ["ready", "H", "--mode", "hand"],
            "take": ["take", "H", *marks],
            "handin": ["handin", "H", "Drew the puff by hand."],
            "change": ["change", "H"],
            "send": ["send", "H"],
            "accept": ["accept", "H"],
        }[step]
        before = game.head()
        event = wrote(game, *arguments)
        if step == "ready":
            marks.append(event["id"])
        written.append((step, before, event))
    return written


def test_every_writer_commits_exactly_one_new_event_file_and_keeps_other_staged_work(game):
    game.write("notes.md", "staged, and not part of any event\n")
    git(game.root, "add", "notes.md")

    written = walk_every_writer(game)

    assert [event["type"] for _, _, event in written] == [
        "question", "link", "dropped", "ready", "taken", "handed_in", "change_opened", "change_sent",
        "change_opened", "no_build",
    ]
    assert {step for step, _, _ in written} == {
        "say", "ready", "take", "handin", "drop", "change", "send", "accept", "link"}
    after = [before for _, before, _ in written[1:]] + [game.head()]
    for (step, before, event), commit in zip(written, after):
        path = frame_events.event_path("H", event["id"])
        assert git(game.root, "rev-parse", f"{commit}^") == before, step
        assert git(game.root, "diff", "--name-status", before, commit) == f"A\t{path}", step
        assert json.loads(git(game.root, "show", f"{commit}:{path}")) == event, step
        assert json.loads((game.root / path).read_text(encoding="utf-8")) == event, step
        assert git(game.root, "log", "-1", "--format=%s", commit) == f"frames: {event['type']} H", step
    assert git(game.root, "status", "--porcelain") == "A  notes.md"
    assert git(game.root, "diff", "--cached", "--name-only") == "notes.md"


def test_an_event_names_who_wrote_it_for_whom_and_when(game):
    in_person = wrote(game, "say", "H", "A thought.")
    by_twin = wrote(game, "say", "H", "A thought from a twin.", twin="codex")

    assert (in_person["v"], in_person["frame"], in_person["type"], in_person["text"]) == (1, "H", "note", "A thought.")
    assert (in_person["by"], in_person["via"], in_person["authority"], in_person["re"]) == ("Ana", None, None, None)
    assert (by_twin["by"], by_twin["via"]) == ("Ana", "codex")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", in_person["at"])
    assert frame_events.EVENT_ID.fullmatch(in_person["id"])
    assert in_person["id"] != by_twin["id"]


def test_show_prints_the_conversation_with_who_role_runtime_and_time_and_answers_under_their_question(game):
    question = wrote(game, "say", "H", "Should the dust be grey?", "--question", who="Cy", twin="claude")
    note = wrote(game, "say", "H", "Looks close.", who="Ben")
    answer = wrote(game, "say", "H", "Grey.", "--answer", question["id"])
    other = wrote(game, "say", "H", "And how big?", "--question", who="Ben")

    frame = shown(game)
    text = act(game, "show", "H").stdout.splitlines()

    listed = {line["id"]: line for line in frame["conversation"]}
    assert set(listed) == {question["id"], note["id"], other["id"]}
    assert (listed[question["id"]]["by"], listed[question["id"]]["role"], listed[question["id"]]["via"]) == (
        "Cy", None, "claude")
    assert listed[question["id"]]["at"] == question["at"]
    assert [(line["id"], line["by"], line["role"], line["via"], line["text"])
            for line in listed[question["id"]]["answers"]] == [(answer["id"], "Ana", "intent", None, "Grey.")]
    assert listed[question["id"]]["open"] is False
    assert listed[other["id"]]["open"] is True and listed[other["id"]]["answers"] == []
    assert frame["open_questions"] == [{"id": other["id"], "by": "Ben", "text": "And how big?"}]

    start = text.index("conversation:")
    asked = next(index for index, line in enumerate(text) if question["id"] in line)
    assert asked > start
    assert text[asked] == f"  {question['at']}  Cy (no role, claude)  question  {question['id']}  \"Should the dust be grey?\""
    assert text[asked + 1] == f"      {answer['at']}  Ana (intent, in person)  answer  {answer['id']}  \"Grey.\""
    assert f"  {note['at']}  Ben (no role, in person)  note  {note['id']}  \"Looks close.\"" in text
    assert text[text.index("open questions:") + 1:] == [f"  {other['id']}  \"And how big?\"  asked by Ben"]


def test_a_question_closes_only_on_an_in_person_answer_from_a_holder_of_the_intent_seat(game):
    question = wrote(game, "say", "H", "Should the dust be grey?", "--question", who="Cy")

    outsider = wrote(game, "say", "H", "I would say grey.", "--answer", question["id"], who="Ben")
    assert outsider["authority"] is None
    assert [open_question["id"] for open_question in shown(game)["open_questions"]] == [question["id"]]

    twin = wrote(game, "say", "H", "Grey, says the twin.", "--answer", question["id"], twin="claude")
    assert twin["authority"] == INTENT_OF_H
    assert [open_question["id"] for open_question in shown(game)["open_questions"]] == [question["id"]]
    assert len(entry(game, question["id"])["answers"]) == 2

    owner = wrote(game, "say", "H", "Grey.", "--answer", question["id"])
    assert owner["authority"] == INTENT_OF_H and owner["via"] is None and owner["re"] == question["id"]
    assert shown(game)["open_questions"] == []
    assert len(entry(game, question["id"])["answers"]) == 3


def test_an_answer_must_name_a_question_on_its_frame(game):
    question = wrote(game, "say", "G", "About the wall?", "--question")
    note = wrote(game, "say", "H", "Not a question.")

    assert "no such question" in refusal(game, "say", "H", "Grey.", "--answer", question["id"])
    assert "no such question" in refusal(game, "say", "H", "Grey.", "--answer", note["id"])


def test_an_answer_claiming_an_owner_who_did_not_write_it_closes_nothing(game):
    question = wrote(game, "say", "H", "Should the dust be grey?", "--question")
    hand_written(game, "H", FIRST_ID, type="answer", text="Grey.", re=question["id"], by="Ben")

    assert [open_question["id"] for open_question in shown(game)["open_questions"]] == [question["id"]]
    assert entry(game, FIRST_ID)["counts"] is False


def test_a_closed_question_stays_closed_after_the_seat_changes_hands_and_a_squash_merge_in_a_fresh_clone(
    game, tmp_path,
):
    git(game.root, "switch", "-q", "-c", "work")
    question = wrote(game, "say", "H", "Should the dust be grey?", "--question", who="Cy")
    still_open = wrote(game, "say", "H", "And how big?", "--question", who="Cy")
    answer = wrote(game, "say", "H", "Grey.", "--answer", question["id"])
    hand_over_the_seat(game)

    clone = squash_merged_fresh_clone(game, tmp_path)

    frame = shown(game, root=clone)
    assert frame["owners"]["intent"]["seats"] == [{"seat": "design", "holders": ["Dee"]}]
    assert [open_question["id"] for open_question in frame["open_questions"]] == [still_open["id"]]
    closed = entry(game, question["id"], root=clone)
    assert closed["open"] is False
    assert [(line["id"], line["by"], line["role"]) for line in closed["answers"]] == [(answer["id"], "Ana", "intent")]
    assert "Dee does not hold" not in refusal(game, "say", "H", "x", "--answer", FIRST_ID)


@pytest.mark.parametrize("twin", [None, "claude", "codex"])
def test_ready_is_accepted_from_a_holder_of_the_intent_seat_or_their_twin_and_stores_the_ownership_path(game, twin):
    mark = wrote(game, "ready", "H", twin=twin)

    assert mark["type"] == "ready" and mark["mode"] == "build"
    assert (mark["by"], mark["via"]) == ("Ana", twin)
    assert mark["authority"] == {"role": "intent", "chain": OWNERSHIP_PATH_OF_H}
    assert committed_event(game, mark) == mark
    line = entry(game, mark["id"])
    assert (line["counts"], line["standing"], line["role"], line["via"]) == (True, True, "intent", twin)


def test_the_ownership_path_ends_at_the_frame_that_declares_the_owner(game):
    assert "has parts: G holds H" in refusal(game, "ready", "G")
    wrote(game, "drop", "H", "Not this sprint.")

    mark = wrote(game, "ready", "G")

    assert mark["authority"]["chain"] == OWNERSHIP_PATH_OF_H[1:]
    assert "has parts: F holds G" in refusal(game, "ready", "F")


def test_a_container_cannot_be_marked_ready_while_a_part_counts_unless_it_was_dropped(game):
    assert "has parts: G holds H" in refusal(game, "ready", "G")

    wrote(game, "drop", "G", "Pause the wall jump.")

    assert wrote(game, "ready", "G")["snapshot"]["parts"] == ["H"]


@pytest.mark.parametrize("who, twin", [("Ben", None), ("Ben", "claude"), ("Cy", None), ("Nobody", None)])
def test_ready_is_refused_from_anyone_who_does_not_hold_the_intent_seat(game, who, twin):
    message = refusal(game, "ready", "H", who=who, twin=twin)

    assert "not an intent owner" in message
    assert who in message and "design" in message and "Ana" in message
    assert shown(game)["conversation"] == []


def test_ready_is_refused_on_a_frame_no_owner_can_be_found_for_and_on_one_that_is_not_drawn(tmp_path):
    game = Game(tmp_path / "game", [frame_element("L", "Loose")])

    assert "no intent owner" in refusal(game, "ready", "L")
    assert "no such frame" in refusal(game, "ready", "Z")
    assert "no such frame" in refusal(game, "say", "Z", "Hello?")


def test_two_seats_on_one_role_give_every_holder_once(tmp_path):
    elements = [frame_element("L", "Shared", owners={"intent": ["design", "art", "ghost"]})]
    game = Game(tmp_path / "game", elements, declaration={
        "adapter": "scene", "board": DRAWING_PATH, "seats": {"design": ["Ana", "Cy"], "art": ["Cy", "Dee"]}})

    mark = wrote(game, "ready", "L", who="Dee")

    assert mark["authority"]["chain"] == [
        {"frame": "L", "owners": ["design", "art"], "holders": ["Ana", "Cy", "Dee"]}]


@pytest.mark.parametrize("step", ["handin", "drop"])
@pytest.mark.parametrize("text", [(), ("",), ("   ",)])
def test_handin_and_drop_are_refused_without_text(game, step, text):
    taken_frame(game, mode="hand")

    assert "no text" in refusal(game, step, "H", *text)


def test_say_is_refused_without_text(game):
    assert "no text" in refusal(game, "say", "H", " ")


@pytest.mark.parametrize("step", ["drop", "change", "send", "accept"])
def test_drop_change_send_and_accept_are_refused_from_a_twin(game, step):
    taken_frame(game)
    if step in ("send", "accept"):
        wrote(game, "change", "H")
    arguments = [step, "H", "No longer wanted."] if step == "drop" else [step, "H"]

    message = refusal(game, *arguments, twin="claude")

    assert "needs a person" in message and "claude" in message
    assert wrote(game, *arguments)["via"] is None


@pytest.mark.parametrize("step", ["take", "handin"])
def test_take_and_handin_are_accepted_from_a_twin(game, step):
    mark = wrote(game, "ready", "H", "--mode", "hand")
    if step == "handin":
        wrote(game, "take", "H", mark["id"])
    arguments = ["take", "H", mark["id"]] if step == "take" else ["handin", "H", "Drew it."]

    event = wrote(game, *arguments, twin="claude")

    assert (event["via"], event["authority"]) == ("claude", INTENT_OF_H)
    assert entry(game, event["id"])["counts"] is True


@pytest.mark.parametrize("step", ["take", "handin", "drop", "change", "send", "accept"])
def test_every_owner_step_is_refused_from_someone_who_does_not_hold_the_intent_seat(game, step):
    mark = taken_frame(game, mode="hand")
    if step in ("send", "accept"):
        wrote(game, "change", "H")
    arguments = {"take": [mark["id"]], "handin": ["Drew it."], "drop": ["No."]}.get(step, [])

    assert "not an intent owner" in refusal(game, step, "H", *arguments, who="Ben")


def test_drop_is_refused_once_the_frame_or_one_under_it_has_a_hand_in(game):
    taken_frame(game, mode="hand")
    hand_in = wrote(game, "handin", "H", "Drew the puff by hand.")

    assert "has a hand-in: H" in refusal(game, "drop", "H", "Changed my mind.")
    assert "has a hand-in: H" in refusal(game, "drop", "G", "Changed my mind.")
    assert "has a hand-in: H" in refusal(game, "drop", "F", "Changed my mind.")
    assert (hand_in["text"], hand_in["replaces"], hand_in["answers"]) == ("Drew the puff by hand.", [], [])


def test_drop_lists_every_mark_on_the_frame_and_a_never_marked_frame_can_be_dropped(game):
    first = wrote(game, "ready", "H")
    second = wrote(game, "ready", "H")
    dropped = wrote(game, "drop", "H", "Not this sprint.")
    unmarked = wrote(game, "drop", "G", "Nor this.")

    assert dropped["drops"] == sorted([first["id"], second["id"]])
    assert dropped["text"] == "Not this sprint."
    assert unmarked["drops"] == []
    assert entry(game, first["id"])["standing"] is False
    assert entry(game, second["id"])["standing"] is False


def test_take_is_refused_unless_it_names_a_standing_ready_event_on_the_frame(game):
    elsewhere = wrote(game, "drop", "H", "Later.")
    mark_on_g = wrote(game, "ready", "G")
    note = wrote(game, "say", "H", "Not a mark.")
    dropped_mark = wrote(game, "ready", "H")
    wrote(game, "drop", "H", "Not this sprint.")

    for named in (FIRST_ID, mark_on_g["id"], note["id"], elsewhere["id"], dropped_mark["id"]):
        assert "no standing mark" in refusal(game, "take", "H", named)

    standing = wrote(game, "ready", "H")
    assert standing["id"] in refusal(game, "take", "H", dropped_mark["id"])
    taken = wrote(game, "take", "H", standing["id"])
    assert (taken["type"], taken["re"], taken["authority"]) == ("taken", standing["id"], INTENT_OF_H)


def test_a_taken_event_stops_counting_when_its_mark_is_dropped(game):
    mark = wrote(game, "ready", "H")
    taken = wrote(game, "take", "H", mark["id"])
    assert entry(game, taken["id"])["counts"] is True

    wrote(game, "drop", "H", "Not this sprint.")

    assert entry(game, taken["id"])["counts"] is False
    assert entry(game, mark["id"])["standing"] is False
    assert "(does not count)" in next(
        line for line in act(game, "show", "H").stdout.splitlines() if taken["id"] in line)


def test_ready_records_the_frames_items_parent_and_parts(game):
    wrote(game, "drop", "H", "Not this sprint.")

    mark = wrote(game, "ready", "G", "--mode", "hand")

    assert mark["mode"] == "hand"
    assert mark["snapshot"] == {
        "intent": [{"id": "r1", "text": "Jump off a wall"}, {"id": "t2", "text": "Feels floaty"}],
        "parent": "F",
        "parts": ["H"],
    }
    root_mark = wrote(game, "ready", "H")
    assert root_mark["snapshot"] == {"intent": [], "parent": "G", "parts": []}


def test_a_snapshot_does_not_move_when_the_drawing_is_rearranged(tmp_path):
    elements = [
        frame_element("L", "Leaf", owners={"intent": ["design"]}),
        item("b", "text", "L", text="second"),
        item("a", "text", "L", text="first"),
    ]
    forward = Game(tmp_path / "forward", elements)
    backward = Game(tmp_path / "backward", list(reversed(elements)))

    assert wrote(forward, "ready", "L")["snapshot"] == wrote(backward, "ready", "L")["snapshot"] == {
        "intent": [{"id": "a", "text": "first"}, {"id": "b", "text": "second"}], "parent": None, "parts": []}


def test_change_on_a_taken_frame_records_its_items_parent_and_parts_as_the_baseline(game):
    wrote(game, "drop", "H", "Not this sprint.")
    mark = wrote(game, "ready", "G")
    wrote(game, "take", "G", mark["id"])

    change = wrote(game, "change", "G")

    assert change["type"] == "change_opened"
    assert change["baseline"] == mark["snapshot"]
    assert change["baseline"]["parts"] == ["H"] and change["baseline"]["parent"] == "F"
    assert change["drops"] == []
    assert shown(game, "G")["open_changes"] == [change["id"]]
    assert entry(game, mark["id"], "G")["standing"] is True


def test_change_on_a_mark_nobody_has_taken_takes_the_mark_back_and_take_naming_it_is_refused(game):
    mark = wrote(game, "ready", "H")

    change = wrote(game, "change", "H")

    assert (change["drops"], change["baseline"]) == ([mark["id"]], None)
    assert shown(game)["open_changes"] == []
    assert entry(game, mark["id"])["standing"] is False
    assert "no standing mark" in refusal(game, "take", "H", mark["id"])
    assert "no open change" in refusal(game, "send", "H")
    assert "free frame" in refusal(game, "change", "H")
    assert "has parts" in refusal(game, "ready", "G")


def test_change_is_refused_on_a_frame_nobody_marked_and_while_a_change_is_open(game):
    assert "free frame" in refusal(game, "change", "H")
    taken_frame(game)
    wrote(game, "change", "H")

    assert "open change" in refusal(game, "change", "H")


def test_take_and_handin_are_refused_while_a_change_is_open(game):
    mark = taken_frame(game, mode="hand")
    change = wrote(game, "change", "H")

    assert change["id"] in refusal(game, "take", "H", mark["id"])
    assert "open change" in refusal(game, "handin", "H", "Drew it.")

    wrote(game, "accept", "H")
    assert wrote(game, "handin", "H", "Drew it.")["type"] == "handed_in"


@pytest.mark.parametrize("step, kind", [("send", "change_sent"), ("accept", "no_build")])
def test_send_and_accept_list_every_open_change_and_are_refused_when_none_is_open(game, step, kind):
    taken_frame(game)
    assert "no open change" in refusal(game, step, "H")
    git(game.root, "switch", "-q", "-c", "one")
    first = wrote(game, "change", "H")
    git(game.root, "switch", "-q", "-c", "two", "main")
    second = wrote(game, "change", "H")
    git(game.root, "merge", "-q", "--no-edit", "one")
    assert shown(game)["open_changes"] == sorted([first["id"], second["id"]])

    ended = wrote(game, step, "H")

    assert ended["type"] == kind
    assert ended["closes"] == sorted([first["id"], second["id"]])
    assert ended["snapshot"] == {"intent": [], "parent": "G", "parts": []}
    assert shown(game)["open_changes"] == []
    assert "no open change" in refusal(game, step, "H")
    assert wrote(game, "change", "H")["baseline"] == ended["snapshot"]


def test_handin_needs_a_taken_hand_mark_and_a_frame_with_no_counted_part(game):
    assert "not taken by hand" in refusal(game, "handin", "H", "Drew it.")
    build_mark = wrote(game, "ready", "H")
    wrote(game, "take", "H", build_mark["id"])
    assert "not taken by hand" in refusal(game, "handin", "H", "Drew it.")
    hand_mark = wrote(game, "ready", "H", "--mode", "hand")
    assert "not taken by hand" in refusal(game, "handin", "H", "Drew it.")
    wrote(game, "take", "H", hand_mark["id"])

    first = wrote(game, "handin", "H", "Drew it.")
    second = wrote(game, "handin", "H", "Drew it again.")

    assert first["replaces"] == [] and second["replaces"] == [first["id"]]
    assert "has parts: G holds H" in refusal(game, "handin", "G", "Drew the wall.")


def edit_under_a_change(game, text):
    wrote(game, "change", "H")
    game.write(DRAWING_PATH, scene(fixture_elements() + [item("t9", "text", "H", text=text)]))
    game.commit_all("the change's edit")


def test_a_link_naming_a_sent_change_or_a_no_build_on_the_same_snapshot_answers_it(game):
    taken_frame(game, mode="hand")
    wrote(game, "handin", "H", "Drew it.")
    edit_under_a_change(game, "Make it grey")
    linked = wrote(game, "send", "H")
    edit_under_a_change(game, "Make it red")
    waiting = wrote(game, "send", "H")
    edit_under_a_change(game, "Make it blue")
    accepted = wrote(game, "send", "H")
    link = wrote(game, "link", "H", "--kind", "spec", "--ref", "specs/dust.md", "--re", linked["id"])
    wrote(game, "change", "H")
    no_build = wrote(game, "accept", "H")

    hand_in = wrote(game, "handin", "H", "Drew it red.")

    assert (link["kind"], link["ref"], link["re"], link["authority"]) == ("spec", "specs/dust.md", linked["id"], None)
    assert no_build["snapshot"] == accepted["snapshot"] != waiting["snapshot"]
    assert hand_in["answers"] == [waiting["id"]]
    line = entry(game, link["id"])
    assert (line["kind"], line["ref"], line["re"], line["counts"]) == ("spec", "specs/dust.md", linked["id"], True)


@pytest.mark.parametrize("kind", ["dropped", "handed_in"])
def test_a_drop_or_a_hand_in_with_no_text_is_ignored_when_read(game, kind):
    mark = taken_frame(game, mode="hand")
    hand_written(game, "H", FIRST_ID, type=kind, text=None, drops=[mark["id"]])
    hand_written(game, "H", SECOND_ID, type=kind, text="With a reason.", drops=[])

    assert entry(game, FIRST_ID)["counts"] is False
    assert entry(game, SECOND_ID)["counts"] is True
    assert entry(game, mark["id"])["standing"] is True


def test_a_sent_change_waits_until_a_hand_in_lists_it(game):
    elements = fixture_elements()
    taken_frame(game, mode="hand")
    wrote(game, "handin", "H", "Drew it.")
    wrote(game, "change", "H")
    game.write(DRAWING_PATH, scene(elements + [item("t9", "text", "H", text="Make it grey")]))
    game.commit_all("the change's edit")
    sent = wrote(game, "send", "H")

    hand_in = wrote(game, "handin", "H", "Drew it grey.")
    later = wrote(game, "handin", "H", "And once more.")

    assert sent["snapshot"]["intent"] == [{"id": "t9", "text": "Make it grey"}]
    assert hand_in["answers"] == [sent["id"]]
    assert later["answers"] == [] and later["replaces"] == [hand_in["id"]]


@pytest.mark.parametrize("handover", [hand_over_the_seat, hand_over_the_frame])
def test_a_ready_event_still_counts_after_a_handover_and_a_squash_merge_in_a_fresh_clone(game, tmp_path, handover):
    git(game.root, "switch", "-q", "-c", "work")
    mark = wrote(game, "ready", "H")
    taken = wrote(game, "take", "H", mark["id"])
    handover(game)
    assert "not an intent owner" in refusal(game, "ready", "H")

    clone = squash_merged_fresh_clone(game, tmp_path)

    assert "Ana" not in json.dumps(shown(game, root=clone)["owners"]["intent"])
    line = entry(game, mark["id"], root=clone)
    assert (line["counts"], line["standing"], line["by"], line["role"]) == (True, True, "Ana", "intent")
    assert entry(game, taken["id"], root=clone)["counts"] is True
    assert committed_event(game, mark, root=clone) == mark


@pytest.mark.parametrize("fields", [
    {"authority": {"role": "intent", "chain": OWNERSHIP_PATH_OF_H[1:]}},
    {"by": "Ben"},
    {"authority": {"role": "intent", "chain": [
        {"frame": "H", "owners": ["design"], "holders": ["Ana"]}, OWNERSHIP_PATH_OF_H[2]]}},
    {"authority": {"role": "signoff", "chain": OWNERSHIP_PATH_OF_H}},
    {"authority": {"role": "intent", "chain": []}},
    {"authority": {"role": "intent", "chain": [{"frame": "H", "owners": None}]}},
    {"authority": None},
])
def test_a_ready_event_whose_path_does_not_start_at_its_frame_or_end_at_its_author_never_counts(game, fields):
    hand_written(game, "H", FIRST_ID, **fields)

    line = entry(game, FIRST_ID)

    assert line["counts"] is False and "standing" not in line
    assert "no standing mark" in refusal(game, "take", "H", FIRST_ID)
    assert "free frame" in refusal(game, "change", "H")


def test_a_hand_written_ready_event_with_a_true_path_counts(game):
    hand_written(game, "H", FIRST_ID)

    assert entry(game, FIRST_ID)["standing"] is True
    assert wrote(game, "take", "H", FIRST_ID)["re"] == FIRST_ID


@pytest.mark.parametrize("kind", ["dropped", "change_opened", "change_sent", "no_build"])
def test_an_in_person_event_written_by_a_twin_is_ignored_when_read(game, kind):
    mark = taken_frame(game)
    hand_written(game, "H", FIRST_ID, type=kind, via="claude", text="By a twin.", drops=[mark["id"]])

    assert entry(game, FIRST_ID)["counts"] is False
    assert entry(game, mark["id"])["standing"] is True


def test_a_file_that_is_not_an_event_is_named_and_skipped(game):
    mark = wrote(game, "ready", "H")
    game.write(".studio/frames/H/broken.json", "{")
    game.write(f".studio/frames/H/{SECOND_ID}.json", json.dumps(dict(mark, frame="G", id=SECOND_ID)))
    game.write(f".studio/frames/G/{FIRST_ID}.json", json.dumps(dict(mark, v=2, frame="G", id=FIRST_ID)))
    game.commit_all("three files that are not events")

    frame = shown(game)

    assert [line["id"] for line in frame["conversation"]] == [mark["id"]]
    assert frame["diagnostics"] == [
        f".studio/frames/H/{SECOND_ID}.json is not a readable event file, so it is skipped",
        ".studio/frames/H/broken.json is not a readable event file, so it is skipped",
    ]
    assert shown(game, "G")["conversation"] == []


@pytest.mark.parametrize("field", ["text", "re", "via", "at", "mode", "kind", "ref", "on"])
@pytest.mark.parametrize("value", [[], {}, 3])
def test_an_event_with_a_field_that_is_not_text_is_named_and_skipped(field, value):
    path = frame_events.event_path("H", FIRST_ID)
    event = {"v": 1, "id": FIRST_ID, "frame": "H", "type": "answer", "by": "Ana"}

    assert frame_events.parse_event(json.dumps(event), path) == event
    assert frame_events.parse_event(json.dumps(dict(event, **{field: None})), path) is not None
    assert frame_events.parse_event(json.dumps(dict(event, **{field: value})), path) is None


def test_show_names_an_answer_whose_question_is_a_list_and_keeps_the_rest(game):
    question = wrote(game, "say", "H", "Why?", "--question")
    path = hand_written(game, "H", FIRST_ID, type="answer", text="Because.", re=[])

    frame = shown(game)

    assert [line["id"] for line in frame["conversation"]] == [question["id"]]
    assert frame["diagnostics"] == [f"{path} is not a readable event file, so it is skipped"]


def test_an_event_whose_role_is_a_list_is_shown_and_does_not_count(game):
    hand_written(game, "H", FIRST_ID, authority={"role": [], "chain": OWNERSHIP_PATH_OF_H})

    line = entry(game, FIRST_ID)

    assert (line["role"], line["counts"]) == (None, False)


def cloned_game(game, tmp_path, remote="origin"):
    clone = tmp_path / "work"
    subprocess.run(
        ["git", "clone", "-q", "--origin", remote, str(game.root), str(clone)], check=True, capture_output=True,
    )
    work = Game.__new__(Game)
    work.root = clone
    work.drawing_path = game.drawing_path
    git(clone, "config", "user.email", "ana@example.com")
    git(clone, "config", "user.name", "Ana")
    git(clone, "switch", "-q", "-c", "work")
    return work


def checked(game, *arguments):
    result = act(game, "check", "--json", *arguments)
    return result.returncode, json.loads(result.stdout)


def test_check_without_a_base_uses_the_merge_base_with_the_last_fetched_default_branch_and_prints_it(game, tmp_path):
    work = cloned_game(game, tmp_path)
    fetched = game.head()
    wrote(game, "say", "H", "On main after the clone, and never fetched.")
    wrote(work, "ready", "H")

    code, result = checked(work)
    text = act(work, "check")

    assert code == 0
    assert (result["commit"], result["base"], result["against"]) == (work.head(), fetched, "refs/remotes/origin/HEAD")
    assert result["problems"] == []
    assert text.returncode == 0
    assert f"base {fetched}, the merge base with refs/remotes/origin/HEAD" in text.stdout.splitlines()
    assert f"commit {work.head()}" in text.stdout.splitlines()


def test_check_falls_back_to_the_fetched_main_branch_and_uses_the_merge_base_not_the_branch_tip(game, tmp_path):
    work = cloned_game(game, tmp_path)
    forked_at = work.head()
    wrote(game, "say", "H", "On main after the fork.")
    git(work.root, "fetch", "-q", "origin")
    git(work.root, "remote", "set-head", "origin", "--delete")
    wrote(work, "ready", "H")

    code, result = checked(work)

    assert code == 0
    assert (result["base"], result["against"]) == (forked_at, "refs/remotes/origin/main")
    assert git(work.root, "rev-parse", "origin/main") != forked_at


def test_check_uses_the_fetched_default_branch_of_a_sole_named_remote(game, tmp_path):
    work = cloned_game(game, tmp_path, remote="upstream")
    base = work.head()
    wrote(work, "ready", "H")

    assert checked(work) == (0, {
        "commit": work.head(), "against": "refs/remotes/upstream/HEAD", "base": base, "problems": [],
    })


def test_check_refuses_asking_for_a_base_in_a_repository_with_no_remote(game):
    wrote(game, "ready", "H")

    result = act(game, "check")

    assert result.returncode == 1 and result.stdout == ""
    assert "no base" in result.stderr and "--base <ref>" in result.stderr
    assert "names no commit" in act(game, "check", "--base", "nowhere").stderr
    assert checked(game, "--base", "HEAD~1") == (0, {
        "commit": game.head(), "against": "HEAD~1", "base": git(game.root, "rev-parse", "HEAD~1"), "problems": []})


def test_check_fails_when_an_event_file_is_edited_or_removed_against_a_base(game):
    edited = wrote(game, "say", "H", "The first thought.")
    removed = wrote(game, "say", "H", "The second thought.")
    base = game.head()
    edited_path = frame_events.event_path("H", edited["id"])
    removed_path = frame_events.event_path("H", removed["id"])
    assert checked(game, "--base", base) == (0, {"commit": base, "against": base, "base": base, "problems": []})

    game.write(edited_path, json.dumps(dict(edited, text="A better thought.")))
    game.commit_all("rewrite an event")
    code, result = checked(game, "--base", base)
    assert code == 1
    assert [problem for problem in result["problems"] if "edited" in problem and edited_path in problem]
    assert removed_path not in json.dumps(result["problems"])

    git(game.root, "rm", "-q", removed_path)
    git(game.root, "commit", "-q", "-m", "remove an event")
    code, result = checked(game, "--base", base)
    text = act(game, "check", "--base", base)
    assert code == 1
    assert [problem for problem in result["problems"] if "removed" in problem and removed_path in problem]
    assert text.returncode == 1 and f"! {removed_path} was removed since {base[:12]}" in text.stdout


def test_check_fails_when_an_event_added_after_the_base_is_edited_or_removed_before_the_tip(game):
    base = game.head()
    added = wrote(game, "say", "H", "The first thought.")
    path = frame_events.event_path("H", added["id"])
    game.write(path, json.dumps(dict(added, text="A better thought.")))
    game.commit_all("rewrite an event")
    rewritten_in = game.head()

    code, result = checked(game, "--base", base)

    assert code == 1
    assert result["problems"] == [f"{path} was edited in {rewritten_in[:12]}; an event file never changes"]


def test_check_fails_when_an_added_events_path_differs_from_the_drawing_in_the_commit_before_it(game):
    base = game.head()
    true_mark = wrote(game, "ready", "H")
    assert checked(game, "--base", base)[0] == 0
    before = game.head()
    claimed = [{"frame": "H", "owners": ["qa"], "holders": ["Ben"]}]
    path = hand_written(game, "H", FIRST_ID, by="Ben", authority={"role": "intent", "chain": claimed})

    code, result = checked(game, "--base", base)

    assert entry(game, FIRST_ID)["counts"] is True
    assert code == 1
    assert result["problems"] == [
        f"{path}, added in {game.head()[:12]}: its ownership path differs from the drawing in {before[:12]}, "
        "the commit before it"
    ]
    assert true_mark["id"] not in json.dumps(result["problems"])


def test_check_rebuilds_each_path_from_the_commit_before_the_event_so_a_handover_passes_and_a_late_claim_fails(game):
    base = game.head()
    wrote(game, "ready", "H")
    wrote(game, "say", "H", "Why?", "--question", who="Cy")
    hand_over_the_seat(game)
    assert checked(game, "--base", base)[0] == 0

    path = hand_written(game, "H", FIRST_ID)

    code, result = checked(game, "--base", base)
    assert code == 1
    assert len(result["problems"]) == 1 and path in result["problems"][0] and "differs" in result["problems"][0]


def test_check_reports_an_event_added_by_the_merge_itself(game):
    base = game.head()
    git(game.root, "switch", "-q", "-c", "work")
    wrote(game, "ready", "H")
    git(game.root, "switch", "-q", "main")
    git(game.root, "merge", "-q", "--no-ff", "--no-commit", "work")
    path = hand_written(game, "H", FIRST_ID, by="Ben", authority={
        "role": "intent", "chain": [{"frame": "H", "owners": ["qa"], "holders": ["Ben"]}],
    })

    code, result = checked(game, "--base", base)

    assert code == 1
    assert result["problems"] == [f"{path} was introduced or changed in merge {game.head()[:12]}"]


def test_check_reports_an_ownership_claim_with_no_chain_on_an_unowned_frame(game):
    game.write(DRAWING_PATH, scene([frame_element("L", "Loose")]))
    game.commit_all("draw an unowned frame")
    base = game.head()
    path = hand_written(game, "L", FIRST_ID, authority={"role": "intent", "chain": None})

    code, result = checked(game, "--base", base)

    assert code == 1
    assert len(result["problems"]) == 1 and path in result["problems"][0] and "differs" in result["problems"][0]


@pytest.mark.parametrize("fields, named", [
    ({"authority": None}, "needs an ownership path"),
    ({"type": "note", "text": "hello"}, "carries no ownership path"),
    ({"type": "answer", "text": "Grey.", "authority": {"role": "intent", "chain": OWNERSHIP_PATH_OF_H[:2]}}, "differs"),
    ({"frame": "Z"}, "differs"),
])
def test_check_names_an_added_event_whose_authority_does_not_fit_its_type(game, fields, named):
    base = game.head()
    address = fields.pop("frame", "H")
    path = hand_written(game, address, FIRST_ID, **fields)

    code, result = checked(game, "--base", base)

    assert code == 1
    assert len(result["problems"]) == 1 and path in result["problems"][0] and named in result["problems"][0]


def test_check_names_an_added_file_that_is_not_an_event_and_passes_an_answer_with_no_authority(game):
    base = game.head()
    question = wrote(game, "say", "H", "Why?", "--question", who="Cy")
    wrote(game, "say", "H", "Because.", "--answer", question["id"], who="Ben")
    wrote(game, "say", "H", "Because I said so.", "--answer", question["id"])
    assert checked(game, "--base", base)[0] == 0
    game.write(".studio/frames/H/broken.json", "{")
    game.commit_all("a broken file")

    code, result = checked(game, "--base", base)

    assert code == 1
    assert result["problems"] == [
        f".studio/frames/H/broken.json, added in {game.head()[:12]}, is not a readable event file"]


def test_every_writers_event_is_in_head_and_in_a_fresh_clone_where_the_studio_folder_is_ignored(tmp_path):
    game = Game(tmp_path / "game", fixture_elements(), ignore=IGNORE_EVERYTHING_STUDIO)
    assert git(game.root, "check-ignore", "--no-index", ".studio/frames/H/event.json") == ".studio/frames/H/event.json"

    written = walk_every_writer(game)

    paths = sorted(frame_events.event_path("H", event["id"]) for _, _, event in written)
    assert len(paths) == len(WRITER_STEPS)
    assert git(game.root, "ls-tree", "-r", "--name-only", "HEAD", "--", ".studio/frames/").splitlines() == paths
    assert git(game.root, "status", "--porcelain") == ""
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", str(game.root), str(clone)], check=True, capture_output=True)
    for _, _, event in written:
        on_disk = clone / frame_events.event_path("H", event["id"])
        assert json.loads(on_disk.read_text(encoding="utf-8")) == event
    assert len(shown(game, root=clone)["conversation"]) == len(WRITER_STEPS)


def test_repeating_an_event_id_with_the_same_content_adds_no_commit(game):
    first = act(game, "ready", "H", "--id", FIRST_ID, "--json")
    assert first.returncode == 0, first.stderr
    added_in = game.head()
    wrote(game, "say", "H", "Something after it.")
    head = game.head()

    repeated = act(game, "ready", "H", "--id", FIRST_ID, "--json")
    text = act(game, "ready", "H", "--id", FIRST_ID)

    assert repeated.returncode == 0, repeated.stderr
    result = json.loads(repeated.stdout)
    assert (result["committed"], result["commit"]) == (False, added_in)
    assert result["event"] == json.loads(first.stdout)["event"]
    assert result["event"]["id"] == FIRST_ID
    assert game.head() == head
    assert git(game.root, "status", "--porcelain") == ""
    assert text.returncode == 0 and f"is already in commit {added_in}" in text.stdout


@pytest.mark.parametrize("arguments, options, differs_in", [
    (["ready", "H", "--mode", "hand"], {}, "mode"),
    (["ready", "G"], {}, "frame"),
    (["say", "H", "Hello."], {}, "type"),
    (["ready", "H"], {"twin": "claude"}, "via"),
    (["ready", "H"], {"who": "Ben"}, "by"),
])
def test_repeating_an_event_id_with_different_content_is_refused(game, arguments, options, differs_in):
    wrote(game, "ready", "H", "--id", FIRST_ID)

    message = refusal(game, *arguments, "--id", FIRST_ID, **options)

    assert "different content" in message and FIRST_ID in message
    assert differs_in in message.split("differs in")[1]


def test_an_event_id_that_is_not_a_uuid_is_refused(game):
    assert "bad event id" in refusal(game, "ready", "H", "--id", "../../escape")


def test_a_write_racing_a_held_lock_leaves_no_file_behind(game):
    lock = game.git_dir() / "studio-forge.lock"
    lock.write_text("motora frames save", encoding="utf-8")

    message = refusal(game, "ready", "H", "--id", FIRST_ID)

    assert "held lock: motora frames save holds" in message
    assert not (game.root / frame_events.event_path("H", FIRST_ID)).exists()
    assert lock.exists()
    lock.unlink()
    wrote(game, "ready", "H", "--id", FIRST_ID)
    assert not lock.exists()


def test_a_write_racing_a_moved_tip_leaves_no_file_behind(game):
    read_at = game.head()
    game.write("other.md", "another commit\n")
    game.commit_all("the branch moved")

    message = refusal(game, "ready", "H", "--id", FIRST_ID, "--tip", read_at)

    assert "moved tip" in message and read_at[:12] in message
    assert not (game.root / frame_events.event_path("H", FIRST_ID)).exists()
    assert "switched branch" in refusal(game, "ready", "H", "--id", FIRST_ID, "--branch", "elsewhere")
    assert not (game.git_dir() / "studio-forge.lock").exists()


def test_a_tip_that_moves_after_the_event_is_built_leaves_no_file_and_no_index_entry(game):
    stale_tip = game.head()
    game.write("other.md", "another commit\n")
    game.commit_all("the branch moved")
    moved_tip = game.head()
    path = frame_events.event_path("H", FIRST_ID)
    content = b'{"v": 1}\n'
    blob = subprocess.run(
        ["git", "-C", str(game.root), "hash-object", "-w", "--stdin"], input=content, check=True, capture_output=True,
    ).stdout.decode("utf-8").strip()

    with pytest.raises(ValueError, match="moved tip"):
        frames.commit_one_path(game.root, "main", stale_tip, path, blob, content, "frames: ready H")

    assert game.head() == moved_tip
    assert not (game.root / path).exists()
    assert frames.staged_blob(game.root, path) is None
    assert git(game.root, "status", "--porcelain", "--untracked-files=all") == ""


def test_a_writer_refuses_an_unchecked_forge_run(game):
    record = game.git_dir() / "studio-forge.json"
    record.write_text(json.dumps({"unit_id": "wall", "checked_at": None}), encoding="utf-8")

    assert "unchecked forge run" in refusal(game, "ready", "H")


def test_a_writer_refuses_when_git_has_no_name_to_write_the_event_in(game):
    assert "no author" in refusal(game, "ready", "H", who="")
