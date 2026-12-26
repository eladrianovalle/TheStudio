from __future__ import annotations

from shlex import quote

import frame_state
import frames
from frame_state import (
    ALL_CHILDREN_APPROVED,
    APPROVED,
    COMPETING,
    DELIVERED,
    DRAFT,
    DROPPED,
    HAND_IN,
    HELD_AT_DRAFT,
    OWN_MARKS,
    READY,
    SENT_BACK,
)


PERSON = "person"
AGENT = "agent"
INTENT_OWNER = "the intent owner"
INTENT_OWNER_IN_PERSON = "the intent owner, in person"
INTENT_OWNER_OR_TWIN = "the intent owner or a twin"
SIGNOFF_OWNER = "its sign-off owner, in person"
MARK_READY = "mark it ready"
ANSWER = "answer it"
END_CHANGE = "send the change, or say it needs no build"
OPEN_CHANGE = "open a change"
TAKE = "take it"
NO_OPEN_UNIT = "this spec plans no open unit"
DO_AND_HAND_IN = "do it, then hand it in"
HAND_IN_REPLACING = "hand it in again, replacing both"
DO_AND_HAND_IN_AGAIN = "do it, then hand it in again"
REVIEW = "review"
REDO = "redo it and hand it in again"
TWO_ROUTES = (
    "its send-back stands: a child's sign-off owner overrides that child's approval, or the intent owner adds a "
    "unit, or opens a change and adds a child frame"
)
APPROVE_SPEC = "approve the spec"
SPEC_COMMAND = "/motora:spec"


def _step(kind, frame, by, who, text, waits_on=None, **extra):
    return {"kind": kind, "frame": frame, "by": by, "for": who, "text": text, "waits_on": waits_on, **extra}


def _answer_steps(world, address):
    return [
        _step("answer", address, PERSON, INTENT_OWNER, f"{ANSWER}: {question['text']}", question["id"])
        for question in sorted(world.log(address).open_questions(), key=lambda question: question["id"])
    ]


def _leaf_steps(world, leaf, person_only=False):
    questions = _answer_steps(world, leaf.address)
    if questions:
        return questions
    reading = world.reading(leaf.address)
    if leaf.problem is not None:
        return [_step("blocked", leaf.address, PERSON, INTENT_OWNER, f"no command: {leaf.problem}", leaf.spec)]
    if reading.state == APPROVED:
        return []
    if reading.state == DELIVERED and reading.basis is not None:
        return [_step("review", leaf.address, PERSON, SIGNOFF_OWNER, REVIEW, reading.basis)]
    if leaf.spec_status == "shipped":
        reason = reading.detail if reading.state == DRAFT else "its spec is shipped, so forge will not build it again"
        return [_step("blocked", leaf.address, PERSON, INTENT_OWNER, f"no command: {reason}", leaf.spec)]
    if leaf.spec_status != "approved":
        return [_step("approve_spec", leaf.address, PERSON, INTENT_OWNER, f"{APPROVE_SPEC} {leaf.spec}", leaf.spec)]
    if person_only:
        return []
    command = f"motora forge --spec {quote(leaf.spec)} --unit {leaf.unit_id}"
    return [_step("forge", leaf.address, AGENT, "an agent", command, leaf.spec, command=command)]


def _children_steps(world, frame, person_only_leaves=False, leaves=True):
    steps = []
    if leaves:
        for leaf in world.leaves_of(frame.id):
            steps.extend(_leaf_steps(world, leaf, person_only_leaves))
    for child in frame.children:
        if not world.log(child).is_dropped():
            steps.extend(_frame_steps(world, world.board.by_id[child]))
    return steps


def _changed_items(world, frame_id):
    return [
        {"change": view["change"], "sent": view["sent"], "altered": view["altered"]}
        for view in world.changes(frame_id) if view["state"] == "waiting"
    ]


def _spec_handoff(frame, changed):
    text = f"{SPEC_COMMAND} for frame {frame.id} {frame_state.quoted(frame.title)}"
    waits_on = changed[0]["sent"] if changed else None
    if changed:
        altered = [frame_state.describe(difference) for view in changed for difference in view["altered"]]
        text += f", planning a unit for the changed items: {'; '.join(altered) or 'nothing listed'}"
    return _step(
        "spec", frame.id, AGENT, "an agent", text, waits_on, command=SPEC_COMMAND, title=frame.title, changed=changed,
    )


def _own_marks_steps(world, frame, reading):
    log = world.log(frame.id)
    if reading.state == DRAFT:
        return [_step("mark_ready", frame.id, PERSON, INTENT_OWNER, MARK_READY)]
    hand_mode = world.mode(frame.id) == "hand"
    hand_takes = log.counting_takes("hand") if hand_mode else []
    if reading.state == READY or (hand_mode and not hand_takes):
        mark = min(mark["id"] for mark in log.standing_marks())
        return [_step("take", frame.id, AGENT, "a twin or the intent owner", TAKE, mark)]
    specs = world.specs_naming(frame.id)
    if specs:
        return [_step("no_open_unit", frame.id, PERSON, INTENT_OWNER, NO_OPEN_UNIT, specs[0].path)]
    if hand_mode:
        take = min(hand_takes, key=lambda event: event["id"])
        by = PERSON if take.get("via") is None else AGENT
        return [_step("hand_in", frame.id, by, f"{take['by']}, who took it", DO_AND_HAND_IN, take["id"])]
    return [_spec_handoff(frame, _changed_items(world, frame.id))]


def _hand_in_steps(world, frame, reading):
    log = world.log(frame.id)
    if reading.detail == COMPETING:
        return [_step("hand_in", frame.id, AGENT, INTENT_OWNER_OR_TWIN, HAND_IN_REPLACING)]
    waiting = sorted(sent["id"] for sent in log.waiting_changes())
    if waiting:
        return [_step("hand_in", frame.id, AGENT, INTENT_OWNER_OR_TWIN, DO_AND_HAND_IN_AGAIN, waiting[0])]
    if reading.state == DELIVERED:
        return [_step("review", frame.id, PERSON, SIGNOFF_OWNER, REVIEW, reading.basis)]
    if reading.state == SENT_BACK:
        return [_step("hand_in", frame.id, AGENT, INTENT_OWNER_OR_TWIN, REDO, reading.basis)]
    return []


def _frame_steps(world, frame):
    reading = world.reading(frame.id)
    log = world.log(frame.id)
    if reading.rule == HELD_AT_DRAFT:
        return []
    if reading.rule == DROPPED:
        return [_step("mark_ready", frame.id, PERSON, INTENT_OWNER, MARK_READY)]
    questions = _answer_steps(world, frame.id)
    if questions:
        return questions + _children_steps(world, frame, leaves=False)
    open_changes = sorted(change["id"] for change in log.open_changes())
    if open_changes:
        end = _step("end_change", frame.id, PERSON, INTENT_OWNER_IN_PERSON, END_CHANGE, open_changes[0])
        return [end] + _children_steps(world, frame, person_only_leaves=True)
    if world.changed_while_held(frame.id) is not None:
        return [_step("open_change", frame.id, PERSON, INTENT_OWNER_IN_PERSON, OPEN_CHANGE)] + _children_steps(world, frame)
    if reading.rule == HAND_IN:
        return _hand_in_steps(world, frame, reading)
    if reading.rule == OWN_MARKS:
        return _own_marks_steps(world, frame, reading)
    changed = _changed_items(world, frame.id)
    every_child_approved = reading.rule == ALL_CHILDREN_APPROVED
    own = []
    if changed:
        own = [_spec_handoff(frame, changed)]
    elif every_child_approved and reading.state == DELIVERED:
        own = [_step("review", frame.id, PERSON, SIGNOFF_OWNER, REVIEW, reading.basis)]
    elif every_child_approved and reading.state == SENT_BACK:
        own = [_step("rework", frame.id, PERSON, "a child's sign-off owner or the intent owner", TWO_ROUTES)]
    return own + _children_steps(world, frame)


def _under_a_dropped_frame(world, frame):
    above = frames.ancestry(frame, world.board.by_id)[1:]
    return any(world.log(link.id).is_dropped() for link in above)


def steps_for(world, address):
    target = world.target(address)
    if target is None:
        raise ValueError(
            f"commit {world.board.commit[:12]} has no live frame or unit {address}. "
            "`motora frames list` prints the ones it has."
        )
    if target.frame is None or _under_a_dropped_frame(world, target.frame):
        return []
    if not target.unit:
        return _frame_steps(world, target.frame)
    holder = target.frame
    if world.log(holder.id).is_dropped():
        return []
    questions = _answer_steps(world, holder.id)
    if questions:
        return questions
    return _leaf_steps(world, target.leaf, person_only=bool(world.log(holder.id).open_changes()))


def all_steps(world):
    steps = []
    for frame in world.board.frames:
        if frame.parent is None:
            steps.extend(_frame_steps(world, frame))
    return steps


def format_steps(steps):
    lines = []
    for step in steps:
        taker = "an agent" if step["by"] == AGENT else "a person"
        line = f"{step['frame']}  {step['text']}  (for {step['for']}; {taker}'s step)"
        if step["waits_on"] is not None and step["kind"] != "forge":
            line += f"  waits on {step['waits_on']}"
        lines.append(line)
    return lines or ["no step is open"]

