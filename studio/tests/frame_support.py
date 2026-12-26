import argparse
import contextlib
import copy
import io
import json
import os
import subprocess
import sys

import delivery_record
import frame_commands
import frame_events
import frame_state
import frames
from test_frames import DRAWING_PATH, RUN_PHASE, SEATS, Game, frame_element, git, item, scene

AGENT_VARIABLES = ("CLAUDECODE", "CODEX_THREAD_ID", "CODEX_SESSION_ID")
TWIN_VARIABLES = {"claude": "CLAUDECODE", "codex": "CODEX_THREAD_ID"}
SPEC_PATH = ".studio/specs/wall.md"
CRITERION = "The player leaves the wall."
SHA = "1111111111111111111111111111111111111111"


def uuid_of(number):
    return f"00000000-0000-4000-8000-{number:012d}"


def three_levels():
    return [
        frame_element("F", "Movement", owners={"intent": ["design"], "signoff": ["qa"]}),
        frame_element("G", "Wall jump", parent="F", owners={"signoff": ["art"]}),
        frame_element("H", "Dust puff", parent="G"),
        item("f1", "text", "F", text="Move well"),
        item("g1", "text", "G", text="Jump off a wall"),
        item("h1", "text", "H", text="A puff of dust"),
    ]


def changed(elements, element_id, **fields):
    elements = copy.deepcopy(elements)
    for element in elements:
        if element["id"] != element_id:
            continue
        if "text" in fields:
            element["text"] = element["originalText"] = fields.pop("text")
        if "parent" in fields:
            element["customData"]["studio"]["parent"] = fields.pop("parent")
        element.update(fields)
    return elements


def without(elements, *element_ids):
    return [element for element in copy.deepcopy(elements) if element["id"] not in element_ids]


def added(elements, *new_elements):
    return copy.deepcopy(elements) + list(new_elements)


def with_spare_parts():
    return three_levels() + [
        frame_element("K", "Landing", parent="G"),
        item("k1", "text", "K", text="Land softly"),
        frame_element("Q", "Sound", owners={"intent": ["design"], "signoff": ["qa"]}),
        item("q1", "text", "Q", text="A thud"),
    ]


def cli(root, *arguments, who="Ana", twin=None):
    environment = {name: value for name, value in os.environ.items() if name not in AGENT_VARIABLES}
    environment.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="user.name", GIT_CONFIG_VALUE_0=who)
    if twin is not None:
        environment[TWIN_VARIABLES[twin]] = "1"
    return subprocess.run(
        [sys.executable, str(RUN_PHASE), "frames", *[str(argument) for argument in arguments]],
        cwd=str(root), capture_output=True, text=True, env=environment,
    )


def spec_text(frame, units, status="approved"):
    lines = ["---", f"status: {status}"]
    if frame is not None:
        lines.append(f"frame: {frame}")
    lines.extend(["---", "## Build Plan"])
    for number, (unit_id, criteria) in enumerate(units, start=1):
        lines.append(f"### {number}. `{unit_id}` — Build {unit_id}")
        if criteria is None:
            lines.append("- **Dropped:** 2026-12-01 — not needed after all")
            continue
        lines.extend(f"- [ ] {criterion}" for criterion in criteria)
    return "\n".join(lines) + "\n"


def record(unit_id, attempt, criteria=(CRITERION,), spec=SPEC_PATH, delivered_sha=SHA, flagged=False, replaces=()):
    return {
        "v": 1, "attempt": attempt, "unit_id": unit_id, "title": f"Build {unit_id}", "spec": spec,
        "branch": f"impl/{unit_id}", "base_sha": SHA, "delivered_sha": delivered_sha, "replaces": list(replaces),
        "flagged": flagged, "gate_config_changed": False, "host_exit": 0, "final_version": "writer", "notes": [],
        "tests": [], "criteria": [{"text": text, "confirmed": True} for text in criteria], "grades": [],
        "check": {"clean": not flagged, "problems": []},
    }


def world_of(elements, events=(), specs=(), records=None):
    frame_list, by_id, diagnostics = frames.build_frames(elements, SEATS)
    board = frames.Board(
        commit="0" * 40, branch="main", path=DRAWING_PATH, blob="", seats=SEATS, frames=frame_list, by_id=by_id,
        elements=elements, diagnostics=diagnostics, notice=None,
    )
    parsed = [frame_state.parse_spec(path, text) for path, text in specs]
    return frame_state.World(None, board, list(events), [], parsed, records or {})


def written_event(world, number, kind, address, by, via=None, at="2026-12-15T01:02:03Z", **fields):
    target = world.target(address)
    authority = None
    if kind in frame_events.ROLES:
        role = frame_events.ROLES[kind][0]
        authority = {"role": role, "chain": world.ownership_path(target, role)}
    event = {
        "v": 1, "id": uuid_of(number), "frame": address, "at": at, "type": kind, "text": None, "re": None,
        "by": by, "via": via, "authority": authority,
    }
    event.update(fields)
    return event


class Desk:
    def __init__(self, game, monkeypatch):
        self.game = game
        self.root = game.root
        self.monkeypatch = monkeypatch
        parser = argparse.ArgumentParser()
        frame_commands.add_parser(parser.add_subparsers(dest="command"))
        self.parser = parser
        self.attempts = 0

    def run(self, *arguments, who="Ana", twin=None, root=None):
        for name in AGENT_VARIABLES:
            self.monkeypatch.delenv(name, raising=False)
        if twin is not None:
            self.monkeypatch.setenv(TWIN_VARIABLES[twin], "1")
        self.monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
        self.monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
        self.monkeypatch.setenv("GIT_CONFIG_VALUE_0", who)
        self.monkeypatch.chdir(root or self.root)
        args = self.parser.parse_args(["frames", *[str(argument) for argument in arguments]])
        output = io.StringIO()
        try:
            with contextlib.redirect_stdout(output):
                code = frame_commands.run(args)
        except ValueError as error:
            return 1, output.getvalue(), str(error)
        return code, output.getvalue(), ""

    def result(self, *arguments, **options):
        code, output, error = self.run(*arguments, "--json", **options)
        assert code == 0, error
        return json.loads(output)

    def wrote(self, *arguments, **options):
        written = self.result(*arguments, **options)
        assert written["committed"] is True
        return written["event"]

    def refusal(self, *arguments, **options):
        root = options.get("root") or self.root
        head = git(root, "rev-parse", "HEAD")
        drawing = (root / DRAWING_PATH).read_bytes()
        code, output, error = self.run(*arguments, **options)
        assert code == 1, output
        assert output == ""
        assert git(root, "rev-parse", "HEAD") == head
        assert (root / DRAWING_PATH).read_bytes() == drawing
        return error

    def text(self, *arguments, **options):
        code, output, error = self.run(*arguments, **options)
        assert code == 0, error
        return output

    def rows(self, root=None):
        return {row["id"]: row for row in self.result("list", root=root)["frames"]}

    def state(self, address, root=None):
        return self.rows(root)[address]["state"]

    def states(self, *addresses, root=None):
        rows = self.rows(root)
        return [rows[address]["state"] for address in addresses]

    def shown(self, address, root=None):
        return self.result("show", address, root=root)["frame"]

    def steps(self, address=None, root=None):
        arguments = ["next"] if address is None else ["next", address]
        return self.result(*arguments, root=root)["steps"]

    def step_texts(self, address=None, root=None):
        return [(step["frame"], step["text"]) for step in self.steps(address, root)]

    def commit(self, path, text, subject, root=None):
        root = root or self.root
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        git(root, "add", "-f", path)
        git(root, "commit", "-q", "-m", subject)

    def spec(self, frame, units, status="approved", path=SPEC_PATH, root=None):
        self.commit(path, spec_text(frame, units, status), f"spec {path}", root)

    def deliver(self, unit_id, root=None, **fields):
        root = root or self.root
        self.attempts += 1
        attempt = fields.pop("attempt", uuid_of(9000 + self.attempts))
        built = record(unit_id, attempt, **fields)
        if "replaces" not in fields and delivery_record.is_reviewable(built):
            built["replaces"] = delivery_record.records_to_replace(delivery_record.unit_records(root, unit_id))
        self.commit(
            delivery_record.record_path(unit_id, attempt), json.dumps(built, indent=2), f"delivery: {unit_id}", root,
        )
        return attempt

    def draw(self, elements, subject="a drawing committed outside save", root=None):
        self.commit(DRAWING_PATH, scene(elements), subject, root)

    def save(self, elements, *options, root=None):
        root = root or self.root
        new_drawing = root.parent / "new-drawing.excalidraw"
        new_drawing.write_text(scene(elements), encoding="utf-8")
        blob = git(root, "rev-parse", f"HEAD:{DRAWING_PATH}")
        return self.run("save", new_drawing, "--from", blob, *options, root=root)

    def saved(self, elements, *options, root=None):
        code, output, error = self.save(elements, *options, root=root)
        assert code == 0, error
        return output

    def save_refusal(self, elements, *options, root=None):
        root = root or self.root
        head = git(root, "rev-parse", "HEAD")
        drawing = (root / DRAWING_PATH).read_bytes()
        code, output, error = self.save(elements, *options, root=root)
        assert code == 1, output
        assert output == ""
        assert git(root, "rev-parse", "HEAD") == head
        assert (root / DRAWING_PATH).read_bytes() == drawing
        assert git(root, "status", "--porcelain") == ""
        return error

    def decide(self, address, verdict, *text, overrides=(), root=None, **options):
        basis = self.shown(address, root=root)["basis"]
        listed = [argument for decision in overrides for argument in ("--overrides", decision)]
        return self.result("decide", address, verdict, *text, "--on", basis, *listed, root=root, **options)

    def decide_refusal(self, address, verdict, *text, overrides=(), basis=None, root=None, **options):
        if basis is None:
            basis = self.shown(address, root=root)["basis"] or "none"
        listed = [argument for decision in overrides for argument in ("--overrides", decision)]
        return self.refusal("decide", address, verdict, *text, "--on", basis, *listed, root=root, **options)

    def taken(self, address, mode="build", **options):
        mark = self.wrote("ready", address, "--mode", mode, **options)
        self.wrote("take", address, mark["id"], **options)
        return mark

    def handed_in(self, address, text="Done by hand."):
        self.taken(address, mode="hand")
        return self.wrote("handin", address, text)

    def checked(self, base, root=None):
        code, output, _ = self.run("check", "--json", "--base", base, root=root)
        return code, json.loads(output)["problems"]

    def head(self, root=None):
        return git(root or self.root, "rev-parse", "HEAD")


def new_game(tmp_path, elements=None, name="game"):
    return Game(tmp_path / name, three_levels() if elements is None else elements)


def clone_of(root, target):
    subprocess.run(["git", "clone", "-q", str(root), str(target)], check=True, capture_output=True)
    git(target, "config", "user.email", "ana@example.com")
    git(target, "config", "user.name", "Ana")
    return target


def squash_merged_fresh_clone(root, tmp_path, branch="work"):
    git(root, "switch", "-q", "main")
    git(root, "merge", "-q", "--squash", branch)
    git(root, "commit", "-q", "-m", f"squash {branch}")
    assert git(root, "rev-list", "--count", "--merges", "HEAD") == "0"
    return clone_of(root, tmp_path / f"fresh-{branch}")


def both_merge_orders(root, first, second):
    orders = []
    for name, base, other in ((f"{first}-then-{second}", first, second), (f"{second}-then-{first}", second, first)):
        git(root, "switch", "-q", "-c", name, base)
        git(root, "merge", "-q", "--no-ff", "-m", f"merge {other}", other)
        orders.append(name)
    return orders
