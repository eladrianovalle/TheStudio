from __future__ import annotations

import hashlib
from dataclasses import dataclass, field, replace
from datetime import datetime

import delivery_record
import frame_events
import frames
import spec_rules
import stats
from obligations import EVIDENCE_SUFFIX


UNIT_PREFIX = "unit."
SPEC_FOLDERS = (".studio/specs", "specs")
DRAFT = "draft"
READY = "ready"
IN_PROGRESS = "in_progress"
DELIVERED = "delivered"
APPROVED = "approved"
SENT_BACK = "sent_back"
STATES = (DRAFT, READY, IN_PROGRESS, DELIVERED, APPROVED, SENT_BACK)
HELD_STATES = (IN_PROGRESS, DELIVERED, SENT_BACK, APPROVED)
MOVING_STATES = (IN_PROGRESS, DELIVERED, APPROVED)
HELD_AT_DRAFT = 0
DROPPED = 1
HAND_IN = 2
OWN_MARKS = 3
OPEN_CHILDREN = 4
ALL_CHILDREN_APPROVED = 5
COMPETING = "competing"
DISAGREEMENT = "disagreement"
AWAITING_REVIEW = "awaiting review"
SPEC_NOT_APPROVED = "spec not approved"
SHIPPED_WITHOUT_RECORD = "shipped with no delivery record"
LABEL_NO_CODE = "no code to review"
LABEL_NO_SPEC = "no spec from this repository"
LABEL_REPLACED = "replaced"
LABEL_OLDER_CRITERIA = "covers older criteria"
LABEL_CURRENT = "current"


@dataclass
class Spec:
    path: str
    status: str
    frame: str | None
    units: list


@dataclass
class Leaf:
    address: str
    unit_id: str
    title: str
    frame: str
    spec: str
    spec_status: str
    criteria: list
    problem: str | None = None


@dataclass
class Target:
    address: str
    frame: object
    leaf: Leaf | None = None

    @property
    def unit(self):
        return self.leaf is not None


@dataclass
class Reading:
    address: str
    state: str
    rule: int
    basis: str | None = None
    standing: list = field(default_factory=list)
    detail: str | None = None
    counts: dict = field(default_factory=dict)


def unit_address(unit_id):
    return UNIT_PREFIX + unit_id


def is_unit_address(address):
    return address.startswith(UNIT_PREFIX)


def parse_spec(path, text):
    frontmatter = stats.parse_frontmatter(text)
    build_plan = stats.build_plan_section(text)
    units = []
    for entry in spec_rules.unit_entries(build_plan) if build_plan is not None else []:
        if stats.DROPPED_LINE.search(entry.body):
            continue
        units.append({
            "unit_id": entry.unit_id,
            "title": stats.entry_title(entry.tail),
            "criteria": [criterion.strip() for criterion in spec_rules.criteria_in(entry.body)],
        })
    return Spec(path=path, status=frontmatter.get("status", ""), frame=frontmatter.get("frame") or None, units=units)


def read_specs(root, commit):
    specs = []
    for folder in SPEC_FOLDERS:
        listing = frames.git(root, "ls-tree", "-z", commit, "--", folder + "/").decode("utf-8", "replace")
        for entry in sorted(listing.split("\0")):
            if not entry:
                continue
            details, path = entry.split("\t", 1)
            _, kind, blob = details.split()
            if kind != "blob" or not path.endswith(".md") or path.endswith(EVIDENCE_SUFFIX):
                continue
            text = frames.git(root, "cat-file", "blob", blob).decode("utf-8", "replace")
            specs.append(parse_spec(path, text.replace("\r\n", "\n").replace("\r", "\n")))
    return sorted(specs, key=lambda spec: spec.path)


def read_records(root, commit):
    folder = delivery_record.DELIVERIES_DIRECTORY + "/"
    listing = frames.git(root, "ls-tree", "-z", "--name-only", commit, "--", folder).decode("utf-8", "replace")
    records = {}
    for path in listing.split("\0"):
        if path:
            unit_id = path[len(folder):]
            records[unit_id] = delivery_record.unit_records(root, unit_id, commit)
    return records


def plan_leaves(specs):
    planned_by = {}
    naming = {}
    for spec in specs:
        if spec.frame is not None:
            naming.setdefault(spec.frame, []).append(spec.path)
        for unit in spec.units:
            planned_by.setdefault(unit["unit_id"], []).append(spec.path)
    leaves = {}
    diagnostics = []
    frame_diagnostics = {}
    for frame_id, paths in naming.items():
        if len(paths) > 1:
            frame_diagnostics[frame_id] = (
                f"{' and '.join(paths)} both name the frame {frame_id}, and a frame takes one spec, "
                "so their units stay draft"
            )
    for spec in specs:
        if spec.frame is None:
            continue
        for unit in spec.units:
            unit_id = unit["unit_id"]
            if spec_rules.RUNNABLE_UNIT_ID.fullmatch(unit_id) is None:
                diagnostics.append(f"{spec.path} plans `{unit_id}`, which is not a unit id forge can run, so it is skipped")
                continue
            address = unit_address(unit_id)
            if address in leaves:
                continue
            problem = frame_diagnostics.get(spec.frame)
            planners = planned_by[unit_id]
            if len(planners) > 1:
                named = " and ".join(sorted(set(planners)))
                problem = f"`{unit_id}` is planned more than once, by {named}, so it stays draft and gets no forge line"
            leaves[address] = Leaf(
                address=address, unit_id=unit_id, title=unit["title"], frame=spec.frame, spec=spec.path,
                spec_status=spec.status, criteria=unit["criteria"], problem=problem,
            )
    return leaves, frame_diagnostics, diagnostics


def digest(lines):
    ordered = sorted(lines, key=lambda line: line[0].encode("utf-8"))
    text = "".join(f"{address}\t{basis}\n" for address, basis in ordered)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def standing_decisions(decisions, twins_may_send_back):
    people = [decision for decision in decisions if decision.get("via") is None]
    twins = [
        decision for decision in decisions
        if decision.get("via") is not None and decision["type"] == "sent_back" and twins_may_send_back
    ]
    set_aside_by_people = {named for decision in people for named in frame_events.listed(decision, "overrides")}
    standing = [decision for decision in people if decision["id"] not in set_aside_by_people]
    if any(decision["type"] == "approved" for decision in standing):
        return standing
    set_aside = set_aside_by_people.union(
        named for decision in twins for named in frame_events.listed(decision, "overrides")
    )
    return standing + [decision for decision in twins if decision["id"] not in set_aside]


def decided_state(standing):
    kinds = {decision["type"] for decision in standing}
    if not kinds:
        return DELIVERED, AWAITING_REVIEW
    if kinds == {"approved"}:
        return APPROVED, None
    if kinds == {"sent_back"}:
        return SENT_BACK, None
    return DELIVERED, DISAGREEMENT


def _is_snapshot(value):
    if not isinstance(value, dict) or not isinstance(value.get("intent"), list):
        return False
    for item in value["intent"]:
        if not isinstance(item, dict) or "id" not in item or not isinstance(item["id"], (str, type(None))):
            return False
    if not isinstance(value.get("parent"), (str, type(None))):
        return False
    parts = value.get("parts")
    return isinstance(parts, list) and all(isinstance(part, str) for part in parts)


def differences(before, after):
    found = []
    earlier = {item["id"]: item.get("text") for item in before["intent"]}
    later = {item["id"]: item.get("text") for item in after["intent"]}
    for item_id in sorted(later, key=str):
        if item_id not in earlier:
            found.append({"what": "item_added", "id": item_id, "text": later[item_id]})
    for item_id in sorted(later, key=str):
        if item_id in earlier and earlier[item_id] != later[item_id]:
            found.append({"what": "item_changed", "id": item_id, "earlier": earlier[item_id], "text": later[item_id]})
    for item_id in sorted(earlier, key=str):
        if item_id not in later:
            found.append({"what": "item_removed", "id": item_id, "earlier": earlier[item_id]})
    for part in sorted(set(after["parts"]) - set(before["parts"])):
        found.append({"what": "part_added", "id": part})
    for part in sorted(set(before["parts"]) - set(after["parts"])):
        found.append({"what": "part_removed", "id": part})
    if before.get("parent") != after.get("parent"):
        found.append({"what": "parent", "earlier": before.get("parent"), "parent": after.get("parent")})
    return found


def describe(difference):
    what = difference["what"]
    if what == "item_added":
        return f"item {difference['id']} added ({quoted(difference['text'])})"
    if what == "item_changed":
        return f"item {difference['id']} edited (was {quoted(difference['earlier'])}, now {quoted(difference['text'])})"
    if what == "item_removed":
        return f"item {difference['id']} removed (was {quoted(difference['earlier'])})"
    if what == "part_added":
        return f"frame {difference['id']} joined it"
    if what == "part_removed":
        return f"frame {difference['id']} left it"
    return f"parent changed from {difference['earlier'] or 'none'} to {difference['parent'] or 'none'}"


def quoted(text):
    return '"' + str(text if text is not None else "").replace("\n", " ") + '"'


def _time(event):
    try:
        return datetime.strptime(str(event.get("at")), "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None


class World:
    def __init__(
        self, root, board, events, event_diagnostics, specs, records, covered=frozenset(), design=None,
        other_heads=None,
    ):
        self.root = root
        self.board = board
        self.events = events
        self.event_diagnostics = event_diagnostics
        self.specs = specs
        self.records = records
        self.covered = covered
        self.design = design
        self.other_heads = other_heads or {}
        self.leaves, self.frame_diagnostics, self.diagnostics = plan_leaves(specs)
        self._logs = {}
        self._readings = {}

    def log(self, address):
        if address not in self._logs:
            self._logs[address] = frame_events.FrameLog(self.events, address)
        return self._logs[address]

    def target(self, address):
        if address in self.board.by_id:
            return Target(address=address, frame=self.board.by_id[address])
        if address in self.leaves:
            leaf = self.leaves[address]
            return Target(address=address, frame=self.board.by_id.get(leaf.frame), leaf=leaf)
        return None

    def ownership_path(self, target, role):
        if target.frame is None:
            return None
        chain = frame_events.ownership_path(self.board, target.frame, role)
        if chain is None or not target.unit:
            return chain
        return [{"frame": target.address, "owners": None}] + chain

    def leaves_of(self, frame_id):
        return [leaf for leaf in self.leaves.values() if leaf.frame == frame_id]

    def specs_naming(self, frame_id):
        return [spec for spec in self.specs if spec.frame == frame_id]

    def counted_children(self, frame_id):
        frame = self.board.by_id[frame_id]
        drawn = [child for child in frame.children if not self.log(child).is_dropped()]
        return [leaf.address for leaf in self.leaves_of(frame_id)] + drawn

    def frames_under(self, frame_id):
        under = []
        pending = list(self.board.by_id[frame_id].children)
        while pending:
            address = pending.pop(0)
            if address in under or address == frame_id:
                continue
            under.append(address)
            pending.extend(self.board.by_id[address].children)
        return under

    def addresses_under(self, frame_id):
        addresses = []
        for address in [frame_id] + self.frames_under(frame_id):
            addresses.append(address)
            addresses.extend(leaf.address for leaf in self.leaves_of(address))
        return addresses

    def current_records(self, unit_id):
        reviewable = [record for record in self.records.get(unit_id, []) if delivery_record.is_reviewable(record)]
        current = delivery_record.records_to_replace(reviewable)
        return [record for record in reviewable if record["attempt"] in current]

    def criteria_match(self, leaf, record):
        criteria = record.get("criteria") if isinstance(record.get("criteria"), list) else []
        texts = {str(entry.get("text", "")).strip() for entry in criteria if isinstance(entry, dict)}
        return texts == set(leaf.criteria)

    def record_label(self, leaf, record):
        if not isinstance(record.get("delivered_sha"), str):
            return LABEL_NO_CODE
        if not isinstance(record.get("spec"), str):
            return LABEL_NO_SPEC
        if record not in self.current_records(leaf.unit_id):
            return LABEL_REPLACED
        if not self.criteria_match(leaf, record):
            return LABEL_OLDER_CRITERIA
        return LABEL_CURRENT

    def _decided(self, address, rule, basis, twins_may_send_back):
        decisions = [
            decision for decision in self.log(address).of_type(*frame_events.DECISION_TYPES)
            if decision.get("on") == basis
        ]
        standing = standing_decisions(decisions, twins_may_send_back)
        state, detail = decided_state(standing)
        return Reading(address=address, state=state, rule=rule, basis=basis, standing=standing, detail=detail)

    def _leaf_reading(self, leaf):
        if leaf.problem is not None:
            return Reading(address=leaf.address, state=DRAFT, rule=4, detail=leaf.problem)
        current = self.current_records(leaf.unit_id)
        if len(current) > 1:
            return Reading(address=leaf.address, state=DELIVERED, rule=1, detail=COMPETING)
        if current and self.criteria_match(leaf, current[0]):
            return self._decided(leaf.address, 2, current[0]["attempt"], current[0].get("flagged") is False)
        if leaf.spec_status == "approved":
            detail = "its delivery covers older criteria" if current else None
            return Reading(address=leaf.address, state=READY, rule=3, detail=detail)
        reason = SPEC_NOT_APPROVED
        if leaf.spec_status == "shipped":
            reason = "shipped, and its delivery covers older criteria" if current else SHIPPED_WITHOUT_RECORD
        return Reading(address=leaf.address, state=DRAFT, rule=4, detail=reason)

    def _frame_reading(self, frame):
        log = self.log(frame.id)
        if frame.held_at_draft:
            return Reading(address=frame.id, state=DRAFT, rule=HELD_AT_DRAFT, detail="; ".join(frame.diagnostics))
        dropping = log.dropping_events()
        if dropping:
            reason = min(dropping, key=lambda event: event["id"])["text"]
            return Reading(address=frame.id, state=DRAFT, rule=DROPPED, detail=f"dropped: {reason}")
        children = self.counted_children(frame.id)
        if not children:
            current = log.current_hand_ins()
            if len(current) > 1:
                return Reading(address=frame.id, state=DELIVERED, rule=HAND_IN, detail=COMPETING)
            if current:
                return self._decided(frame.id, HAND_IN, current[0]["id"], False)
            if log.counting_takes():
                return Reading(address=frame.id, state=IN_PROGRESS, rule=OWN_MARKS)
            return Reading(address=frame.id, state=READY if log.standing_marks() else DRAFT, rule=OWN_MARKS)
        readings = [self.reading(child) for child in children]
        counts = {}
        for reading in readings:
            counts[reading.state] = counts.get(reading.state, 0) + 1
        if all(reading.state == APPROVED for reading in readings):
            basis = digest([(reading.address, reading.basis) for reading in readings])
            decided = self._decided(frame.id, ALL_CHILDREN_APPROVED, basis, False)
            decided.counts = counts
            return decided
        if SENT_BACK in counts:
            state = SENT_BACK
        elif self.leaves_of(frame.id) or log.hand_ins() or any(moving in counts for moving in MOVING_STATES):
            state = IN_PROGRESS
        elif DRAFT in counts:
            state = DRAFT
        else:
            state = READY
        return Reading(address=frame.id, state=state, rule=OPEN_CHILDREN, counts=counts)

    def reading(self, address):
        if address not in self._readings:
            if address in self.leaves:
                self._readings[address] = self._leaf_reading(self.leaves[address])
            else:
                self._readings[address] = self._frame_reading(self.board.by_id[address])
        return self._readings[address]

    def mode(self, frame_id):
        standing = self.log(frame_id).standing_marks()
        if not standing:
            return None
        return min(standing, key=lambda mark: mark["id"]).get("mode") or "build"

    def holds_work(self, frame_id):
        return bool(self.log(frame_id).standing_marks()) or self.reading(frame_id).state in HELD_STATES

    def is_held(self, frame_id):
        if self.log(frame_id).open_changes():
            return False
        return self.holds_work(frame_id) or frame_id in self.covered

    def recorded_snapshots(self, frame_id):
        log = self.log(frame_id)
        recorded = log.standing_marks() + log.of_type("approved", "change_sent", "no_build")
        return [(event["id"], event["snapshot"]) for event in recorded if _is_snapshot(event.get("snapshot"))]

    def changed_while_held(self, frame_id):
        if not self.is_held(frame_id):
            return None
        log = self.log(frame_id)
        approvals = [decision for decision in self.reading(frame_id).standing if decision["type"] == "approved"]
        if not any(_is_snapshot(event.get("snapshot")) for event in log.standing_marks() + approvals):
            return None
        current = frame_events.snapshot(self.board, self.board.by_id[frame_id])
        compared = [
            (len(differences(recorded, current)), event_id, recorded)
            for event_id, recorded in self.recorded_snapshots(frame_id)
        ]
        count, event_id, closest = min(compared, key=lambda entry: entry[:2])
        if count == 0:
            return None
        return {"against": event_id, "snapshot": closest, "differences": differences(closest, current)}

    def change_plan(self, frame_id):
        covered = frame_id in self.covered
        reading = self.reading(frame_id)
        if not covered and reading.rule == OWN_MARKS and reading.state == READY:
            standing = self.log(frame_id).standing_marks()
            return {"drops": sorted(mark["id"] for mark in standing), "baseline": None}
        if not covered and not self.holds_work(frame_id):
            return None
        changed = self.changed_while_held(frame_id)
        if changed is not None:
            return {"drops": [], "baseline": changed["snapshot"]}
        return {"drops": [], "baseline": frame_events.snapshot(self.board, self.board.by_id[frame_id])}

    def changes(self, frame_id):
        log = self.log(frame_id)
        current = frame_events.snapshot(self.board, self.board.by_id[frame_id])
        views = [
            {"change": change["id"], "state": "open", "sent": None,
             "altered": differences(change["baseline"], current)}
            for change in log.open_changes() if _is_snapshot(change["baseline"])
        ]
        openings = {
            change["id"]: change["baseline"] for change in log.of_type("change_opened")
            if _is_snapshot(change.get("baseline"))
        }
        for sent in log.waiting_changes():
            if not _is_snapshot(sent.get("snapshot")):
                continue
            for opening in frame_events.listed(sent, "closes"):
                if opening in openings:
                    views.append({
                        "change": opening, "state": "waiting", "sent": sent["id"],
                        "altered": differences(openings[opening], sent["snapshot"]),
                    })
        return sorted(views, key=lambda view: view["change"])

    def changes_in_the_design_checkout(self, frame_id):
        if self.design is None:
            return {"open": [], "waiting": []}
        log = self.design.log(frame_id)
        return {
            "open": sorted(change["id"] for change in log.open_changes()),
            "waiting": sorted(sent["id"] for sent in log.waiting_changes()),
        }

    def drop_refusal(self, frame_id):
        under = [frame_id] + self.frames_under(frame_id)
        for address in under:
            if self.log(address).hand_ins():
                return f"has a hand-in: {address} has a hand-in, so {frame_id} cannot be dropped."
            for leaf in self.leaves_of(address):
                records = self.records.get(leaf.unit_id, [])
                if any(delivery_record.is_reviewable(record) for record in records):
                    return (
                        f"has a delivery: {leaf.address} has a reviewable delivery, so {frame_id} cannot be dropped."
                    )
        above = [link.id for link in frames.ancestry(self.board.by_id[frame_id], self.board.by_id)]
        built = sorted(self.covered.intersection(under + above))
        if built:
            return (
                f"being built: a build that has not merged covers {', '.join(built)}, so {frame_id} cannot be "
                "dropped until it merges."
            )
        return None

    def own_approval_refusal(self, frame_id):
        log = self.log(frame_id)
        open_changes = [change["id"] for change in log.open_changes()]
        if open_changes:
            return (
                f"open change: a change is open on {frame_id} ({', '.join(open_changes)}), and an approval now "
                "would record a half-made intent. End it with `motora frames send` or `motora frames accept`."
            )
        waiting = [sent["id"] for sent in log.waiting_changes()]
        if waiting:
            return (
                f"waiting change: {frame_id} waits for the work of a sent change ({', '.join(waiting)}), and its "
                "evidence came before that change. A send-back is still accepted."
            )
        elsewhere = self.changes_in_the_design_checkout(frame_id)
        if elsewhere["open"] or elsewhere["waiting"]:
            named = ", ".join(elsewhere["open"] + elsewhere["waiting"])
            return (
                f"waiting change: {frame_id} waits for its change in the design checkout ({named}), "
                "so its own evidence cannot be approved yet."
            )
        return None

    def view(self, address):
        reading = self.reading(address)
        standing = ", ".join(f"{decision['type']} {decision['id']}" for decision in reading.standing) or "none"
        detail = f", {reading.detail}" if reading.detail else ""
        return (
            f"Current view of {address}: {reading.state}{detail}; basis {reading.basis or 'none'}; "
            f"standing decisions: {standing}."
        )

    def decision_refusal(self, target, request):
        reading = self.reading(target.address)
        view = self.view(target.address)
        if reading.basis is None:
            return f"nothing to decide: {target.address} has no single piece of evidence to decide on. {view}"
        if request["on"] != reading.basis:
            return f"stale basis: this decision names {request['on'] or 'no basis'}. {view}"
        standing = {decision["id"]: decision for decision in reading.standing}
        if request["via"] is not None:
            if not target.unit:
                return "needs a person: a twin decides only a unit's delivery, and this is a frame's own evidence."
            record = self.current_records(target.leaf.unit_id)[0]
            if record.get("flagged") is not False:
                return "needs a person: forge flagged this delivery, so a twin cannot send it back."
            if any(decision["type"] == "approved" and decision.get("via") is None for decision in standing.values()):
                return f"needs a person: a person's approval stands on this delivery. {view}"
        stale = sorted(set(request["overrides"]) - set(standing))
        if stale:
            return f"stale decision: {', '.join(stale)} is not a standing decision on this basis. {view}"
        unlisted = sorted(
            decision_id for decision_id, decision in standing.items()
            if decision["type"] != request["type"] and decision_id not in request["overrides"]
        )
        if unlisted:
            return (
                f"unlisted standing decision: {', '.join(unlisted)} stands against this one. "
                f"Name each with `--overrides`. {view}"
            )
        if request["type"] == "approved" and not target.unit:
            return self.own_approval_refusal(target.address)
        return None

    def held_frame_problems(self):
        problems = []
        for frame in self.board.frames:
            changed = self.changed_while_held(frame.id)
            if changed is not None:
                listed = "; ".join(describe(difference) for difference in changed["differences"])
                problems.append(
                    f"{frame.id} changed while held, with no change open: {listed} "
                    f"(against the snapshot in {changed['against']})"
                )
            parent = frame.declared_parent
            stranded = isinstance(parent, str) and parent not in self.board.by_id and self.holds_work(frame.id)
            recorded_as_root = any(recorded.get("parent") is None for _, recorded in self.recorded_snapshots(frame.id))
            if stranded and not recorded_as_root:
                problems.append(
                    f"{frame.id} is held, and its parent {parent} is gone from the drawing. "
                    "Put the frame back from an earlier commit."
                )
        named = {event["frame"] for event in self.events if not is_unit_address(event["frame"])}
        named.update(spec.frame for spec in self.specs if spec.frame is not None)
        for address in sorted(named - set(self.board.by_id)):
            log = self.log(address)
            if log.is_dropped():
                continue
            holding = []
            if log.standing_marks():
                holding.append("a ready mark stands on it")
            if log.hand_ins():
                holding.append("it has a hand-in")
            holding.extend(f"{spec.path} plans a unit in it" for spec in self.specs_naming(address) if spec.units)
            if holding:
                problems.append(
                    f"{address} is held and is gone from the drawing: {', and '.join(holding)}. "
                    "Put the frame back from an earlier commit."
                )
        return problems

    def _timeline(self, frame_id):
        under = set(self.addresses_under(frame_id))
        timed = [(_time(event), event) for event in self.events if event["frame"] in under]
        return [(moment, event) for moment, event in timed if moment is not None]

    def in_progress_since(self, frame_id):
        timeline = self._timeline(frame_id)
        approvals = [
            moment for moment, event in timeline
            if event["frame"] == frame_id and event["type"] == "approved" and frame_events.counts(event)
        ]
        if approvals:
            later = [(moment, event) for moment, event in timeline if moment > max(approvals)]
        else:
            takes = {take["id"] for address in self.addresses_under(frame_id) for take in self._takes(address)}
            later = [(moment, event) for moment, event in timeline if event["id"] in takes]
        return min(later, key=lambda entry: entry[0])[1]["at"] if later else None

    def _takes(self, address):
        return [] if is_unit_address(address) else self.log(address).counting_takes()

    def last_event_at(self, frame_id):
        timeline = self._timeline(frame_id)
        return max(timeline, key=lambda entry: entry[0])[1]["at"] if timeline else None


def held_changes(world, new_elements):
    new_frames, new_by_id, _ = frames.build_frames(new_elements, world.board.seats)
    new_board = replace(world.board, frames=new_frames, by_id=new_by_id, elements=new_elements)
    problems = []
    for frame in world.board.frames:
        if not world.holds_work(frame.id) and frame.id not in world.covered:
            continue
        after = new_by_id.get(frame.id)
        if after is None:
            problems.append(f"{frame.id}: the frame is deleted")
            continue
        if world.log(frame.id).open_changes():
            continue
        before = frame_events.snapshot(world.board, frame)
        for difference in differences(before, frame_events.snapshot(new_board, after)):
            problems.append(f"{frame.id}: {describe(difference)}")
    return problems


def read_world(root, commit=None, covered=frozenset(), design=None, other_heads=None):
    board = frames.read_board(root, commit)
    events, diagnostics = frame_events.read_events(root, board.commit)
    return World(
        root, board, events, diagnostics, read_specs(root, board.commit), read_records(root, board.commit),
        covered=covered, design=design, other_heads=other_heads,
    )
