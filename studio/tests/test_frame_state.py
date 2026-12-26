import hashlib
import json
import re
import shlex
from datetime import datetime
from pathlib import Path

import pytest

import frame_events
import frame_state
from frame_support import (
    CRITERION,
    SPEC_PATH,
    Desk,
    both_merge_orders,
    cli,
    new_game,
    record,
    spec_text,
    squash_merged_fresh_clone,
    three_levels,
    uuid_of,
    world_of,
    written_event,
)
from test_frames import SEATS, Game, frame_element, git

DIGEST_DOCUMENT = Path(__file__).resolve().parents[1] / "docs" / "FRAME_DIGEST.md"
LITERAL_PATH = "The save file lands in `/Users/ana/saves/slot1.json`."
FIRST, SECOND, THIRD = uuid_of(1), uuid_of(2), uuid_of(3)
WALL = "unit.wall"


@pytest.fixture
def desk(tmp_path, monkeypatch):
    return Desk(new_game(tmp_path), monkeypatch)


def wall_spec(criteria=(CRITERION,), status="approved", frame="H"):
    return [(SPEC_PATH, spec_text(frame, [("wall", list(criteria))], status))]


def leaf_world(specs, records, decisions=()):
    plain = world_of(three_levels(), specs=specs, records={"wall": records})
    events = [
        written_event(plain, 100 + number, kind, WALL, "Cy", **fields)
        for number, (kind, fields) in enumerate(decisions)
    ]
    return world_of(three_levels(), events=events, specs=specs, records={"wall": records})


APPROVAL = ("approved", {"on": FIRST})
SEND_BACK = ("sent_back", {"on": FIRST, "text": "It sticks."})
NO_CODE = record("wall", SECOND, delivered_sha=None, replaces=[])
TITLE_ONLY = record("wall", SECOND, criteria=[], spec=None)
OTHER_REPOSITORY = record("wall", SECOND, criteria=["Another game's criterion."], spec=None)
QUOTED = 'Shows "Game Over" when the last life is lost.'
QUOTED_WITH_A_SPACE = 'Shows "Game  Over" when the last life is lost.'


@pytest.mark.parametrize("name, specs, records, decisions, state, detail, basis", [
    ("approved spec, nothing delivered", wall_spec(), [], [], "ready", None, None),
    ("draft spec", wall_spec(status="draft"), [], [], "draft", "spec not approved", None),
    ("shipped with no record", wall_spec(status="shipped"), [], [], "draft", "shipped with no delivery record", None),
    ("only a delivery with no code", wall_spec(), [NO_CODE], [], "ready", None, None),
    ("one reviewable delivery", wall_spec(), [record("wall", FIRST)], [], "delivered", "awaiting review", FIRST),
    ("a drafted spec keeps its delivery", wall_spec(status="draft"), [record("wall", FIRST)], [], "delivered",
     "awaiting review", FIRST),
    ("approved", wall_spec(), [record("wall", FIRST)], [APPROVAL], "approved", None, FIRST),
    ("sent back", wall_spec(), [record("wall", FIRST)], [SEND_BACK], "sent_back", None, FIRST),
    ("approved, then no code", wall_spec(), [record("wall", FIRST), NO_CODE], [APPROVAL], "approved", None, FIRST),
    ("sent back, then no code", wall_spec(), [record("wall", FIRST), NO_CODE], [SEND_BACK], "sent_back", None, FIRST),
    ("reviewable, then title-only", wall_spec(), [record("wall", FIRST), TITLE_ONLY], [APPROVAL], "approved", None,
     FIRST),
    ("reviewable, then another repository's", wall_spec(), [record("wall", FIRST), OTHER_REPOSITORY], [SEND_BACK],
     "sent_back", None, FIRST),
    ("two from separate branches", wall_spec(), [record("wall", FIRST), record("wall", SECOND)], [APPROVAL],
     "delivered", "competing", None),
    ("a build that saw both", wall_spec(),
     [record("wall", FIRST), record("wall", SECOND), record("wall", THIRD, replaces=[FIRST, SECOND])], [APPROVAL],
     "delivered", "awaiting review", THIRD),
    ("a redelivery", wall_spec(), [record("wall", FIRST), record("wall", SECOND, replaces=[FIRST])], [APPROVAL],
     "delivered", "awaiting review", SECOND),
    ("a literal path left alone", wall_spec([LITERAL_PATH]), [record("wall", FIRST, criteria=[LITERAL_PATH])],
     [APPROVAL], "approved", None, FIRST),
    ("a literal path edited", wall_spec([LITERAL_PATH.replace("slot1", "slot2")]),
     [record("wall", FIRST, criteria=[LITERAL_PATH])], [APPROVAL], "ready", "its delivery covers older criteria", None),
    ("a space inside a quoted string", wall_spec([QUOTED_WITH_A_SPACE]), [record("wall", FIRST, criteria=[QUOTED])],
     [APPROVAL], "ready", "its delivery covers older criteria", None),
    ("criteria reordered", wall_spec(["Second.", "First."]), [record("wall", FIRST, criteria=["First.", "Second."])],
     [APPROVAL], "approved", None, FIRST),
    ("older criteria on a shipped spec", wall_spec(["New."], status="shipped"), [record("wall", FIRST)], [],
     "draft", "shipped, and its delivery covers older criteria", None),
])
def test_every_leaf_rule(name, specs, records, decisions, state, detail, basis):
    reading = leaf_world(specs, records, decisions).reading(WALL)

    assert (reading.state, reading.detail, reading.basis) == (state, detail, basis), name


def test_ticking_a_criterion_changes_nothing():
    ticked = spec_text("H", [("wall", [CRITERION])]).replace("- [ ]", "- [x]")

    reading = leaf_world([(SPEC_PATH, ticked)], [record("wall", FIRST)], [APPROVAL]).reading(WALL)

    assert reading.state == "approved"


def test_every_record_that_is_not_current_stays_visible_with_its_label():
    world = leaf_world(
        wall_spec(["New."]),
        [record("wall", FIRST), record("wall", SECOND, replaces=[FIRST]), NO_CODE | {"attempt": THIRD},
         TITLE_ONLY | {"attempt": uuid_of(4)}],
    )
    leaf = world.leaves[WALL]

    assert [world.record_label(leaf, entry) for entry in world.records["wall"]] == [
        "replaced", "covers older criteria", "no code to review", "no spec from this repository"]


def pair_board():
    return [
        frame_element("P", "Parent", owners={"intent": ["design"], "signoff": ["qa"]}),
        frame_element("A", "First child", parent="P"),
        frame_element("B", "Second child", parent="P"),
    ]


def child_in_state(world, address, state, number):
    def event(offset, kind, by, **fields):
        return written_event(world, number + offset, kind, address, by, **fields)

    mark = event(0, "ready", "Ana", mode="hand")
    take = event(1, "taken", "Ana", re=mark["id"])
    hand_in = event(2, "handed_in", "Ana", text="Done.", replaces=[], answers=[])
    return {
        "draft": [],
        "ready": [mark],
        "in_progress": [mark, take],
        "delivered": [mark, take, hand_in],
        "approved": [mark, take, hand_in, event(3, "approved", "Ben", on=hand_in["id"], overrides=[])],
        "sent_back": [mark, take, hand_in, event(3, "sent_back", "Ben", on=hand_in["id"], text="No.", overrides=[])],
    }[state]


PAIRS = {
    ("draft", "draft"): "draft",
    ("draft", "ready"): "draft",
    ("draft", "in_progress"): "in_progress",
    ("draft", "delivered"): "in_progress",
    ("draft", "approved"): "in_progress",
    ("draft", "sent_back"): "sent_back",
    ("ready", "ready"): "ready",
    ("ready", "in_progress"): "in_progress",
    ("ready", "delivered"): "in_progress",
    ("ready", "approved"): "in_progress",
    ("ready", "sent_back"): "sent_back",
    ("in_progress", "in_progress"): "in_progress",
    ("in_progress", "delivered"): "in_progress",
    ("in_progress", "approved"): "in_progress",
    ("in_progress", "sent_back"): "sent_back",
    ("delivered", "delivered"): "in_progress",
    ("delivered", "approved"): "in_progress",
    ("delivered", "sent_back"): "sent_back",
    ("approved", "approved"): "delivered",
    ("approved", "sent_back"): "sent_back",
    ("sent_back", "sent_back"): "sent_back",
}


@pytest.mark.parametrize("first, second", sorted(PAIRS))
def test_every_pair_of_the_six_child_states(first, second):
    assert {state for pair in PAIRS for state in pair} == set(frame_state.STATES)
    plain = world_of(pair_board())
    for states in ((first, second), (second, first)):
        events = child_in_state(plain, "A", states[0], 10) + child_in_state(plain, "B", states[1], 20)
        world = world_of(pair_board(), events=events)

        reading = world.reading("P")

        assert (world.reading("A").state, world.reading("B").state) == states
        assert reading.state == PAIRS[(first, second)]
        assert sum(reading.counts.values()) == 2
        assert reading.counts[first] == (2 if first == second else 1)
        assert (reading.basis is not None) == (first == second == "approved")


def test_the_empty_set_has_a_digest_and_a_frame_with_no_counted_child_reads_by_its_own_marks():
    plain = world_of(pair_board())
    dropped = [
        written_event(plain, number, "dropped", address, "Ana", text="Not now.", drops=[])
        for number, address in ((1, "A"), (2, "B"))
    ]
    mark = written_event(plain, 3, "ready", "P", "Ana", mode="build")
    take = written_event(plain, 4, "taken", "P", "Ana", re=mark["id"])

    assert frame_state.digest([]) == hashlib.sha256(b"").hexdigest()
    assert world_of(pair_board(), events=dropped).reading("P").state == "draft"
    assert world_of(pair_board(), events=dropped + [mark]).reading("P").state == "ready"
    assert world_of(pair_board(), events=dropped + [mark, take]).reading("P").state == "in_progress"
    assert world_of(pair_board(), events=dropped + [mark, take]).reading("P").basis is None


def test_the_published_three_level_digest_vector_is_what_the_reader_computes():
    published = json.loads(re.search(r"```json\n(.*?)\n```", DIGEST_DOCUMENT.read_text(encoding="utf-8"), re.S)[1])
    specs = [
        (".studio/specs/wall.md", spec_text("F", [("wall", [CRITERION])])),
        (".studio/specs/dust.md", spec_text("G", [("dust", [CRITERION])])),
    ]
    records = {
        "wall": [record("wall", FIRST, spec=".studio/specs/wall.md")],
        "dust": [record("dust", SECOND, spec=".studio/specs/dust.md")],
    }
    plain = world_of(three_levels(), specs=specs, records=records)
    hand_in = written_event(plain, 3, "handed_in", "H", "Ana", text="Drawn by hand.", replaces=[], answers=[])
    events = [
        hand_in,
        written_event(plain, 11, "approved", "H", "Cy", on=THIRD, overrides=[]),
        written_event(plain, 12, "approved", "unit.dust", "Cy", on=SECOND, overrides=[]),
        written_event(plain, 13, "approved", "unit.wall", "Ben", on=FIRST, overrides=[]),
    ]
    middle = world_of(three_levels(), events=events, specs=specs, records=records).reading("G").basis
    events.append(written_event(plain, 14, "approved", "G", "Cy", on=middle, overrides=[]))

    world = world_of(three_levels(), events=events, specs=specs, records=records)

    assert published["lines"] == {
        "G": f"H\t{THIRD}\nunit.dust\t{SECOND}\n",
        "F": f"G\t{published['digests']['G']}\nunit.wall\t{FIRST}\n",
    }
    for address in ("G", "F"):
        assert hashlib.sha256(published["lines"][address].encode("utf-8")).hexdigest() == published["digests"][address]
        assert world.reading(address).basis == published["digests"][address]
    assert (world.reading("G").state, world.reading("F").state) == ("approved", "delivered")


def test_a_second_approval_of_the_same_evidence_leaves_the_parent_digest_alone():
    specs = wall_spec()
    plain = world_of(three_levels(), specs=specs, records={"wall": [record("wall", FIRST)]})
    once = [written_event(plain, 11, "approved", WALL, "Cy", on=FIRST, overrides=[])]
    twice = once + [written_event(plain, 12, "approved", WALL, "Cy", on=FIRST, overrides=[])]

    digests = [
        world_of(three_levels(), events=events, specs=specs, records={"wall": [record("wall", FIRST)]}).reading("H").basis
        for events in (once, twice)
    ]

    assert digests[0] == digests[1] == frame_state.digest([(WALL, FIRST)])


def test_a_spec_naming_a_frame_yields_one_leaf_per_undropped_unit(desk):
    desk.spec("H", [("wall", [CRITERION]), ("dust", None), ("slide", ["Slides down."])])

    rows = desk.rows()

    assert [(row["id"], row["parent"], row["kind"], row["state"]) for row in rows.values() if row["kind"] == "unit"] == [
        ("unit.wall", "H", "unit", "ready"), ("unit.slide", "H", "unit", "ready")]
    assert [unit["id"] for unit in desk.shown("H")["units"]] == ["unit.wall", "unit.slide"]
    assert desk.shown("unit.wall")["criteria"] == [CRITERION]
    assert desk.shown("H")["specs"] == [SPEC_PATH]


@pytest.mark.parametrize("moved_to", [".studio/specs/renamed.md", "specs/wall.md", "specs/Wall jump.md"])
def test_moving_the_spec_file_changes_nothing(desk, moved_to):
    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    desk.deliver("wall")
    desk.decide("unit.wall", "approve", who="Cy")
    before = desk.states("unit.wall", "unit.slide", "H", "G", "F")
    basis = desk.shown("H")["basis"]

    (desk.root / moved_to).parent.mkdir(parents=True, exist_ok=True)
    git(desk.root, "mv", SPEC_PATH, moved_to)
    git(desk.root, "commit", "-q", "-m", "move the spec")

    assert desk.states("unit.wall", "unit.slide", "H", "G", "F") == before == [
        "approved", "ready", "in_progress", "in_progress", "in_progress"]
    assert desk.shown("H")["basis"] == basis
    assert desk.shown("unit.wall")["spec"] == moved_to
    [(address, command)] = desk.step_texts()
    assert address == "unit.slide"
    assert shlex.split(command) == ["motora", "forge", "--spec", moved_to, "--unit", "slide"]


def test_two_specs_on_one_frame_are_both_named_and_their_units_stay_draft(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.spec("H", [("slide", ["Slides down."])], path=".studio/specs/slide.md")
    desk.deliver("wall")

    diagnostics = desk.shown("H")["diagnostics"]

    assert desk.states("unit.wall", "unit.slide") == ["draft", "draft"]
    assert len(diagnostics) == 1 and SPEC_PATH in diagnostics[0] and ".studio/specs/slide.md" in diagnostics[0]
    assert diagnostics == desk.rows()["H"]["diagnostics"]
    assert [step["kind"] for step in desk.steps()] == ["blocked", "blocked"]
    assert "forge" not in desk.text("next")


def test_one_unit_id_in_two_specs_names_both_and_prints_no_forge_line(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.spec(None, [("wall", ["Another wall."])], path=".studio/specs/other.md")

    steps = desk.steps()

    assert desk.state("unit.wall") == "draft"
    assert [step["kind"] for step in steps] == ["blocked"]
    assert SPEC_PATH in steps[0]["text"] and ".studio/specs/other.md" in steps[0]["text"]
    assert "motora forge" not in desk.text("next")


@pytest.mark.parametrize("verdict, text, state", [("approve", [], "approved"), ("send-back", ["It sticks."], "sent_back")])
def test_another_repositorys_delivery_under_the_same_unit_id_leaves_the_decision_alone(
    desk, tmp_path, verdict, text, state,
):
    desk.spec("H", [("wall", [CRITERION])])
    git(desk.root, "switch", "-q", "-c", "work")
    attempt = desk.deliver("wall")
    desk.decide("unit.wall", verdict, *text, who="Cy")

    desk.deliver("wall", spec=None, criteria=["A criterion from another repository's spec."])
    clone = squash_merged_fresh_clone(desk.root, tmp_path)

    shown = desk.shown("unit.wall", root=clone)
    assert (shown["state"], shown["basis"]) == (state, attempt)
    assert sorted(delivery["label"] for delivery in shown["evidence"]["deliveries"]) == [
        "current", "no spec from this repository"]


class Clock:
    def __init__(self, moment):
        self.moment = moment

    def now(self, zone):
        return self.moment


def two_qa_holders(tmp_path):
    seats = dict(SEATS, qa=["Ben", "Bea"])
    return Game(tmp_path / "game", three_levels(), declaration={
        "adapter": "scene", "board": "design/board.excalidraw", "seats": seats})


def test_concurrent_opposite_decisions_disagree_under_both_merge_orders_until_one_overrides_both(
    tmp_path, monkeypatch,
):
    desk = Desk(two_qa_holders(tmp_path), monkeypatch)
    desk.spec("F", [("wall", [CRITERION])])
    desk.deliver("wall")
    git(desk.root, "switch", "-q", "-c", "approving")
    monkeypatch.setattr(frame_events, "datetime", Clock(datetime(2031, 1, 1)))
    approval = desk.decide("unit.wall", "approve", who="Ben")["event"]
    git(desk.root, "switch", "-q", "-c", "sending-back", "main")
    monkeypatch.setattr(frame_events, "datetime", Clock(datetime(2021, 1, 1)))
    send_back = desk.decide("unit.wall", "send-back", "It sticks.", who="Bea")["event"]
    monkeypatch.undo()
    assert approval["at"] > send_back["at"]

    for order in both_merge_orders(desk.root, "approving", "sending-back"):
        git(desk.root, "switch", "-q", order)
        shown = desk.shown("unit.wall")
        assert (shown["state"], shown["detail"]) == ("delivered", "disagreement")
        assert sorted(d["id"] for d in shown["evidence"]["decisions"] if d["standing"]) == sorted(
            [approval["id"], send_back["id"]])
        assert desk.step_texts("unit.wall") == [("unit.wall", "review")]

    unlisted = desk.decide_refusal("unit.wall", "approve", who="Ben")
    half = desk.decide_refusal("unit.wall", "approve", who="Ben", overrides=[approval["id"]])
    stale_basis = desk.decide_refusal("unit.wall", "approve", who="Ben", basis=uuid_of(77))
    stale_decision = desk.decide_refusal("unit.wall", "approve", who="Ben", overrides=[send_back["id"], uuid_of(78)])
    assert "unlisted standing decision" in unlisted and send_back["id"] in unlisted
    assert "unlisted standing decision" in half
    assert "stale basis" in stale_basis and "Current view of unit.wall: delivered, disagreement" in stale_basis
    assert "stale decision" in stale_decision and uuid_of(78) in stale_decision

    final = desk.decide("unit.wall", "approve", who="Ben", overrides=[approval["id"], send_back["id"]])["event"]

    shown = desk.shown("unit.wall")
    assert shown["state"] == "approved"
    assert [d["id"] for d in shown["evidence"]["decisions"] if d["standing"]] == [final["id"]]


def hand_written(desk, address, number, **fields):
    event = {
        "v": 1, "id": uuid_of(number), "frame": address, "at": "2026-12-15T01:02:03Z", "type": "approved",
        "text": None, "re": None, "by": "Cy", "via": None, "overrides": [],
    }
    event.update(fields)
    desk.commit(frame_events.event_path(address, event["id"]), json.dumps(event), "an event written by hand")
    return event


SIGNOFF_OF_WALL = {"role": "signoff", "chain": [
    {"frame": "unit.wall", "owners": None}, {"frame": "H", "owners": None},
    {"frame": "G", "owners": ["art"], "holders": ["Cy"]},
]}


def test_a_unit_approval_counts_after_a_handover_a_move_of_its_spec_and_a_squash_merge(desk, tmp_path):
    desk.spec("H", [("wall", [CRITERION])])
    git(desk.root, "switch", "-q", "-c", "work")
    attempt = desk.deliver("wall")
    approval = desk.decide("unit.wall", "approve", who="Cy")["event"]
    assert approval["authority"] == SIGNOFF_OF_WALL and approval["on"] == attempt

    desk.commit(".studio/board.json", json.dumps(
        {"adapter": "scene", "board": "design/board.excalidraw", "seats": dict(SEATS, art=["Dee"])}), "Dee takes art")
    desk.spec("F", [("wall", [CRITERION])])
    clone = squash_merged_fresh_clone(desk.root, tmp_path)

    shown = desk.shown("unit.wall", root=clone)
    assert (shown["state"], shown["parent"], shown["basis"]) == ("approved", "F", attempt)
    assert shown["owners"]["signoff"]["source"] == "F"


def test_a_claim_through_a_frame_that_did_not_hold_the_unit_is_refused_and_fails_the_check(desk):
    desk.spec("H", [("wall", [CRITERION])])
    attempt = desk.deliver("wall")
    base = desk.head()

    refused = desk.decide_refusal("unit.wall", "approve", who="Ben")
    claimed = {"role": "signoff", "chain": [
        {"frame": "unit.wall", "owners": None}, {"frame": "F", "owners": ["qa"], "holders": ["Ben"]}]}
    event = hand_written(desk, "unit.wall", 50, by="Ben", on=attempt, authority=claimed)
    code, problems = desk.checked(base)

    assert "not a sign-off owner: Ben does not hold the sign-off seat of unit.wall" in refused
    assert code == 1
    assert len(problems) == 1 and frame_events.event_path("unit.wall", event["id"]) in problems[0]
    assert "its ownership path differs from the drawing" in problems[0]

    true_approval = desk.decide("unit.wall", "approve", who="Cy")["event"]
    code, problems = desk.checked(desk.head() + "~1")
    assert (code, problems) == (0, []) and true_approval["authority"] == SIGNOFF_OF_WALL


@pytest.mark.parametrize("flagged", [False, True])
def test_a_twins_approval_is_refused_when_written_and_ignored_when_read(desk, flagged):
    desk.spec("H", [("wall", [CRITERION])])
    attempt = desk.deliver("wall", flagged=flagged)

    refused = desk.decide_refusal("unit.wall", "approve", who="Cy", twin="claude")
    hand_written(desk, "unit.wall", 50, via="claude", on=attempt, authority=SIGNOFF_OF_WALL)

    assert "needs a person" in refused
    assert desk.shown("unit.wall")["state"] == "delivered"
    assert desk.shown("unit.wall")["evidence"]["decisions"] == []


def test_a_twins_send_back_counts_on_an_unflagged_delivery_and_not_on_a_flagged_one(desk):
    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    desk.deliver("wall")
    flagged = desk.deliver("slide", criteria=["Slides down."], flagged=True)

    sent_back = desk.decide("unit.wall", "send-back", "It sticks.", who="Cy", twin="codex")["event"]
    refused = desk.decide_refusal("unit.slide", "send-back", "It sticks.", who="Cy", twin="codex")
    hand_written(
        desk, "unit.slide", 50, type="sent_back", text="It sticks.", via="codex", on=flagged,
        authority={"role": "signoff", "chain": [{"frame": "unit.slide", "owners": None}] + SIGNOFF_OF_WALL["chain"][1:]},
    )

    assert (sent_back["via"], sent_back["authority"]) == ("codex", SIGNOFF_OF_WALL)
    assert "needs a person: forge flagged this delivery" in refused
    assert desk.states("unit.wall", "unit.slide") == ["sent_back", "delivered"]


def test_a_twins_send_back_never_moves_a_unit_out_of_a_persons_standing_approval(desk):
    desk.spec("H", [("wall", [CRITERION])])
    attempt = desk.deliver("wall")
    git(desk.root, "switch", "-q", "-c", "twin")
    beside = desk.decide("unit.wall", "send-back", "It sticks.", who="Cy", twin="claude")["event"]
    assert desk.state("unit.wall") == "sent_back"
    git(desk.root, "switch", "-q", "-c", "person", "main")
    approval = desk.decide("unit.wall", "approve", who="Cy")["event"]

    refused = desk.decide_refusal(
        "unit.wall", "send-back", "It sticks.", who="Cy", twin="claude", overrides=[approval["id"]])
    hand_written(
        desk, "unit.wall", 50, type="sent_back", text="It sticks.", via="claude", on=attempt,
        overrides=[approval["id"]], authority=SIGNOFF_OF_WALL,
    )
    listing_it = desk.shown("unit.wall")
    states = []
    for order in both_merge_orders(desk.root, "person", "twin"):
        git(desk.root, "switch", "-q", order)
        states.append(desk.state("unit.wall"))
        standing = [d["id"] for d in desk.shown("unit.wall")["evidence"]["decisions"] if d["standing"]]
        assert standing == [approval["id"]] and beside["id"] not in standing

    assert "a person's approval stands" in refused
    assert listing_it["state"] == "approved"
    assert states == ["approved", "approved"]


def commits_since(desk, commit):
    return git(desk.root, "log", "--format=%s", f"{commit}..HEAD").splitlines()


def test_approving_the_last_open_child_approves_the_frame_in_a_second_commit(desk):
    desk.spec("H", [("wall", [CRITERION]), ("slide", ["Slides down."])])
    desk.deliver("wall")
    desk.deliver("slide", criteria=["Slides down."])
    start = desk.head()

    first = desk.decide("unit.wall", "approve", who="Cy")
    after_first = desk.head()
    second = desk.decide("unit.slide", "approve", who="Cy")

    assert first["then"] is None
    assert commits_since(desk, start)[-1:] == ["frames: approved unit.wall"]
    assert commits_since(desk, after_first) == ["frames: approved H", "frames: approved unit.slide"]
    assert second["then"]["event"]["frame"] == "H"
    assert second["then"]["event"]["on"] == frame_state.digest(
        [("unit.wall", first["event"]["on"]), ("unit.slide", second["event"]["on"])])
    assert second["then"]["event"]["snapshot"]["intent"] == [{"id": "h1", "text": "A puff of dust"}]
    assert desk.states("unit.wall", "unit.slide", "H") == ["approved", "approved", "approved"]


def test_the_second_commit_is_written_when_the_frame_also_holds_drawn_children(desk):
    desk.handed_in("H")
    desk.decide("H", "approve", who="Cy")
    assert desk.state("G") == "approved"
    desk.spec("G", [("wall", [CRITERION])])
    desk.deliver("wall")
    assert desk.states("G", "F") == ["in_progress", "in_progress"]
    start = desk.head()

    approved = desk.decide("unit.wall", "approve", who="Cy")

    assert commits_since(desk, start) == ["frames: approved G", "frames: approved unit.wall"]
    assert approved["then"]["event"]["on"] == desk.shown("G")["basis"]
    assert desk.states("unit.wall", "H", "G", "F") == ["approved", "approved", "approved", "delivered"]


def test_an_approver_who_does_not_hold_the_frames_sign_off_writes_one_commit_and_leaves_it_delivered(desk):
    desk.wrote("drop", "H", "Not this sprint.")
    desk.handed_in("G")
    start = desk.head()

    approved = desk.decide("G", "approve", who="Cy")

    assert approved["then"] is None
    assert commits_since(desk, start) == ["frames: approved G"]
    assert desk.states("G", "F") == ["approved", "delivered"]
    assert desk.step_texts() == [("F", "review")]

    by_its_owner = desk.decide("F", "approve", who="Ben")
    assert by_its_owner["then"] is None and desk.state("F") == "approved"


def test_the_command_line_lists_decides_and_gives_the_next_step(desk):
    desk.spec("H", [("wall", [CRITERION])])
    attempt = desk.deliver("wall")

    listed = cli(desk.root, "list")
    waiting = cli(desk.root, "next")
    by_a_twin = cli(desk.root, "decide", "unit.wall", "approve", "--on", attempt, who="Cy", twin="claude")
    stale = cli(desk.root, "decide", "unit.wall", "approve", "--on", uuid_of(77), who="Cy")
    approved = cli(desk.root, "decide", "unit.wall", "approve", "--on", attempt, who="Cy")
    shown = cli(desk.root, "show", "unit.wall")
    done = cli(desk.root, "next", "H")

    assert listed.returncode == 0
    assert 'unit.wall  "Build wall"  parent H  children 0  delivered, awaiting review' in listed.stdout.splitlines()
    assert "unit.wall  review  (for its sign-off owner, in person; a person's step)  waits on " + attempt in (
        waiting.stdout.splitlines())
    assert (by_a_twin.returncode, by_a_twin.stdout) == (1, "") and "needs a person" in by_a_twin.stderr
    assert (stale.returncode, stale.stdout) == (1, "") and "stale basis" in stale.stderr
    assert approved.returncode == 0, approved.stderr
    assert [line.split()[:2] for line in approved.stdout.splitlines()] == [["wrote", "approved"], ["wrote", "approved"]]
    assert "every counted child is approved, and you hold its sign-off" in approved.stdout
    assert f"state: approved\nbasis: {attempt}" in shown.stdout
    assert f"  delivery {attempt}  current  not flagged" in shown.stdout
    assert done.stdout.splitlines()[-1] == "no step is open"


def test_check_fails_when_a_delivery_record_is_edited_or_removed_since_the_base(desk):
    desk.spec("H", [("wall", [CRITERION])])
    edited = desk.deliver("wall")
    removed = desk.deliver("wall")
    base = desk.head()
    added_later = desk.deliver("wall")
    assert desk.checked(base) == (0, [])
    edited_path = f".studio/deliveries/wall/{edited}.json"
    removed_path = f".studio/deliveries/wall/{removed}.json"

    desk.commit(edited_path, json.dumps(record("wall", edited, flagged=True)), "rewrite a record")
    rewritten_in = desk.head()
    git(desk.root, "rm", "-q", removed_path)
    git(desk.root, "commit", "-q", "-m", "remove a record")
    code, problems = desk.checked(base)

    assert code == 1
    assert problems == [
        f"{edited_path} was edited since {base[:12]}; a delivery record never changes",
        f"{removed_path} was removed since {base[:12]}; a delivery record never changes",
        f"{edited_path} was edited in {rewritten_in[:12]}; a delivery record never changes",
        f"{removed_path} was removed in {desk.head()[:12]}; a delivery record never changes",
    ]
    assert added_later not in json.dumps(problems)


def test_a_ruling_is_written_by_either_owner_or_a_twin_and_changes_no_state(desk):
    desk.spec("H", [("wall", [CRITERION])])
    desk.deliver("wall")
    base = desk.head()
    before = desk.states("unit.wall", "H")

    by_signoff = desk.wrote("decide", "unit.wall", "ruling", "The wall may be any height.", who="Cy", twin="claude")
    by_intent = desk.wrote("decide", "H", "ruling", "Dust is grey.")
    by_neither = desk.refusal("decide", "H", "ruling", "Dust is red.", who="Dee")
    no_text = desk.refusal("decide", "H", "ruling")
    claimed = dict(by_intent, id=uuid_of(60), authority={"role": "owner", "chain": by_intent["authority"]["chain"]})
    path = frame_events.event_path("H", claimed["id"])
    desk.commit(path, json.dumps(claimed), "a ruling written by hand")
    code, problems = desk.checked(base)

    assert (by_signoff["authority"], by_signoff["via"]) == (SIGNOFF_OF_WALL, "claude")
    assert by_intent["authority"]["role"] == "intent" and "on" not in by_intent
    assert "not an owner: Dee holds neither the intent nor the sign-off seat of H" in by_neither
    assert "no text" in no_text
    assert desk.states("unit.wall", "H") == before
    rulings = {entry["id"]: entry for entry in desk.shown("H")["conversation"] if entry["type"] == "ruling"}
    assert (rulings[by_intent["id"]]["counts"], rulings[by_intent["id"]]["role"]) == (True, "intent")
    assert rulings[claimed["id"]]["counts"] is False
    assert code == 1 and len(problems) == 1 and path in problems[0]
    assert 'a `ruling` is written in the intent or signoff role, and this one claims "owner"' in problems[0]


def test_a_unit_takes_the_conversation_and_link_writers_and_refuses_the_ones_for_a_drawn_frame(desk):
    desk.spec("H", [("wall", [CRITERION])])

    note = desk.wrote("say", "unit.wall", "Looks close.", who="Ben")
    link = desk.wrote("link", "unit.wall", "--kind", "pr", "--ref", "https://example.com/pr/7")
    refused = [
        desk.refusal(*arguments) for arguments in (
            ("ready", "unit.wall"), ("take", "unit.wall", uuid_of(1)), ("handin", "unit.wall", "Done."),
            ("drop", "unit.wall", "No."), ("change", "unit.wall"), ("send", "unit.wall"), ("accept", "unit.wall"),
        )
    ]
    unknown = desk.refusal("say", "unit.nowhere", "Hello?")

    assert (note["frame"], note["authority"], link["frame"]) == ("unit.wall", None, "unit.wall")
    assert git(desk.root, "ls-tree", "-r", "--name-only", "HEAD", "--", ".studio/frames/").splitlines() == sorted(
        frame_events.event_path("unit.wall", event["id"]) for event in (note, link))
    assert all("not a drawn frame: unit.wall is a unit" in message for message in refused)
    assert "no such frame" in unknown and "unit.nowhere" in unknown
    shown = desk.shown("unit.wall")
    assert sorted(entry["id"] for entry in shown["conversation"]) == sorted([note["id"], link["id"]])
    assert shown["links"] == [
        {"id": link["id"], "kind": "pr", "ref": "https://example.com/pr/7", "re": None, "by": "Ana"}]
