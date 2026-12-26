import json
from datetime import datetime, timezone

import pytest

import frame_commands
import frame_events
import frame_state
from frame_support import (
    CRITERION,
    SPEC_PATH,
    Desk,
    both_merge_orders,
    new_game,
    three_levels,
    uuid_of,
)
from test_frames import frame_element, git, item

INTENT_OF_H = {"role": "intent", "chain": [
    {"frame": "H", "owners": None}, {"frame": "G", "owners": None},
    {"frame": "F", "owners": ["design"], "holders": ["Ana"]},
]}
SIGNOFF_OF_F = {"role": "signoff", "chain": [{"frame": "F", "owners": ["qa"], "holders": ["Ben"]}]}
SIGNOFF_OF_H = {"role": "signoff", "chain": [
    {"frame": "H", "owners": None}, {"frame": "G", "owners": ["art"], "holders": ["Cy"]}]}
FORGE_WALL = f"motora forge --spec {SPEC_PATH} --unit wall"
FORGE_SLIDE = f"motora forge --spec {SPEC_PATH} --unit slide"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(new_game(tmp_path), monkeypatch)


def hand_written(desk, address, number, kind, **fields):
    event = {
        "v": 1, "id": uuid_of(number), "frame": address, "at": "2026-12-15T01:02:03Z", "type": kind, "text": None,
        "re": None, "by": "Ana", "via": None, "authority": INTENT_OF_H,
    }
    event.update(fields)
    desk.commit(frame_events.event_path(address, event["id"]), json.dumps(event), "an event written by hand")
    return event


def test_next_follows_a_frame_read_by_its_own_marks_from_draft_to_the_spec_handoff(desk):
    assert desk.steps() == [{
        "kind": "mark_ready", "frame": "H", "by": "person", "for": "the intent owner", "text": "mark it ready",
        "waits_on": None,
    }]

    mark = desk.wrote("ready", "H")
    take_it = desk.steps()
    desk.wrote("take", "H", mark["id"], twin="claude")
    handoff = desk.steps()
    desk.spec("H", [("wall", None)])
    no_open_unit = desk.steps()

    assert [(step["kind"], step["text"], step["by"], step["waits_on"]) for step in take_it] == [
        ("take", "take it", "agent", mark["id"])]
    assert [(step["kind"], step["frame"], step["by"], step["command"], step["title"]) for step in handoff] == [
        ("spec", "H", "agent", "/motora:spec", "Dust puff")]
    assert handoff[0]["text"] == '/motora:spec for frame H "Dust puff"'
    assert [(step["kind"], step["text"], step["by"], step["waits_on"]) for step in no_open_unit] == [
        ("no_open_unit", "this spec plans no open unit", "person", SPEC_PATH)]


@pytest.mark.parametrize("twin, by", [(None, "person"), ("codex", "agent")])
def test_a_frame_taken_by_hand_is_done_and_handed_in_by_whoever_took_it(desk, twin, by):
    mark = desk.wrote("ready", "H", "--mode", "hand")
    take = desk.wrote("take", "H", mark["id"], twin=twin)

    assert [(step["kind"], step["text"], step["by"], step["for"], step["waits_on"]) for step in desk.steps()] == [
        ("hand_in", "do it, then hand it in", by, "Ana, who took it", take["id"])]


def test_next_follows_a_hand_in_through_review_send_back_redo_and_approval(desk):
    first = desk.handed_in("H", "Drew the puff by hand.")
    review = desk.steps()
    assert desk.states("H", "G", "F") == ["delivered", "in_progress", "in_progress"]

    sent_back = desk.decide("H", "send-back", "Too big.", who="Cy")["event"]
    redo = desk.steps()
    kept = desk.shown("H")["evidence"]["hand_ins"]
    assert desk.states("H", "G", "F") == ["sent_back", "sent_back", "sent_back"]

    second = desk.wrote("handin", "H", "Drew it smaller.", twin="claude")
    needs_a_new_decision = desk.shown("H")
    approved = desk.decide("H", "approve", who="Cy")

    assert [(step["frame"], step["text"], step["by"], step["waits_on"]) for step in review] == [
        ("H", "review", "person", first["id"])]
    assert [(step["frame"], step["text"], step["by"]) for step in redo] == [
        ("H", "redo it and hand it in again", "agent")]
    assert [(entry["id"], entry["text"], entry["current"]) for entry in kept] == [
        (first["id"], "Drew the puff by hand.", True)]
    assert second["replaces"] == [first["id"]]
    assert (needs_a_new_decision["state"], needs_a_new_decision["basis"]) == ("delivered", second["id"])
    assert [d["standing"] for d in needs_a_new_decision["evidence"]["decisions"] if d["id"] == sent_back["id"]] == [False]
    assert approved["then"]["event"]["on"] == frame_state.digest([("H", second["id"])])
    assert desk.states("H", "G", "F") == ["approved", "approved", "delivered"]
    assert desk.step_texts() == [("F", "review")]


def test_a_twins_decision_on_a_hand_in_is_refused_when_written_and_ignored_when_read(desk):
    hand_in = desk.handed_in("H")

    refused = desk.decide_refusal("H", "send-back", "Too big.", who="Cy", twin="claude")
    approval = desk.decide_refusal("H", "approve", who="Cy", twin="claude")
    hand_written(
        desk, "H", 50, "sent_back", by="Cy", via="claude", text="Too big.", on=hand_in["id"], overrides=[],
        authority=SIGNOFF_OF_H,
    )

    assert "needs a person: a twin decides only a unit's delivery" in refused
    assert "needs a person" in approval
    assert desk.shown("H")["state"] == "delivered" and desk.shown("H")["detail"] == "awaiting review"


def test_two_hand_ins_from_separate_branches_compete_until_one_hand_in_replaces_both(desk):
    desk.taken("H", mode="hand")
    git(desk.root, "switch", "-q", "-c", "ana")
    first = desk.wrote("handin", "H", "Drew it grey.")
    git(desk.root, "switch", "-q", "-c", "twin", "main")
    second = desk.wrote("handin", "H", "Drew it white.", twin="claude")

    for order in both_merge_orders(desk.root, "ana", "twin"):
        git(desk.root, "switch", "-q", order)
        shown = desk.shown("H")
        assert (shown["state"], shown["detail"], shown["basis"]) == ("delivered", "competing", None)
        assert [(step["text"], step["by"]) for step in desk.steps()] == [
            ("hand it in again, replacing both", "agent")]
        assert "nothing to decide" in desk.decide_refusal("H", "approve", who="Cy")

    third = desk.wrote("handin", "H", "Drew it grey and white.")

    assert third["replaces"] == sorted([first["id"], second["id"]])
    assert (desk.shown("H")["state"], desk.shown("H")["basis"]) == ("delivered", third["id"])


def unit_steps(desk):
    return [(step["kind"], step["frame"], step["text"], step["by"]) for step in desk.steps()]


def test_next_gives_each_unit_its_row_and_no_forge_line_for_a_draft_shipped_or_dropped_unit(desk):
    units = [("wall", [CRITERION]), ("dust", None), ("slide", ["Slides down."])]
    desk.spec("H", units, status="draft")
    drafted = unit_steps(desk)
    desk.spec("H", units)
    planned = desk.steps()
    attempt = desk.deliver("wall")
    delivered = unit_steps(desk)
    desk.decide("unit.wall", "send-back", "It sticks.", who="Cy")
    sent_back = unit_steps(desk)
    desk.spec("H", units, status="shipped")
    shipped = unit_steps(desk)
    shipped_text = desk.text("next")

    assert drafted == [
        ("approve_spec", "unit.wall", f"approve the spec {SPEC_PATH}", "person"),
        ("approve_spec", "unit.slide", f"approve the spec {SPEC_PATH}", "person"),
    ]
    assert [(step["kind"], step["frame"], step["command"], step["by"], step["waits_on"]) for step in planned] == [
        ("forge", "unit.wall", FORGE_WALL, "agent", SPEC_PATH),
        ("forge", "unit.slide", FORGE_SLIDE, "agent", SPEC_PATH),
    ]
    assert delivered == [
        ("review", "unit.wall", "review", "person"), ("forge", "unit.slide", FORGE_SLIDE, "agent")]
    assert desk.steps()[0]["waits_on"] != attempt
    assert sent_back == [("forge", "unit.wall", FORGE_WALL, "agent"), ("forge", "unit.slide", FORGE_SLIDE, "agent")]
    assert shipped == [
        ("blocked", "unit.wall", "no command: its spec is shipped, so forge will not build it again", "person"),
        ("blocked", "unit.slide", "no command: shipped with no delivery record", "person"),
    ]
    assert "motora forge" not in shipped_text and "unit.dust" not in shipped_text
    assert "--allow-draft" not in json.dumps([drafted, planned, delivered, sent_back, shipped])


def test_competing_deliveries_get_the_forge_line_and_an_approved_unit_gets_nothing(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.deliver("wall", replaces=[])
    desk.deliver("wall", replaces=[])
    competing = unit_steps(desk)
    desk.deliver("wall")
    desk.decide("unit.wall", "approve", who="Cy")

    assert competing == [("forge", "unit.wall", FORGE_WALL, "agent")]
    assert desk.states("unit.wall", "H", "G", "F") == ["approved", "approved", "delivered", "in_progress"]
    assert desk.step_texts() == [("G", "review")]


def test_an_inherited_send_back_and_a_parents_own_send_back_go_through_rework_to_approval(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.deliver("wall")
    desk.decide("unit.wall", "send-back", "It sticks.", who="Cy")
    inherited = (desk.states("unit.wall", "H", "G", "F"), desk.step_texts())

    desk.deliver("wall")
    unit_approval = desk.decide("unit.wall", "approve", who="Cy")
    frame_approval = unit_approval["then"]["event"]
    assert desk.states("unit.wall", "H", "G", "F") == ["approved", "approved", "delivered", "in_progress"]

    own = desk.decide("H", "send-back", "The puff is late.", who="Cy", overrides=[frame_approval["id"]])["event"]
    own_send_back = (desk.states("unit.wall", "H", "G", "F"), desk.steps())
    desk.decide("unit.wall", "send-back", "Start the puff sooner.", who="Cy", overrides=[unit_approval["event"]["id"]])
    rework = desk.step_texts()
    desk.deliver("wall")
    review = desk.step_texts()
    again = desk.decide("unit.wall", "approve", who="Cy")

    assert inherited == (["sent_back", "sent_back", "sent_back", "sent_back"], [("unit.wall", FORGE_WALL)])
    assert own_send_back[0] == ["approved", "sent_back", "sent_back", "sent_back"]
    assert [(step["kind"], step["frame"], step["by"]) for step in own_send_back[1]] == [("rework", "H", "person")]
    assert "overrides that child's approval" in own_send_back[1][0]["text"]
    assert "adds a unit" in own_send_back[1][0]["text"]
    assert rework == [("unit.wall", FORGE_WALL)]
    assert review == [("unit.wall", "review")]
    assert again["then"]["event"]["frame"] == "H" and again["then"]["event"]["on"] != own["on"]
    assert desk.states("unit.wall", "H", "G", "F") == ["approved", "approved", "delivered", "in_progress"]

    desk.decide("G", "approve", who="Cy")
    assert desk.step_texts() == [("F", "review")]
    desk.decide("F", "approve", who="Ben")
    assert desk.steps() == [] and desk.text("next").splitlines()[-1] == "no step is open"


def test_a_frame_reads_in_progress_from_a_taken_event_or_from_a_unit_leaf_under_it(desk):
    desk.taken("H")
    from_a_take = desk.states("H", "G", "F")
    desk.wrote("drop", "H", "Start over.")

    desk.spec("H", [("wall", [CRITERION])])
    desk.wrote("ready", "H")
    from_a_unit = desk.states("unit.wall", "H", "G", "F")
    desk.spec("H", [("wall", [CRITERION])], status="draft")
    drafted = desk.states("unit.wall", "H", "G", "F")

    assert from_a_take == ["in_progress", "in_progress", "in_progress"]
    assert from_a_unit == ["ready", "in_progress", "in_progress", "in_progress"]
    assert drafted == ["draft", "in_progress", "in_progress", "in_progress"]


def test_a_spec_whose_every_unit_is_dropped_leaves_the_frame_to_its_marks(desk):
    desk.spec("H", [("wall", None), ("slide", None)])
    unmarked = desk.state("H")
    mark = desk.wrote("ready", "H")
    marked = desk.state("H")
    desk.wrote("take", "H", mark["id"])

    assert (unmarked, marked, desk.state("H")) == ("draft", "ready", "in_progress")
    assert desk.shown("H")["units"] == []


def with_a_second_part():
    return three_levels() + [frame_element("K", "Landing", parent="G"), item("k1", "text", "K", text="Land softly")]


def test_a_dropped_frame_reads_draft_with_its_reason_and_leaves_its_parents_count_and_digest(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, with_a_second_part()), monkeypatch)
    landing = desk.handed_in("K")
    desk.spec("H", [("wall", [CRITERION])])
    before = desk.rows()["G"]["counts"]

    dropped = desk.wrote("drop", "H", "Not this sprint.")
    approved = desk.decide("K", "approve", who="Cy")

    row = desk.rows()["H"]
    assert before == {"in_progress": 1, "delivered": 1}
    assert dropped["drops"] == []
    assert (row["state"], row["detail"], row["held"]) == ("draft", "dropped: Not this sprint.", False)
    assert desk.rows()["G"]["counts"] == {"approved": 1}
    assert approved["then"]["event"]["on"] == frame_state.digest([("K", landing["id"])]) == desk.shown("G")["basis"]
    assert desk.state("unit.wall") == "ready"
    assert "motora forge" not in desk.text("next")
    assert desk.step_texts("H") == [("H", "mark it ready")]
    assert desk.steps("unit.wall") == []

    desk.wrote("ready", "H")

    assert desk.states("unit.wall", "H", "G") == ["ready", "in_progress", "in_progress"]
    assert desk.step_texts() == [("unit.wall", FORGE_WALL)]


def test_a_parent_whose_every_part_is_dropped_can_be_marked_ready_and_dropped_itself(desk):
    assert "has parts: G holds H" in desk.refusal("ready", "G")
    desk.wrote("drop", "H", "Not this sprint.")

    mark = desk.wrote("ready", "G")
    assert desk.states("G", "F") == ["ready", "ready"]
    dropped = desk.wrote("drop", "G", "Nor the wall jump.")

    assert dropped["drops"] == [mark["id"]]
    assert desk.rows()["G"]["detail"] == "dropped: Nor the wall jump."
    assert desk.step_texts() == [("F", "mark it ready")]


def test_a_dropped_frame_with_a_live_drawn_child_can_be_marked_ready_again(desk):
    desk.wrote("drop", "G", "Pause the wall jump.")
    assert desk.step_texts() == [("F", "mark it ready")]
    assert desk.steps("H") == []

    desk.wrote("ready", "G")

    assert desk.states("H", "G") == ["draft", "draft"]
    assert desk.step_texts() == [("H", "mark it ready")]


def test_drop_is_refused_once_a_hand_in_or_a_reviewable_delivery_sits_anywhere_under_the_frame(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.deliver("wall", delivered_sha=None)
    desk.deliver("wall", spec=None)
    not_yet = desk.run("drop", "H", "Changed my mind.")
    desk.wrote("ready", "H")
    desk.deliver("wall")

    for address in ("H", "G", "F"):
        assert f"has a delivery: unit.wall has a reviewable delivery, so {address} cannot be dropped" in desk.refusal(
            "drop", address, "Changed my mind.")
    assert not_yet[0] == 0


def test_an_in_person_event_written_by_a_twin_changes_no_state(desk):
    mark = desk.taken("H", mode="hand")
    hand_written(desk, "H", 51, "dropped", via="claude", text="By a twin.", drops=[mark["id"]])
    assert desk.state("H") == "in_progress"
    desk.wrote("handin", "H", "Done.")
    change = desk.wrote("change", "H")
    for number, kind in ((52, "change_sent"), (53, "no_build")):
        hand_written(desk, "H", number, kind, via="claude", closes=[change["id"]], snapshot={
            "intent": [], "parent": "G", "parts": []})

    shown = desk.shown("H")

    assert shown["open_changes"] == [change["id"]]
    assert (shown["state"], shown["held"]) == ("delivered", False)
    assert [entry["counts"] for entry in shown["conversation"] if entry["via"] == "claude"] == [False, False, False]


def test_a_twins_decision_on_a_parent_digest_is_refused_when_written_and_ignored_when_read(desk):
    desk.wrote("drop", "H", "Not this sprint.")
    desk.handed_in("G")
    desk.decide("G", "approve", who="Cy")
    digest = desk.shown("F")["basis"]

    refused = desk.decide_refusal("F", "send-back", "Not yet.", who="Ben", twin="claude")
    hand_written(
        desk, "F", 50, "sent_back", by="Ben", via="claude", text="Not yet.", on=digest, overrides=[],
        authority=SIGNOFF_OF_F,
    )

    assert "needs a person: a twin decides only a unit's delivery" in refused
    assert (desk.shown("F")["state"], desk.shown("F")["basis"]) == ("delivered", digest)


def test_a_drawn_child_added_inside_an_approved_frame_takes_it_and_its_ancestors_to_in_progress(desk):
    desk.handed_in("H")
    desk.decide("H", "approve", who="Cy")
    desk.decide("F", "approve", who="Ben")
    assert desk.states("H", "G", "F") == ["approved", "approved", "approved"]

    desk.draw(three_levels() + [frame_element("K", "Spark", parent="H")])

    assert desk.states("K", "H", "G", "F") == ["draft", "in_progress", "in_progress", "in_progress"]


def test_handin_is_refused_on_a_frame_with_a_unit_leaf_or_an_untaken_or_build_mark(desk):
    desk.wrote("ready", "H", "--mode", "hand")
    untaken = desk.refusal("handin", "H", "Done.")
    desk.wrote("drop", "H", "Start over.")
    desk.taken("H")
    built = desk.refusal("handin", "H", "Done.")
    desk.wrote("drop", "H", "Start over again.")
    desk.taken("H", mode="hand")
    desk.spec("H", [("wall", [CRITERION])])

    assert "not taken by hand" in untaken
    assert "not taken by hand" in built
    assert "has parts: H holds unit.wall" in desk.refusal("handin", "H", "Done.")


@pytest.mark.parametrize("lowest, mode", [("hand", "hand"), ("build", "build")])
def test_two_marks_with_different_modes_give_the_frame_the_mode_of_the_lowest_event_id(desk, lowest, mode):
    other = "build" if lowest == "hand" else "hand"
    git(desk.root, "switch", "-q", "-c", "first")
    desk.wrote("ready", "H", "--mode", other, "--id", uuid_of(2))
    git(desk.root, "switch", "-q", "-c", "second", "main")
    desk.wrote("ready", "H", "--mode", lowest, "--id", uuid_of(1))

    for order in both_merge_orders(desk.root, "first", "second"):
        git(desk.root, "switch", "-q", order)
        assert desk.shown("H")["mode"] == mode
        standing = [entry for entry in desk.shown("H")["conversation"] if entry["standing"]]
        assert [(entry["id"], entry["mode"]) for entry in sorted(standing, key=lambda entry: entry["id"])] == [
            (uuid_of(1), lowest), (uuid_of(2), other)]

        desk.wrote("take", "H", uuid_of(2))
        if mode == "hand":
            assert "not taken by hand" in desk.refusal("handin", "H", "Done.")
            assert [(step["kind"], step["waits_on"]) for step in desk.steps("H")] == [("take", uuid_of(1))]
            take = desk.wrote("take", "H", uuid_of(1))
            assert [(step["kind"], step["waits_on"]) for step in desk.steps("H")] == [("hand_in", take["id"])]
            desk.wrote("handin", "H", "Done.")
        else:
            assert [step["kind"] for step in desk.steps("H")] == ["spec"]


def test_an_open_question_holds_its_frame_and_that_frames_units_until_an_intent_owner_answers_in_person(desk):
    desk.spec("H", [("wall", [CRITERION])])
    question = desk.wrote("say", "H", "Should the dust be grey?", "--question", who="Cy")
    expected = [("answer", "H", "answer it: Should the dust be grey?", "person", question["id"])]

    def answer_steps(address=None):
        return [(s["kind"], s["frame"], s["text"], s["by"], s["waits_on"]) for s in desk.steps(address)]

    held = (answer_steps(), answer_steps("H"), answer_steps("unit.wall"))
    desk.wrote("say", "H", "Grey.", "--answer", question["id"], twin="claude")
    desk.wrote("say", "H", "White.", "--answer", question["id"], who="Ben")
    after_a_twin = answer_steps()
    desk.wrote("say", "H", "Grey.", "--answer", question["id"])

    assert held == (expected, expected, expected)
    assert after_a_twin == expected
    assert desk.step_texts() == [("unit.wall", FORGE_WALL)]


def test_a_question_on_a_unit_holds_only_that_unit_and_drawn_children_keep_their_steps(desk):
    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    on_the_unit = desk.wrote("say", "unit.wall", "Which wall?", "--question", who="Ben")
    on_the_parent = desk.wrote("say", "G", "Is this one jump?", "--question", who="Ben")

    steps = [(step["kind"], step["frame"], step["waits_on"]) for step in desk.steps()]
    answer = desk.wrote("say", "unit.wall", "The left one.", "--answer", on_the_unit["id"])

    assert steps == [
        ("answer", "G", on_the_parent["id"]), ("answer", "unit.wall", on_the_unit["id"]),
        ("forge", "unit.slide", SPEC_PATH),
    ]
    assert answer["authority"] == {"role": "intent", "chain": [{"frame": "unit.wall", "owners": None}] + INTENT_OF_H["chain"]}
    assert [step["kind"] for step in desk.steps("H")] == ["forge", "forge"]


def two_roots():
    return three_levels() + [
        frame_element("R", "Sound", owners={"intent": ["art"], "signoff": ["qa"]}),
        item("r1", "text", "R", text="A thud"),
    ]


def test_next_json_with_no_address_returns_every_roots_steps_with_kind_frame_taker_and_what_it_waits_on(
    tmp_path, monkeypatch,
):
    desk = Desk(new_game(tmp_path, two_roots()), monkeypatch)
    desk.spec("H", [("wall", [CRITERION])])
    mark = desk.wrote("ready", "R", who="Cy")

    result = desk.result("next")

    assert result["commit"] == desk.head()
    assert [(s["kind"], s["frame"], s["by"], s["waits_on"]) for s in result["steps"]] == [
        ("forge", "unit.wall", "agent", SPEC_PATH), ("take", "R", "agent", mark["id"])]
    assert all(set(step) >= {"kind", "frame", "by", "for", "text", "waits_on"} for step in result["steps"])
    assert [s["frame"] for s in desk.steps("R")] == ["R"]


def test_a_board_whose_open_steps_are_all_reviews_has_no_agent_step(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, two_roots()), monkeypatch)
    desk.spec("H", [("wall", [CRITERION])])
    attempt = desk.deliver("wall")
    desk.taken("R", mode="hand", who="Cy")
    hand_in = desk.wrote("handin", "R", "Recorded the thud.", who="Cy")

    steps = desk.steps()

    assert [(s["kind"], s["frame"], s["by"], s["for"], s["waits_on"]) for s in steps] == [
        ("review", "unit.wall", "person", "its sign-off owner, in person", attempt),
        ("review", "R", "person", "its sign-off owner, in person", hand_in["id"]),
    ]
    assert not [step for step in steps if step["by"] == "agent"]


class Clock:
    def __init__(self):
        self.moment = None

    def at(self, day, hour=0):
        self.moment = datetime(2026, 12, day, hour)

    def now(self, zone):
        return self.moment


def at(day, hour=0):
    return datetime(2026, 12, day, hour, tzinfo=timezone.utc)


def test_list_shows_each_in_progress_frames_age_and_then_the_quiet_ones(tmp_path, monkeypatch):
    desk = Desk(new_game(tmp_path, two_roots()), monkeypatch)
    clock = Clock()
    monkeypatch.setattr(frame_events, "datetime", clock)
    clock.at(1)
    mark = desk.wrote("ready", "H", "--mode", "hand")
    clock.at(3)
    desk.wrote("take", "H", mark["id"])
    clock.at(4, 12)
    desk.wrote("say", "G", "Looks close.", who="Ben")
    desk.spec("R", [("thud", ["Thuds."])])

    listing = desk.result("list")
    rows = {row["id"]: row for row in listing["frames"]}
    text = frame_commands.format_list(listing, at(5)).splitlines()
    later = frame_commands.format_list(listing, at(9, 6)).splitlines()

    assert [rows[address]["state"] for address in ("H", "G", "F", "R")] == ["in_progress"] * 4
    assert rows["H"]["in_progress_since"] == rows["G"]["in_progress_since"] == "2026-12-03T00:00:00Z"
    assert (rows["H"]["last_event_at"], rows["G"]["last_event_at"]) == ("2026-12-03T00:00:00Z", "2026-12-04T12:00:00Z")
    assert (rows["R"]["in_progress_since"], rows["R"]["last_event_at"]) == (None, None)
    assert not [key for row in rows.values() for key in row if "age" in key]
    assert [line for line in text if line.startswith("H ")] == [
        'H  "Dust puff"  parent G  children 0  in_progress  held  in progress for 2d']
    assert [line for line in text if line.startswith("R ")] == [
        'R  "Sound"  parent none  children 0  in_progress (1 of 1 ready)  held']
    assert text[-2:] == ["in progress and quiet for more than a day:", "  H  no event for 2d"]
    assert later[-4:] == [
        "in progress and quiet for more than a day:", "  F  no event for 4d", "  G  no event for 4d",
        "  H  no event for 6d"]
    assert [line for line in later if line.startswith("G ")][0].endswith("in progress for 6d")


def test_a_frame_reopened_after_approval_counts_its_age_from_the_first_event_after_that_approval(desk, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(frame_events, "datetime", clock)
    clock.at(1)
    desk.handed_in("H")
    clock.at(2)
    desk.decide("H", "approve", who="Cy")
    desk.spec("G", [("wall", [CRITERION])])
    before_any_event = desk.rows()["G"]
    clock.at(6)
    desk.wrote("say", "unit.wall", "Starting on it.", who="Ben")
    clock.at(8)
    desk.wrote("say", "G", "Still going.", who="Ben")

    row = desk.rows()["G"]

    assert (before_any_event["state"], before_any_event["in_progress_since"]) == ("in_progress", None)
    assert (row["state"], row["in_progress_since"], row["last_event_at"]) == (
        "in_progress", "2026-12-06T00:00:00Z", "2026-12-08T00:00:00Z")


def test_moving_the_clock_changes_no_state_and_no_step(desk, monkeypatch):
    clock = Clock()
    monkeypatch.setattr(frame_events, "datetime", clock)
    clock.at(1)
    desk.taken("H")
    listing = desk.result("list")
    steps = desk.result("next")

    texts = [frame_commands.format_list(listing, at(day)) for day in (2, 20)]

    assert texts[0] != texts[1] and "in progress for 1d" in texts[0] and "in progress for 19d" in texts[1]
    assert desk.result("list") == listing and desk.result("next") == steps
    assert "2026-12-01T00:00:00Z" in json.dumps(listing["frames"]) and "1d" not in json.dumps(listing["frames"])
