import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from dataclasses import dataclass, field
from pathlib import Path

from frame_support import AGENT_VARIABLES
from test_frames import RUN_PHASE, Game, git

COMMANDS = Path(__file__).resolve().parents[1] / "commands"
BOARD_TEXT = (COMMANDS / "board.md").read_text(encoding="utf-8")
SPEC_TEXT = (COMMANDS / "spec.md").read_text(encoding="utf-8")
DRAWN_HEADING = "\n## A drawn board\n"
DRAWN = BOARD_TEXT.split(DRAWN_HEADING)[1]
DEFAULT_BRANCH = "origin/main"
PR_URL = "https://example.test/pull/"

MOTORA_SHIM = """#!/bin/sh
if [ "$1" = frames ] && [ "$2" = check ]; then echo check >> "$BOARD_RUN_LOG"; fi
if [ "$1" = frames ] && [ "$2" = link ]; then echo link >> "$BOARD_RUN_LOG"; fi
exec "{python}" "{run_phase}" "$@"
"""

GIT_SHIM = """#!/bin/sh
if [ "$1" = push ]; then echo push >> "$BOARD_RUN_LOG"; fi
exec "{git}" "$@"
"""

GH_STAND_IN = r'''
import json, os, pathlib, subprocess, sys

arguments = sys.argv[1:]
state = pathlib.Path(os.environ["BOARD_RUN_PULLS"])
pulls = json.loads(state.read_text()) if state.exists() else []
if arguments[:3] == ["pr", "list", "--head"]:
    assert arguments[4:] == ["--state", "open", "--json", "url", "--jq", ".[].url"], arguments
    for pull in pulls:
        if pull["branch"] == arguments[3] and pull["state"] == "open":
            print(pull["url"])
    raise SystemExit(0)
assert arguments[:3] == ["pr", "create", "--draft"], arguments
branch = arguments[arguments.index("--head") + 1]
assert pathlib.Path(arguments[arguments.index("--body-file") + 1]).is_file()
pushed = subprocess.run(["git", "ls-remote", "--exit-code", "origin", "refs/heads/" + branch], capture_output=True)
assert pushed.returncode == 0, "a pull request was opened for a branch that was never pushed"
assert not any(pull["branch"] == branch and pull["state"] == "open" for pull in pulls)
url = os.environ["BOARD_RUN_PR_URL"] + str(len(pulls) + 1)
pulls.append({"branch": branch, "url": url, "state": "open"})
state.write_text(json.dumps(pulls))
with open(os.environ["BOARD_RUN_LOG"], "a") as log:
    log.write("pr\n")
print(url)
'''


def subsection(text, heading):
    start = text.index(f"\n### {heading}\n")
    end = text.find("\n### ", start + 1)
    return text[start:end if end >= 0 else None]


def command_blocks(text):
    found = re.findall(r"^[ ]*```bash\n(.*?)^[ ]*```$", text, re.DOTALL | re.MULTILINE)
    return [textwrap.dedent(block).strip().splitlines() for block in found]


def step_table(text):
    rows = dict(re.findall(r"^\s*\| `(\w+)` \| (.*) \|$", text, re.MULTILINE))
    del rows["kind"]
    return rows


SEE_LINES = command_blocks(subsection(DRAWN, "See the board"))[0]
BUILD = subsection(DRAWN, "Build")
(
    *BEFORE_GIT, NAMES, TOGETHER, GO_BACK, READ, MERGED, DELETE_LOCAL, NEW_BRANCH, APPROVAL_BRANCH, UNPUSHED, PUBLISH, HAND_OVER,
    ON_THE_BRANCH,
) = command_blocks(BUILD)
TABLE = step_table(BUILD)
TAKE = re.search(r"`(motora frames take [^`]+)`", TABLE["take"]).group(1)
SPEC_HANDOVER = re.search(r"run `(/motora:spec [^`]+)`", BUILD).group(1)


def install_tools(tmp_path, monkeypatch, binaries=None):
    real_git = shutil.which("git")
    if binaries is None:
        binaries = tmp_path / "bin"
        binaries.mkdir()
        monkeypatch.setenv("PATH", f"{binaries}{os.pathsep}/usr/bin{os.pathsep}/bin")
    else:
        real_git = str((binaries / "git").resolve())
        (binaries / "git").unlink()
    scripts = {
        "git": GIT_SHIM.format(git=real_git),
        "motora": MOTORA_SHIM.format(python=sys.executable, run_phase=RUN_PHASE),
        "gh": f"#!{sys.executable}\n" + GH_STAND_IN,
    }
    for name, script in scripts.items():
        (binaries / name).write_text(script)
        (binaries / name).chmod(0o755)
    log = tmp_path / "board-run-log.txt"
    log.write_text("")
    monkeypatch.setenv("BOARD_RUN_LOG", str(log))
    monkeypatch.setenv("BOARD_RUN_PULLS", str(tmp_path / "pulls.json"))
    monkeypatch.setenv("BOARD_RUN_PR_URL", PR_URL)
    for name in ("STUDIO_ARTIFACT_ROOT", "STUDIO_PROJECT_ROOT", "STUDIO_FORGE_PYTHON", "FORGE_GATE", *AGENT_VARIABLES):
        monkeypatch.delenv(name, raising=False)
    return log


def game_with_a_remote(tmp_path, elements, files=None):
    game = Game(tmp_path / "game", elements)
    for path, content in (files or {}).items():
        game.write(path, content)
    if files:
        game.commit_all("the game's own files")
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(origin)], check=True, capture_output=True)
    git(game.root, "remote", "add", "origin", str(origin))
    git(game.root, "push", "-q", "origin", "main")
    git(game.root, "fetch", "-q", "origin")
    return game


@dataclass
class Report:
    said: list = field(default_factory=list)
    taken: list = field(default_factory=list)
    forged: list = field(default_factory=list)
    approved: list = field(default_factory=list)
    handed_over: list = field(default_factory=list)
    waiting: list = field(default_factory=list)
    set_aside: list = field(default_factory=list)
    branch: str = None
    url: str = None


class Agent:
    def __init__(self, root, tmp_path, log, approve_spec=None, before_forge=None):
        self.root = root
        self.tmp_path = tmp_path
        self.log = log
        self.approve_spec = approve_spec
        self.before_forge = before_forge

    def sh(self, line, **values):
        for name, value in values.items():
            line = line.replace(f"<{name}>", str(value)).replace(f"<{name.replace('_', ' ')}>", str(value))
        assert "<" not in line or line.startswith("/motora:spec"), line
        environment = {**os.environ, "CLAUDECODE": "1"}
        return subprocess.run(["/bin/sh", "-c", line], cwd=str(self.root), capture_output=True, text=True, env=environment)

    def ok(self, line, **values):
        done = self.sh(line, **values)
        assert done.returncode == 0, f"{line}\n{done.stdout}{done.stderr}"
        return done.stdout

    def logged(self):
        return self.log.read_text().split()

    def head(self):
        return git(self.root, "rev-parse", "HEAD")

    def see(self):
        return [self.ok(line) for line in SEE_LINES]

    def steps(self, address):
        return self.sh(READ[0].replace(" <address>", "" if address is None else f" {address}"))

    def rows(self):
        return {row["id"]: row for row in json.loads(self.ok("motora frames list --json"))["frames"]}

    def exists(self, reference):
        found = subprocess.run(["git", "-C", str(self.root), "rev-parse", "--verify", "-q", reference], capture_output=True)
        return found.returncode == 0

    def go_back(self, back, report, why):
        self.ok(GO_BACK[1], back=back)
        report.said.append(why)
        return report

    def build(self, address=None):
        report = Report()
        for block in BEFORE_GIT:
            for line in block:
                checked = self.sh(line)
                if checked.returncode:
                    report.said.append(checked.stderr.strip())
                    return report
        branch = f"build/{address}" if address is not None else "build/board"
        read_start, read_current, fetch = NAMES
        detach, *merges = TOGETHER
        start = self.ok(read_start).strip()
        back = self.ok(read_current).strip() or f"--detach {start}"
        self.ok(fetch)
        if not self.exists(f"origin/{branch}"):
            merges = merges[:1]
        names = {"default_branch": DEFAULT_BRANCH, "start": start, "branch": branch}
        self.ok(detach, **names)
        for line in merges:
            if self.sh(line, **names).returncode:
                self.ok(GO_BACK[0])
                return self.go_back(back, report, f"a merge conflicted: {line}")
        read = self.steps(address)
        if read.returncode:
            return self.go_back(back, report, read.stderr.strip())
        steps = json.loads(read.stdout)["steps"]
        report.waiting = [(step["frame"], step["text"], step["for"]) for step in steps if step["by"] == "person"]
        merged = []
        for step in steps:
            if step["kind"] != "approve_spec" or step["waits_on"] in merged:
                continue
            if self.sh(MERGED[0], spec_path=step["waits_on"], **names).returncode == 0:
                merged.append(step["waits_on"])
        if not merged and not any(step["by"] == "agent" for step in steps):
            return self.go_back(back, report, "no step is open" if not steps else "every open step waits for a person")
        if self.exists(f"refs/heads/{branch}") and self.sh(DELETE_LOCAL[0], **names).returncode:
            return self.go_back(back, report, f"{branch} holds commits found nowhere else")
        if merged:
            self.ok(APPROVAL_BRANCH[0], **names)
            for path in merged:
                self.approve_spec(self.root, path)
                report.approved.append(path)
            for line in merges:
                self.ok(line, **names)
        else:
            self.ok(NEW_BRANCH[0], **names)
        report.branch = branch
        handovers = self.follow(address, report)
        if self.ok(UNPUSHED[0], **names).strip():
            self.publish(report)
        for step in handovers:
            self.hand_over(step, report)
        if handovers:
            self.ok(ON_THE_BRANCH[0], **names)
        return report

    def follow(self, address, report):
        aside = []
        handovers = []
        while True:
            read = self.steps(address)
            assert read.returncode == 0, read.stderr
            steps = json.loads(read.stdout)["steps"]
            report.waiting = [(step["frame"], step["text"], step["for"]) for step in steps if step["by"] == "person"]
            mine = [step for step in steps if step["by"] == "agent" and (step["kind"], step["frame"]) not in aside]
            if not mine:
                return handovers
            step = mine[0]
            if step["kind"] == "take":
                self.ok(TAKE, frame=step["frame"], waits_on=step["waits_on"])
                report.taken.append(step["frame"])
                continue
            aside.append((step["kind"], step["frame"]))
            if step["kind"] == "forge":
                assert self.before_forge is not None, f"a forge line was run: {step['command']}"
                self.before_forge(step)
                code = self.sh(step["command"]).returncode
                report.forged.append((step["command"], code))
                if code:
                    return handovers
            elif step["kind"] == "spec":
                handovers.append(step)
            else:
                report.set_aside.append((step["frame"], step["text"]))

    def publish(self, report):
        check, push, pull_request, link, check_again, push_again = PUBLISH
        body = self.tmp_path / "pr-body.md"
        body.write_text("What this build holds.\n")
        rows = self.rows()
        worked_on = list(report.taken)
        for command, _ in report.forged:
            holder = rows[f"unit.{command.split('--unit ')[1]}"]["parent"]
            if holder not in worked_on:
                worked_on.append(holder)
        checked = self.sh(check)
        if checked.returncode:
            report.said.append(checked.stdout.strip())
            return
        self.ok(push, branch=report.branch)
        report.url = self.ok(pull_request, branch=report.branch, title="Build the ready frames", body_file=body).strip()
        for frame in worked_on:
            self.ok(link, frame=frame, url=report.url)
        self.ok(check_again)
        self.ok(push_again, branch=report.branch)

    def hand_over(self, step, report):
        detach, show = HAND_OVER
        self.ok(detach, default_branch=DEFAULT_BRANCH)
        shown = self.ok(show, frame=step["frame"])
        if step["waits_on"] is not None and f"sent as {step['waits_on']}" not in shown:
            report.said.append(f"the change on {step['frame']} has to reach the default branch first")
            return
        intent = []
        for item in shown.split("\nintent:\n")[1].splitlines():
            if not item.startswith("  "):
                break
            intent.append(item.split("  ", 3)[3])
        if step["changed"]:
            intent = [step["text"].split("changed items: ")[1]]
        line = SPEC_HANDOVER.replace("<title>", step["title"]).replace("<intent>", " ".join(intent))
        report.handed_over.append((step["frame"], line.replace("<frame>", step["frame"])))
