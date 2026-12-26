from __future__ import annotations

import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import PurePosixPath

import delivery_record
import frames
from run_phase_roles import agent_runtime


EVENTS_PATH = ".studio/frames"
IMMUTABLE_FOLDERS = (EVENTS_PATH, delivery_record.DELIVERIES_DIRECTORY)
EVENT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
INTENT_ROLE = "intent"
SIGNOFF_ROLE = "signoff"
ROLE_NAMES = {INTENT_ROLE: "intent", SIGNOFF_ROLE: "sign-off"}
OWNER_TYPES = ("ready", "taken", "handed_in", "dropped", "change_opened", "change_sent", "no_build")
DECISION_TYPES = ("approved", "sent_back")
IN_PERSON_TYPES = ("dropped", "change_opened", "change_sent", "no_build", "approved")
OPEN_TYPES = ("question", "note", "link")
TEXT_TYPES = ("handed_in", "dropped", "sent_back", "ruling")
CONVERSATION_TYPES = OWNER_TYPES + OPEN_TYPES + ("answer", "ruling") + DECISION_TYPES
ROLES = {
    **{kind: (INTENT_ROLE,) for kind in OWNER_TYPES},
    **{kind: (SIGNOFF_ROLE,) for kind in DECISION_TYPES},
    "answer": (INTENT_ROLE,),
    "ruling": (INTENT_ROLE, SIGNOFF_ROLE),
}
MODES = ("build", "hand")
STEP_TYPES = {
    "ready": "ready",
    "take": "taken",
    "handin": "handed_in",
    "drop": "dropped",
    "change": "change_opened",
    "send": "change_sent",
    "accept": "no_build",
    "link": "link",
}
VERDICTS = {"approve": "approved", "send-back": "sent_back", "ruling": "ruling"}
ACTS = {
    "ready": "mark it ready",
    "taken": "take it",
    "handed_in": "hand it in",
    "dropped": "drop it",
    "change_opened": "open a change on it",
    "change_sent": "send its change",
    "no_build": "say its change needs no build",
    "approved": "approve it",
    "sent_back": "send it back",
}
OPTIONAL_TEXT_FIELDS = ("text", "re", "via", "at", "mode", "kind", "ref", "on")
COPIED_FIELDS = ("mode", "kind", "ref", "on", "overrides")
NOTHING_WRITTEN = "Nothing was written."


def event_path(address, event_id):
    return f"{EVENTS_PATH}/{address}/{event_id}.json"


def parse_event(text, path):
    try:
        event = json.loads(text)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("v") != 1:
        return None
    named = all(isinstance(event.get(key), str) for key in ("id", "frame", "type", "by"))
    if not named or path != event_path(event["frame"], event["id"]):
        return None
    if not all(isinstance(event.get(key), (str, type(None))) for key in OPTIONAL_TEXT_FIELDS):
        return None
    if len(PurePosixPath(path).parts) != 4:
        return None
    return event


def read_events(root, commit):
    listing = frames.git(root, "ls-tree", "-r", "-z", commit, "--", EVENTS_PATH + "/").decode("utf-8")
    events = []
    diagnostics = []
    for entry in listing.split("\0"):
        if not entry:
            continue
        details, path = entry.split("\t", 1)
        blob = details.split()[2]
        text = frames.git(root, "cat-file", "blob", blob).decode("utf-8", "replace")
        event = parse_event(text, path)
        if event is None:
            diagnostics.append(f"{path} is not a readable event file, so it is skipped")
        else:
            events.append(event)
    return events, diagnostics


def chain_holds(event, roles=(INTENT_ROLE,)):
    authority = event.get("authority")
    if not isinstance(authority, dict) or authority.get("role") not in roles:
        return False
    chain = authority.get("chain")
    if not isinstance(chain, list) or not chain:
        return False
    if not all(isinstance(entry, dict) for entry in chain):
        return False
    if chain[0].get("frame") != event["frame"]:
        return False
    if any(entry.get("owners") is not None for entry in chain[:-1]):
        return False
    last = chain[-1]
    if not isinstance(last.get("owners"), list) or not isinstance(last.get("holders"), list):
        return False
    return event["by"] in last["holders"]


def counts(event):
    kind = event["type"]
    if kind in OPEN_TYPES:
        return event.get("authority") is None
    if kind == "answer":
        return event.get("authority") is None or chain_holds(event)
    if kind not in ROLES or not chain_holds(event, ROLES[kind]):
        return False
    if kind in IN_PERSON_TYPES and event.get("via") is not None:
        return False
    if kind in TEXT_TYPES and not frames.is_text(event.get("text")):
        return False
    if kind in DECISION_TYPES and not isinstance(event.get("on"), str):
        return False
    return True


def listed(event, key):
    value = event.get(key)
    return [entry for entry in value if isinstance(entry, str)] if isinstance(value, list) else []


class FrameLog:
    def __init__(self, events, address):
        self.address = address
        self.events = [event for event in events if event["frame"] == address]
        self.counting = [event for event in self.events if counts(event)]

    def of_type(self, *kinds):
        return [event for event in self.counting if event["type"] in kinds]

    def _named_in(self, key, *kinds):
        return {named for event in self.of_type(*kinds) for named in listed(event, key)}

    def marks(self):
        return self.of_type("ready")

    def standing_marks(self):
        taken_back = self._named_in("drops", "dropped", "change_opened")
        return [mark for mark in self.marks() if mark["id"] not in taken_back]

    def counting_takes(self, mode=None):
        standing = {mark["id"] for mark in self.standing_marks() if mode is None or mark.get("mode") == mode}
        return [take for take in self.of_type("taken") if take.get("re") in standing]

    def hand_ins(self):
        return self.of_type("handed_in")

    def current_hand_ins(self):
        replaced = self._named_in("replaces", "handed_in")
        return [hand_in for hand_in in self.hand_ins() if hand_in["id"] not in replaced]

    def open_changes(self):
        closed = self._named_in("closes", "change_sent", "no_build")
        return [
            change for change in self.of_type("change_opened")
            if isinstance(change.get("baseline"), dict) and change["id"] not in closed
        ]

    def waiting_changes(self):
        answered = self._named_in("answers", "handed_in")
        answered.update(link.get("re") for link in self.of_type("link"))
        accepted = [event.get("snapshot") for event in self.of_type("no_build")]
        return [
            sent for sent in self.of_type("change_sent")
            if sent["id"] not in answered and sent.get("snapshot") not in accepted
        ]

    def open_questions(self):
        closed = {answer.get("re") for answer in self.events if closes_its_question(answer)}
        return [question for question in self.of_type("question") if question["id"] not in closed]

    def dropping_events(self):
        if self.standing_marks():
            return []
        marks = {mark["id"] for mark in self.marks()}
        return [event for event in self.of_type("dropped") if marks.issubset(listed(event, "drops"))]

    def is_dropped(self):
        return bool(self.dropping_events())


def ownership_path(board, frame, role):
    chain = []
    for link in frames.ancestry(frame, board.by_id):
        if role not in link.owners:
            chain.append({"frame": link.id, "owners": None})
            continue
        seats = [entry for entry in link.owners[role] if entry in board.seats]
        holders = []
        for seat in seats:
            holders.extend(holder for holder in board.seats[seat] if holder not in holders)
        chain.append({"frame": link.id, "owners": seats, "holders": holders})
        return chain
    return None


def snapshot(board, frame):
    items = [{"id": item["id"], "text": item["text"]} for item in frames.intent_items(board, frame)]
    return {
        "intent": sorted(items, key=lambda item: str(item["id"])),
        "parent": frame.parent,
        "parts": sorted(frame.children),
    }


def _refuse(reason):
    raise ValueError(f"{reason} {NOTHING_WRITTEN}")


def _drawn_frame(target, request):
    if target.unit:
        _refuse(
            f"not a drawn frame: {target.address} is a unit, and `{request['type']}` is written on a drawn frame."
        )
    return target.frame


def _owner_authority(world, target, request, role):
    kind = request["type"]
    act = ACTS[kind]
    name = ROLE_NAMES[role]
    article = "an" if role == INTENT_ROLE else "a"
    chain = world.ownership_path(target, role)
    if chain is None:
        _refuse(
            f"no {name} owner: neither {target.address} nor a frame above it declares {article} {name} owner, "
            f"so nobody can {act}."
        )
    owner = chain[-1]
    if request["by"] not in owner["holders"]:
        seats = ", ".join(owner["owners"]) or "no declared seat"
        holders = ", ".join(owner["holders"]) or "nobody"
        _refuse(
            f"not {article} {name} owner: {request['by']} does not hold the {name} seat of {target.address} "
            f"({seats}, held by {holders}, declared on {owner['frame']}), so cannot {act}."
        )
    if kind in IN_PERSON_TYPES and request["via"] is not None:
        _refuse(
            f"needs a person: only a holder of the {name} seat, in person, can {act}, "
            f"and this is a twin acting for {request['by']} through {request['via']}."
        )
    return {"role": role, "chain": chain}


def _refuse_open_change(log, act):
    open_changes = log.open_changes()
    if open_changes:
        opened = ", ".join(change["id"] for change in open_changes)
        _refuse(
            f"open change: a change is open on {log.address} ({opened}), so nobody can {act} "
            "until `motora frames send` or `motora frames accept` ends it."
        )


def _build_say(world, target, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: `say` needs something to say.")
    if request["type"] != "answer":
        return {"authority": None}
    questions = {question["id"] for question in world.log(target.address).of_type("question")}
    if request["re"] not in questions:
        _refuse(f"no such question: {request['re']} is not a question on {target.address}.")
    chain = world.ownership_path(target, INTENT_ROLE)
    if chain is None or request["by"] not in chain[-1]["holders"]:
        return {"authority": None}
    return {"authority": {"role": INTENT_ROLE, "chain": chain}}


def _build_ready(world, target, request):
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    children = world.counted_children(frame.id)
    if children and not world.log(frame.id).is_dropped():
        _refuse(
            f"has parts: {frame.id} holds {', '.join(children)}, so its state comes from them. "
            "Mark those ready instead."
        )
    return {"authority": authority, "snapshot": snapshot(world.board, frame)}


def _build_taken(world, target, request):
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    log = world.log(frame.id)
    standing = [mark["id"] for mark in log.standing_marks()]
    if request["re"] not in standing:
        _refuse(
            f"no standing mark: {request['re']} is not a `ready` event that stands on {frame.id} "
            f"(standing: {', '.join(standing) or 'none'})."
        )
    _refuse_open_change(log, ACTS["taken"])
    return {"authority": authority}


def _build_handed_in(world, target, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: a hand-in's only evidence is its text, so `handin` needs some.")
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    log = world.log(frame.id)
    _refuse_open_change(log, ACTS["handed_in"])
    elsewhere = world.changes_in_the_design_checkout(frame.id)
    if elsewhere["open"]:
        _refuse(
            f"open change: a change is open on {frame.id} in the design checkout ({', '.join(elsewhere['open'])}), "
            f"so nobody can {ACTS['handed_in']} until it is sent or accepted there."
        )
    children = world.counted_children(frame.id)
    if children:
        _refuse(f"has parts: {frame.id} holds {', '.join(children)}, so its evidence comes from them.")
    if not log.hand_ins() and not log.counting_takes("hand"):
        _refuse(
            f"not taken by hand: {frame.id} has no hand-in yet, and no `ready --mode hand` mark on it "
            "was taken."
        )
    waiting = {sent["id"] for sent in log.waiting_changes()}
    return {
        "authority": authority,
        "replaces": sorted(hand_in["id"] for hand_in in log.current_hand_ins()),
        "answers": sorted(waiting.union(elsewhere["waiting"])),
    }


def _build_dropped(world, target, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: `drop` needs the reason.")
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    reason = world.drop_refusal(frame.id)
    if reason is not None:
        _refuse(reason)
    return {"authority": authority, "drops": sorted(mark["id"] for mark in world.log(frame.id).marks())}


def _build_change_opened(world, target, request):
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    _refuse_open_change(world.log(frame.id), ACTS["change_opened"])
    plan = world.change_plan(frame.id)
    if plan is None:
        _refuse(f"free frame: {frame.id} is not held, so there is nothing to change. Edit it and save.")
    return {"authority": authority, **plan}


def _build_change_ended(world, target, request):
    frame = _drawn_frame(target, request)
    authority = _owner_authority(world, target, request, INTENT_ROLE)
    open_changes = world.log(frame.id).open_changes()
    if not open_changes:
        _refuse(f"no open change: no change is open on {frame.id}. `motora frames change` opens one.")
    return {
        "authority": authority,
        "snapshot": snapshot(world.board, frame),
        "closes": sorted(change["id"] for change in open_changes),
    }


def _build_link(world, target, request):
    if not frames.is_text(request["kind"]) or not frames.is_text(request["ref"]):
        _refuse("no link: `link` needs both `--kind` and `--ref`.")
    return {"authority": None}


def _build_decision(world, target, request):
    if request["type"] == "sent_back" and not frames.is_text(request["text"]):
        _refuse("no text: a send-back needs the reason.")
    authority = _owner_authority(world, target, request, SIGNOFF_ROLE)
    reason = world.decision_refusal(target, request)
    if reason is not None:
        _refuse(reason)
    if request["type"] == "approved" and not target.unit:
        return {"authority": authority, "snapshot": snapshot(world.board, target.frame)}
    return {"authority": authority}


def _build_ruling(world, target, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: a ruling needs its text.")
    for role in ROLES["ruling"]:
        chain = world.ownership_path(target, role)
        if chain is not None and request["by"] in chain[-1]["holders"]:
            return {"authority": {"role": role, "chain": chain}}
    _refuse(f"not an owner: {request['by']} holds neither the intent nor the sign-off seat of {target.address}.")


BUILDERS = {
    "note": _build_say,
    "question": _build_say,
    "answer": _build_say,
    "ready": _build_ready,
    "taken": _build_taken,
    "handed_in": _build_handed_in,
    "dropped": _build_dropped,
    "change_opened": _build_change_opened,
    "change_sent": _build_change_ended,
    "no_build": _build_change_ended,
    "link": _build_link,
    "approved": _build_decision,
    "sent_back": _build_decision,
    "ruling": _build_ruling,
}


def build_event(world, request, event_id, at):
    target = world.target(request["frame"])
    if target is None:
        _refuse(
            f"no such frame: commit {world.board.commit[:12]} has no live frame or unit {request['frame']} "
            f"in {world.board.path}."
        )
    built = BUILDERS[request["type"]](world, target, request)
    event = {
        "v": 1,
        "id": event_id,
        "frame": target.address,
        "at": at,
        "type": request["type"],
        "text": request["text"],
        "re": request["re"],
        "by": request["by"],
        "via": request["via"],
        "authority": built.pop("authority"),
    }
    for key in COPIED_FIELDS:
        if key in request:
            event[key] = request[key]
    event.update(built)
    return event


def author(root):
    result = subprocess.run(
        ["git", "-C", str(root), "config", "user.name"], capture_output=True, text=True,
    )
    name = result.stdout.strip()
    if result.returncode != 0 or not name:
        _refuse("no author: git `user.name` is not set, and an event is written in that name.")
    return name


def _repeated(root, world, request, event_id):
    existing = next((event for event in world.events if event["id"] == event_id), None)
    if existing is None:
        return None
    differing = [key for key, value in request.items() if existing.get(key) != value]
    if differing:
        _refuse(
            f"different content: event {event_id} is already committed as a `{existing['type']}` on "
            f"{existing['frame']}, and this write differs in {', '.join(differing)}. An event file never changes."
        )
    path = event_path(existing["frame"], event_id)
    added_in = frames.git_text(
        root, "--literal-pathspecs", "log", "-1", "--diff-filter=A", "--format=%H", world.board.commit, "--", path,
    )
    return {"commit": added_in, "path": path, "event": existing, "committed": False}


def commit_event(root, branch, world, request, event_id, before_commit=None):
    at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    event = build_event(world, request, event_id, at)
    content = (json.dumps(event, indent=2) + "\n").encode("utf-8")
    blob = frames.git(root, "hash-object", "--stdin", stdin=content).decode("utf-8").strip()
    path = event_path(event["frame"], event_id)
    if before_commit is not None:
        before_commit(world)
    commit = frames.commit_one_path(
        root, branch, world.board.commit, path, blob, content, f"frames: {event['type']} {event['frame']}",
    )
    return {"commit": commit, "path": path, "event": event, "committed": True}


def write_event(
    root, request, read_world, event_id=None, expected_tip=None, expected_branch=None, before_commit=None,
    after_commit=None,
):
    request = dict(request, by=author(root), via=agent_runtime())
    seen_branch = frames.current_branch(root)
    world = read_world(root)
    if event_id is None:
        event_id = str(uuid.uuid4())
    elif EVENT_ID.fullmatch(event_id) is None:
        _refuse(f"bad event id: {event_id} is not a lower-case UUID.")
    repeated = _repeated(root, world, request, event_id)
    if repeated is not None:
        return repeated
    branch = expected_branch if expected_branch is not None else seen_branch
    with frames.writer_lock(root, f"motora frames {request['type']}"):
        frames.require_branch(root, branch)
        tip = frames.head_commit(root)
        wanted_tip = world.board.commit
        if expected_tip is not None:
            wanted_tip = frames.git_text(root, "rev-parse", "--verify", "--end-of-options", expected_tip + "^{commit}")
        if tip != wanted_tip or tip != world.board.commit:
            stale_tip = wanted_tip if tip != wanted_tip else world.board.commit
            raise ValueError(
                f"moved tip: {branch} is at {tip[:12]}, not at {stale_tip[:12]}, where the board was read. "
                f"{NOTHING_WRITTEN} Read the board again and repeat the write."
            )
        written = commit_event(root, branch, world, request, event_id, before_commit)
        if after_commit is not None:
            written["then"] = after_commit(branch, written)
    return written


def _entry(event, log):
    authority = event.get("authority")
    role = authority.get("role") if isinstance(authority, dict) else None
    entry = {
        "id": event["id"],
        "type": event["type"],
        "by": event["by"],
        "role": role if isinstance(role, str) and role in ROLE_NAMES and chain_holds(event, (role,)) else None,
        "via": event.get("via"),
        "at": event.get("at"),
        "text": event.get("text"),
        "re": event.get("re"),
        "counts": counts(event),
    }
    if event["type"] == "ready" and entry["counts"]:
        entry["mode"] = event.get("mode")
        entry["standing"] = event in log.standing_marks()
    if event["type"] == "taken" and entry["counts"]:
        entry["counts"] = event in log.counting_takes()
    if event["type"] == "link":
        entry["kind"] = event.get("kind")
        entry["ref"] = event.get("ref")
    if event["type"] in DECISION_TYPES:
        entry["on"] = event.get("on")
    return entry


def _display_order(entry):
    return (str(entry["at"]), entry["id"])


def closes_its_question(answer):
    return answer["type"] == "answer" and chain_holds(answer) and answer.get("via") is None


def conversation(events, address):
    log = FrameLog(events, address)
    shown = [event for event in log.events if event["type"] in CONVERSATION_TYPES]
    questions = {event["id"]: event for event in shown if event["type"] == "question" and counts(event)}
    answers = {}
    entries = []
    for event in shown:
        if event["type"] == "answer" and event.get("re") in questions:
            answers.setdefault(event["re"], []).append(event)
            continue
        entries.append(_entry(event, log))
    open_questions = []
    for entry in entries:
        if entry["id"] not in questions:
            continue
        given = answers.get(entry["id"], [])
        entry["answers"] = sorted((_entry(answer, log) for answer in given), key=_display_order)
        entry["open"] = not any(closes_its_question(answer) for answer in given)
        if entry["open"]:
            open_questions.append({"id": entry["id"], "by": entry["by"], "text": entry["text"]})
    return {
        "conversation": sorted(entries, key=_display_order),
        "open_questions": sorted(open_questions, key=lambda question: question["id"]),
        "open_changes": sorted(change["id"] for change in log.open_changes()),
    }


def _entry_line(entry, indent):
    who = f"{entry['by']} ({ROLE_NAMES.get(entry['role'], 'no role')}, {entry['via'] or 'in person'})"
    line = f"{indent}{entry['at']}  {who}  {entry['type']}  {entry['id']}"
    if entry["text"] is not None:
        line += f"  {json.dumps(entry['text'])}"
    if entry["type"] == "link":
        line += f"  {entry['kind']} {entry['ref']}"
    if entry["type"] in ("taken", "link") and entry["re"] is not None:
        line += f"  re {entry['re']}"
    if entry["type"] in DECISION_TYPES:
        line += f"  on {entry['on']}"
    if not entry["counts"]:
        line += "  (does not count)"
    elif entry["type"] == "ready":
        line += f"  {entry['mode']}, {'standing' if entry['standing'] else 'taken back'}"
    return line


def format_conversation(frame):
    lines = ["conversation:"]
    for entry in frame["conversation"]:
        lines.append(_entry_line(entry, "  "))
        for answer in entry.get("answers", []):
            lines.append(_entry_line(answer, "      "))
    lines.append("open questions:")
    for question in frame["open_questions"]:
        lines.append(f"  {question['id']}  {json.dumps(question['text'])}  asked by {question['by']}")
    if frame["open_changes"]:
        lines.append(f"open changes: {', '.join(frame['open_changes'])}")
    return lines


def _resolve(root, reference):
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", "--end-of-options", reference + "^{commit}"],
        capture_output=True, text=True,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def check_base(root, head, base):
    if base is None:
        remotes = frames.git_text(root, "remote").splitlines()
        if "origin" in remotes:
            remote = "origin"
        elif len(remotes) == 1:
            remote = remotes[0]
        else:
            remote = None
        if remote is not None:
            for name in ("HEAD", "main"):
                ref = f"refs/remotes/{remote}/{name}"
                if _resolve(root, ref) is not None:
                    base = ref
                    break
        if base is None:
            raise ValueError(
                "no base: could not find a last-fetched default branch. "
                "Name one with `motora frames check --base <ref>`."
            )
    elif _resolve(root, base) is None:
        raise ValueError(f"no base: {base} names no commit in this repository.")
    result = subprocess.run(
        ["git", "-C", str(root), "merge-base", head, base], capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise ValueError(f"no base: HEAD and {base} share no commit, so there is nothing to check against.")
    return base, result.stdout.strip()


def _record_folders():
    return [folder + "/" for folder in IMMUTABLE_FOLDERS]


def _changes(root, *arguments):
    listing = frames.git_text(root, *arguments, "--name-status", "--no-renames", "--", *_record_folders())
    return [line.split("\t", 1) for line in listing.splitlines() if line]


def _is_event_path(path):
    return path.startswith(EVENTS_PATH + "/")


def _never_changes(path):
    return "an event file never changes" if _is_event_path(path) else "a delivery record never changes"


def _authority_problem(event, world_before):
    claimed = event.get("authority")
    kind = event["type"]
    if kind in OPEN_TYPES:
        return None if claimed is None else f"a `{kind}` carries no ownership path, and this one does"
    if kind not in ROLES:
        return None
    if claimed is None:
        return None if kind == "answer" else f"a `{kind}` needs an ownership path, and this one has none"
    if isinstance(world_before, str):
        return f"its ownership path cannot be compared with the commit before it: {world_before}"
    before = world_before.board.commit[:12]
    role = claimed.get("role") if isinstance(claimed, dict) else None
    if role not in ROLES[kind]:
        allowed = " or ".join(ROLES[kind])
        return f"a `{kind}` is written in the {allowed} role, and this one claims {json.dumps(role)}"
    target = world_before.target(event["frame"])
    chain = world_before.ownership_path(target, role) if target is not None else None
    if chain is None or claimed != {"role": role, "chain": chain}:
        return f"its ownership path differs from the drawing in {before}, the commit before it"
    if event["by"] not in chain[-1]["holders"]:
        return f"{event['by']} did not hold the seat its ownership path ends at in {before}, the commit before it"
    return None


def check(root, base, read_world):
    head = frames.head_commit(root)
    against, merge_base = check_base(root, head, base)
    problems = []
    for status, path in _changes(root, "diff", merge_base, head):
        if status != "A":
            what = "removed" if status == "D" else "edited"
            problems.append(f"{path} was {what} since {merge_base[:12]}; {_never_changes(path)}")
    worlds = {}
    commits = frames.git_text(
        root, "rev-list", "--reverse", "--full-history", f"{merge_base}..{head}", "--", *_record_folders(),
    )
    for commit in commits.split():
        parents = frames.git_text(root, "rev-list", "--parents", "-n", "1", commit).split()[1:]
        if len(parents) > 1:
            for _, path in _changes(root, "diff-tree", "--cc", "-r", "--no-commit-id", commit):
                problems.append(f"{path} was introduced or changed in merge {commit[:12]}")
        if len(parents) != 1:
            continue
        parent = parents[0]
        for status, path in _changes(root, "diff-tree", "-r", "--no-commit-id", commit):
            if status != "A":
                what = "removed" if status == "D" else "edited"
                problems.append(f"{path} was {what} in {commit[:12]}; {_never_changes(path)}")
                continue
            if not _is_event_path(path):
                continue
            text = frames.git(root, "cat-file", "blob", f"{commit}:{path}").decode("utf-8", "replace")
            event = parse_event(text, path)
            if event is None:
                problems.append(f"{path}, added in {commit[:12]}, is not a readable event file")
                continue
            if parent not in worlds:
                try:
                    worlds[parent] = read_world(root, parent)
                except ValueError as error:
                    worlds[parent] = str(error)
            problem = _authority_problem(event, worlds[parent])
            if problem is not None:
                problems.append(f"{path}, added in {commit[:12]}: {problem}")
    return {"commit": head, "against": against, "base": merge_base, "problems": list(dict.fromkeys(problems))}


def format_check(result):
    lines = [f"commit {result['commit']}", f"base {result['base']}, the merge base with {result['against']}"]
    lines.extend(f"! {problem}" for problem in result["problems"])
    if not result["problems"]:
        lines.append(
            "no event file or delivery record was edited or removed, every added ownership path matches its "
            "drawing, and no held frame was changed or is missing"
        )
    return "\n".join(lines)


def _writer_parser(steps, name, help_text):
    parser = steps.add_parser(name, help=help_text)
    parser.add_argument("address", help="A frame's id or a unit's `unit.<unit_id>`, as `motora frames list` prints it.")
    return parser


def add_parser(subparsers):
    steps = frames.add_parser(subparsers)
    say = _writer_parser(steps, "say", "Add a note, a question or an answer to a frame's conversation.")
    say.add_argument("text")
    kind = say.add_mutually_exclusive_group()
    kind.add_argument("--question", action="store_true", help="Ask a question, which stays open until answered.")
    kind.add_argument("--answer", metavar="QUESTION_ID", help="Answer the question with this event id.")
    ready = _writer_parser(steps, "ready", "Mark a frame ready, as a holder of its intent seat or their twin.")
    ready.add_argument("--mode", choices=MODES, default="build")
    take = _writer_parser(steps, "take", "Take a ready frame, naming the `ready` event that stands on it.")
    take.add_argument("mark", help="The id of the standing `ready` event.")
    handin = _writer_parser(steps, "handin", "Hand in work that needs no build, with a note.")
    handin.add_argument("text", nargs="?")
    drop = _writer_parser(steps, "drop", "Drop a frame, with the reason.")
    drop.add_argument("text", nargs="?")
    change = _writer_parser(steps, "change", "Open a change on a held frame, or take back an untaken ready mark.")
    send = _writer_parser(steps, "send", "End the open change by sending it to be built.")
    accept = _writer_parser(steps, "accept", "End the open change by saying it needs no build.")
    link = _writer_parser(steps, "link", "Attach a link, such as a pull request, to a frame.")
    link.add_argument("--kind", required=True)
    link.add_argument("--ref", required=True)
    link.add_argument("--re", help="The id of the event this link answers, such as a sent change.")
    decide = _writer_parser(steps, "decide", "Approve or send back the evidence `motora frames show` displays.")
    decide.add_argument("verdict", choices=sorted(VERDICTS))
    decide.add_argument("text", nargs="?")
    decide.add_argument("--on", help="The basis that was displayed: an attempt id, a hand-in id or a parent digest.")
    decide.add_argument(
        "--overrides", action="append", default=[], metavar="DECISION_ID",
        help="A standing decision this one replaces. Repeat it for each.",
    )
    writers = (say, ready, take, handin, drop, change, send, accept, link, decide)
    for parser in writers:
        parser.add_argument("--id", dest="event_id", help="The event's id, to repeat a write safely. A new one by default.")
        parser.add_argument("--tip", help="The commit the board was read from.")
        parser.add_argument("--branch", help="The branch the board was read on.")
        parser.add_argument("--json", action="store_true")
    check_parser = steps.add_parser(
        "check", help="Fail if a record changed, an ownership path is false, or a held frame changed or is missing.",
    )
    check_parser.add_argument("--base", help="The ref to check against. The last-fetched default branch by default.")
    check_parser.add_argument("--json", action="store_true")
    return steps, writers


def request_from(args):
    step = args.frames_step
    request = {"type": STEP_TYPES.get(step), "frame": args.address, "text": getattr(args, "text", None), "re": None}
    if step == "say":
        request["type"] = "question" if args.question else "answer" if args.answer else "note"
        request["re"] = args.answer
    elif step == "ready":
        request["mode"] = args.mode
    elif step == "take":
        request["re"] = args.mark
    elif step == "link":
        request.update(kind=args.kind, ref=args.ref, re=args.re)
    elif step == "decide":
        request["type"] = VERDICTS[args.verdict]
        if request["type"] in DECISION_TYPES:
            request.update(on=args.on, overrides=sorted(set(args.overrides)))
    return request
