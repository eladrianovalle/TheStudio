---
feature: Remove the live-board path — Studio runs with no board, and the only board it reads is a drawing in the repository
slug: remove-miro-board-path
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261227_182054
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, because every approved spec carries a `## Verification` section.
verification_due: 2027-01-26
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# Remove the Live-Board Path — Architecture Spec

## In Plain Language

Studio is meant to be a generic engine: it plans, debates, writes specs and builds code from a terminal,
with no board and no other product attached. Today it also carries code for one kind of outside product, a
live design board such as Miro. That code reads the board, posts status comments on it, copies a guide onto
it, and builds from notes tagged as ready. It belongs in a product built on Studio, not in Studio.

This spec removes it. What stays is the **frame model**: the description of a piece of work, with its owners,
state, evidence and decisions, kept as files in the game's own repository and read with `motora frames`. A
board drawn in the repository uses that model, and `/motora:board` keeps building from it. A repository with
no board at all keeps every other part of Studio.

The written guide that tells agents how to talk about a live board leaves too. A game that follows it takes
its own copy when it moves to the new release, so its agents keep the same habits. A game that has its own
board command keeps it: Studio never loaded it.

## Architecture at a Glance

```mermaid
flowchart TD
    subgraph STAYS["Studio after this change"]
        PHASES["phases · /motora:spec · /motora:forge<br/>need no board"]
        CMD["/motora:board<br/>drawn boards only"]
        FRAMES["motora frames<br/>states and next steps"]
        HOOK["hooks: session start · stop · git and gh guard"]
    end
    subgraph LEAVES["Removed"]
        TOOL["studio/board/<br/>Miro and file adapters, statuses,<br/>comments, mirror, note builds"]
        CAPTURE["capture hook after every<br/>outside tool call"]
        GUIDES["BOARD_BUILD.md · DESIGN_BOARD.md"]
    end
    subgraph GAME["Game repository"]
        DRAWING[("drawing, specs,<br/>decision files")]
        OWN["the game's own board command,<br/>reader and guide, if it has them"]
    end
    PRODUCT["A product built on Studio"] -->|"/motora:board build address"| CMD
    PRODUCT -->|"reads --json"| FRAMES
    CMD --> FRAMES
    CMD -->|"forge lines from next"| PHASES
    DRAWING --> FRAMES
    GUIDES -.->|"copied before the pin moves"| OWN
    CMD -.->|"cut"| TOOL
    CAPTURE -.->|"cut"| TOOL
```

The kept half already stands alone: `motora frames` reads the checked-out commit and needs no session, hook
or outside call. The removed half has two ways in, the top of `/motora:board`'s text and the hook that runs
after outside tool calls. Cutting both leaves nothing that can reach the deleted code.

## How It Works (Technical)

### What is deleted

- `studio/board/`, with its tests and fixtures.
- `studio/docs/BOARD_BUILD.md` and `studio/docs/DESIGN_BOARD.md`.

### Engine and plugin

| File | Change |
|---|---|
| `studio/hook.py` | Remove `run_post_tool_use` and its entry. An event the engine does not know already exits 0 in silence. |
| `studio/plugin/claude/hooks/hooks.json` | Remove the `PostToolUse` group. |
| `studio/frames.py` | Replace the message for an adapter that is not `scene`, below. The check stays. |
| `studio/commands/board.md` | Remove everything above "A drawn board" and the sentence "Nothing above this heading applies to a drawn board." Keep that heading, which the test support reads. New title, opening paragraph, `description` and `argument-hint` (`[build [<address>]]`) that speak only of drawn boards. Add the check below. |
| `studio/plugin/claude/commands/board.md` | The same `description` and `argument-hint`; a test compares them. |
| `studio/migrate.py` | No change. It names the old capture hook so it can remove it from old installs. |

**A check before Build touches git.** Today `build` fetches, switches and merges before it first reads the
board, so a missing remote or a merge conflict hides the real problem. `build` now starts with
`motora frames list`, and when that fails it reports the line and stops, with nothing fetched, switched or
merged. The cost: a build started from a commit that has no drawn board stops, where today it would merge the
default branch first. `studio/docs/CLAUDE_CODE_USAGE.md` says a build sees the same board whichever checkout
it starts in; it gains "that has a drawn board".

**Messages.** `motora frames list` on a declaration that is not a drawing prints this to stderr and exits 1:

```
Error: .studio/board.json declares the adapter "miro". Studio reads only a board drawn in this repository, whose adapter is "scene". The "miro" and "file" adapters were removed. Read this board with its own tool.
```

The declared value is printed as it is today, so any other adapter reads the same way. `/motora:board` passes
the line on once. The message for a repository with no declaration does not change, and neither does the shape
of `motora frames check --json`, which reports problems on stdout.

### Plugin and engine versions

The plugin and the engine update separately: the plugin from the marketplace, the engine from each
repository's pin.

| Plugin | Engine | Drawn board, or no board | `miro` declared | `file` declared |
|---|---|---|---|---|
| new | new | No capture hook | Refused with the message above | Refused with the message above |
| new | old | Works | Reads are no longer saved, so the old command asks for them again and stops | Still works: the old tool reads the file itself |
| old | new | The old hook fires only where a board is declared, and exits 0 in silence | The hook is silent; the board is refused | The same |
| old | old | Unchanged | Unchanged | Unchanged |

There is no shim and no deprecation release. On 2026-12-27 none of the owner's 13 GitHub repositories that pin
Studio declared `miro` or `file` on its main branch, and one declared `scene`. Pinning an older engine alone
does not bring capture back, because the hook lives in the plugin.

### Docs and prompts

- **Live-board pointers go** from `CLAUDE.md`, `studio/docs/CODING_PRINCIPLES.md`, `studio/docs/INDEX.md` and
  `studio/commands/spec.md` (the "Scoping against a design board" paragraph and the "Scoped from" bullet).
  `/motora:spec`'s instructions for a drawn frame stay.
- `studio/commands/run-phase.md` grounds a design debate in the game's files, and in the repository's design
  source where its own instructions name one.
- `studio/docs/DESIGN_LEDGER.md` stays, without its reference to the removed guide. It describes a file a game
  keeps about its own design decisions, and needs no board.
- `README.md`, `studio/docs/API.md`, `studio/docs/ARCHITECTURE.md` and `studio/docs/CLAUDE_CODE_USAGE.md` lose
  the capture hook, the note builds and the status comments. `ARCHITECTURE.md` says what an older plugin's
  `post-tool-use` call gets. `API.md`'s line on ids gives the rule itself, not "an id a file board would
  refuse".
- **Migration guidance stays** where `API.md` and `CLAUDE_CODE_USAGE.md` explain old installs.
- **History is left alone:** the changelog's past entries, the evaluation records, shipped specs, and
  `reviewer-concerns/`.

### What a game does before it moves its pin

The changelog's `### Removed` entry says this. A game with a drawn board or no board does nothing. A game whose
instructions point at `DESIGN_BOARD.md` in the pinned engine makes these changes in the same pull request as
the new pin, copying first, while the old release still has the file:

1. Copy the guide into its own repository and point its `CLAUDE.md` at the copy.
2. In the copy, remove the rule that the guide applies only when `.studio/board.json` declares a board, and
   the paragraphs on adapters, building and drawn boards. **Without this step the copy tells the game's own
   agents that it has no board.**
3. In the copy, name the board, the tool that reads it, and where an agent's writes go. The guide looks those
   up in the declaration today.
4. Keep the rules themselves: locate first, source every claim to something just read, read again before
   writing, propose before writing. If the game uses `/motora:spec` against its board, add that a spec names the
   region it came from and never copies it.

It needs no `.studio/board.json`.

### Older specs

- `specs/board-build-path.md` and `specs/game-design-board.md` become `status: shipped`. The first line under
  each title says the feature was removed, when, and by this spec. Their results files record what happened:
  - **board-build-path:** the comparison of the old and new commands passed on both days, the planned switch
    did not happen, and the second-repository half was withdrawn before it was measured. Verdict: criterion
    not met. The counts exist in the owner's private replay records and go in as counts only.
  - **game-design-board:** the measured rows and the "criterion not met" verdict stay as they are, with a dated
    line saying no more runs will be made here.
- `specs/pinned-engine.md` is a live contract that `studio/tests/test_hooks.py` reads. Its hook table,
  registration text and criterion lose the capture hook. Its dated measurements stay.
- `specs/frame-model.md` keeps its Build Plan criteria word for word. Two committed delivery records quote
  "File boards, Miro boards and specs with no frame behave as before", and Studio compares that text exactly
  to decide whether a delivery is current. A dated note beside the statements about file and Miro boards
  points here instead.
- `specs/forge-test-integrity.md` is approved and shows a gate example with the deleted test path. The example
  loses that path.

### Tests and gates

- CI and `studio/.studio/implementation_loop.toml` stop naming `studio/board/`; Node stays for the workflow
  tests. `studio/tests/test_red_on_base.py` holds the matching list.
- `studio/tests/test_hooks.py` loses the capture cases and their helpers, including the payload in
  `test_an_empty_role_flag_still_suppresses_every_plugin_hook`, and gains the older-plugin case.
- `studio/tests/test_design_board.py` keeps its name, because another test imports its vendor-name guard. It
  keeps that guard and its self-tests, the public-text scan and the ledger tests, and loses the rest.
- `studio/tests/test_migrate.py` links to both deleted guides as files of an old install. Its fixture supplies
  them as fixed text, so those cases still test real links.
- `studio/tests/legacy_install_support.py`, `test_served_prompts.py`, `test_installer_retired.py`,
  `test_frames.py`, `board_run_support.py` and `test_board_frames_command.py` follow the code they cover.

### Dependencies

None added. `studio/board/` was Studio's only code that spoke to a board vendor.

## Key Decisions

- **Studio is the engine; board products are built on it** (owner, 2026-12-27). An earlier decision put
  anything a person starts in Studio, the live board included. A later one made the interface a separate
  product with its own board, and the live-board code was not revisited then.
- **The frame model stays** (owner, 2026-12-27). It is what a product needs from the engine, and it works from a
  terminal with nothing else installed.
- **The conversational guide leaves too** (owner, 2026-12-27). Keeping it would leave board rules, a prompt
  clause and an unproven spec in an engine that has no live board.
- **Old specs close as shipped, marked removed, with the verdict they earned** (owner, 2026-12-27). Rejected: a
  fourth status, which every spec check would have to learn, and deleting them, which hides the results.
- **No deprecation period.** Nothing surveyed uses the removed path, and a pin keeps an old release until its
  repository moves.
- **The refusal does not say to delete the declaration.** A game's own tool may read that file.

## Non-Goals / Cut Scope

- No plug-in point for outside board adapters.
- No tool that turns a live board into a drawing.
- No change to the frame model, `motora frames`' output for a drawn board, or how `build` works after its new
  first check.
- No change in any game repository from this pull request.

## Risks & Open Questions

- **The survey is a snapshot.** It covers one owner's main branches on one day. Someone outside it with a
  `miro` declaration loses capture as soon as their plugin updates, before they choose a new release.
- **The guide's copy is hand work.** A game that moves its pin without copying is left with a pointer to a file
  that is not there. The changelog is the only thing that says so.
- **`shipped` on a removed feature can mislead** someone who reads only the status, which is why the first line
  says it was removed.
- **Not reviewed again since the last correction.** The design review rejected the detailed plan over the points
  now settled above: the copied guide, the quoted criteria, the version table, the exact error line, and a
  build order that could not pass. This text is the correction.

## Verification

- **Pass criterion.** This works if and only if, on the release that carries it and with the plugin updated:
  (a) in a repository with a drawn board, `/motora:board build <address>`, sent by the product built on Studio
  with no change on its side, selects that frame or unit, works on `build/<address>`, opens a draft pull
  request or adds to the open one, and links it to the frame; (b) in a repository with no board, one design
  debate and one `/motora:forge` unit finish, and `/motora:board build` stops with the engine's no-board line
  and leaves the checkout as it was; and (c) in the game that takes a copy of the guide, an agent asked about
  its board reads the board, says where each claim came from, and proposes a write without making it.
- **Baseline.** On `v2026.12.27`, in a repository with no board and no remote, `/motora:board build` tries git
  first and reports git's failure instead of the missing board. In a repository with a drawn board, every
  outside tool call also starts Studio's capture tool. For (c), move the pin without copying the guide: the
  game's pointer names a file that does not exist.
- **Where the evidence goes.** `specs/remove-miro-board-path-eval-results.md`, created from the skeleton when
  this spec is approved. It records the plugin and engine versions of each run and names no repository.
- **Stop condition.** While that file still says `FILL_ME`, nobody may call this working and this spec stays
  `status: approved`. Once it is filled in, `/motora:sprint-review` flips it to `shipped` with the human.

## Build Plan

One pull request. Its first commit approves this spec. Its second takes `studio/board/` out of CI, Studio's own
gate configuration and the matching test, by hand, with both test suites run: `/motora:forge` fixes its gate at
launch and exits non-zero when a unit changes it. Unit 1 starts from that commit. Each test is removed in the
same unit as the code or document it covers.

### 1. `live_board_path_removed` — Studio carries no live-board code or guide, and a drawn board builds as before

Everything under "What is deleted", "Engine and plugin", "Docs and prompts" and "Tests and gates", the
changelog entry, and the edits to `specs/pinned-engine.md`, `specs/frame-model.md` and
`specs/forge-test-integrity.md`.

**Acceptance criteria:**
- [ ] No tracked file is left under `studio/board/`, `BOARD_BUILD.md` and `DESIGN_BOARD.md` are gone, the plugin registers only `SessionStart`, `Stop` and `PreToolUse`, and no served command names the board tool, a session id or a removed guide.
- [ ] `motora hook post-tool-use` in a pinned project that has a `.studio/board.json` prints nothing, exits 0 and never starts `node`, checked by a new case in `studio/tests/test_hooks.py`.
- [ ] `motora frames list` exits 1 with the exact line in this spec for a committed `miro` declaration and a committed `file` one, and `motora frames check --json` still prints its report on stdout, checked in `studio/tests/test_frames.py`.
- [ ] `/motora:board build` with no declaration, a `miro` one or a `file` one relays the engine's line and leaves `HEAD`, the branch and the working tree unchanged with no remote configured, and every existing drawn-board case still passes, checked in `studio/tests/test_board_frames_command.py`.
- [ ] The migration tests still hold the cleanup for links into both old guides, and `studio/migrate.py` still removes the old capture hook, checked by `studio/tests/test_migrate.py`.
- [ ] The changelog's `### Removed` entry carries the four steps for a game that uses the guide, including removing the rule that needs a declaration, and names no repository; the Build Plan criteria of `specs/frame-model.md` are unchanged.

**Out of scope:** the two older board specs, and any game repository.

### 2. `board_specs_closed` — the two older board specs say what was measured and that the feature was removed

**Acceptance criteria:**
- [ ] `specs/board-build-path.md` and `specs/game-design-board.md` say `status: shipped`, open with a line saying the feature was removed and by which spec, and pass `motora check-specs`.
- [ ] `specs/board-build-path-eval-results.md` has no placeholder, keeps its original criterion, reports the replay as counts with no id, name or URL, and Studio's evidence reader returns "criterion not met" for it.
- [ ] `specs/game-design-board-eval-results.md` keeps its measured rows, and Studio's evidence reader still returns "criterion not met" for it.
- [ ] `motora stats` lists neither spec among what the repository owes.

**Out of scope:** any new measurement of either feature.
