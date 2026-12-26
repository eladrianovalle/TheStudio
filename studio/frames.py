from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import impl_loop


DECLARATION_PATH = ".studio/board.json"
SCENE_ADAPTER = "scene"
WATCH_VALUES = ("tick", "manual")
NOTIFY_VALUES = ("slack", "off")
DECLARATION_KEYS = ("adapter", "board", "seats", "watch", "notify")
FRAME_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")
BASE_ROLES = ("intent", "signoff")
NO_VERSION = "none"
UNNAMED_LOCK_HOLDER = "a /motora:forge run, launch or check"
SAVE_HOLDER = "motora frames save"


@dataclass
class Frame:
    id: str
    title: str
    declared_parent: object
    owners: dict
    parent: str | None = None
    children: list = field(default_factory=list)
    diagnostics: list = field(default_factory=list)
    owner_diagnostics: dict = field(default_factory=dict)


@dataclass
class Board:
    commit: str
    branch: str | None
    path: str
    blob: str
    seats: dict
    frames: list
    by_id: dict
    elements: list
    diagnostics: list
    notice: str | None


def _git(root, *arguments, stdin=None, environment=None):
    result = subprocess.run(
        ["git", "-C", str(root), *arguments],
        input=stdin,
        capture_output=True,
        env=environment,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise ValueError(f"git {' '.join(arguments)} failed: {detail}")
    return result.stdout


def _git_text(root, *arguments):
    return _git(root, *arguments).decode("utf-8").strip()


def repository_root(directory):
    result = subprocess.run(
        ["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ValueError(f"{directory} is not inside a git repository.")
    return Path(result.stdout.strip())


def head_commit(root, reference="HEAD"):
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", reference + "^{commit}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise ValueError("this repository has no commit yet, and `motora frames` reads only committed files.")
    return result.stdout.strip()


def current_branch(root):
    result = subprocess.run(
        ["git", "-C", str(root), "symbolic-ref", "--quiet", "HEAD"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    reference = result.stdout.strip()
    return reference.removeprefix("refs/heads/") if reference.startswith("refs/heads/") else None


def blob_at(root, commit, path):
    result = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--verify", "--quiet", f"{commit}:{path}"],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip()


def staged_blob(root, path):
    listing = _git(root, "--literal-pathspecs", "ls-files", "--stage", "-z", "--", path).decode("utf-8")
    for entry in listing.split("\0"):
        if not entry:
            continue
        details, entry_path = entry.split("\t", 1)
        if entry_path == path:
            _, blob, stage = details.split()
            if stage != "0":
                raise ValueError(f"stale version: {path} has an unresolved index conflict. Nothing was saved.")
            return blob
    return None


def working_blob(root, path):
    file_path = Path(root) / path
    if not file_path.is_file():
        return None
    return _git_text(root, "hash-object", "--no-filters", "--", str(file_path))


def _is_text(value):
    return isinstance(value, str) and bool(value.strip())


def _one_of(name, value, allowed):
    if value not in allowed:
        choices = " or ".join(f"`{choice}`" for choice in allowed)
        raise ValueError(f"{DECLARATION_PATH}: `{name}` must be {choices}, not {json.dumps(value)}.")


def parse_declaration(text):
    try:
        declaration = json.loads(text)
    except ValueError as error:
        raise ValueError(f"{DECLARATION_PATH} is not readable JSON: {error}") from error
    if not isinstance(declaration, dict):
        raise ValueError(f"expected an object in {DECLARATION_PATH}")
    adapter = declaration.get("adapter")
    if adapter != SCENE_ADAPTER:
        raise ValueError(
            f"{DECLARATION_PATH} declares the adapter {json.dumps(adapter)}, not a drawing. "
            "`motora frames` reads only a board whose adapter is `scene`; use /motora:board for this one."
        )
    for key in declaration:
        if key not in DECLARATION_KEYS:
            raise ValueError(f"{DECLARATION_PATH}: unknown key `{key}` for a drawn board.")
    board = declaration.get("board")
    if not _is_text(board):
        raise ValueError(f"{DECLARATION_PATH}: `board` must be the drawing's path in this repository.")
    board_path = PurePosixPath(board)
    if board_path.is_absolute() or ".." in board_path.parts or "\\" in board:
        raise ValueError(f"{DECLARATION_PATH}: `board` must be a path inside this repository, not {board}.")
    seats = declaration.get("seats", {})
    if not isinstance(seats, dict):
        raise ValueError(f"{DECLARATION_PATH}: `seats` must map each seat to the list of people who hold it.")
    for seat, holders in seats.items():
        if not isinstance(holders, list) or not all(_is_text(holder) for holder in holders):
            raise ValueError(f"{DECLARATION_PATH}: seat `{seat}` must list its holders as names.")
    if "watch" in declaration:
        _one_of("watch", declaration["watch"], WATCH_VALUES)
    if "notify" in declaration:
        _one_of("notify", declaration["notify"], NOTIFY_VALUES)
    return {"board": str(board_path), "seats": seats}


def parse_scene(text, path):
    try:
        scene = json.loads(text)
    except ValueError as error:
        raise ValueError(f"the drawing {path} is not readable JSON: {error}") from error
    if not isinstance(scene, dict) or not isinstance(scene.get("elements"), list):
        raise ValueError(f"the drawing {path} has no `elements` list, so it is not an Excalidraw drawing.")
    return [element for element in scene["elements"] if isinstance(element, dict) and not element.get("isDeleted")]


def _studio_data(element, diagnostics):
    custom = element.get("customData")
    data = custom.get("studio") if isinstance(custom, dict) else None
    if data is None:
        return {}
    if not isinstance(data, dict) or data.get("v") != 1:
        diagnostics.append("its Studio data is not version 1, so its parent and owners are not read")
        return {}
    return data


def _declared_owners(data, seats, frame):
    owners = data.get("owners", {})
    well_formed = isinstance(owners, dict) and all(
        isinstance(entries, list) and all(isinstance(entry, str) for entry in entries)
        for entries in owners.values()
    )
    if not well_formed:
        frame.diagnostics.append("its owners are not a map of role to seat names, so it declares no owner")
        return
    frame.owners = owners
    for role, entries in owners.items():
        for entry in entries:
            if entry not in seats:
                frame.owner_diagnostics.setdefault(role, []).append(
                    f"the {role} owner entry `{entry}` on {frame.id} names no declared seat, so it owns nothing"
                )


def _cycle_from(frame, by_id):
    path = [frame.id]
    current = frame
    while True:
        parent = by_id.get(current.declared_parent) if isinstance(current.declared_parent, str) else None
        if parent is None:
            return None
        if parent.id == frame.id:
            return path + [frame.id]
        if parent.id in path:
            return None
        path.append(parent.id)
        current = parent


def build_frames(elements, seats):
    frames = []
    diagnostics = []
    by_id = {}
    for element in elements:
        if element.get("type") != "frame":
            continue
        frame_id = element.get("id")
        if not isinstance(frame_id, str) or FRAME_ID.fullmatch(frame_id) is None:
            diagnostics.append(
                f"a frame with the id {json.dumps(frame_id)} is skipped: "
                "a frame id is 1 to 64 letters, digits, `_` or `-`"
            )
            continue
        name = element.get("name")
        frame = Frame(id=frame_id, title=name if isinstance(name, str) else "", declared_parent=None, owners={})
        data = _studio_data(element, frame.diagnostics)
        frame.declared_parent = data.get("parent")
        _declared_owners(data, seats, frame)
        frames.append(frame)
        by_id.setdefault(frame_id, frame)
    occurrences = {}
    for frame in frames:
        occurrences[frame.id] = occurrences.get(frame.id, 0) + 1
    for frame in frames:
        if occurrences[frame.id] > 1:
            frame.diagnostics.append(
                f"{occurrences[frame.id]} live frames share the id {frame.id}, so it is held at draft"
            )
        declared = frame.declared_parent
        if declared is None:
            continue
        if not isinstance(declared, str) or declared not in by_id:
            frame.diagnostics.append(f"its parent {json.dumps(declared)} is not a live frame, so it is shown as a root")
            continue
        frame.parent = declared
        cycle = _cycle_from(frame, by_id)
        if cycle is not None:
            frame.diagnostics.append(f"its parents form a cycle ({' -> '.join(cycle)}), so it is held at draft")
    for frame in frames:
        if frame.parent is not None:
            by_id[frame.parent].children.append(frame.id)
    return frames, by_id, diagnostics


def _uncommitted_notice(root, commit, paths):
    changed = [
        path.replace("\r", r"\r").replace("\n", r"\n")
        for path in paths
        if _git(root, "--literal-pathspecs", "status", "--porcelain", "--", path).strip()
    ]
    if not changed:
        return None
    return f"Uncommitted edits to {' and '.join(changed)} are ignored: everything here is read from commit {commit[:12]}."


def read_board(root):
    branch = current_branch(root)
    commit = head_commit(root, f"refs/heads/{branch}" if branch else "HEAD")
    declaration_blob = blob_at(root, commit, DECLARATION_PATH)
    if declaration_blob is None:
        raise ValueError(f"commit {commit[:12]} has no {DECLARATION_PATH}, so there is no board to read.")
    declaration = parse_declaration(_git(root, "cat-file", "blob", declaration_blob).decode("utf-8"))
    path = declaration["board"]
    blob = blob_at(root, commit, path)
    if blob is None:
        raise ValueError(
            f"commit {commit[:12]} has no drawing at {path}, the path {DECLARATION_PATH} declares. "
            f"Commit one with `motora frames save --from {NO_VERSION} <file>`."
        )
    elements = parse_scene(_git(root, "cat-file", "blob", blob).decode("utf-8"), path)
    frames, by_id, diagnostics = build_frames(elements, declaration["seats"])
    return Board(
        commit=commit,
        branch=branch,
        path=path,
        blob=blob,
        seats=declaration["seats"],
        frames=frames,
        by_id=by_id,
        elements=elements,
        diagnostics=diagnostics,
        notice=_uncommitted_notice(root, commit, [DECLARATION_PATH, path]),
    )


def _ancestry(frame, by_id):
    chain = []
    seen = set()
    current = frame
    while current is not None and current.id not in seen:
        chain.append(current)
        seen.add(current.id)
        current = by_id.get(current.parent) if current.parent is not None else None
    return chain


def resolve_owners(board, frame):
    chain = _ancestry(frame, board.by_id)
    roles = list(BASE_ROLES)
    for link in chain:
        for role in link.owners:
            if role not in roles:
                roles.append(role)
    owners = {}
    diagnostics = []
    for role in roles:
        source = next((link for link in chain if role in link.owners), None)
        if source is None:
            owners[role] = None
            continue
        seats = [
            {"seat": entry, "holders": list(board.seats[entry])}
            for entry in source.owners[role]
            if entry in board.seats
        ]
        owners[role] = {"source": source.id, "seats": seats}
        diagnostics.extend(source.owner_diagnostics.get(role, []))
    return owners, diagnostics


def _element_text(element):
    for key in ("originalText", "text"):
        if isinstance(element.get(key), str):
            return element[key]
    return ""


def intent_items(board, frame):
    live_ids = {element.get("id") for element in board.elements}
    bound_text = {}
    for element in board.elements:
        container = element.get("containerId")
        if element.get("type") == "text" and container is not None and container in live_ids:
            bound_text.setdefault(container, []).append(_element_text(element))
    items = []
    for element in board.elements:
        if element.get("frameId") != frame.id or element.get("type") == "frame":
            continue
        if element.get("type") == "text":
            if element.get("containerId") in live_ids and element.get("containerId") is not None:
                continue
            text = _element_text(element)
        else:
            text = "\n".join(bound_text.get(element.get("id"), []))
        items.append({"id": element.get("id"), "type": element.get("type"), "text": text})
    return items


def _envelope(board):
    return {
        "commit": board.commit,
        "branch": board.branch,
        "drawing": {"path": board.path, "blob": board.blob},
        "notice": board.notice,
    }


def list_frames(board):
    rows = []
    for frame in board.frames:
        rows.append({
            "id": frame.id,
            "title": frame.title,
            "parent": frame.parent,
            "children": len(frame.children),
            "diagnostics": frame.diagnostics + [
                line for lines in frame.owner_diagnostics.values() for line in lines
            ],
        })
    return {**_envelope(board), "frames": rows, "diagnostics": board.diagnostics}


def show_frame(board, address):
    frame = board.by_id.get(address)
    if frame is None:
        raise ValueError(
            f"commit {board.commit[:12]} has no live frame {address} in {board.path}. "
            "`motora frames list` prints the ones it has."
        )
    owners, owner_diagnostics = resolve_owners(board, frame)
    return {**_envelope(board), "frame": {
        "id": frame.id,
        "title": frame.title,
        "parent": frame.parent,
        "children": list(frame.children),
        "owners": owners,
        "intent": intent_items(board, frame),
        "diagnostics": frame.diagnostics + owner_diagnostics,
    }}


def _header(result):
    place = f" on {result['branch']}" if result["branch"] else ""
    lines = [f"commit {result['commit']}{place}", f"drawing {result['drawing']['path']} {result['drawing']['blob']}"]
    if result["notice"]:
        lines.append(result["notice"])
    return lines


def format_list(result):
    lines = _header(result)
    for row in result["frames"]:
        parent = row["parent"] if row["parent"] is not None else "none"
        lines.append(f"{row['id']}  {json.dumps(row['title'])}  parent {parent}  children {row['children']}")
        lines.extend(f"  ! {diagnostic}" for diagnostic in row["diagnostics"])
    lines.extend(f"! {diagnostic}" for diagnostic in result["diagnostics"])
    return "\n".join(lines)


def format_show(result):
    frame = result["frame"]
    lines = _header(result)
    lines.append(f"{frame['id']}  {json.dumps(frame['title'])}")
    lines.append(f"parent: {frame['parent'] if frame['parent'] is not None else 'none'}")
    lines.append(f"children: {', '.join(frame['children']) if frame['children'] else 'none'}")
    lines.append("owners:")
    for role, owner in frame["owners"].items():
        if owner is None:
            lines.append(f"  {role}: none")
            continue
        seats = [f"{seat['seat']} ({', '.join(seat['holders']) or 'nobody'})" for seat in owner["seats"]]
        lines.append(f"  {role}: {', '.join(seats) or 'nobody'}, from {owner['source']}")
    lines.append("intent:")
    for item in frame["intent"]:
        lines.append(f"  {item['id']}  {item['type']}  {json.dumps(item['text'])}")
    lines.extend(f"! {diagnostic}" for diagnostic in frame["diagnostics"])
    return "\n".join(lines)


@contextmanager
def _locked_index(root):
    index = Path(_git_text(root, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    pending = index.with_name(index.name + ".lock")
    with pending.open("xb"):
        pass
    try:
        yield index
    finally:
        pending.unlink()


@contextmanager
def _replace_for_commit(target, prepared):
    previous = prepared.with_name("previous")
    if target.exists():
        os.link(target, previous)
    prepared.replace(target)
    try:
        yield
    except Exception:
        if previous.exists():
            previous.replace(target)
        else:
            target.unlink()
        raise


def _require_branch(root, wanted_branch):
    branch = current_branch(root)
    if branch is None:
        raise ValueError("HEAD is detached, so there is no branch to commit the drawing to. Nothing was saved.")
    if branch != wanted_branch:
        raise ValueError(
            f"switched branch: this checkout is on {branch}, not on {wanted_branch}, where the drawing was "
            "loaded. Nothing was saved."
        )


def _check_versions(root, tip, path, loaded_from):
    versions = {
        "committed": blob_at(root, tip, path) or NO_VERSION,
        "staged": staged_blob(root, path) or NO_VERSION,
        "working": working_blob(root, path) or NO_VERSION,
    }
    if loaded_from is None:
        loaded_from = versions["committed"]
    if any(version != loaded_from for version in versions.values()):
        found = ", ".join(f"{name} {version}" for name, version in versions.items())
        raise ValueError(
            f"stale version: the drawing was loaded from {loaded_from}, but {path} is {found}. "
            "Nothing was saved, and none of the three was changed."
        )


def commit_one_path(root, branch, expected_tip, path, blob, content, message, *, loaded_from=None):
    file_path = Path(root).resolve() / path
    update_index = ("update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    with _locked_index(root) as index, tempfile.TemporaryDirectory(dir=index.parent) as temporary:
        _check_versions(root, expected_tip, path, loaded_from)
        if file_path.resolve() != file_path or (file_path.exists() and not file_path.is_file()):
            raise ValueError(f"{path} must be a regular file inside the working tree. Nothing was saved.")
        _git(root, "hash-object", "-w", "--stdin", stdin=content)
        tree_environment = dict(os.environ, GIT_INDEX_FILE=os.path.join(temporary, "tree-index"))
        _git(root, "read-tree", expected_tip, environment=tree_environment)
        _git(root, *update_index, environment=tree_environment)
        tree = _git(root, "write-tree", environment=tree_environment).decode("utf-8").strip()
        commit = _git(
            root, "commit-tree", tree, "-p", expected_tip, stdin=(message + "\n").encode("utf-8"),
        ).decode("utf-8").strip()

        prepared_index = Path(temporary) / "index"
        if index.exists():
            shutil.copy2(index, prepared_index)
        index_environment = dict(os.environ, GIT_INDEX_FILE=str(prepared_index))
        _git(root, *update_index, environment=index_environment)

        file_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=file_path.parent) as working:
            prepared_drawing = Path(working) / "drawing"
            prepared_drawing.write_bytes(content)
            if file_path.exists():
                shutil.copymode(file_path, prepared_drawing)
            _require_branch(root, branch)
            try:
                with _replace_for_commit(file_path, prepared_drawing), _replace_for_commit(index, prepared_index):
                    _git(root, "update-ref", "-m", message, f"refs/heads/{branch}", commit, expected_tip)
            except ValueError as error:
                raise ValueError(
                    f"moved tip: {branch} could not be advanced from {expected_tip[:12]}, so nothing was committed. "
                    f"Read the board again and repeat the write. {error}"
                ) from error
    return commit


def _refuse_unchecked_run(root, record_path):
    if not record_path.exists():
        return
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        unchecked = record["checked_at"] is None
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(
            f"{record_path} is there but cannot be read as a /motora:forge loop record, so nothing was written. "
            "Look at it; once no /motora:forge run is using this tree, remove it and repeat the write."
        ) from error
    if unchecked:
        raise ValueError(
            "unchecked forge run: a /motora:forge run in this checkout was never checked, so nothing was written. "
            f"Check it first:\n\n    {impl_loop.check_command(root)}"
        )


@contextmanager
def writer_lock(root, holder):
    git_dir = Path(_git_text(root, "rev-parse", "--absolute-git-dir"))
    record_path = git_dir / impl_loop.LOOP_RECORD_NAME
    lock_path = git_dir / impl_loop.LOOP_LOCK_NAME
    _refuse_unchecked_run(root, record_path)
    try:
        descriptor = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as error:
        try:
            named = lock_path.read_text(encoding="utf-8").strip()
        except OSError:
            named = ""
        raise ValueError(
            f"held lock: {named or UNNAMED_LOCK_HOLDER} holds {lock_path}, so nothing was written. "
            f"Let it finish and repeat the write; if nothing is running, remove {lock_path}."
        ) from error
    try:
        os.write(descriptor, holder.encode("utf-8"))
        _refuse_unchecked_run(root, record_path)
        yield
    finally:
        os.close(descriptor)
        lock_path.unlink()


def save_drawing(root, content, loaded_from, expected_tip=None, expected_branch=None):
    seen_branch = current_branch(root)
    commit = head_commit(root)
    declaration_blob = blob_at(root, commit, DECLARATION_PATH)
    if declaration_blob is None:
        raise ValueError(f"commit {commit[:12]} has no {DECLARATION_PATH}, so there is no board to save to.")
    path = parse_declaration(_git(root, "cat-file", "blob", declaration_blob).decode("utf-8"))["board"]
    try:
        parse_scene(content.decode("utf-8"), "given to save")
    except UnicodeDecodeError as error:
        raise ValueError("the drawing given to save is not UTF-8 text, so nothing was saved.") from error
    new_blob = _git(root, "hash-object", "--stdin", stdin=content).decode("utf-8").strip()
    if new_blob == blob_at(root, commit, path):
        last_change = _git_text(root, "--literal-pathspecs", "log", "-1", "--format=%H", commit, "--", path)
        return {"commit": last_change, "blob": new_blob, "path": path, "committed": False}
    branch = expected_branch if expected_branch is not None else seen_branch
    with writer_lock(root, SAVE_HOLDER):
        _require_branch(root, branch)
        tip = head_commit(root)
        wanted_tip = commit
        if expected_tip is not None:
            wanted_tip = _git_text(root, "rev-parse", "--verify", "--end-of-options", expected_tip + "^{commit}")
        if tip != wanted_tip or tip != commit:
            stale_tip = wanted_tip if tip != wanted_tip else commit
            raise ValueError(
                f"moved tip: {branch} is at {tip[:12]}, not at {stale_tip[:12]}, where the drawing was loaded. "
                "Nothing was saved. Read the board again and repeat the save."
            )
        new_commit = commit_one_path(
            root, branch, tip, path, new_blob, content, f"frames: save {path}", loaded_from=loaded_from,
        )
    return {"commit": new_commit, "blob": new_blob, "path": path, "committed": True}


def add_parser(subparsers):
    parser = subparsers.add_parser(
        "frames", help="Read a drawn board from one commit, and save a new drawing to it.",
    )
    steps = parser.add_subparsers(dest="frames_step", required=True)
    list_parser = steps.add_parser("list", help="Every live frame with its parent, title and child count.")
    list_parser.add_argument("--json", action="store_true")
    show_parser = steps.add_parser("show", help="One frame's owners, intent items and children.")
    show_parser.add_argument("address")
    show_parser.add_argument("--json", action="store_true")
    save_parser = steps.add_parser("save", help="Commit a new drawing, and nothing else.")
    save_parser.add_argument("file", help="The new drawing, or - to read it from standard input.")
    save_parser.add_argument(
        "--from", dest="loaded_from", required=True,
        help=f"The blob the drawing was loaded from, as list and show print it, or `{NO_VERSION}` for a first drawing.",
    )
    save_parser.add_argument("--tip", help="The commit the drawing was loaded from.")
    save_parser.add_argument("--branch", help="The branch the drawing was loaded on.")
    save_parser.add_argument("--json", action="store_true")


def run(args):
    root = repository_root(Path.cwd())
    if args.frames_step == "save":
        content = sys.stdin.buffer.read() if args.file == "-" else Path(args.file).read_bytes()
        result = save_drawing(root, content, args.loaded_from, expected_tip=args.tip, expected_branch=args.branch)
        if args.json:
            print(json.dumps(result, indent=2))
        elif result["committed"]:
            print(f"saved {result['path']} as blob {result['blob']} in commit {result['commit']}")
        else:
            print(f"{result['path']} already holds blob {result['blob']}, committed in {result['commit']}")
        return 0
    board = read_board(root)
    if args.frames_step == "list":
        result = list_frames(board)
        print(json.dumps(result, indent=2) if args.json else format_list(result))
    else:
        result = show_frame(board, args.address)
        print(json.dumps(result, indent=2) if args.json else format_show(result))
    return 0
