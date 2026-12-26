from __future__ import annotations

import json
import re
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import frames
from run_phase_roles import agent_runtime


EVENTS_PATH = ".studio/frames"
EVENT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
INTENT_ROLE = "intent"
OWNER_TYPES = ("ready", "taken", "handed_in", "dropped", "change_opened", "change_sent", "no_build")
IN_PERSON_TYPES = ("dropped", "change_opened", "change_sent", "no_build")
OPEN_TYPES = ("question", "note", "link")
TEXT_TYPES = ("handed_in", "dropped")
CONVERSATION_TYPES = OWNER_TYPES + OPEN_TYPES + ("answer",)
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
ACTS = {
    "ready": "mark it ready",
    "taken": "take it",
    "handed_in": "hand it in",
    "dropped": "drop it",
    "change_opened": "open a change on it",
    "change_sent": "send its change",
    "no_build": "say its change needs no build",
}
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


def chain_holds(event):
    authority = event.get("authority")
    if not isinstance(authority, dict) or authority.get("role") != INTENT_ROLE:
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
    if kind not in OWNER_TYPES or not chain_holds(event):
        return False
    if kind in IN_PERSON_TYPES and event.get("via") is not None:
        return False
    if kind in TEXT_TYPES and not frames.is_text(event.get("text")):
        return False
    return True


def _listed(event, key):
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
        return {named for event in self.of_type(*kinds) for named in _listed(event, key)}

    def marks(self):
        return self.of_type("ready")

    def standing_marks(self):
        taken_back = self._named_in("drops", "dropped", "change_opened")
        return [mark for mark in self.marks() if mark["id"] not in taken_back]

    def counting_takes(self):
        standing = {mark["id"] for mark in self.standing_marks()}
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

    def is_dropped(self):
        if self.standing_marks():
            return False
        marks = {mark["id"] for mark in self.marks()}
        return any(marks.issubset(_listed(event, "drops")) for event in self.of_type("dropped"))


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


def counted_children(events, frame):
    return [child for child in frame.children if not FrameLog(events, child).is_dropped()]


def _frames_under(board, frame):
    under = []
    pending = list(frame.children)
    while pending:
        address = pending.pop()
        if address in under or address == frame.id:
            continue
        under.append(address)
        pending.extend(board.by_id[address].children)
    return under


def _refuse(reason):
    raise ValueError(f"{reason} {NOTHING_WRITTEN}")


def _intent_authority(board, frame, request):
    kind = request["type"]
    act = ACTS[kind]
    chain = ownership_path(board, frame, INTENT_ROLE)
    if chain is None:
        _refuse(
            f"no intent owner: neither {frame.id} nor a frame above it declares an intent owner, "
            f"so nobody can {act}."
        )
    owner = chain[-1]
    if request["by"] not in owner["holders"]:
        seats = ", ".join(owner["owners"]) or "no declared seat"
        holders = ", ".join(owner["holders"]) or "nobody"
        _refuse(
            f"not an intent owner: {request['by']} does not hold the intent seat of {frame.id} "
            f"({seats}, held by {holders}, declared on {owner['frame']}), so cannot {act}."
        )
    if kind in IN_PERSON_TYPES and request["via"] is not None:
        _refuse(
            f"needs a person: only a holder of the intent seat, in person, can {act}, "
            f"and this is a twin acting for {request['by']} through {request['via']}."
        )
    return {"role": INTENT_ROLE, "chain": chain}


def _refuse_open_change(log, act):
    open_changes = log.open_changes()
    if open_changes:
        opened = ", ".join(change["id"] for change in open_changes)
        _refuse(
            f"open change: a change is open on {log.address} ({opened}), so nobody can {act} "
            "until `motora frames send` or `motora frames accept` ends it."
        )


def _build_say(board, events, frame, log, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: `say` needs something to say.")
    if request["type"] != "answer":
        return {"authority": None}
    questions = {question["id"] for question in log.of_type("question")}
    if request["re"] not in questions:
        _refuse(f"no such question: {request['re']} is not a question on {frame.id}.")
    chain = ownership_path(board, frame, INTENT_ROLE)
    if chain is None or request["by"] not in chain[-1]["holders"]:
        return {"authority": None}
    return {"authority": {"role": INTENT_ROLE, "chain": chain}}


def _build_ready(board, events, frame, log, request):
    authority = _intent_authority(board, frame, request)
    children = counted_children(events, frame)
    if children:
        _refuse(
            f"has parts: {frame.id} holds {', '.join(children)}, so its state comes from them. "
            "Mark those ready instead."
        )
    return {"authority": authority, "snapshot": snapshot(board, frame)}


def _build_taken(board, events, frame, log, request):
    authority = _intent_authority(board, frame, request)
    standing = [mark["id"] for mark in log.standing_marks()]
    if request["re"] not in standing:
        _refuse(
            f"no standing mark: {request['re']} is not a `ready` event that stands on {frame.id} "
            f"(standing: {', '.join(standing) or 'none'})."
        )
    _refuse_open_change(log, ACTS["taken"])
    return {"authority": authority}


def _build_handed_in(board, events, frame, log, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: a hand-in's only evidence is its text, so `handin` needs some.")
    authority = _intent_authority(board, frame, request)
    _refuse_open_change(log, ACTS["handed_in"])
    children = counted_children(events, frame)
    if children:
        _refuse(f"has parts: {frame.id} holds {', '.join(children)}, so its evidence comes from them.")
    hand_marks = {mark["id"] for mark in log.standing_marks() if mark.get("mode") == "hand"}
    taken_by_hand = any(take["re"] in hand_marks for take in log.counting_takes())
    if not log.hand_ins() and not taken_by_hand:
        _refuse(
            f"not taken by hand: {frame.id} has no hand-in yet, and no `ready --mode hand` mark on it "
            "was taken."
        )
    return {
        "authority": authority,
        "replaces": sorted(hand_in["id"] for hand_in in log.current_hand_ins()),
        "answers": sorted(sent["id"] for sent in log.waiting_changes()),
    }


def _build_dropped(board, events, frame, log, request):
    if not frames.is_text(request["text"]):
        _refuse("no text: `drop` needs the reason.")
    authority = _intent_authority(board, frame, request)
    for address in [frame.id] + _frames_under(board, frame):
        if FrameLog(events, address).hand_ins():
            _refuse(f"has a hand-in: {address} has a hand-in, so {frame.id} cannot be dropped.")
    return {"authority": authority, "drops": sorted(mark["id"] for mark in log.marks())}


def _build_change_opened(board, events, frame, log, request):
    authority = _intent_authority(board, frame, request)
    standing = log.standing_marks()
    if not standing:
        _refuse(
            f"free frame: no `ready` mark stands on {frame.id}, so there is nothing to change. "
            "Edit it and save."
        )
    _refuse_open_change(log, ACTS["change_opened"])
    if log.counting_takes() or log.hand_ins():
        return {"authority": authority, "drops": [], "baseline": snapshot(board, frame)}
    return {"authority": authority, "drops": sorted(mark["id"] for mark in standing), "baseline": None}


def _build_change_ended(board, events, frame, log, request):
    authority = _intent_authority(board, frame, request)
    open_changes = log.open_changes()
    if not open_changes:
        _refuse(f"no open change: no change is open on {frame.id}. `motora frames change` opens one.")
    return {
        "authority": authority,
        "snapshot": snapshot(board, frame),
        "closes": sorted(change["id"] for change in open_changes),
    }


def _build_link(board, events, frame, log, request):
    if not frames.is_text(request["kind"]) or not frames.is_text(request["ref"]):
        _refuse("no link: `link` needs both `--kind` and `--ref`.")
    return {"authority": None}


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
}


def build_event(board, events, request, event_id, at):
    frame = board.by_id.get(request["frame"])
    if frame is None:
        _refuse(
            f"no such frame: commit {board.commit[:12]} has no live frame {request['frame']} in {board.path}."
        )
    built = BUILDERS[request["type"]](board, events, frame, FrameLog(events, frame.id), request)
    event = {
        "v": 1,
        "id": event_id,
        "frame": frame.id,
        "at": at,
        "type": request["type"],
        "text": request["text"],
        "re": request["re"],
        "by": request["by"],
        "via": request["via"],
        "authority": built.pop("authority"),
    }
    for key in ("mode", "kind", "ref"):
        if key in request:
            event[key] = request[key]
    event.update(built)
    return event


def _author(root):
    result = subprocess.run(
        ["git", "-C", str(root), "config", "user.name"], capture_output=True, text=True,
    )
    name = result.stdout.strip()
    if result.returncode != 0 or not name:
        _refuse("no author: git `user.name` is not set, and an event is written in that name.")
    return name


def _repeated(root, board, events, request, event_id):
    existing = next((event for event in events if event["id"] == event_id), None)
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
        root, "--literal-pathspecs", "log", "-1", "--diff-filter=A", "--format=%H", board.commit, "--", path,
    )
    return {"commit": added_in, "path": path, "event": existing, "committed": False}


def write_event(root, request, event_id=None, expected_tip=None, expected_branch=None):
    request = dict(request, by=_author(root), via=agent_runtime())
    seen_branch = frames.current_branch(root)
    board = frames.read_board(root)
    events, _ = read_events(root, board.commit)
    if event_id is None:
        event_id = str(uuid.uuid4())
    elif EVENT_ID.fullmatch(event_id) is None:
        _refuse(f"bad event id: {event_id} is not a lower-case UUID.")
    repeated = _repeated(root, board, events, request, event_id)
    if repeated is not None:
        return repeated
    branch = expected_branch if expected_branch is not None else seen_branch
    with frames.writer_lock(root, f"motora frames {request['type']}"):
        frames.require_branch(root, branch)
        tip = frames.head_commit(root)
        wanted_tip = board.commit
        if expected_tip is not None:
            wanted_tip = frames.git_text(root, "rev-parse", "--verify", "--end-of-options", expected_tip + "^{commit}")
        if tip != wanted_tip or tip != board.commit:
            stale_tip = wanted_tip if tip != wanted_tip else board.commit
            raise ValueError(
                f"moved tip: {branch} is at {tip[:12]}, not at {stale_tip[:12]}, where the board was read. "
                f"{NOTHING_WRITTEN} Read the board again and repeat the write."
            )
        at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        event = build_event(board, events, request, event_id, at)
        content = (json.dumps(event, indent=2) + "\n").encode("utf-8")
        blob = frames.git(root, "hash-object", "--stdin", stdin=content).decode("utf-8").strip()
        path = event_path(event["frame"], event_id)
        commit = frames.commit_one_path(
            root, branch, tip, path, blob, content, f"frames: {event['type']} {event['frame']}",
        )
    return {"commit": commit, "path": path, "event": event, "committed": True}


def _entry(event, log):
    entry = {
        "id": event["id"],
        "type": event["type"],
        "by": event["by"],
        "role": INTENT_ROLE if chain_holds(event) else None,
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
    return entry


def _display_order(entry):
    return (str(entry["at"]), entry["id"])


def _closes(answer):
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
        entry["open"] = not any(_closes(answer) for answer in given)
        if entry["open"]:
            open_questions.append({"id": entry["id"], "by": entry["by"], "text": entry["text"]})
    return {
        "conversation": sorted(entries, key=_display_order),
        "open_questions": sorted(open_questions, key=lambda question: question["id"]),
        "open_changes": sorted(change["id"] for change in log.open_changes()),
    }


def show_frame(root, board, address):
    result = frames.show_frame(board, address)
    events, diagnostics = read_events(root, board.commit)
    result["frame"].update(conversation(events, address))
    folder = f"{EVENTS_PATH}/{address}/"
    result["frame"]["diagnostics"].extend(line for line in diagnostics if line.startswith(folder))
    return result


def _entry_line(entry, indent):
    who = f"{entry['by']} ({entry['role'] or 'no role'}, {entry['via'] or 'in person'})"
    line = f"{indent}{entry['at']}  {who}  {entry['type']}  {entry['id']}"
    if entry["text"] is not None:
        line += f"  {json.dumps(entry['text'])}"
    if entry["type"] == "link":
        line += f"  {entry['kind']} {entry['ref']}"
    if entry["type"] in ("taken", "link") and entry["re"] is not None:
        line += f"  re {entry['re']}"
    if not entry["counts"]:
        line += "  (does not count)"
    elif entry["type"] == "ready":
        line += f"  {entry['mode']}, {'standing' if entry['standing'] else 'taken back'}"
    return line


def format_show(result):
    frame = result["frame"]
    lines = [frames.format_show(result), "conversation:"]
    for entry in frame["conversation"]:
        lines.append(_entry_line(entry, "  "))
        for answer in entry.get("answers", []):
            lines.append(_entry_line(answer, "      "))
    lines.append("open questions:")
    for question in frame["open_questions"]:
        lines.append(f"  {question['id']}  {json.dumps(question['text'])}  asked by {question['by']}")
    if frame["open_changes"]:
        lines.append(f"open changes: {', '.join(frame['open_changes'])}")
    return "\n".join(lines)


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


def _changes(root, *arguments):
    listing = frames.git_text(root, *arguments, "--name-status", "--no-renames", "--", EVENTS_PATH + "/")
    return [line.split("\t", 1) for line in listing.splitlines() if line]


def _authority_problem(event, board_before):
    claimed = event.get("authority")
    kind = event["type"]
    if kind in OPEN_TYPES:
        return None if claimed is None else f"a `{kind}` carries no ownership path, and this one does"
    if kind not in OWNER_TYPES and kind != "answer":
        return None
    if claimed is None:
        return None if kind == "answer" else f"a `{kind}` needs an ownership path, and this one has none"
    if isinstance(board_before, str):
        return f"its ownership path cannot be compared with the commit before it: {board_before}"
    frame = board_before.by_id.get(event["frame"])
    chain = ownership_path(board_before, frame, INTENT_ROLE) if frame is not None else None
    if chain is None or claimed != {"role": INTENT_ROLE, "chain": chain}:
        return f"its ownership path differs from the drawing in {board_before.commit[:12]}, the commit before it"
    if event["by"] not in chain[-1]["holders"]:
        return (
            f"{event['by']} did not hold the seat its ownership path ends at in {board_before.commit[:12]}, "
            "the commit before it"
        )
    return None


def check(root, base=None):
    head = frames.head_commit(root)
    against, merge_base = check_base(root, head, base)
    problems = []
    for status, path in _changes(root, "diff", merge_base, head):
        if status != "A":
            what = "removed" if status == "D" else "edited"
            problems.append(f"{path} was {what} since {merge_base[:12]}; an event file never changes")
    boards = {}
    commits = frames.git_text(
        root, "rev-list", "--reverse", "--full-history", f"{merge_base}..{head}", "--", EVENTS_PATH + "/",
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
                problems.append(f"{path} was {what} in {commit[:12]}; an event file never changes")
                continue
            text = frames.git(root, "cat-file", "blob", f"{commit}:{path}").decode("utf-8", "replace")
            event = parse_event(text, path)
            if event is None:
                problems.append(f"{path}, added in {commit[:12]}, is not a readable event file")
                continue
            if parent not in boards:
                try:
                    boards[parent] = frames.read_board(root, parent)
                except ValueError as error:
                    boards[parent] = str(error)
            problem = _authority_problem(event, boards[parent])
            if problem is not None:
                problems.append(f"{path}, added in {commit[:12]}: {problem}")
    return {"commit": head, "against": against, "base": merge_base, "problems": list(dict.fromkeys(problems))}


def format_check(result):
    lines = [f"commit {result['commit']}", f"base {result['base']}, the merge base with {result['against']}"]
    lines.extend(f"! {problem}" for problem in result["problems"])
    if not result["problems"]:
        lines.append("no event file was edited or removed, and every added ownership path matches its drawing")
    return "\n".join(lines)


def _writer_parser(steps, name, help_text):
    parser = steps.add_parser(name, help=help_text)
    parser.add_argument("address", help="The frame's id, as `motora frames list` prints it.")
    return parser


def _writer_options(parser):
    parser.add_argument("--id", dest="event_id", help="The event's id, to repeat a write safely. A new one by default.")
    parser.add_argument("--tip", help="The commit the board was read from.")
    parser.add_argument("--branch", help="The branch the board was read on.")
    parser.add_argument("--json", action="store_true")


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
    for parser in (say, ready, take, handin, drop, change, send, accept, link):
        _writer_options(parser)
    check_parser = steps.add_parser("check", help="Fail if an event file changed or an ownership path is false.")
    check_parser.add_argument("--base", help="The ref to check against. The last-fetched default branch by default.")
    check_parser.add_argument("--json", action="store_true")


def _request(args):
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
    return request


def run(args):
    step = args.frames_step
    if step in ("list", "save"):
        return frames.run(args)
    root = frames.repository_root(Path.cwd())
    if step == "show":
        result = show_frame(root, frames.read_board(root), args.address)
        print(json.dumps(result, indent=2) if args.json else format_show(result))
        return 0
    if step == "check":
        result = check(root, args.base)
        print(json.dumps(result, indent=2) if args.json else format_check(result))
        return 1 if result["problems"] else 0
    result = write_event(
        root, _request(args), event_id=args.event_id, expected_tip=args.tip, expected_branch=args.branch,
    )
    event = result["event"]
    if args.json:
        print(json.dumps(result, indent=2))
    elif result["committed"]:
        print(f"wrote {event['type']} {event['id']} on {event['frame']} in commit {result['commit']}")
    else:
        print(f"{event['type']} {event['id']} on {event['frame']} is already in commit {result['commit']}; nothing was added")
    return 0
