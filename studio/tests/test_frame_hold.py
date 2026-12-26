import json

import pytest

import frame_events
from frame_support import (
    CRITERION,
    SPEC_PATH,
    Desk,
    added,
    both_merge_orders,
    changed,
    new_game,
    squash_merged_fresh_clone,
    three_levels,
    uuid_of,
    with_spare_parts,
    without,
)
from test_frames import git, item

INTENT_OF_H = {"role": "intent", "chain": [
    {"frame": "H", "owners": None}, {"frame": "G", "owners": None},
    {"frame": "F", "owners": ["design"], "holders": ["Ana"]},
]}


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(new_game(tmp_path), monkeypatch)


@pytest.mark.parametrize("broken", [
    {"intent": [{"id": [], "text": "A cloud"}], "parent": "G", "parts": []},
    {"intent": [], "parent": "G", "parts": [["K"]]},
    {"intent": [], "parent": ["G"], "parts": []},
])
def test_a_mark_with_a_malformed_snapshot_holds_its_frame_as_it_stands(desk, broken):
    mark = {
        "v": 1, "id": uuid_of(1), "frame": "H", "at": "2026-12-15T01:02:03Z", "type": "ready", "text": None,
        "re": None, "by": "Ana", "via": None, "authority": INTENT_OF_H, "mode": "build", "snapshot": broken,
    }
    desk.commit(frame_events.event_path("H", uuid_of(1)), json.dumps(mark), "a mark written by hand")

    row = desk.shown("H")

    assert (row["state"], row["held"], row["changed_while_held"]) == ("ready", True, None)


def hold_h(desk, state):
    if state == "ready":
        desk.wrote("ready", "H")
    elif state == "in_progress":
        desk.taken("H")
    else:
        desk.handed_in("H")
    if state == "sent_back":
        desk.decide("H", "send-back", "Too big.", who="Cy")
    if state == "approved":
        desk.decide("H", "approve", who="Cy")
    assert desk.state("H") == state
    assert desk.rows()["H"]["held"] is True


EDITS = [
    ("adds an item", lambda e: added(e, item("h2", "text", "H", text="And a spark")), ['H: item h2 added ("And a spark")']),
    ("removes an item", lambda e: without(e, "h1"), ['H: item h1 removed (was "A puff of dust")']),
    ("edits an item", lambda e: changed(e, "h1", text="A cloud"), ['H: item h1 edited (was "A puff of dust", now "A cloud")']),
    ("moves an item out", lambda e: changed(e, "h1", frameId="K"), ['H: item h1 removed (was "A puff of dust")']),
    ("moves an item in", lambda e: changed(e, "k1", frameId="H"), ['H: item k1 added ("Land softly")']),
    ("moves a frame in", lambda e: changed(e, "K", parent="H"), ["H: frame K joined it"]),
    ("gives it another parent", lambda e: changed(e, "H", parent="Q"), ["H: parent changed from G to Q"]),
    ("deletes it", lambda e: without(e, "H", "h1"), ["H: the frame is deleted"]),
    ("deletes its parent", lambda e: without(changed(e, "K", parent="F"), "G", "g1"), ["H: parent changed from G to none"]),
]


@pytest.mark.parametrize("name, edit, named", EDITS, ids=[name for name, _, _ in EDITS])
def test_a_save_that_changes_a_frame_marked_ready_is_refused_whole_naming_each_frame_and_item(
    tmp_path, monkeypatch, name, edit, named,
):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    hold_h(desk, "ready")
    also_free = changed(edit(with_spare_parts()), "q1", text="A louder thud")

    refused = desk.save_refusal(also_free)

    assert refused.startswith("held frame: this save changes frames that are held, so nothing was saved")
    assert [line.strip() for line in refused.splitlines()[1:-1]] == named


@pytest.mark.parametrize("state", ["in_progress", "delivered", "sent_back", "approved"])
def test_a_save_that_edits_a_frame_in_any_later_state_is_refused_and_one_that_moves_it_commits(
    tmp_path, monkeypatch, state,
):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    hold_h(desk, state)
    moved = changed(changed(with_spare_parts(), "H", x=400, y=20, width=900, name="Dust cloud"), "h1", x=410)

    edited = desk.save_refusal(changed(with_spare_parts(), "h1", text="A cloud"))
    lost_a_part = desk.save_refusal(without(with_spare_parts(), "K", "k1"))
    desk.saved(moved)

    assert 'H: item h1 edited (was "A puff of dust", now "A cloud")' in edited
    assert [line.strip() for line in lost_a_part.splitlines()[1:-1]] == ["G: frame K left it"]
    assert (desk.shown("H")["title"], desk.state("H")) == ("Dust cloud", state)
    assert desk.shown("H")["changed_while_held"] is None


def test_one_save_changing_two_held_frames_names_both_and_commits_nothing(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.wrote("ready", "H")
    desk.wrote("ready", "K")
    edit = changed(changed(with_spare_parts(), "h1", text="A cloud"), "k1", text="Land hard")

    refused = desk.save_refusal(edit)

    assert [line.strip() for line in refused.splitlines()[1:-1]] == [
        'H: item h1 edited (was "A puff of dust", now "A cloud")',
        'K: item k1 edited (was "Land softly", now "Land hard")',
    ]


def test_a_save_that_changes_a_draft_frame_a_dropped_frame_or_a_container_ready_through_its_parts_commits(
    tmp_path, monkeypatch,
):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.wrote("ready", "H")
    desk.wrote("ready", "K")
    desk.taken("Q")
    desk.wrote("drop", "Q", "Not this sprint.")
    rows = desk.rows()
    assert [(rows[a]["state"], rows[a]["held"]) for a in ("F", "G", "Q")] == [
        ("ready", False), ("ready", False), ("draft", False)]

    edit = changed(changed(changed(with_spare_parts(), "g1", text="Jump twice"), "q1", text="A boom"), "f1", text="Run")
    desk.saved(edit)

    assert [entry["text"] for entry in desk.shown("G")["intent"]] == ["Jump twice"]
    assert [entry["text"] for entry in desk.shown("Q")["intent"]] == ["A boom"]


def test_change_on_a_mark_nobody_has_taken_leaves_the_frame_draft_and_free(desk):
    mark = desk.wrote("ready", "H")

    taken_back = desk.wrote("change", "H")
    desk.saved(changed(three_levels(), "h1", text="A cloud"))

    row = desk.rows()["H"]
    assert (taken_back["drops"], taken_back["baseline"]) == ([mark["id"]], None)
    assert (row["state"], row["detail"], row["held"]) == ("draft", None, False)
    assert desk.shown("H")["open_changes"] == []
    assert "free frame: H is not held" in desk.refusal("change", "H")


def test_a_frame_dropped_marked_again_and_taken_back_reads_draft_and_not_dropped(desk):
    desk.wrote("ready", "H")
    desk.wrote("drop", "H", "Not this sprint.")
    assert desk.rows()["H"]["detail"] == "dropped: Not this sprint."
    desk.wrote("ready", "H")

    desk.wrote("change", "H")

    row = desk.rows()["H"]
    assert (row["state"], row["detail"], row["held"]) == ("draft", None, False)
    assert desk.rows()["G"]["counts"] == {"draft": 1}


@pytest.mark.parametrize("state", ["in_progress", "delivered", "sent_back", "approved"])
@pytest.mark.parametrize("ending", ["send", "accept"])
def test_change_on_a_later_state_opens_a_change_that_keeps_the_state_and_lets_its_items_save(desk, state, ending):
    hold_h(desk, state)
    before = desk.shown("H")["evidence"]

    change = desk.wrote("change", "H")
    opened = desk.rows()["H"]
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    during = desk.rows()["H"]
    again = desk.refusal("change", "H")
    ended = desk.wrote(ending, "H")

    assert change["drops"] == [] and change["baseline"]["intent"] == [{"id": "h1", "text": "A puff of dust"}]
    assert [(row["state"], row["held"]) for row in (opened, during)] == [(state, False), (state, False)]
    assert "open change" in again
    assert ended["closes"] == [change["id"]] and ended["snapshot"]["intent"] == [{"id": "h1", "text": "A cloud"}]
    assert (desk.rows()["H"]["state"], desk.rows()["H"]["held"]) == (state, True)
    assert desk.shown("H")["evidence"] == before
    assert 'H: item h1 edited (was "A cloud", now "A fog")' in desk.save_refusal(
        changed(three_levels(), "h1", text="A fog"))


def test_change_is_refused_on_a_free_frame_and_from_a_twin(desk):
    free = desk.refusal("change", "H")
    desk.taken("H")
    from_a_twin = desk.refusal("change", "H", twin="claude")

    assert "free frame: H is not held" in free
    assert "needs a person" in from_a_twin


@pytest.mark.parametrize("state", ["approved", "delivered"])
def test_an_open_change_lets_a_frames_items_be_edited_and_never_the_frame_deleted(desk, state):
    hold_h(desk, state)
    evidence = desk.shown("H")["evidence"]
    desk.wrote("change", "H")

    deleted = desk.save_refusal(without(three_levels(), "H", "h1"))
    desk.saved(changed(three_levels(), "h1", text="A cloud"))

    assert [line.strip() for line in deleted.splitlines()[1:-1]] == ["G: frame H left it", "H: the frame is deleted"]
    assert desk.shown("H")["evidence"] == evidence and desk.state("H") == state
    assert [entry["text"] for entry in desk.shown("H")["intent"]] == ["A cloud"]


def test_a_hand_in_lists_the_waiting_changes_it_saw_and_an_unseen_change_waits_after_the_merge(desk):
    desk.handed_in("H")
    git(desk.root, "switch", "-q", "-c", "design")
    desk.wrote("change", "H")
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    sent = desk.wrote("send", "H")
    git(desk.root, "switch", "-q", "-c", "build", "main")
    unseeing = desk.wrote("handin", "H", "Done again, before the change.")

    orders = both_merge_orders(desk.root, "design", "build")
    for order in orders:
        git(desk.root, "switch", "-q", order)
        waiting = [view for view in desk.shown("H")["changes"] if view["state"] == "waiting"]
        assert [view["sent"] for view in waiting] == [sent["id"]]
        assert desk.step_texts() == [("H", "do it, then hand it in again")]
        assert desk.steps()[0]["waits_on"] == sent["id"]
    seeing = desk.wrote("handin", "H", "Done as a cloud.")

    assert unseeing["answers"] == []
    assert seeing["answers"] == [sent["id"]]
    assert desk.shown("H")["changes"] == []
    assert desk.step_texts() == [("H", "review")]


def standing_decisions(desk, address):
    return [d["id"] for d in desk.shown(address)["evidence"]["decisions"] if d["standing"]]


@pytest.mark.parametrize("answer", ["hand-in", "link", "no_build"])
def test_a_change_holds_the_frames_own_approval_until_it_is_answered(desk, answer):
    mark = desk.wrote("ready", "H", "--mode", "hand")
    desk.wrote("take", "H", mark["id"])
    desk.wrote("handin", "H", "Done by hand.")
    change = desk.wrote("change", "H")

    while_open = [
        desk.refusal("take", "H", mark["id"]),
        desk.refusal("handin", "H", "Done again."),
        desk.decide_refusal("H", "approve", who="Cy"),
    ]
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    sent = desk.wrote("send", "H")
    while_waiting = desk.decide_refusal("H", "approve", who="Cy")
    sent_back = desk.decide("H", "send-back", "Too big anyway.", who="Cy")["event"]
    if answer == "hand-in":
        assert desk.wrote("handin", "H", "Done as a cloud.")["answers"] == [sent["id"]]
    elif answer == "link":
        desk.wrote("link", "H", "--kind", "spec", "--ref", SPEC_PATH, "--re", sent["id"])
    else:
        desk.wrote("change", "H")
        assert desk.wrote("accept", "H")["snapshot"] == sent["snapshot"]
    approved = desk.decide("H", "approve", who="Cy", overrides=standing_decisions(desk, "H"))

    assert all("open change" in refused and change["id"] in refused for refused in while_open)
    assert "waiting change" in while_waiting and sent["id"] in while_waiting
    assert sent_back["type"] == "sent_back"
    assert approved["event"]["snapshot"]["intent"] == [{"id": "h1", "text": "A cloud"}]
    assert desk.state("H") == "approved"


def test_an_open_change_leaves_the_frame_one_step_and_its_units_only_their_person_steps(desk):
    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    desk.deliver("wall")
    change = desk.wrote("change", "H")

    steps = [(step["kind"], step["frame"], step["text"], step["by"], step["waits_on"]) for step in desk.steps()]
    of_the_unit = desk.step_texts("unit.slide")
    review = desk.decide("unit.wall", "approve", who="Cy")

    assert steps[0] == (
        "end_change", "H", "send the change, or say it needs no build", "person", change["id"])
    assert [(kind, frame, text) for kind, frame, text, _, _ in steps[1:]] == [("review", "unit.wall", "review")]
    assert of_the_unit == []
    assert review["then"] is None and desk.states("unit.wall", "H") == ["approved", "in_progress"]
    assert "motora forge" not in desk.text("next")


def approved_by_hand(desk, elements):
    desk.draw(elements, "start with three items")
    desk.handed_in("H")
    desk.decide("H", "approve", who="Cy")
    assert desk.state("H") == "approved"


THREE_ITEMS = added(three_levels(), item("h2", "text", "H", text="And a spark"), item("h3", "text", "H", text="And a pop"))
ALTERED = [
    {"what": "item_added", "id": "h4", "text": "And a hiss"},
    {"what": "item_changed", "id": "h1", "earlier": "A puff of dust", "text": "A cloud"},
    {"what": "item_removed", "id": "h3", "earlier": "And a pop"},
]


def test_an_approved_frame_with_a_change_keeps_its_state_and_lists_what_the_change_altered(desk, tmp_path):
    approved_by_hand(desk, THREE_ITEMS)
    git(desk.root, "switch", "-q", "-c", "work")
    change = desk.wrote("change", "H")
    desk.saved(added(without(changed(THREE_ITEMS, "h1", text="A cloud"), "h3"), item("h4", "text", "H", text="And a hiss")))
    git(desk.root, "switch", "-q", "-c", "other", "main")
    desk.wrote("say", "F", "Unrelated.", who="Ben")

    views = []
    for order in both_merge_orders(desk.root, "work", "other"):
        git(desk.root, "switch", "-q", order)
        views.append((desk.state("H"), desk.shown("H")["changes"]))
    clone = squash_merged_fresh_clone(desk.root, tmp_path, "work")
    views.append((desk.state("H", root=clone), desk.shown("H", root=clone)["changes"]))

    expected = ("approved", [{"change": change["id"], "state": "open", "sent": None, "altered": ALTERED}])
    assert views == [expected, expected, expected]
    text = desk.text("show", "H", root=clone)
    assert 'item h1 edited (was "A puff of dust", now "A cloud")' in text
    assert 'item h3 removed (was "And a pop")' in text and 'item h4 added ("And a hiss")' in text


def test_accept_ends_a_change_and_a_later_change_lists_only_what_it_altered(desk):
    approved_by_hand(desk, THREE_ITEMS)
    desk.wrote("change", "H")
    desk.saved(changed(THREE_ITEMS, "h1", text="A cloud"))
    desk.wrote("accept", "H")
    ended = (desk.shown("H")["changes"], desk.state("H"), desk.steps("H"))

    later = desk.wrote("change", "H")
    desk.saved(changed(changed(THREE_ITEMS, "h1", text="A cloud"), "h2", text="And two sparks"))

    assert ended == ([], "approved", [])
    assert desk.shown("H")["changes"] == [{"change": later["id"], "state": "open", "sent": None, "altered": [
        {"what": "item_changed", "id": "h2", "earlier": "And a spark", "text": "And two sparks"}]}]


def test_after_send_a_handed_in_frame_gets_the_hand_in_step_and_moves_only_when_the_hand_in_arrives(desk):
    approved_by_hand(desk, THREE_ITEMS)
    desk.wrote("change", "H")
    desk.saved(changed(THREE_ITEMS, "h1", text="A cloud"))
    sent = desk.wrote("send", "H")

    waiting = (desk.states("H", "G"), desk.step_texts())
    desk.wrote("handin", "H", "Done as a cloud.")

    assert waiting == (["approved", "approved"], [("F", "review"), ("H", "do it, then hand it in again")])
    assert desk.shown("H")["changes"] == [] and sent["closes"]
    assert desk.states("H", "G") == ["delivered", "in_progress"]


def all_approved_by_a_unit(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.deliver("wall")
    desk.decide("unit.wall", "approve", who="Cy")
    desk.decide("G", "approve", who="Cy")
    desk.decide("F", "approve", who="Ben")
    assert desk.states("unit.wall", "H", "G", "F") == ["approved"] * 4


def test_after_send_a_frame_with_units_gets_the_spec_handoff_with_the_changed_items(desk):
    all_approved_by_a_unit(desk)
    change = desk.wrote("change", "H")
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    sent = desk.wrote("send", "H")

    steps = desk.steps()
    altered = [{"what": "item_changed", "id": "h1", "earlier": "A puff of dust", "text": "A cloud"}]

    assert desk.states("unit.wall", "H", "G", "F") == ["approved"] * 4
    assert desk.shown("H")["changes"] == [
        {"change": change["id"], "state": "waiting", "sent": sent["id"], "altered": altered}]
    assert [(step["kind"], step["frame"], step["by"], step["waits_on"]) for step in steps] == [
        ("spec", "H", "agent", sent["id"])]
    assert steps[0]["changed"] == [{"change": change["id"], "sent": sent["id"], "altered": altered}]
    assert steps[0]["text"] == (
        '/motora:spec for frame H "Dust puff", planning a unit for the changed items: '
        'item h1 edited (was "A puff of dust", now "A cloud")')
    assert "waiting change" in desk.decide_refusal("H", "approve", who="Cy")


def test_a_unit_added_for_a_change_reopens_the_frame_and_every_approved_ancestor(desk):
    all_approved_by_a_unit(desk)
    desk.wrote("change", "H")
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    sent = desk.wrote("send", "H")
    old = {address: desk.shown(address)["basis"] for address in ("H", "G", "F")}

    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    desk.wrote("link", "H", "--kind", "spec", "--ref", SPEC_PATH, "--re", sent["id"])
    reopened = desk.states("unit.wall", "unit.slide", "H", "G", "F")
    desk.deliver("slide", criteria=["Slides down."])
    approved = desk.decide("unit.slide", "approve", who="Cy")

    assert reopened == ["approved", "ready", "in_progress", "in_progress", "in_progress"]
    assert approved["then"]["event"]["frame"] == "H" and approved["then"]["event"]["on"] != old["H"]
    assert desk.states("H", "G", "F") == ["approved", "delivered", "in_progress"]
    assert desk.shown("G")["basis"] != old["G"] and desk.step_texts() == [("G", "review")]
    desk.decide("G", "approve", who="Cy")
    assert desk.state("F") == "delivered" and desk.shown("F")["basis"] != old["F"]
    assert desk.step_texts() == [("F", "review")]


def test_a_child_sent_back_and_approved_again_on_the_same_evidence_restores_its_ancestors_approvals(desk):
    all_approved_by_a_unit(desk)
    approval = standing_decisions(desk, "unit.wall")
    bases = {address: desk.shown(address)["basis"] for address in ("H", "G", "F")}

    sent_back = desk.decide("unit.wall", "send-back", "It sticks.", who="Cy", overrides=approval)["event"]
    while_sent_back = desk.states("unit.wall", "H", "G", "F")
    again = desk.decide("unit.wall", "approve", who="Cy", overrides=[sent_back["id"]])

    assert while_sent_back == ["sent_back"] * 4
    assert again["then"] is None
    assert desk.states("unit.wall", "H", "G", "F") == ["approved"] * 4
    assert {address: desk.shown(address)["basis"] for address in ("H", "G", "F")} == bases


def test_a_question_on_a_held_frame_is_asked_and_answered_with_no_change_open(desk):
    desk.wrote("ready", "H")

    question = desk.wrote("say", "H", "Should the dust be grey?", "--question", who="Cy")
    desk.wrote("say", "H", "Grey.", "--answer", question["id"])

    shown = desk.shown("H")
    assert (shown["open_questions"], shown["open_changes"], shown["state"], shown["held"]) == ([], [], "ready", True)


def test_a_part_marked_ready_inside_a_draft_parent_is_held_while_the_parents_other_items_save(desk):
    desk.wrote("ready", "H")
    assert [(desk.rows()[a]["state"], desk.rows()[a]["held"]) for a in ("G", "H")] == [("ready", False), ("ready", True)]

    desk.saved(changed(three_levels(), "g1", text="Jump twice"))
    saved = changed(three_levels(), "g1", text="Jump twice")
    deleted_parent = desk.save_refusal(without(saved, "G", "g1"))
    lost_part = desk.save_refusal(changed(saved, "H", parent="F"))
    part_edit = desk.save_refusal(changed(saved, "h1", text="A cloud"))

    assert [line.strip() for line in deleted_parent.splitlines()[1:-1]] == ["H: parent changed from G to none"]
    assert [line.strip() for line in lost_part.splitlines()[1:-1]] == ["H: parent changed from G to F"]
    assert "H: item h1 edited" in part_edit


def test_a_held_frame_cannot_be_deleted_and_once_dropped_it_can(desk):
    desk.taken("H")
    gone = without(three_levels(), "H", "h1")

    assert "H: the frame is deleted" in desk.save_refusal(gone)
    desk.wrote("drop", "H", "Not this sprint.")
    desk.saved(gone)

    assert "H" not in desk.rows()
    assert desk.checked(desk.head() + "~3") == (0, [])


def test_a_drawing_committed_outside_save_makes_a_held_frame_read_changed_until_a_change_is_opened_and_ended(desk):
    mark = desk.taken("H")
    base = desk.head()
    desk.draw(added(changed(three_levels(), "h1", text="A cloud"), item("h2", "text", "H", text="And a spark")))
    differences = [
        {"what": "item_added", "id": "h2", "text": "And a spark"},
        {"what": "item_changed", "id": "h1", "earlier": "A puff of dust", "text": "A cloud"},
    ]

    shown = desk.shown("H")
    steps = [(step["kind"], step["frame"], step["text"], step["by"], step["for"]) for step in desk.steps()]
    code, problems = desk.checked(base)

    assert shown["changed_while_held"] == {"against": mark["id"], "differences": differences}
    assert (shown["state"], shown["held"]) == ("in_progress", True)
    assert steps == [("open_change", "H", "open a change", "person", "the intent owner, in person")]
    assert code == 1 and len(problems) == 1
    assert problems[0].startswith("H changed while held, with no change open: item h2 added")
    assert 'item h1 edited (was "A puff of dust", now "A cloud")' in problems[0] and mark["id"] in problems[0]
    assert "changed while held, against the snapshot in " + mark["id"] in desk.text("show", "H")

    change = desk.wrote("change", "H")
    assert (change["drops"], change["baseline"]) == ([], mark["snapshot"])
    assert desk.shown("H")["changes"][0]["altered"] == differences
    desk.wrote("accept", "H")

    assert desk.shown("H")["changed_while_held"] is None
    assert desk.step_texts() == [("H", '/motora:spec for frame H "Dust puff"')]
    assert desk.checked(base) == (0, [])


def test_a_ready_frame_nobody_took_that_was_changed_outside_save_is_cleared_by_taking_its_mark_back(desk):
    mark = desk.wrote("ready", "H")
    base = desk.head()
    desk.draw(changed(three_levels(), "h1", text="A cloud"))
    assert desk.shown("H")["changed_while_held"]["against"] == mark["id"]
    assert desk.step_texts() == [("H", "open a change")] and desk.checked(base)[0] == 1

    taken_back = desk.wrote("change", "H")

    assert taken_back["drops"] == [mark["id"]]
    assert desk.shown("H")["changed_while_held"] is None
    assert desk.step_texts() == [("H", "mark it ready")] and desk.checked(base) == (0, [])


def test_a_frame_changed_while_held_is_compared_with_the_closest_recorded_snapshot(desk):
    desk.taken("H")
    desk.wrote("change", "H")
    with_a_spark = added(three_levels(), item("h2", "text", "H", text="And a spark"))
    desk.saved(with_a_spark)
    accepted = desk.wrote("accept", "H")

    desk.draw(added(with_a_spark, item("h3", "text", "H", text="And a pop")))

    assert desk.shown("H")["changed_while_held"] == {
        "against": accepted["id"], "differences": [{"what": "item_added", "id": "h3", "text": "And a pop"}]}
    assert desk.wrote("change", "H")["baseline"] == accepted["snapshot"]


def test_a_frame_whose_only_mark_carries_no_intent_is_held_as_its_items_stand(desk):
    base = desk.head()
    event = {
        "v": 1, "id": uuid_of(50), "frame": "H", "at": "2026-12-15T01:02:03Z", "type": "ready", "text": None,
        "re": None, "by": "Ana", "via": None, "authority": INTENT_OF_H, "mode": "build",
    }
    desk.commit(frame_events.event_path("H", event["id"]), json.dumps(event), "a mark with no snapshot")
    desk.draw(changed(three_levels(), "h1", text="A cloud"))

    shown = desk.shown("H")

    assert (shown["state"], shown["held"], shown["changed_while_held"]) == ("ready", True, None)
    assert "changed while held" not in desk.text("show", "H")
    assert desk.checked(base) == (0, [])
    assert 'H: item h1 edited (was "A cloud", now "A fog")' in desk.save_refusal(
        changed(three_levels(), "h1", text="A fog"))


def test_a_waiting_change_lists_every_item_part_and_parent_it_altered(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.taken("H")
    first = desk.wrote("change", "H")
    for address in ("G", "Q"):
        if desk.rows()[address]["held"]:
            desk.wrote("change", address)
    edit = changed(changed(changed(with_spare_parts(), "h1", text="A cloud"), "H", parent="Q"), "K", parent="H")
    desk.saved(added(edit, item("h2", "text", "H", text="And a spark")))
    sent = desk.wrote("send", "H")

    views = desk.shown("H")["changes"]

    assert views == [{"change": first["id"], "state": "waiting", "sent": sent["id"], "altered": [
        {"what": "item_added", "id": "h2", "text": "And a spark"},
        {"what": "item_changed", "id": "h1", "earlier": "A puff of dust", "text": "A cloud"},
        {"what": "part_added", "id": "K"},
        {"what": "parent", "earlier": "G", "parent": "Q"},
    ]}]
    text = desk.text("show", "H")
    assert "frame K joined it" in text and "parent changed from G to Q" in text


def test_a_later_change_after_an_accepted_one_and_two_changes_waiting_at_once_each_list_their_own(desk):
    all_approved_by_a_unit(desk)
    desk.wrote("change", "H")
    desk.saved(changed(three_levels(), "h1", text="A cloud"))
    desk.wrote("accept", "H")
    second = desk.wrote("change", "H")
    two_items = added(changed(three_levels(), "h1", text="A cloud"), item("h2", "text", "H", text="And a spark"))
    desk.saved(two_items)
    second_sent = desk.wrote("send", "H")
    after_an_accepted_one = desk.shown("H")["changes"]
    third = desk.wrote("change", "H")
    desk.saved(without(two_items, "h1"))
    third_sent = desk.wrote("send", "H")

    added_a_spark = [{"what": "item_added", "id": "h2", "text": "And a spark"}]
    removed_the_cloud = [{"what": "item_removed", "id": "h1", "earlier": "A cloud"}]
    expected = sorted([
        {"change": second["id"], "state": "waiting", "sent": second_sent["id"], "altered": added_a_spark},
        {"change": third["id"], "state": "waiting", "sent": third_sent["id"], "altered": removed_the_cloud},
    ], key=lambda view: view["change"])
    assert after_an_accepted_one == [
        {"change": second["id"], "state": "waiting", "sent": second_sent["id"], "altered": added_a_spark}]
    assert desk.shown("H")["changes"] == expected
    handoff = desk.steps()[0]
    assert handoff["kind"] == "spec"
    assert handoff["changed"] == [
        {"change": view["change"], "sent": view["sent"], "altered": view["altered"]} for view in expected]


def test_a_held_frame_given_another_parent_or_a_part_outside_save_reads_changed_while_held(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.wrote("drop", "H", "Start over.")
    desk.wrote("drop", "K", "Start over.")
    git(desk.root, "switch", "-q", "-c", "work")
    desk.wrote("ready", "G")
    desk.wrote("ready", "H")
    base = desk.head()

    desk.draw(changed(changed(with_spare_parts(), "H", parent="Q"), "K", parent="H"))

    assert desk.shown("H")["changed_while_held"]["differences"] == [
        {"what": "part_added", "id": "K"}, {"what": "parent", "earlier": "G", "parent": "Q"}]
    assert desk.shown("G")["changed_while_held"]["differences"] == [
        {"what": "part_removed", "id": "H"}, {"what": "part_removed", "id": "K"}]
    code, problems = desk.checked(base)
    clone = squash_merged_fresh_clone(desk.root, tmp_path)
    in_the_clone = desk.checked("HEAD~1", root=clone)
    assert code == 1 and in_the_clone == (1, problems)
    assert [problem.split(":")[0] for problem in problems] == [
        "G changed while held, with no change open", "H changed while held, with no change open"]
    assert "frame H left it; frame K left it" in problems[0]
    assert "frame K joined it; parent changed from G to Q" in problems[1]


def held_by(desk, holder):
    if holder == "a mark":
        desk.wrote("ready", "H")
        return "a ready mark stands on it"
    if holder == "a hand-in":
        desk.handed_in("H")
        return "it has a hand-in"
    desk.spec("H", [("wall", [CRITERION])])
    return f"{SPEC_PATH} plans a unit in it"


@pytest.mark.parametrize("holder", ["a mark", "a hand-in", "a spec"])
def test_a_held_frame_deleted_outside_save_fails_the_check_until_it_is_put_back(desk, holder):
    reason = held_by(desk, holder)
    base = desk.head()

    desk.draw(without(three_levels(), "H", "h1"), "delete a held frame by hand")
    code, problems = desk.checked(base)
    desk.draw(three_levels(), "put the frame back")

    assert code == 1 and len(problems) == 1
    assert problems[0].startswith("H is held and is gone from the drawing: ") and reason in problems[0]
    assert desk.checked(base) == (0, [])


def test_a_held_container_deleted_outside_save_fails_the_check_naming_each_held_part_left_behind(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.spec("H", [("wall", [CRITERION])])
    desk.spec("K", [("land", ["Lands."])], path=".studio/specs/land.md")
    assert [(desk.rows()[a]["state"], desk.rows()[a]["held"]) for a in ("G", "H", "K")] == [("in_progress", True)] * 3
    base = desk.head()

    desk.draw(without(with_spare_parts(), "G", "g1"), "delete a held container by hand")
    code, problems = desk.checked(base)
    desk.draw(with_spare_parts(), "put the container back")

    assert code == 1
    assert problems == [
        "H is held, and its parent G is gone from the drawing. Put the frame back from an earlier commit.",
        "K is held, and its parent G is gone from the drawing. Put the frame back from an earlier commit.",
    ]
    assert desk.checked(base) == (0, [])


def test_deleting_a_draft_frame_a_dropped_one_or_one_whose_mark_was_taken_back_does_not_fail_the_check(
    tmp_path, monkeypatch,
):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    base = desk.head()
    desk.spec("H", [("wall", [CRITERION])])
    desk.wrote("drop", "H", "Not this sprint.")
    desk.wrote("ready", "K")
    desk.wrote("change", "K")
    desk.wrote("say", "Q", "Not sure about this one.", who="Ben")

    desk.saved(without(with_spare_parts(), "H", "h1", "K", "k1", "Q", "q1"))

    assert sorted(row for row in desk.rows() if not row.startswith("unit.")) == ["F", "G"]
    assert desk.checked(base) == (0, [])


def test_an_approved_container_whose_last_part_moved_away_under_ended_changes_can_be_deleted_through_save(
    tmp_path, monkeypatch,
):
    desk = Desk(new_game(tmp_path, with_spare_parts()), monkeypatch)
    desk.wrote("drop", "K", "Not this sprint.")
    desk.handed_in("H")
    desk.decide("H", "approve", who="Cy")
    base = desk.head()
    assert desk.states("H", "G") == ["approved", "approved"]
    desk.wrote("change", "G")
    desk.wrote("change", "H")
    moved = changed(without(with_spare_parts(), "K", "k1"), "H", parent="Q")
    desk.saved(moved)
    desk.wrote("accept", "G")
    desk.wrote("accept", "H")
    assert (desk.rows()["G"]["state"], desk.rows()["G"]["held"]) == ("draft", False)

    desk.saved(without(moved, "G", "g1"))

    assert "G" not in desk.rows()
    assert desk.states("H", "Q") == ["approved", "delivered"]
    assert desk.checked(base) == (0, [])
