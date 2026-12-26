from __future__ import annotations

import json
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import frame_events
import frame_state
import frame_steps
import frames


ATTEMPTS = 3
QUIET_AFTER = timedelta(days=1)
NOTHING_WRITTEN = frame_events.NOTHING_WRITTEN
MOVING_CHECKOUTS = (
    "moving checkouts: a checkout named by `--build` or `--design` committed each time this write was checked."
)


class InputsMoved(Exception):
    pass


def checkout_head(checkout):
    return frames.head_commit(checkout)


def require_unmoved(world):
    for checkout, head in world.other_heads.items():
        if checkout_head(checkout) != head:
            raise InputsMoved()


def _read_checkout(root, option, path):
    try:
        checkout = frames.repository_root(path)
        if checkout.resolve() == Path(root).resolve():
            raise ValueError("it names the checkout this command writes in.")
        return checkout, frame_state.read_world(checkout)
    except ValueError as error:
        raise ValueError(f"unreadable checkout: `{option}` cannot be used: {error} {NOTHING_WRITTEN}") from error


def _related(board, first, second):
    if first not in board.by_id or second not in board.by_id:
        return first == second
    above_first = [link.id for link in frames.ancestry(board.by_id[first], board.by_id)]
    above_second = [link.id for link in frames.ancestry(board.by_id[second], board.by_id)]
    return first in above_second or second in above_first


def open_world(root, build_options=(), design_option=None):
    heads = {}
    builds = []
    for option in build_options:
        address, separator, path = option.partition("=")
        named = f"--build {option}"
        if not separator or not address or not path:
            raise ValueError(f"bad input: `{named}` must read `--build <frame id>=<checkout>`. {NOTHING_WRITTEN}")
        checkout, build_world = _read_checkout(root, named, path)
        if address not in build_world.board.by_id:
            raise ValueError(
                f"no such frame: the drawing in the checkout of `{named}` has no live frame {address}. "
                f"{NOTHING_WRITTEN}"
            )
        heads[checkout] = build_world.board.commit
        builds.append((named, address, build_world))
    design = None
    if design_option is not None:
        checkout, design = _read_checkout(root, f"--design {design_option}", design_option)
        heads[checkout] = design.board.commit
    covered = set()
    for _, address, build_world in builds:
        for under in [address] + build_world.frames_under(address):
            if under == address or build_world.reading(under).state != frame_state.DRAFT:
                covered.add(under)
    world = frame_state.read_world(root, covered=frozenset(covered), design=design, other_heads=heads)
    boards = [world.board] + [build_world.board for _, _, build_world in builds]
    for index, (named, address, _) in enumerate(builds):
        for other_named, other_address, _ in builds[index + 1:]:
            if any(_related(board, address, other_address) for board in boards):
                raise ValueError(
                    f"overlapping builds: `{named}` and `{other_named}` name the same frame, or one above the "
                    f"other. Name each unmerged build once, by the frame it was started on. {NOTHING_WRITTEN}"
                )
    return world


def _repeat_while_inputs_move(write):
    for _ in range(ATTEMPTS):
        try:
            return write()
        except InputsMoved:
            continue
    raise ValueError(f"{MOVING_CHECKOUTS} {NOTHING_WRITTEN}")


def _age(at, now):
    moment = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    seconds = int((now - moment).total_seconds())
    if seconds >= 86400:
        return f"{seconds // 86400}d"
    if seconds >= 3600:
        return f"{seconds // 3600}h"
    return f"{max(seconds, 0) // 60}m"


def list_frames(world):
    result = frames.list_frames(world.board)
    rows = []
    for row in result["frames"]:
        frame_id = row["id"]
        reading = world.reading(frame_id)
        in_progress = reading.state == frame_state.IN_PROGRESS
        row.update(
            kind="frame", state=reading.state, detail=reading.detail, held=world.is_held(frame_id),
            counts=reading.counts,
            in_progress_since=world.in_progress_since(frame_id) if in_progress else None,
            last_event_at=world.last_event_at(frame_id) if in_progress else None,
        )
        if frame_id in world.frame_diagnostics:
            row["diagnostics"].append(world.frame_diagnostics[frame_id])
        rows.append(row)
        rows.extend(_leaf_row(world, leaf) for leaf in world.leaves_of(frame_id))
    for leaf in world.leaves.values():
        if leaf.frame not in world.board.by_id:
            rows.append(_leaf_row(world, leaf))
    result["frames"] = rows
    result["diagnostics"] = result["diagnostics"] + world.diagnostics
    return result


def _leaf_row(world, leaf):
    reading = world.reading(leaf.address)
    diagnostics = []
    if leaf.frame not in world.board.by_id:
        diagnostics.append(f"{leaf.spec} names the frame {leaf.frame}, which is not a live frame")
    return {
        "id": leaf.address, "title": leaf.title, "parent": leaf.frame, "children": 0, "diagnostics": diagnostics,
        "kind": "unit", "state": reading.state, "detail": reading.detail, "held": None, "counts": {},
        "in_progress_since": None, "last_event_at": None,
    }


def _state_text(row):
    text = row["state"]
    if row["detail"]:
        text += f", {row['detail']}"
    if row["counts"]:
        total = sum(row["counts"].values())
        counted = ", ".join(f"{count} of {total} {state}" for state, count in sorted(row["counts"].items()))
        text += f" ({counted})"
    return text


def format_list(result, now):
    lines = frames.header(result)
    quiet = []
    for row in result["frames"]:
        parent = row["parent"] if row["parent"] is not None else "none"
        line = f"{row['id']}  {json.dumps(row['title'])}  parent {parent}  children {row['children']}  {_state_text(row)}"
        if row["held"] is not None:
            line += "  held" if row["held"] else "  free"
        if row["in_progress_since"] is not None:
            line += f"  in progress for {_age(row['in_progress_since'], now)}"
        lines.append(line)
        lines.extend(f"  ! {diagnostic}" for diagnostic in row["diagnostics"])
        last = row["last_event_at"]
        if last is not None:
            moment = datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if now - moment > QUIET_AFTER:
                quiet.append(f"  {row['id']}  no event for {_age(last, now)}")
    lines.extend(f"! {diagnostic}" for diagnostic in result["diagnostics"])
    if quiet:
        lines.append("in progress and quiet for more than a day:")
        lines.extend(quiet)
    return "\n".join(lines)


def _decisions(world, address):
    reading = world.reading(address)
    standing = {decision["id"] for decision in reading.standing}
    return [
        {
            "id": decision["id"], "type": decision["type"], "by": decision["by"], "via": decision.get("via"),
            "on": decision["on"], "text": decision.get("text"), "standing": decision["id"] in standing,
            "on_current_basis": decision["on"] == reading.basis,
        }
        for decision in world.log(address).of_type(*frame_events.DECISION_TYPES)
    ]


def _links(world, address):
    return [
        {"id": link["id"], "kind": link.get("kind"), "ref": link.get("ref"), "re": link.get("re"), "by": link["by"]}
        for link in world.log(address).of_type("link")
    ]


def _state_fields(world, address):
    reading = world.reading(address)
    return {"state": reading.state, "detail": reading.detail, "basis": reading.basis, "counts": reading.counts}


def _show_unit(world, target):
    leaf = target.leaf
    owners, diagnostics = ({}, [])
    if target.frame is not None:
        owners, diagnostics = frames.resolve_owners(world.board, target.frame)
    else:
        diagnostics = [f"{leaf.spec} names the frame {leaf.frame}, which is not a live frame"]
    deliveries = [
        {
            "attempt": record["attempt"], "label": world.record_label(leaf, record),
            "flagged": record.get("flagged"), "delivered_sha": record.get("delivered_sha"),
            "spec": record.get("spec"), "notes": record.get("notes"), "criteria": record.get("criteria"),
            "check": record.get("check"),
        }
        for record in world.records.get(leaf.unit_id, [])
    ]
    frame = {
        "id": leaf.address, "kind": "unit", "title": leaf.title, "parent": leaf.frame, "unit_id": leaf.unit_id,
        "spec": leaf.spec, "spec_status": leaf.spec_status, "criteria": leaf.criteria, "owners": owners,
        **_state_fields(world, leaf.address),
        "evidence": {"deliveries": deliveries, "decisions": _decisions(world, leaf.address)},
        "links": _links(world, leaf.address),
        "diagnostics": diagnostics,
    }
    frame.update(frame_events.conversation(world.events, leaf.address))
    return {**frames.envelope(world.board), "frame": frame}


def show(world, address):
    target = world.target(address)
    if target is not None and target.unit:
        result = _show_unit(world, target)
    else:
        result = frames.show_frame(world.board, address)
        frame = result["frame"]
        log = world.log(address)
        current = {hand_in["id"] for hand_in in log.current_hand_ins()}
        changed = world.changed_while_held(address)
        frame.update(
            kind="frame", **_state_fields(world, address), held=world.is_held(address), mode=world.mode(address),
            specs=[spec.path for spec in world.specs_naming(address)],
            units=[
                {"id": leaf.address, "title": leaf.title, "state": world.reading(leaf.address).state}
                for leaf in world.leaves_of(address)
            ],
            evidence={
                "hand_ins": [
                    {"id": hand_in["id"], "by": hand_in["by"], "via": hand_in.get("via"), "text": hand_in["text"],
                     "current": hand_in["id"] in current}
                    for hand_in in log.hand_ins()
                ],
                "decisions": _decisions(world, address),
            },
            links=_links(world, address),
            changes=world.changes(address),
            changed_while_held=None if changed is None else {
                "against": changed["against"], "differences": changed["differences"]},
        )
        frame.update(frame_events.conversation(world.events, address))
        if address in world.frame_diagnostics:
            frame["diagnostics"].append(world.frame_diagnostics[address])
    folder = f"{frame_events.EVENTS_PATH}/{address}/"
    result["frame"]["diagnostics"].extend(line for line in world.event_diagnostics if line.startswith(folder))
    return result


def _evidence_lines(frame):
    lines = ["evidence:"]
    for delivery in frame["evidence"].get("deliveries", []):
        flag = "flagged" if delivery["flagged"] else "not flagged"
        lines.append(f"  delivery {delivery['attempt']}  {delivery['label']}  {flag}  {delivery['delivered_sha'] or 'no code'}")
    for hand_in in frame["evidence"].get("hand_ins", []):
        standing = "current" if hand_in["current"] else "replaced"
        lines.append(f"  hand-in {hand_in['id']}  by {hand_in['by']}  {json.dumps(hand_in['text'])}  {standing}")
    for decision in frame["evidence"]["decisions"]:
        if decision["standing"]:
            standing = "standing"
        else:
            standing = "set aside" if decision["on_current_basis"] else "on earlier evidence"
        lines.append(f"  {decision['type']} {decision['id']}  by {decision['by']}  on {decision['on']}  {standing}")
    return lines


def _difference_lines(differences, indent):
    return [f"{indent}{frame_state.describe(difference)}" for difference in differences]


def format_show(result):
    frame = result["frame"]
    if frame["kind"] == "unit":
        lines = frames.header(result)
        lines.append(f"{frame['id']}  {json.dumps(frame['title'])}")
        lines.append(f"frame: {frame['parent']}")
        lines.append(f"spec: {frame['spec']} ({frame['spec_status'] or 'no status'})")
        lines.append("criteria:")
        lines.extend(f"  - {criterion}" for criterion in frame["criteria"])
        lines.extend(f"! {diagnostic}" for diagnostic in frame["diagnostics"])
    else:
        lines = [frames.format_show(result)]
    state = frame["state"] + (f", {frame['detail']}" if frame["detail"] else "")
    if frame["kind"] == "frame":
        state += ", held" if frame["held"] else ", free"
        if frame["mode"] is not None:
            state += f", mode {frame['mode']}"
    lines.append(f"state: {state}")
    lines.append(f"basis: {frame['basis'] or 'none'}")
    if frame["kind"] == "frame":
        lines.append(f"specs: {', '.join(frame['specs']) or 'none'}")
        lines.extend(f"  {unit['id']}  {json.dumps(unit['title'])}  {unit['state']}" for unit in frame["units"])
    lines.extend(_evidence_lines(frame))
    for change in frame.get("changes", []):
        sent = f", sent as {change['sent']}" if change["sent"] else ""
        lines.append(f"change {change['change']}: {change['state']}{sent}")
        lines.extend(_difference_lines(change["altered"], "  "))
    if frame.get("changed_while_held") is not None:
        lines.append(f"changed while held, against the snapshot in {frame['changed_while_held']['against']}:")
        lines.extend(_difference_lines(frame["changed_while_held"]["differences"], "  "))
    lines.append("links:")
    for link in frame["links"]:
        answered = f"  re {link['re']}" if link["re"] else ""
        lines.append(f"  {link['kind']} {link['ref']}{answered}")
    lines.extend(frame_events.format_conversation(frame))
    return "\n".join(lines)


def next_steps(world, address=None):
    steps = frame_steps.all_steps(world) if address is None else frame_steps.steps_for(world, address)
    return {**frames.envelope(world.board), "steps": steps}


def check(root, base=None):
    result = frame_events.check(root, base, frame_state.read_world)
    try:
        held = frame_state.read_world(root, result["commit"]).held_frame_problems()
    except ValueError as error:
        held = [f"the board cannot be read at {result['commit'][:12]}, so its held frames cannot be checked: {error}"]
    result["problems"].extend(problem for problem in held if problem not in result["problems"])
    return result


def save(root, content, loaded_from, expected_tip=None, expected_branch=None, build_options=()):
    try:
        frames.read_board(root)
        elements = frames.parse_scene(content.decode("utf-8"), "given to save")
    except (ValueError, UnicodeDecodeError):
        return frames.save_drawing(root, content, loaded_from, expected_tip=expected_tip, expected_branch=expected_branch)

    def attempt():
        world = open_world(root, build_options)
        problems = frame_state.held_changes(world, elements)
        if problems:
            require_unmoved(world)
            listed = "\n".join(f"  {problem}" for problem in problems)
            raise ValueError(
                "held frame: this save changes frames that are held, so nothing was saved and the drawing is "
                f"unchanged.\n{listed}\nOpen a change on each with `motora frames change <frame id>`, then save again."
            )

        def before_commit():
            if frames.head_commit(root) != world.board.commit:
                raise ValueError(
                    f"moved tip: the branch left {world.board.commit[:12]}, where the held frames were read. "
                    "Nothing was saved. Read the board again and repeat the save."
                )
            require_unmoved(world)

        return frames.save_drawing(
            root, content, loaded_from, expected_tip=expected_tip, expected_branch=expected_branch,
            before_commit=before_commit,
        )

    return _repeat_while_inputs_move(attempt)


def _parent_frame(world, address):
    target = world.target(address)
    if target is None or target.frame is None:
        return None
    return target.frame.id if target.unit else target.frame.parent


def _not_approved(parent, refusal):
    reason = str(refusal).removesuffix(NOTHING_WRITTEN).strip()
    return {"committed": False, "frame": parent, "refused": reason}


def _approve_the_frame_too(root, build_options, design_option, branch, written):
    event = written["event"]
    if event["type"] != "approved":
        return None
    parent = None
    for _ in range(ATTEMPTS):
        try:
            world = open_world(root, build_options, design_option)
        except ValueError as refusal:
            return _not_approved(parent, refusal)
        parent = _parent_frame(world, event["frame"])
        if parent is None:
            return None
        reading = world.reading(parent)
        if reading.rule != frame_state.ALL_CHILDREN_APPROVED or reading.standing:
            return None
        chain = world.ownership_path(world.target(parent), frame_events.SIGNOFF_ROLE)
        if chain is None or event["by"] not in chain[-1]["holders"]:
            return None
        request = {
            "type": "approved", "frame": parent, "text": None, "re": None, "by": event["by"], "via": event["via"],
            "on": reading.basis, "overrides": [],
        }
        try:
            return frame_events.commit_event(root, branch, world, request, str(uuid.uuid4()), require_unmoved)
        except InputsMoved:
            continue
        except ValueError as refusal:
            return _not_approved(parent, refusal)
    return {"committed": False, "frame": parent, "refused": MOVING_CHECKOUTS}


def write(root, request, event_id=None, expected_tip=None, expected_branch=None, build_options=(), design_option=None):
    def after_commit(branch, written):
        return _approve_the_frame_too(root, build_options, design_option, branch, written)

    def attempt():
        return frame_events.write_event(
            root, request, lambda checkout: open_world(checkout, build_options, design_option),
            event_id=event_id, expected_tip=expected_tip, expected_branch=expected_branch,
            before_commit=require_unmoved, after_commit=after_commit,
        )

    return _repeat_while_inputs_move(attempt)


def format_written(result):
    event = result["event"]
    if not result["committed"]:
        return f"{event['type']} {event['id']} on {event['frame']} is already in commit {result['commit']}; nothing was added"
    lines = [f"wrote {event['type']} {event['id']} on {event['frame']} in commit {result['commit']}"]
    then = result.get("then")
    if then is not None and then["committed"]:
        approval = then["event"]
        lines.append(
            f"wrote approved {approval['id']} on {approval['frame']} in commit {then['commit']}: "
            "every counted child is approved, and you hold its sign-off"
        )
    elif then is not None and then["frame"] is None:
        lines.append(
            f"the frame {event['frame']} sits in was not read again, so it was not approved with it: "
            f"{then['refused']}"
        )
    elif then is not None:
        lines.append(f"{then['frame']} was not approved with it and reads delivered: {then['refused']}")
    return "\n".join(lines)


def add_parser(subparsers):
    steps, writers = frame_events.add_parser(subparsers)
    next_parser = steps.add_parser("next", help="The next steps for one frame or unit, or for every root.")
    next_parser.add_argument("address", nargs="?")
    next_parser.add_argument("--json", action="store_true")
    save_parser = steps.choices["save"]
    for parser in (*writers, save_parser):
        parser.add_argument(
            "--build", action="append", default=[], metavar="FRAME=CHECKOUT",
            help="In the design checkout: a build that has not merged, by the frame it was started on and its "
                 "checkout. Repeat it for every unmerged build.",
        )
    for parser in writers:
        parser.add_argument("--design", metavar="CHECKOUT", help="In a build checkout: the design checkout.")


def run(args):
    root = frames.repository_root(Path.cwd())
    step = args.frames_step
    if step == "save":
        content = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        result = save(
            root, content, args.loaded_from, expected_tip=args.tip, expected_branch=args.branch,
            build_options=args.build,
        )
        if args.json:
            print(json.dumps(result, indent=2))
        elif result["committed"]:
            print(f"saved {result['path']} as blob {result['blob']} in commit {result['commit']}")
        else:
            print(f"{result['path']} already holds blob {result['blob']}, committed in {result['commit']}")
        return 0
    if step == "check":
        result = check(root, args.base)
        print(json.dumps(result, indent=2) if args.json else frame_events.format_check(result))
        return 1 if result["problems"] else 0
    if step in ("list", "show", "next"):
        world = frame_state.read_world(root)
        if step == "list":
            result = list_frames(world)
            text = format_list(result, datetime.now(timezone.utc))
        elif step == "show":
            result = show(world, args.address)
            text = format_show(result)
        else:
            result = next_steps(world, args.address)
            text = "\n".join(frames.header(result) + frame_steps.format_steps(result["steps"]))
        print(json.dumps(result, indent=2) if args.json else text)
        return 0
    result = write(
        root, frame_events.request_from(args), event_id=args.event_id, expected_tip=args.tip,
        expected_branch=args.branch, build_options=args.build, design_option=args.design,
    )
    print(json.dumps(result, indent=2) if args.json else format_written(result))
    return 0
