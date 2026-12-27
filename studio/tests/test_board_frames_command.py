import json
import re
import subprocess
import sys

import pytest

import board_run_support
from board_run_support import BOARD_TEXT, BUILD, DRAWN, DRAWN_HEADING, PR_URL, SPEC_TEXT, Agent, command_blocks
from delivery_support import GATE_FROM_THE_ENVIRONMENT, install_stand_ins
from frame_support import changed, cli, spec_text, with_spare_parts
from test_design_board import _mid_sentence_capitalized_words
from test_frames import DRAWING_PATH, REFUSED_ADAPTER, RUN_PHASE, Game, git, scene

SPEC_PATH = ".studio/specs/wall.md"
UNITS = [
    ("wall_jump", ["The player leaves the wall."]),
    ("wall_dust", ["Dust rises where the player left."]),
    ("wall_sound", ["A thud plays on landing."]),
]
FLAGGING_EDITOR = {"handoff": {"mvi_verdict": False}}
FORGE_FILES = {
    ".studio/implementation_loop.toml": (
        f"[gate]\ntest_command = {json.dumps(GATE_FROM_THE_ENVIRONMENT)}\n"
        '\n[gate.replay.pytest]\nfiles = ["tests/test_*.py"]\n'
        f"argv = {json.dumps([sys.executable, '-m', 'pytest'])}\n"
    ),
    ".gitignore": "__pycache__/\n.studio/output/\n",
    "conftest.py": "",
    "app.py": "VALUE = 0\n",
}


def person(root, *arguments, who="Ana"):
    done = cli(root, *arguments, "--json", who=who)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def wrote(root, *arguments, who="Ana"):
    return person(root, *arguments, who=who)["event"]


def shown(root, address):
    return person(root, "show", address)["frame"]


def state(root, address):
    return {row["id"]: row for row in person(root, "list")["frames"]}[address]


def event_types(root, address, revision="HEAD"):
    listed = git(root, "ls-tree", "-r", "--name-only", revision, "--", f".studio/frames/{address}/")
    return sorted(json.loads(git(root, "show", f"{revision}:{path}"))["type"] for path in listed.splitlines())


def commit_file(root, path, text, subject):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    git(root, "add", "-f", path)
    git(root, "commit", "-q", "-m", subject)


def approve_as_the_spec_command_asks(root, path):
    text = (root / path).read_text(encoding="utf-8")
    assert "status: draft\n" in text
    commit_file(root, path, text.replace("status: draft\n", "status: approved\n"), f"Approve {path}")


def branch_of(root):
    return git(root, "branch", "--show-current")


def subjects(root, revisions):
    return git(root, "log", "--reverse", "--format=%s", revisions).splitlines()


@pytest.fixture
def log(tmp_path, monkeypatch):
    return board_run_support.install_tools(tmp_path, monkeypatch)


@pytest.fixture
def game(tmp_path, log):
    return board_run_support.game_with_a_remote(tmp_path, with_spare_parts())


@pytest.fixture
def agent(game, tmp_path, log):
    return Agent(game.root, tmp_path, log, approve_spec=approve_as_the_spec_command_asks)


def test_the_command_speaks_only_of_drawn_boards_and_names_no_vendor():
    frontmatter, body = BOARD_TEXT.removeprefix("---\n").split("\n---\n", 1)
    before, drawn = body.split(DRAWN_HEADING)

    assert "\n## " not in before and "\n## " not in drawn
    assert "argument-hint: '[build [<address>]]'" in frontmatter
    assert "Nothing above this heading" not in drawn
    assert board_run_support.BEFORE_GIT == [["motora frames list"]]
    assert "with nothing fetched, switched or merged" in BUILD
    for removed in ("resume", "capture hook", "status comment", "mirror", "`board "):
        assert removed not in BOARD_TEXT
    assert not re.search(r"mcp__[a-z0-9]", BOARD_TEXT)
    assert _mid_sentence_capitalized_words(body) == []
    assert "gh pr ready" not in drawn and "gh pr merge" not in drawn and "gh pr comment" not in drawn
    assert "--allow-draft" not in drawn


@pytest.mark.parametrize("address", [None, "H"])
@pytest.mark.parametrize("adapter", [None, "miro", "file"])
def test_build_with_no_drawn_board_relays_the_engines_line_and_leaves_the_checkout_as_it_was(
    tmp_path, log, adapter, address,
):
    game = Game(tmp_path / "game", with_spare_parts(), declaration={"adapter": adapter, "board": "lantern"})
    if adapter is None:
        git(game.root, "rm", "-q", ".studio/board.json")
        git(game.root, "commit", "-q", "-m", "declare no board")
    game.write(DRAWING_PATH, scene([]))
    game.write("notes.txt", "not committed\n")
    assert git(game.root, "remote") == ""
    agent = Agent(game.root, tmp_path, log)
    if adapter is None:
        line = f"commit {agent.head()[:12]} has no .studio/board.json, so there is no board to read."
    else:
        line = REFUSED_ADAPTER.format(adapter=adapter)

    def checkout():
        return [
            agent.head(), branch_of(game.root), git(game.root, "for-each-ref"), git(game.root, "reflog"),
            git(game.root, "status", "--porcelain"), git(game.root, "diff"),
        ]

    before = checkout()

    report = agent.build(address)

    assert report.said == [f"Error: {line}"]
    assert report.branch is None and report.taken == [] and report.handed_over == []
    assert checkout() == before
    assert agent.logged() == []


def test_the_drawn_text_leaves_every_rule_to_frames_next_and_reports_a_persons_step():
    assert "`motora frames next` decides who does what" in DRAWN
    assert "**Do a step only when its `by` is `agent`.**" in BUILD
    assert "Never do it and never work around it: report it" in BUILD
    assert sorted(board_run_support.TABLE) == ["forge", "hand_in", "spec", "take"]
    assert "Run the step's `command` exactly as printed" in board_run_support.TABLE["forge"]
    assert "On a non-zero exit, follow no more steps" in board_run_support.TABLE["forge"]
    assert "Set aside and report a step of any other kind." in BUILD
    for state_rule in ("`draft`", "`ready`", "in_progress", "`delivered`", "sent_back", "`approved`", "question", "held"):
        assert state_rule not in DRAWN


def test_the_board_shows_frames_list_takes_a_ready_frame_and_hands_an_unspecced_build_frame_to_the_spec_command(
    game, agent,
):
    wrote(game.root, "ready", "Q")
    hand_mark = wrote(game.root, "ready", "H", "--mode", "hand")
    wrote(game.root, "take", "H", hand_mark["id"])
    wrote(game.root, "handin", "H", "Drew the dust by hand.")

    listing, steps = agent.see()
    report = agent.build()

    assert 'Q  "Sound"  parent none  children 0  ready  held' in listing
    assert "Q  take it  (for a twin or the intent owner; an agent's step)" in steps
    assert report.taken == ["Q"]
    assert event_types(game.root, "Q") == ["link", "ready", "taken"]
    assert state(game.root, "Q")["state"] == "in_progress"
    assert report.handed_over == [("Q", '/motora:spec "Sound: "A thud"" --frame Q')]
    assert ("H", "review", "its sign-off owner, in person") in report.waiting
    assert event_types(game.root, "H") == ["handed_in", "ready", "taken"]
    assert event_types(game.root, "G") == []
    assert state(game.root, "H")["state"] == "delivered" and state(game.root, "G")["state"] == "in_progress"
    assert branch_of(game.root) == "build/board"


def test_a_frame_with_an_open_question_is_left_alone_until_the_answer_is_in(game, agent):
    wrote(game.root, "ready", "Q")
    wrote(game.root, "ready", "H")
    question = wrote(game.root, "say", "Q", "Which thud?", "--question", who="Ben")

    first = agent.build()

    assert first.taken == ["H"]
    assert [frame for frame, _ in first.handed_over] == ["H"]
    assert first.forged == []
    assert ("Q", "answer it: Which thud?", "the intent owner") in first.waiting
    assert event_types(game.root, "Q") == ["question", "ready"]

    wrote(game.root, "say", "Q", "A low one.", "--answer", question["id"])
    later = agent.build()

    assert later.taken == ["Q"]
    assert "Q" in [frame for frame, _ in later.handed_over]
    assert event_types(game.root, "Q") == ["answer", "link", "question", "ready", "taken"]


def test_a_container_that_is_ready_only_through_its_parts_is_never_taken_and_its_ready_parts_are(game, agent):
    wrote(game.root, "ready", "H")
    wrote(game.root, "ready", "K")
    container = state(game.root, "G")
    assert (container["state"], container["held"]) == ("ready", False)

    report = agent.build()

    assert report.taken == ["H", "K"]
    assert event_types(game.root, "G") == [] and event_types(game.root, "F") == []
    assert "taken" in event_types(game.root, "H") and "taken" in event_types(game.root, "K")


def test_build_with_an_address_takes_only_that_frame_and_writes_nothing_for_an_unknown_or_agentless_one(game, agent):
    wrote(game.root, "ready", "H")
    wrote(game.root, "ready", "Q")
    start = agent.head()

    unknown = agent.build("nowhere")
    agentless = agent.build("K")

    assert len(unknown.said) == 1 and "has no live frame or unit nowhere" in unknown.said[0]
    assert agentless.said == ["every open step waits for a person"]
    assert agentless.waiting == [("K", "mark it ready", "the intent owner")]
    assert agent.head() == start and branch_of(game.root) == "main"
    assert git(game.root, "branch", "--format=%(refname:short)").splitlines() == ["main"]
    assert agent.logged() == []

    named = agent.build("G")

    assert named.branch == "build/G" and branch_of(game.root) == "build/G"
    assert named.taken == ["H"]
    assert event_types(game.root, "Q") == ["ready"]
    assert [frame for frame, _ in named.handed_over] == ["H"]


def test_an_unmerged_draft_spec_stops_with_its_approval_step(game, agent):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS, status="draft"), "a spec nobody merged")
    start = agent.head()

    report = agent.build("H")

    assert report.approved == [] and report.forged == [] and report.taken == []
    assert report.said == ["every open step waits for a person"]
    assert ("unit.wall_jump", f"approve the spec {SPEC_PATH}", "the intent owner") in report.waiting
    assert agent.head() == start and branch_of(game.root) == "main"
    assert "status: draft" in (game.root / SPEC_PATH).read_text()


def test_a_merged_draft_spec_is_approved_as_the_first_commit_and_a_failed_forge_line_stops_the_units(game, agent):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS, status="draft"), "the merged spec")
    git(game.root, "push", "-q", "origin", "main")
    start = agent.head()
    agent.log.write_text("")
    agent.sh = forge_exiting(agent, 1)
    agent.before_forge = lambda step: None

    report = agent.build("H")

    assert report.approved == [SPEC_PATH]
    assert subjects(game.root, f"{start}..HEAD")[0] == f"Approve {SPEC_PATH}"
    first_commit = git(game.root, "rev-list", "--reverse", f"{start}..HEAD").splitlines()[0]
    assert git(game.root, "rev-parse", f"{first_commit}^") == start
    assert git(game.root, "diff-tree", "--no-commit-id", "--name-only", "-r", first_commit).splitlines() == [SPEC_PATH]
    assert report.forged == [(f"motora forge --spec {SPEC_PATH} --unit wall_jump", 1)]
    assert agent.logged() == ["check", "push", "pr", "link", "check", "push"]


def forge_exiting(agent, code):
    run = agent.sh

    def sh(line, **values):
        if line.startswith("motora forge "):
            return subprocess.CompletedProcess(line, code, "", "")
        return run(line, **values)

    return sh


def test_a_frame_with_a_change_open_gets_nothing_written_and_no_forge_line(game, agent):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS), "the approved spec")
    git(game.root, "push", "-q", "origin", "main")
    before = json.loads(agent.ok("motora frames next H --json"))["steps"]
    assert [(step["kind"], step["by"]) for step in before] == [("forge", "agent")] * 3
    wrote(game.root, "change", "H")
    start = agent.head()
    events = event_types(game.root, "H")

    for address in ("H", None):
        report = agent.build(address)

        assert report.forged == [] and report.taken == [] and report.handed_over == []
        assert ("H", "send the change, or say it needs no build", "the intent owner, in person") in report.waiting
    assert agent.head() == start and branch_of(game.root) == "main"
    assert event_types(game.root, "H") == events
    assert agent.logged() == []


def test_a_build_started_before_is_carried_on_from_its_pushed_branch(game, agent):
    wrote(game.root, "ready", "H")
    first = agent.build("H")
    assert first.taken == ["H"] and first.url == PR_URL + "1"
    git(game.root, "switch", "-q", "main")
    git(game.root, "branch", "-q", "-D", "build/H")
    wrote(game.root, "ready", "K")
    wrote(game.root, "drop", "H", "Not this sprint.")
    marked = agent.head()

    again = agent.build("G")
    second = agent.build("H")

    assert again.taken == ["K"] and again.url == PR_URL + "2"
    assert second.said == ["every open step waits for a person"]
    git(game.root, "switch", "-q", "main")
    git(game.root, "branch", "-q", "-D", "build/G")
    wrote(game.root, "ready", "Q")
    wrote(game.root, "ready", "H")
    resumed = agent.build("H")

    assert resumed.branch == "build/H" and resumed.url == PR_URL + "1"
    assert git(game.root, "merge-base", "--is-ancestor", marked, "HEAD") == ""
    assert git(game.root, "merge-base", "--is-ancestor", "origin/build/H", "HEAD") == ""
    assert git(game.root, "rev-parse", "origin/build/H") == agent.head()


def first_build_then_the_spec_merges(game, agent):
    wrote(game.root, "ready", "H")
    git(game.root, "push", "-q", "origin", "main")
    first = agent.build("H")
    assert first.taken == ["H"] and first.url == PR_URL + "1"
    assert [frame for frame, _ in first.handed_over] == ["H"]
    git(game.root, "switch", "-q", "main")
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS, status="draft"), "Merge the spec pull request")
    git(game.root, "push", "-q", "origin", "main")
    agent.sh = forge_exiting(agent, 0)
    agent.before_forge = lambda step: None
    agent.log.write_text("")
    return git(game.root, "rev-parse", "origin/build/H")


def first_parent_subjects(root):
    return git(root, "log", "--first-parent", "--reverse", "--format=%s", "origin/main..HEAD").splitlines()


@pytest.mark.parametrize("begins_on", ["main", "build/H"])
def test_a_spec_merged_while_the_first_pull_request_is_open_is_approved_first_and_its_units_built(
    game, agent, begins_on,
):
    pushed_by_the_first_build = first_build_then_the_spec_merges(game, agent)
    git(game.root, "switch", "-q", begins_on)

    built = agent.build("H")

    first_commit = git(game.root, "rev-list", "--first-parent", "--reverse", "origin/main..HEAD").splitlines()[0]
    assert built.approved == [SPEC_PATH]
    assert first_parent_subjects(game.root)[0] == f"Approve {SPEC_PATH}"
    assert git(game.root, "rev-parse", f"{first_commit}^") == git(game.root, "rev-parse", "origin/main")
    assert built.handed_over == [] and built.taken == []
    assert built.forged == [(f"motora forge --spec {SPEC_PATH} --unit {unit_id}", 0) for unit_id, _ in UNITS]
    assert event_types(game.root, "H").count("taken") == 1
    assert git(game.root, "merge-base", "--is-ancestor", pushed_by_the_first_build, "origin/build/H") == ""
    assert git(game.root, "rev-parse", "origin/build/H") == agent.head()
    assert agent.logged() == ["check", "push", "link", "check", "push"]
    assert built.url == PR_URL + "1" and branch_of(game.root) == "build/H"


def test_a_build_after_its_first_pull_request_merged_opens_a_new_one_and_links_it(game, agent, tmp_path):
    first_build_then_the_spec_merges(game, agent)
    git(game.root, "merge", "-q", "--squash", "origin/build/H")
    git(game.root, "commit", "-q", "-m", "Merge the first pull request")
    git(game.root, "push", "-q", "origin", "main")
    pulls = tmp_path / "pulls.json"
    first_pull, = json.loads(pulls.read_text())
    pulls.write_text(json.dumps([dict(first_pull, state="merged")]))

    built = agent.build("H")

    assert built.approved == [SPEC_PATH] and len(built.forged) == len(UNITS)
    assert agent.logged() == ["check", "push", "pr", "link", "check", "push"]
    assert built.url == PR_URL + "2"
    assert sorted(link["ref"] for link in shown(game.root, "H")["links"]) == [PR_URL + "1", PR_URL + "2"]
    assert git(game.root, "rev-parse", "origin/build/H") == agent.head()


def test_a_resumed_build_does_not_approve_again_a_spec_approved_on_its_build_branch(game, agent):
    first_build_then_the_spec_merges(game, agent)
    approved = agent.build("H")
    assert approved.approved == [SPEC_PATH]
    git(game.root, "switch", "-q", "main")
    assert "status: draft" in (game.root / SPEC_PATH).read_text()

    resumed = agent.build("H")

    assert (resumed.approved, resumed.said, resumed.waiting) == ([], [], [])
    assert resumed.forged == approved.forged and len(resumed.forged) == len(UNITS)
    assert subjects(game.root, "origin/main..HEAD").count(f"Approve {SPEC_PATH}") == 1
    assert "status: approved" in (game.root / SPEC_PATH).read_text()
    assert git(game.root, "rev-parse", "origin/build/H") == agent.head()


def test_an_unknown_address_and_an_agentless_frame_leave_a_checkout_behind_the_default_branch_as_it_was(game, agent):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS), "the approved spec")
    behind = agent.head()
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS[1:]), "plan one unit fewer")
    wrote(game.root, "change", "H")
    git(game.root, "push", "-q", "origin", "main")
    git(game.root, "reset", "-q", "--hard", behind)
    seen_here = json.loads(agent.ok("motora frames next H --json"))["steps"]
    assert [(step["frame"], step["by"]) for step in seen_here][0] == ("unit.wall_jump", "agent")

    unknown = agent.build("unit.wall_jump")

    assert len(unknown.said) == 1 and "has no live frame or unit unit.wall_jump" in unknown.said[0]
    assert agent.head() == behind and branch_of(game.root) == "main"

    git(game.root, "switch", "-q", "--detach")
    agentless = agent.build("H")

    assert agentless.said == ["every open step waits for a person"]
    assert ("H", "send the change, or say it needs no build", "the intent owner, in person") in agentless.waiting
    assert agent.head() == behind and branch_of(game.root) == ""
    assert git(game.root, "for-each-ref", "--format=%(refname:short) %(objectname)", "refs/heads") == f"main {behind}"
    assert agent.logged() == []


def test_a_local_build_branch_with_commits_found_nowhere_else_stops_the_run_and_keeps_them(game, agent):
    wrote(game.root, "ready", "H")
    first = agent.build("H")
    assert first.url == PR_URL + "1" and branch_of(game.root) == "build/H"
    commit_file(game.root, "notes.txt", "kept\n", "a commit found nowhere else")
    kept = agent.head()
    pushed = git(game.root, "rev-parse", "origin/build/H")
    git(game.root, "switch", "-q", "main")
    start = agent.head()
    agent.log.write_text("")

    stopped = agent.build("H")

    assert stopped.said == ["build/H holds commits found nowhere else"]
    assert stopped.handed_over == [] and stopped.branch is None
    assert agent.head() == start and branch_of(game.root) == "main"
    assert git(game.root, "rev-parse", "build/H") == kept
    assert git(game.root, "rev-parse", "origin/build/H") == pushed
    assert agent.logged() == []


def test_a_merge_that_conflicts_is_undone_and_the_run_goes_back(game, agent):
    wrote(game.root, "ready", "H")
    commit_file(game.root, "notes.txt", "one\n", "notes on the default branch")
    git(game.root, "push", "-q", "origin", "main")
    git(game.root, "reset", "-q", "--hard", "HEAD~1")
    commit_file(game.root, "notes.txt", "another\n", "other notes here")
    start = agent.head()

    stopped = agent.build("H")

    assert stopped.said == ["a merge conflicted: git merge --no-edit <start>"]
    assert agent.head() == start and branch_of(game.root) == "main"
    assert git(game.root, "status", "--porcelain") == ""
    assert git(game.root, "branch", "--format=%(refname:short)").splitlines() == ["main"]
    assert event_types(game.root, "H") == ["ready"]


def test_a_frame_whose_sent_change_has_not_reached_the_default_branch_is_not_handed_over(game, agent, tmp_path):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    wrote(game.root, "change", "H")
    drawing = tmp_path / "new-drawing.excalidraw"
    drawing.write_text(scene(changed(with_spare_parts(), "h1", text="A cloud")), encoding="utf-8")
    saved = cli(game.root, "save", drawing, "--from", git(game.root, "rev-parse", f"HEAD:{DRAWING_PATH}"))
    assert saved.returncode == 0, saved.stderr
    wrote(game.root, "send", "H")

    early = agent.build("H")

    assert early.handed_over == []
    assert early.said == ["the change on H has to reach the default branch first"]
    assert branch_of(game.root) == "build/H" and agent.logged() == []

    git(game.root, "push", "-q", "origin", "main:main")
    later = agent.build("H")

    assert [frame for frame, _ in later.handed_over] == ["H"] and later.said == []
    assert branch_of(game.root) == "build/H"


def test_a_container_awaiting_its_sign_off_owners_review_gets_the_review_step_and_no_event(game, agent):
    for part in ("H", "K"):
        mark = wrote(game.root, "ready", part, "--mode", "hand")
        wrote(game.root, "take", part, mark["id"])
        wrote(game.root, "handin", part, "Done by hand.")
        person(game.root, "decide", part, "approve", "--on", shown(game.root, part)["basis"], who="Cy")
    assert [state(game.root, address)["state"] for address in ("H", "K", "G", "F")] == [
        "approved", "approved", "approved", "delivered",
    ]
    start = agent.head()

    report = agent.build("F")

    assert report.waiting == [("F", "review", "its sign-off owner, in person")]
    assert report.said == ["every open step waits for a person"]
    assert report.taken == [] and report.handed_over == [] and report.forged == []
    assert event_types(game.root, "F") == []
    assert agent.head() == start and branch_of(game.root) == "main" and agent.logged() == []


def test_units_run_in_plan_order_stop_at_the_first_failed_forge_line_and_the_link_is_pushed(tmp_path, monkeypatch):
    binaries = install_stand_ins(tmp_path, monkeypatch)
    log = board_run_support.install_tools(tmp_path, monkeypatch, binaries)
    game = board_run_support.game_with_a_remote(tmp_path, with_spare_parts(), FORGE_FILES)
    script = tmp_path / "stand-in-script.json"
    launches = tmp_path / "stand-in-launches.txt"
    launches.write_text("")
    monkeypatch.setenv("STAND_IN_SCRIPT", str(script))
    monkeypatch.setenv("STAND_IN_LOG", str(launches))
    criteria = dict(UNITS)

    def before_forge(step):
        unit_id = step["frame"].removeprefix("unit.")
        script.write_text(json.dumps({
            "unit_id": unit_id, "criteria": criteria[unit_id],
            "writer": {"files": {f"{unit_id}.py": "VALUE = 1\n"}},
            "editor": FLAGGING_EDITOR if unit_id == "wall_dust" else {},
        }))

    agent = Agent(game.root, tmp_path, log, approve_spec=approve_as_the_spec_command_asks, before_forge=before_forge)
    wrote(game.root, "ready", "H")
    git(game.root, "push", "-q", "origin", "main")
    log.write_text("")

    claimed = agent.build("H")

    assert claimed.taken == ["H"] and claimed.forged == []
    assert claimed.handed_over == [("H", '/motora:spec "Dust puff: "A puff of dust"" --frame H')]
    assert agent.logged() == ["check", "push", "pr", "link", "check", "push"]
    assert claimed.url == PR_URL + "1"

    git(game.root, "switch", "-q", "main")
    git(game.root, "merge", "-q", "--ff-only", "build/H")
    git(game.root, "branch", "-q", "-D", "build/H")
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS, status="draft"), "Merge the spec pull request")
    git(game.root, "push", "-q", "origin", "main")
    git(game.root, "push", "-q", "origin", "--delete", "build/H")
    start = agent.head()
    log.write_text("")
    (tmp_path / "pulls.json").unlink()

    built = agent.build("H")

    assert built.approved == [SPEC_PATH]
    assert subjects(game.root, f"{start}..HEAD")[0] == f"Approve {SPEC_PATH}"
    assert built.forged == [
        (f"motora forge --spec {SPEC_PATH} --unit wall_jump", 0),
        (f"motora forge --spec {SPEC_PATH} --unit wall_dust", 1),
    ]
    assert launches.read_text().split() == ["writer", "editor", "writer", "editor"]
    assert subjects(game.root, f"{start}..HEAD") == [
        f"Approve {SPEC_PATH}", "writer: wall_jump", "delivery: wall_jump", "writer: wall_dust",
        "delivery: wall_dust", "frames: link H",
    ]
    assert agent.logged() == ["check", "push", "pr", "link", "check", "push"]
    assert built.url == PR_URL + "1"

    fresh = tmp_path / "fresh"
    subprocess.run(
        ["git", "clone", "-q", "--branch", "build/H", str(tmp_path / "origin.git"), str(fresh)],
        check=True, capture_output=True,
    )
    assert git(fresh, "rev-parse", "HEAD") == agent.head()
    assert [(link["kind"], link["ref"]) for link in shown(fresh, "H")["links"]] == [("pr", PR_URL + "1")] * 2
    flagged = git(fresh, "ls-tree", "-r", "--name-only", "HEAD", "--", ".studio/deliveries/wall_dust/").splitlines()
    assert len(flagged) == 1 and json.loads(git(fresh, "show", f"HEAD:{flagged[0]}"))["flagged"] is True
    assert git(fresh, "ls-tree", "-r", "--name-only", "HEAD", "--", ".studio/deliveries/wall_sound/") == ""
    assert [state(fresh, f"unit.{unit_id}")["state"] for unit_id, _ in UNITS] == ["delivered", "delivered", "ready"]


def spec_section(start, end):
    return SPEC_TEXT[SPEC_TEXT.index(start):SPEC_TEXT.index(end)]


def test_the_spec_command_reads_a_drawn_board_through_frames_list_then_frames_show(game, agent):
    planning = spec_section("**Planning a drawn frame:**", "### Step 1: Resolve the spec's identity")
    read_list, read_show = command_blocks(planning)[0]

    assert (read_list, read_show) == ("motora frames list", "motora frames show <frame id>")
    assert "you read the board only through these two calls, in this\norder" in planning
    assert "A repository with no drawn board\nskips this paragraph and every later step that names a frame." in planning
    assert "[--frame <frame id>]" in SPEC_TEXT.split("---\n")[1]
    assert 'H  "Dust puff"  parent G' in agent.ok(read_list)
    assert 'h1  text  "A puff of dust"' in agent.ok(read_show, frame_id="H")


def test_the_spec_template_has_no_frame_line_and_the_text_adds_one_only_for_a_drawn_frame():
    template = SPEC_TEXT.split("````markdown")[1].split("````")[0]

    assert "frame:" not in template
    assert "add the frontmatter line `frame: <frame id>` under\n`ticket:`" in SPEC_TEXT
    assert "A spec with no drawn frame carries no\n`frame:` line." in SPEC_TEXT


@pytest.mark.parametrize("frame_line", ["", "frame: H\n"])
def test_the_spec_checker_accepts_a_spec_with_and_without_a_frame_line(tmp_path, frame_line):
    spec = (
        f"---\nfeature: Wall\nstatus: draft\n{frame_line}---\n\n# Wall\n\n## Build Plan\n\n"
        "### 1. `wall_jump` — the player leaves the wall\n\n- [ ] The player leaves the wall.\n"
    )
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / ".studio" / "specs").mkdir(parents=True)
    (tmp_path / ".studio" / "specs" / "wall.md").write_text(spec, encoding="utf-8")

    checked = subprocess.run(
        [sys.executable, str(RUN_PHASE), "check-specs", "--target", str(tmp_path)], capture_output=True, text=True,
    )

    assert checked.returncode == 0, checked.stdout + checked.stderr


def test_the_spec_command_links_the_sent_change_it_plans_so_the_change_stops_waiting(game, agent, tmp_path):
    mark = wrote(game.root, "ready", "H")
    wrote(game.root, "take", "H", mark["id"])
    commit_file(game.root, SPEC_PATH, spec_text("H", UNITS), "The existing wall spec")
    original_spec = agent.head()
    git(game.root, "branch", "spec/wall")
    git(game.root, "push", "-q", "origin", "spec/wall")
    wrote(game.root, "change", "H")
    drawing = tmp_path / "new-drawing.excalidraw"
    drawing.write_text(scene(changed(with_spare_parts(), "h1", text="A cloud")), encoding="utf-8")
    saved = cli(game.root, "save", drawing, "--from", git(game.root, "rev-parse", f"HEAD:{DRAWING_PATH}"))
    assert saved.returncode == 0, saved.stderr
    sent = wrote(game.root, "send", "H")
    git(game.root, "push", "-q", "origin", "main")
    opening = spec_section("### Step 4: Open a PR for the spec", "The spec goes up at `status: draft`.")
    (switch, add, commit), (link, check), (push, *_) = command_blocks(opening)
    printed = agent.ok("motora frames show <frame id>", frame_id="H")
    step = json.loads(agent.ok("motora frames next H --json"))["steps"][0]

    assert "For a drawn-frame revision, choose a fresh branch name" in opening
    assert "printed it as\n`change <id>: waiting, sent as <sent change id>`" in opening
    assert "Before anything is pushed" in opening and "once for each waiting change" in opening
    assert SPEC_PATH in printed
    assert f"waiting, sent as {sent['id']}" in printed
    assert (step["kind"], step["waits_on"]) == ("spec", sent["id"])
    assert [view["state"] for view in shown(game.root, "H")["changes"]] == ["waiting"]
    revision = "spec/wall-revision"
    agent.ok(switch, spec_branch=revision)
    (game.root / SPEC_PATH).write_text(spec_text("H", UNITS, status="draft"), encoding="utf-8")
    (game.root / "notes.txt").write_text("Notes\n", encoding="utf-8")
    git(game.root, "add", "notes.txt")
    agent.log.write_text("")

    agent.ok(add, spec_path=SPEC_PATH)
    agent.ok(commit.replace("git commit", 'git commit -m "Revise the wall spec"', 1), spec_path=SPEC_PATH)
    agent.ok(link, frame_id="H", spec_path=SPEC_PATH, sent_change_id=sent["id"])
    agent.ok(check)
    agent.ok(push, **{"remote-url": "origin", "spec_branch": revision})

    assert agent.logged() == ["link", "check", "push"]
    assert git(game.root, "diff", "--cached", "--name-only") == "notes.txt"
    assert git(game.root, "rev-parse", "spec/wall", "origin/spec/wall").splitlines() == [original_spec] * 2
    assert git(game.root, "rev-parse", f"origin/{revision}") == agent.head()
    assert ("spec", SPEC_PATH, sent["id"]) in [
        (entry["kind"], entry["ref"], entry["re"]) for entry in shown(game.root, "H")["links"]
    ]
    assert shown(game.root, "H")["changes"] == []
    assert git(game.root, "log", "-1", "--format=%s") == "frames: link H"
