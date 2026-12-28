---
feature: Design board build path — from a note marked ready to a draft pull request built by /forge
slug: board-build-path
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: shipped
studio_run: studio/output/tech/run_tech_20261205_171550
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-25
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact: none
shipped_changed: The planned switch to Studio's board command never happened, and Studio's live-board path was removed on 2026-12-27.
---

# Design board build path — Architecture Spec

**Removed from Studio on 2026-12-27 by [`remove-miro-board-path.md`](./remove-miro-board-path.md).** The rest of
this spec describes the feature as it was designed. Its pass criterion was not met; see
[`board-build-path-eval-results.md`](./board-build-path-eval-results.md) for what was measured.

## In Plain Language

A designer works on a shared design board. When part of the design is ready to build, they tag a
note on it as ready. Today one game repository has its own local `/board` command that turns that
tag into working code. It lists every ready note with a status worked out by a tested script, never
guessed by the model. It asks numbered questions when a design is too vague, then writes a small
spec or hands off to `/spec`. It opens a draft pull request so everyone can see the note is taken,
and then runs `/forge`. This spec moves that build path into Studio, so any repository that
installs Studio can do the same.

The parts that work for any game move into Studio: the status table, the rules for when a read of
the board is complete, the approval rules for writing to the board, and the hand-off from note to
draft pull request to `/forge`. The parts that belong to one game stay with that game: what its play
links mean, its screenshot checks and its module layout. The board sits behind an adapter. Version
1 ships two adapters, one for Miro and one for a board kept as a JSON file in the repository. The
file board is also what the public tests run against, so no real board data enters Studio.

Every write to the board follows one rule: show the exact write first, wait for a yes, then read
the destination again just before writing. When one yes covers several writes, each write needs
its own fresh read of its whole destination, taken after the yes and after the previous write was
confirmed. If anything there was added, removed or edited since the yes, that write is dropped and
proposed again. If the confirmation of a write went missing, nothing else is written until a new
read shows whether it landed. Work that runs on a schedule, with nobody at the keyboard, is out of
scope. That lives in a private operations repository, which will call the same library later.

## Architecture at a Glance

```mermaid
flowchart TD
    Designer["Designer in a Claude Code session"] -->|"/board, build N, resume N, yes"| Cmd["/board command text"]
    Cmd -->|"makes exactly the vendor calls the CLI prints"| Vendor["Board vendor tools (Miro MCP)"]
    Vendor -->|"every result"| Hook["capture hook"]
    Hook --> Reads[("session read records, timestamped")]
    Cmd -->|"runs"| CLI["board CLI (cli.mjs)"]
    Reads --> CLI
    State[("session state: table, selection, approvals, pending write")] <--> CLI
    Config[".studio/board.json"] --> CLI
    CLI --> Adapter{"adapter"}
    Adapter --> Miro["adapter_miro.mjs"]
    Adapter --> FileA["adapter_file.mjs"]
    FileA <-->|"read, compare-and-swap write"| BoardFile[("board file in repo")]
    Adapter -->|"complete / incomplete / failed"| Core["core.mjs: coverage, statuses, destination views, proposals"]
    CLI -->|"git, gh (injectable runner)"| Git[("origin/main units record, PRs, board/id branch")]
    Core --> CLI
    CLI -->|"table, read requests, one write call"| Cmd
    Cmd -->|"feature-sized"| Spec["/spec, wait for its PR to merge"]
    Cmd -->|"forge-plan output, stop on first failure"| Forge["/forge per unit, portable host"]
    Forge -->|"commits"| Git
    Ops["Operations repository tick (later, out of scope)"] -.->|"timestamped read arrays + runner"| CLI
```

The designer only talks to the `/board` command. The command never builds a vendor call or a
status by itself. It runs the CLI, and the CLI prints the calls to make: reads first, then at most
one write at a time. A hook saves every result of a vendor tool to the session's read folder, with
its capture time. The CLI hands those records to the configured adapter, which says whether the
board read is complete, which reads are still needed, or which call failed. Only a complete read
reaches the vendor-neutral core. Git and `gh` are reached only through the CLI's injectable runner.
Reading, status and proposals run from a plain array of records, so a caller with no session can
use them. Approvals and write progress live in a state folder the caller supplies.

## How It Works (Technical)

### Components

All source is under `studio/board/`. Every `.mjs` file imports only `node:` built-ins and sibling
files in `studio/board/`. It needs Node 18 or later, and only in a repository that has a
`.studio/board.json`.

| File | Pure | Responsibility |
|---|---|---|
| `core.mjs` | yes | Markers, coverage, the five statuses, the table, the unit printout, the units record, destination views, proposals. Knows no vendor. |
| `adapter_miro.mjs` | yes | Turns Miro read records into a snapshot and reports how complete they are. Lists the next read requests. Builds comment and mirror write calls, including Miro's addressing and coordinates. Owns the markdown-to-board rendering for the mirror. |
| `adapter_file.mjs` | yes, except `applyWrite` | Reads the JSON board file into a snapshot. Validates ids. `applyWrite` does a compare-and-swap write to the board file. |
| `comments.mjs` | yes | Status comment texts, recognising them after entity decoding, which comments are pending, and the opaque play link. |
| `config.mjs` | yes | Parses and checks `.studio/board.json`. Detects a `CLAUDE.md` board address that conflicts with it. |
| `capture.mjs` | no | PostToolUse hook. Saves one record per tool the configured adapter owns, reads and writes alike. Always exits 0. |
| `cli.mjs` | no | The only part that touches disk, git or `gh`. Exports `main(argv, {run, reads, readsRoot, stateRoot, stdout, stderr, now})`. |
| `tests/*.test.mjs`, `tests/fixtures/` | — | `node:test` suites run on invented boards. Not shipped. |

Docs: `studio/docs/BOARD_BUILD.md` is new and explains the build path for people without naming a
vendor. `studio/docs/DESIGN_BOARD.md` is edited in place, as described under Key Decisions. Command:
`.claude/commands/board.md`, built by hand and registered in the same change (unit 8).

### Data flow

**Status.**
1. `begin` empties the session folder, reads and state alike.
2. `status` asks the adapter for `want = {markerSearch: true}`. The adapter's first request is
   always the structural listing, captured after `begin`. Then it asks for every page of the marker
   search, then a whole read of each region holding a found marker.
3. For a search hit with no region (a loose marker), the adapter asks for a direct read of that
   item. It does the same when a region read does not hold a marker the search placed there (a
   moved marker).
4. A direct read that shows the item somewhere else asks for that region. A direct read that comes
   back without the item means it was deleted. It gets no row and is not asked for again.
5. A row's note text always comes from a read, never from a search snippet.
6. Each read request carries the region's name as the board gives it and the reason for the read.
   The command prints these lines before it makes the calls, which is DESIGN_BOARD.md rule 1 done
   mechanically.
7. Once the reads are complete, the CLI fetches `origin/main`, reads `<units_path>` there and lists
   pull requests through the runner (repository evidence, below). `core.statuses()` returns the
   rows in `compareIds` order of their marker ids.
8. `status` saves `table.json`: the marker id shown on each row. This is what "row N" means later.

**Writes (comments and the mirror).**
1. `proposals` computes the pending status comments, plus the mirror difference when the mirror is
   configured. Comments come first, the mirror last, so the mirror's own write cannot change a
   region a later comment depends on.
2. It saves `proposals.json`. Each entry has a key, a destination, the exact content, and the
   **destination view** it was computed from (defined under the data model).
3. The command prints the proposals and waits.
4. On a yes, the command runs `approve --writes [keys]`, which saves the approved keys and an
   approval mark (a microsecond time from `now`).
5. `next` takes the first approved entry not yet settled. Its **boundary** is the approval mark for
   the first entry, and for every later entry the capture time of the record that settled the
   previous one. It requires a structural listing and the destination's reads, all captured after
   the boundary. Without them it exits 1 and names the reads.
6. From those reads and fresh `gh` and `origin/main` facts, it computes the destination view and the
   content again. If either differs from the approved entry, the entry is dropped, its difference is
   printed, and `next` moves on with the same boundary. Otherwise it saves `pending.json` (key, the
   exact call, and an emitted mark) and then prints **exactly one** write call (exit 3).
7. The agent makes that call, the hook captures the result, and the agent runs `next` again.
8. With a pending entry, `next` looks for a capture of that exact call after the emitted mark.
   - A successful capture settles the entry at that capture's time.
   - An error result, or no capture at all, makes the outcome unknown. `next` exits 1 asking for a
     fresh read of the destination (the note's comments, or the mirror region) captured after the
     emitted mark. It writes nothing else in the meantime, and a missing capture never moves the
     boundary.
   - When that read shows the content, the entry is settled at the read's capture time. When it
     does not, the entry goes back through step 6 using that read.
9. For the file adapter, `next --apply` performs the write itself through `applyWrite` and records
   the result as a capture, so steps 5 to 8 run unchanged.

**Build.** "build N" runs these steps in order:
1. `select N` resolves N against the saved `table.json`, the table the person saw. It saves
   `selection.json` with the marker id, the row and a selection mark. A marker id is accepted in
   place of a row number.
2. `unit` requires a listing, the marker's region and the decisions region, all captured after the
   selection mark. It exits 2 when the marker is gone, or when row N of the fresh table now holds a
   different marker id, and asks the person to look at the table again. Otherwise it prints the unit
   printout and saves `build-proposal.json`: the marker id, the destination view of its region, the
   decisions region's view, and the status.
3. The command checks readiness. If the covered items leave player-visible behaviour unresolved, or
   contain the configured `undecided_marker`, it prints numbered questions citing item ids and
   stops. The answers go on the board, and the next "build N" starts again at step 1.
4. The command sizes the unit. It is feature-sized when it needs more than one independently
   verifiable unit, or touches a path in `feature_paths`; otherwise it is small. It writes the small
   unit spec, or the feature's list of units, to `<session>/build-spec.md`, prints it and waits.
5. On a yes, the command runs `approve --build`. That saves the approval mark, the size and a
   SHA-256 of `build-spec.md`.
6. `record` requires the same three reads captured after the approval mark. It exits 2 when either
   view differs from `build-proposal.json`, when the status is no longer Ready or Edited on fresh
   `gh` and `origin/main` facts, when `build-spec.md` no longer matches its hash, or when the working
   tree is dirty. Otherwise it backs up any local `board/<id>` branch as
   `board/<id>-before-<timestamp>`, switches to a new `board/<id>` from `origin/main`, and writes the
   units record. For a small unit it also writes the approved spec, with `status: approved`, at
   `.studio/specs/board-<id>.md`.
7. The agent commits what `record` wrote.
8. `publish` claims the branch and opens the draft pull request (claim rules below). For a small
   unit with `play` configured, the draft body carries the line from the spec's `## Play line`
   section that starts with `play.line_prefix`, copied as written.
9. **Feature-sized:** the command then runs `/spec --id board-<id>` from a detached `origin/main` and
   stops. Later, once that spec's PR has merged, the person says "resume N". The command runs
   `select N`, switches to `board/<id>` and merges `origin/main`. `/spec` merges a spec at
   `status: draft`, and merging is the approval, so `forge-plan --approve` then commits `/spec`'s
   approval step on `board/<id>`, and refuses when the PR named by `spec-pr:` is not merged. It
   changes the `status:` line from `draft` to `approved`. When the spec has a `## Verification`
   section, it also sets `verification_due` to 30 days from today and creates
   `.studio/specs/board-<id>-eval-results.md` from `/spec`'s evidence skeleton, with the pass
   criterion copied word for word and every `FILL_ME` left in place. It changes nothing else in the
   spec, and commits the spec and the evidence file together.
10. `forge-plan` runs for both sizes. It exits 2 unless the current branch is `board/<id>`, the spec
    at `.studio/specs/board-<id>.md` says `status: approved`, its Build Plan resolves through
    Forge's own unit parser, and the spec was approved for this build:
    - **Small:** the spec is absent from or different on `origin/main`, and it was last changed by a
      commit in `origin/main..HEAD`.
    - **Feature:** the draft PR's body carries a `spec-pr: <number>` line naming a `/spec` PR that
      `gh pr view` reports as merged, and the spec on `board/<id>` is the one that PR merged. The
      command writes that line into the draft body with `gh pr edit` right after `/spec` opens its
      PR, keeping the rest of the body. `forge-plan` reads the PR's merge commit and the spec blob
      at `.studio/specs/board-<id>.md` in it (`git show <merge>:<path>`), and requires the branch's
      spec to equal that blob except for the approval lines: `status:`, which must read
      `approved`, and, only when the spec has a `## Verification` section, `verification_due:`,
      which must hold a `YYYY-MM-DD` date, with the evidence file present beside the spec. Any
      other difference fails, so the criteria the `/spec` PR merged are the ones built. An older
      approved spec at the same path, or a later PR that changed the file after this build's spec
      merged, fails this check, and the message names the merge commit it compared against.
    On a feature resume with `play` configured, if the draft body has no line starting with
    `line_prefix` and the spec has one, `forge-plan` appends it once with `gh pr edit`, keeping the
    rest of the body (decision 12). It then prints one `/forge --spec board-<id> --unit <u>` line
    per unit in order, adding `--test` only when the spec has a `## Gate` line.
11. The command runs the lines one at a time. After each unit it does a fast-forward push to the
    draft and posts that unit's verdict as a PR comment. If `/forge` exits non-zero (flagged, not
    delivered, an error, or a changed gate config), the command pushes the commits it has, posts
    the verdict or interruption, and stops. A later unit may depend on the criterion that failed.
    The PR stays a draft; a person marks it ready and merges it.

### Interfaces and contracts

**Read record:** `{capturedAt, tool_name, tool_input, tool_use_id, result, error?}`. `capturedAt` is
an integer count of microseconds since the epoch. The hook writes one record per file at
`<readsRoot>/<session>/<17-digit capturedAt>-<tool_use_id>.json`, and the loader takes `capturedAt`
from the name. A caller with no session passes `reads: Record[]`. Its `capturedAt` values must
strictly increase, or the CLI exits 2. Marks from `now` use the same clock.

**Sessionless scope** (decision 4): `status` and `proposals` run from `reads` with no session
folder and no environment variable. `select`, `unit`, `approve`, `next`, `record`, `publish` and
`forge-plan` keep their state in `<stateRoot>/<session>/`. Tests pass a temporary folder.

**Adapter:**
```js
{
  name: 'miro' | 'file',
  ownsTool(toolName) -> boolean,
  compareIds(a, b) -> -1 | 0 | 1,
  boardOf(record) -> string | null,
  interpret(reads, want, config) -> ReadState,
  destinationFor(snapshot, target) -> Destination | null,
  commentWrite(destination, content) -> WriteCall,
  mirrorWrite(destination, documentText) -> WriteCall,
  mirrorText(documentText) -> string,
  mirrorHolds(boardText, documentText) -> boolean,
  sameCall(record, writeCall) -> boolean,
  writeLanded(snapshot, destination, content) -> boolean,
  applyWrite?(boardPath, writeCall, expectedFile) -> 'written' | 'refused',
  addressesIn(text) -> string[],
}
want        = { markerSearch: boolean, regions: string[], items: string[], comments: string[],
                mirrorRegion: string | null, after: number | null }
Destination = { regionId: string | null, itemId: string | null, address: object }
ReadState   = { state: 'complete', snapshot }
            | { state: 'incomplete', requests: [{ call: {tool, input}, region: string|null, why }] }
            | { state: 'failed', failures: [{ call, reason }] }
```
- `after`, when set, means only records with a later `capturedAt` count, including the structural
  listing.
- Records whose `boardOf` differs from `config.board` never satisfy a request.
- `failed` wins over `incomplete`. Only a later successful call with the same arguments clears a
  failure.
- A result whose shape the adapter does not recognise is `failed`, never empty.
- Search pages must be contiguous by cursor. Comment pages must be unfiltered and contiguous by
  offset.
- The file adapter rejects ids outside `^[A-Za-z0-9_-]{1,64}$` as `failed`, because ids go into
  branch names and spec paths unchanged. Miro's numeric ids pass, so existing branch names keep
  working.

**Repository evidence**, following the reference CLI:
- `git fetch origin main` must succeed, or the CLI exits 2.
- A units file missing on the fetched `origin/main` means no builds yet: `{}`.
- Any other `git show` failure exits 2.
- `gh pr list` runs with `--limit 1000`. A list that reaches the limit exits 2. A failed or cut-short
  lookup can never make a row **Ready**.

### Data model

**Snapshot:**
```js
Snapshot = { board, regions: Map<id,{id,title}>, items: Map<id,Item>, comments: Map<id,Comment[]> }
Item     = { id, regionId: string|null, kind: 'note'|'text'|'shape'|'drawn'|'link',
             tags: string[], text: string|null, position: {x,y}|null,
             start: string|null, end: string|null }
Comment  = { createdAt, text }
```
A marker is a `note` with a tag equal to `marker_tag`, ignoring case and surrounding spaces. `link`
items join `start` to `end`. `position` is what an adapter needs to address a comment: the rounded
centre from the read for Miro, an optional field for a file board. Ids are always strings. Comments
are not items, so posting one changes only its note's comment list.

**Coverage**, as the reference defines it:
- A marker in no region covers nothing.
- Otherwise, take the items in the marker's region. A **joined item** is the far end of a `link` in
  that region whose other end is the marker, when that far end is in the region and is neither a
  marker nor a `link`.
- If there is at least one joined item, coverage is the marker plus its joined items.
- If not, coverage is the marker plus every item in the region except other markers and `link`
  items touching any marker.
- The region itself is never covered. Joins that leave the region are not counted.

**Units record:** `{ "<markerId>": { "<itemId>": "<text>" | null } }`, one entry per coverage member
including the marker, ordered by `compareIds` at both levels. Only the copy on `origin/main` counts
for status. It records build provenance. It is not used for approvals.

**The five statuses**, applied in order:
1. The marker is in no region: **Covers nothing**.
2. There is an open PR from `board/<id>`: **In PR #n**.
3. There is no record on main: **Ready**.
4. The record equals the live coverage: **Built**.
5. Otherwise: **Edited**, with one line per added, removed or changed item.

Drawn items have `text: null`, and the table says that changes to drawings are not detected.

**Destination view**, computed by `core.destinationView(snapshot, destination)`: canonical JSON of
every item in the destination's region, sorted by `compareIds`, each with all its `Item` fields;
for a destination in no region, the target item alone. A comment's view adds the target note's
comment list. Any item added, removed or edited anywhere in the region therefore changes the view,
and so does a moved target. The build path uses the same function for the marker's region and the
decisions region.

**Session state** under `<stateRoot>/<session>/`: `table.json`, `selection.json`,
`build-proposal.json`, `build-spec.md`, `approval.json`, `proposals.json`, `pending.json`,
`settled.json`.

**CLI subcommands.** Exit codes: 0 done, 1 reads needed, 2 failure (one plain-words line, no table),
3 something to propose or one write to make.

| Subcommand | Does | Exits |
|---|---|---|
| `begin --session S` | Empties the session's reads and state | 0 |
| `status --session S` | Prints the table, saves `table.json` | 0/1/2 |
| `select --session S N` | Pins row N of the shown table, or a marker id, with a selection mark | 0/2 |
| `unit --session S` | Fresh printout of the pinned marker; saves `build-proposal.json` | 0/1/2 |
| `proposals --session S` | Pending comments and the mirror difference; saves `proposals.json` | 0/1/2/3 |
| `approve --session S (--writes K,… \| --build)` | Saves the approval mark (and the spec hash for a build) | 0/2 |
| `next --session S [--apply]` | One approved write at a time, as described above | 0/1/2/3 |
| `record --session S` | Fresh check, clean tree, branch preparation, units record, small spec | 0/1/2 |
| `publish --session S` | Claims the branch and opens the draft PR | 0/2 |
| `forge-plan --session S --approve` | Commits the feature spec's approval step on `board/<id>`: the `status:` flip, plus the due date and evidence file for a spec with `## Verification`; refuses while the `spec-pr:` PR is unmerged | 0/2 |
| `forge-plan --session S` | Checks the spec belongs to this build, adds a missing play line once, prints the `/forge` lines | 0/2 |

With no config, every subcommand exits 2 with "this repository has no `.studio/board.json`".

**`publish` claim rules.** These run in the existing Git and PR flow, with no lock service. The
first push is the claim. `publish` reads the remote head with `git ls-remote` and every PR from the
branch with `gh pr list --head board/<id> --state all`, including `headRefOid`.

| Remote `board/<id>` | Action |
|---|---|
| Absent | `git push --force-with-lease=refs/heads/board/<id>: origin HEAD:refs/heads/board/<id>`, which creates the branch only if it still does not exist, then `gh pr create --draft`. A refused push means another builder claimed the note first: stop. |
| Has an open PR | Stop: "In PR #n". |
| Equals local `HEAD`, or is an ancestor of it, with no open PR | Recovery from an earlier push whose PR creation failed. Fast-forward push if needed, then `gh pr create --draft`. |
| Equals the `headRefOid` of a closed or merged PR | An earlier build that finished. Fetch it to `board/<id>-before-<timestamp>-remote`, push with a lease against that exact commit, then open the draft. |
| Anything else | Stop and report the branch and its head (decision 11). No takeover in v1. |

**`.studio/board.json`** is the single board declaration (decision 10):
```json
{
  "adapter": "miro",
  "board": "https://example.invalid/board/abc",
  "marker_tag": "build-ready",
  "comment_prefix": "Build:",
  "units_path": ".studio/board-units.json",
  "destinations": { "default": "Agent notes" },
  "decisions_region": null,
  "undecided_marker": null,
  "feature_paths": [],
  "mirror": { "document": "docs/GUIDE.md", "region": "How to use this board" },
  "play": { "line_prefix": "Play:", "main": "https://example.invalid/play",
            "preview": "https://example.invalid/{branch}/play" }
}
```
- Required keys: `adapter`, `board`, `marker_tag` and `comment_prefix`. An unknown key is an error.
- Optional keys and their defaults: `units_path` `.studio/board-units.json`; `destinations`
  `{"default": "Agent notes"}`; `decisions_region` and `undecided_marker` `null` (no decision
  cards are read); `feature_paths` `[]` (only the unit count decides size);
  `mirror` and `play` absent (both off). The config example above writes every default out.
- `mirror` and `play` are opt-in. With `play` set, the text after `line_prefix` in a PR body is
  copied as an opaque query string, escaped only at the transport boundary (commas become `%2C`).
  Studio interprets none of the game's coordinates. In `preview`, `{branch}` becomes the build branch
  as preview hosts spell it: lower case, with every character other than a letter or digit as `-`.
- The installer never writes this file.
- The CLI stops with a message when `CLAUDE.md` holds a board address, found by
  `adapter.addressesIn`, that differs from `board`.

### Failure modes

| Failure | Behaviour |
|---|---|
| A vendor call fails or returns an unknown shape | `failed`; exit 2 naming the call; nothing computed |
| Something in a write's destination changes after the yes | That write is dropped and its difference printed |
| A write's result capture is lost or is an error | Nothing else is written until a fresh read shows whether it landed |
| The hook stops capturing (resumed session) | The CLI keeps asking for reads already made; the command says "run `/board` again" and writes nothing |
| Row N changed or the note was deleted between the table and "build N" | `unit` exits 2 |
| Two designers build the same note | The conditional first push lets one win; the other stops |
| An older approved spec sits at the feature's spec path | `forge-plan` exits 2 until this build's spec PR merges |
| A `/forge` unit is flagged or fails | The sequence stops after posting the verdict on the draft |
| `git fetch`, `gh` or the units file read fails | Exit 2; never **Ready** |

### Dependencies

- Node 18+ built-ins.
- `git` and `gh` on the person's machine.
- Claude Code for an interactive Miro run. The capture hook is declared in the command's
  frontmatter (decision 9).
- The Miro MCP server, connected at user level.
- Studio's installer (`SOURCE_FILES`, `SLASH_COMMANDS`).
- `forge.py`'s unit resolution, used by `forge-plan`; the portable `/forge` host and its exit code.
- `/spec`.

## Key Decisions

- **One board-write rule: propose, then yes** (decision 1). The printed proposals are the proposal,
  and one yes covers the batch. Repositories that let agents write without asking do so in their
  own `CLAUDE.md`, and Studio neither parses nor ships that.
- **Rule 4 holds for comments, checked per write against the whole destination** (decision 5).
  Each write compares a fresh read of its entire destination region with the one shown at proposal
  time, not a list of fields, so any added, removed or edited item blocks it. Freshness advances
  only on a capture that exists. DESIGN_BOARD.md rule 4 gains one sentence, edited in place: "When
  one yes approves several writes, re-read each destination after the yes and after the previous
  write is confirmed, just before its own write; drop any whose destination changed and propose it
  again."
- **The board sits behind a vendor adapter, Miro and a file board in v1** (decision 2). The vendor
  boundary sits at the read records. Vendor tool names and payloads live only in
  `adapter_miro.mjs`. A Studio-owned board is roadmap, not this spec.
- **Split by who starts the work** (decision 3). Studio owns what a person starts in a session: the
  command, the adapters, the status engine, the units record and the approval contracts. The private
  operations repository owns scheduled work and will call this library instead of keeping its own
  parser. Game repositories own their board config, gates and play-line meaning.
- **One library for pull now and push later** (decision 4). Reading, status and comment
  computation run from timestamped arrays with no session. The interactive caller owns approval and
  write progress. Moving the unattended builder onto `/forge` is a later spec in the operations
  repository.
- **Play links are opt-in and opaque** (decision 6). A small unit's draft carries the play line
  from its spec. A feature-sized draft gets it once on resume, after its spec is approved
  (decision 12).
- **The guide mirror ships generic and opt-in** (decision 7). One document, one destination region,
  proposed as a difference, written after a yes, always last in the batch.
- **The second repository proves portability on a real Miro board** (decision 8). Dropped from the
  pass criterion on 2026-12-21 for want of a second board.
- **An interactive Miro `/board` run requires Claude Code in v1** (decision 9). The command states
  this in one fixed sentence, which the neutrality guard lets through by exact match and nothing
  else.
- **`.studio/board.json` is the one board declaration** (decision 10). DESIGN_BOARD.md's opening
  changes from "names a design board in its own `CLAUDE.md`" to "declares a design board in
  `.studio/board.json`". Its "Where writes land" section points at `destinations`.
- **The first push is the claim; an unknown head stops** (decision 11).
- **"build N" means the row the person saw.** The table's row-to-marker mapping is saved, and the
  note is read again before any question, sizing or spec is shown. The yes binds to the exact
  `build-spec.md` shown.
- **A feature-sized spec must be approved for this build** (owner ruling, 2026-12-05). The draft
  PR's body records the `/spec` PR number, and `forge-plan` accepts the spec only once that PR has
  merged. Comparing commit times was rejected: exact state beats inferring order from timestamps.

- **The command is built by hand and registered in the same change** (unit 8). The installer's
  registration tests check both directions, so the command file and its `SLASH_COMMANDS` entry must
  land together. The library and guide install on their own one unit earlier.

## Non-Goals / Cut Scope

- No scheduled tick, issue creation, builder fleet or game registry.
- No interactive Codex `/board` for Miro in v1.
- No Studio-owned board.
- No interpretation of play lines, screenshot gates, module layout rules or game-specific gate
  commands. A unit spec's optional `## Gate` line is passed through as written.
- The mirror never creates its destination region. A missing region, several regions with the
  title, or a region holding more than one text item stops with a plain reason.
- No `gh pr ready`, and no PR body edits besides the `spec-pr:` line and the one play-line append
  on a feature build.
  Verdicts go in as PR comments.
- No board write on the build path. Status comments come from a later `/board` run.
- No batch execution of writes, no lock service, no takeover of an unknown branch head.
- No per-key rounding of play links.
- Nothing about the conversational board criterion due 2026-12-16. This work does not count toward
  it, and it stays unmet until its own comparison passes.

## Risks & Open Questions

- **Updating can switch off the board discipline.** A repository whose board is declared only in
  `CLAUDE.md` loses DESIGN_BOARD.md's discipline on update until it adds `.studio/board.json`. The
  update notes say so, `/board` says so when it finds a `CLAUDE.md` board address and no config, and
  the cross-repository push adds the file.
- **Whole-region comparison re-proposes more often.** Any edit in a note's region, including a
  one-unit nudge or a change to a neighbouring note, drops that note's comment and costs a second
  yes. Accepted: it is the safe direction.
- **The privacy scan's name check runs only where the owner keeps a private list.** CI checks
  structure (no URLs outside `example.invalid`, no runs of ten or more digits, fixture ids matching
  the invented scheme). The name check reads `.private/public-scan-names.txt` when it exists, so
  only a local run catches a private name.
- **A vendor shape change** is caught as `failed`, never as empty, but stops every run until the
  adapter is updated.
- **The migration has not been run.** The private reference suites could not start in the review
  checkout, because their fixture module was not supplied. No parity number exists yet.

## Verification

This feature is partly prompt-shaped. The CLI is covered by tests, but whether the agent follows the
printed calls, waits for the yes and keeps the order can only be judged from transcripts.

- **Pass criterion.** This works if and only if (a) holds. Part (b) was dropped on 2026-12-21:
  no second game repository keeps its own board, so portability goes unproven and is not claimed.
  - **(a) Migration.** In the existing repository, a pinned old worktree running the legacy command
    and an updated candidate worktree are replayed on two separate days on the same frozen inputs:
    read records, main revision, units record, recorded `gh` responses, mirror source and play
    settings. Statuses are identical on every row and there are zero duplicate proposals (a
    proposal for content that is already current). Every other difference is listed and explained:
    unit printouts, mirror difference, pending destinations and texts, link-only re-proposals
    counted separately, and display wording. After cutover the installed `/board` is still present.
- **Baseline.** (a) The legacy command replayed against itself on the same frozen inputs shows zero
  differences, which proves the harness is deterministic. This runs first.
- **Where the evidence goes.** `specs/board-build-path-eval-results.md`, redacted: counts per status,
  difference counts by category, and the order of events. No ids, no names, no URLs.
- **Stop condition.** While that file says `FILL_ME`, this spec stays `approved` and nobody calls
  the build path working.

**Migration procedure**, which carries (a):
1. On a migration branch in the existing repository, *before* updating Studio, rename the local
   command to `board-legacy.md` and keep its tool directory, so the installer's `board.md` lands on
   a free path.
2. Update Studio and write `.studio/board.json` with the repository's current tag, prefix, units
   path, decisions region, mirror and play settings.
3. Run the replay harness, kept privately on that branch and not shipped. Each CLI gets its own
   frozen input transport:
   - **Legacy:** the frozen capture files are copied, names unchanged, into a fresh temporary
     `readsRoot/<session>/`. Its `main()` gets that `readsRoot`, `--session`, a `playtestPath` to
     the frozen play settings, and the recorded runner.
   - **Candidate:** the same files, loaded in name order into a `reads` array with `capturedAt` from
     each name. Its `main()` gets that array, a fresh temporary `stateRoot`, and the same recorded
     runner.
   - Proposal and state files sit outside both input folders.
4. Only after both days pass, delete the legacy command and its tools. Keep the installer-owned
   `board.md` and the existing units record.

## Build Plan

### 1. `board_file_status` — a person can run the board CLI on a file board and see the five-status table

What gets built: `core.mjs`, `adapter_file.mjs`, `config.mjs`, `cli.mjs` (`begin`, `status`),
invented fixtures, `node:test` suites, and the CI step that runs them.

**Acceptance criteria:**
- [ ] Against invented file-board fixtures, `status` prints each status once: Covers nothing, In PR #n, Ready, Built, and Edited with added, removed and changed lines, and saves `table.json` with each row's marker id. Checked by `studio/board/tests/status.test.mjs`.
- [ ] Coverage follows the data model on fixtures for each case: a loose marker, a marker joined to two items in a region of several, a join to another marker, a join to a `link`, no join (whole region minus other markers and links touching markers). The test asserts exact members and the resulting units record. Checked by `studio/board/tests/coverage.test.mjs`.
- [ ] A units file missing on `origin/main` gives `{}`. A failed fetch, any other `git show` failure, a failed `gh pr list`, or one that reaches its limit exits 2 and prints no table. Checked by `studio/board/tests/evidence.test.mjs`.
- [ ] A missing config, an unknown or missing required key, a file-board id outside `^[A-Za-z0-9_-]{1,64}$`, or a `CLAUDE.md` board address that differs from `board` exits 2 naming the cause. Checked by `studio/board/tests/config.test.mjs`.
- [ ] `main()` runs `status` from a `reads` array with `capturedAt` values and a stub runner, with an empty `process.env` and no session folder. An array whose `capturedAt` values do not strictly increase exits 2. Checked by `studio/board/tests/sessionless.test.mjs`.
- [ ] Every `studio/board/*.mjs` imports only `node:` modules and siblings (`studio/board/tests/imports.test.mjs`), and `.github/workflows/ci.yml` runs `node --test .claude/workflows/tests/*.test.mjs studio/board/tests/*.test.mjs`.

**Out of scope:** Miro, writes, git branch work.

### 2. `board_miro_reads` — Miro reads produce the same table, or say exactly what is unread or failed

**Acceptance criteria:**
- [ ] `adapter_miro.interpret` first requests the structural listing captured after the mark, then every marker-search page and the containing regions, each request naming its region and reason. Checked by `studio/board/tests/adapter_miro.test.mjs`.
- [ ] Invented captures tell apart an empty region, a loose marker (direct item read requested), a moved marker (direct read, then the new region), a deleted marker (no row, not requested again), a truncated search or comment list, a read of another board (never satisfies a request), and a failed or unrecognised result (`failed`, cleared only by a successful repeat). Checked by the same suite.
- [ ] A Miro fixture and a file fixture with equivalent structure, including joined and unjoined markers, give identical coverage members and `statuses()` rows. The test drives each adapter from a plain array by following its requests. Checked by `studio/board/tests/parity.test.mjs`.
- [ ] `capture.mjs` records only tools the configured adapter owns, writes included, names each file with its 17-digit capture time, and exits 0 even on bad input. Checked by `studio/board/tests/capture.test.mjs`.

**Out of scope:** writing to Miro.

### 3. `board_approved_comments` — status comments post one at a time, only where nothing in the destination changed since the yes and the previous confirmed write

**Acceptance criteria:**
- [ ] `proposals` exits 3 with each pending comment's destination, exact content and destination view, and exits 0 when every note's newest status comment is current after entity decoding. Checked by `studio/board/tests/comments.test.mjs`.
- [ ] `next` exits 1 until a listing and the destination's reads are captured after its boundary (the approval mark, then the settling capture of the previous entry). It saves `pending.json` before printing exactly one write call. Checked by `studio/board/tests/next.test.mjs`.
- [ ] On both adapters, after the yes: adding an item anywhere in the destination region, removing one, editing one, moving the target, changing its comments, or a change that alters the regenerated content each drops that entry and prints the difference. An unchanged region posts. Checked by the same suite.
- [ ] With two approved comments, losing the first write's capture makes `next` exit 1 for a reconciliation read and print no second call. When that read shows the first comment, it is not posted again, and the second destination must be read again after the reconciliation capture before its call is printed. An error result reconciles the same way, and re-emits the call when the content is absent. Checked by the same suite.
- [ ] `next --apply` on the file adapter refuses when the board file changed between its read and the swap, otherwise preserves every unrelated part of the file, and records its result as a capture. Checked by `studio/board/tests/file_write.test.mjs`.
- [ ] With `play` configured, In PR, Built and Edited comments carry the PR's play query copied as written with commas escaped, and an In PR link names the branch as preview hosts spell it; without `play`, no link appears. Checked by `comments.test.mjs`.

**Out of scope:** the mirror; the build path.

### 4. `board_document_mirror` — an opted-in repository document is mirrored into one board region after a yes

**Acceptance criteria:**
- [ ] With `mirror` configured, `proposals` lists the mirror after every comment and shows the line difference between the document on `origin/main` and the region's single text item, plus the exact replacement and destination. Without `mirror`, nothing about it is shown. Checked by `studio/board/tests/mirror.test.mjs`.
- [ ] A missing region, several regions with the title, or a region holding more than one text item exits 2 with a plain reason and proposes no write. Checked by the same suite.
- [ ] If the document on `origin/main` changed, or any item in the destination region was added, removed or edited after the yes, `next` drops the mirror write and asks for a new proposal. Checked by the same suite.
- [ ] Both adapters write the mirror, Miro through `mirrorWrite` and the file board through `applyWrite`, leaving other items in the region unchanged. Checked by the same suite with both fixtures.

**Out of scope:** creating the region; more than one document.

### 5. `board_build_publish` — after a yes, the note the person chose becomes a claimed branch with a draft PR, and Forge runs only against the spec approved for this build

**Acceptance criteria:**
- [ ] `select N` pins the marker shown on row N of the saved table. `unit` then requires fresh reads after the selection mark, exits 2 when the marker is gone or the fresh row N holds a different id, and otherwise saves `build-proposal.json` with both destination views and the status. Checked by `studio/board/tests/select.test.mjs`.
- [ ] `record` exits 2 when, on reads after `approve --build`, the marker's region view or decisions view differs, the status is no longer Ready or Edited, `build-spec.md` no longer matches its approved hash, or the tree is dirty. Otherwise it backs up an existing local branch, writes the units record changing only that marker's entry in `compareIds` order, and for a small unit writes the approved spec. Checked by `studio/board/tests/record.test.mjs`, using a temporary git repository.
- [ ] `publish` against a temporary bare remote creates an absent head conditionally and opens the draft. It stops when the head was created by someone else between read and push, when there is an open PR, and on any unknown head. It only opens the PR for a head equal to or behind local `HEAD`, and backs up and replaces a closed or merged PR's head under a lease. A small unit's draft body carries the spec's play line when `play` is set. Checked by `studio/board/tests/publish.test.mjs`, with `gh` stubbed by the runner.
- [ ] `forge-plan` exits 2 off `board/<id>`, on a missing or unapproved spec, on a small spec not changed in `origin/main..HEAD`, on a feature spec whose draft body has no `spec-pr:` line or names a `/spec` PR that is not merged, and on a feature spec that differs from the blob the named PR merged other than in its approval lines (covering an older approved spec at the path, a later PR replacing it, and a changed `verification_due:` on a spec with no `## Verification` section). `forge-plan --approve` changes the `status:` line from `draft` to `approved`; for a spec with `## Verification` it also sets `verification_due` 30 days out and creates the evidence file from `/spec`'s skeleton with the pass criterion copied word for word; it commits that, and refuses while the named PR is unmerged. Starting from a `/spec` template draft with `## Verification` and a blank `verification_due`, merged and then approved this way, the spec passes both `forge-plan` and Studio's spec-verification rules. Otherwise it prints one `/forge` line per unit in order, with `--test` only when a `## Gate` line exists. Checked by `studio/board/tests/forge_plan.test.mjs`.
- [ ] On a feature resume with `play` configured, `forge-plan` appends the spec's play line to a draft body that lacks one, exactly once and keeping the rest, and makes no edit when the line is already there. Checked by `forge_plan.test.mjs`.

**Out of scope:** running `/spec` or `/forge` (the command does that); board writes.

### 6. `board_docs_and_privacy` — the docs declare the board through its config, and shipped library files carry no private names, ids or board addresses

**Acceptance criteria:**
- [ ] `DESIGN_BOARD.md` opens by applying only when `.studio/board.json` declares a board. Its "Where writes land" points at `destinations`, and rule 4 carries the batch re-read sentence. Checked by updated cases in `studio/tests/test_design_board.py`.
- [ ] `BOARD_BUILD.md` passes the existing vendor-noun and proper-noun guard, reused from `test_design_board.py` rather than copied. Checked by new cases in that file.
- [ ] A scan over `studio/board/**`, `BOARD_BUILD.md` and `specs/board-build-path*.md` finds no URL outside `example.invalid`, no run of ten or more digits, and fixture ids that all match the invented scheme. When `.private/public-scan-names.txt` exists, it also finds no listed name, matched case-insensitively. Checked by new cases in `test_design_board.py`.
- [ ] `docs/INDEX.md` lists `BOARD_BUILD.md`, and `DESIGN_BOARD.md` links it. Checked by `test_design_board.py`.

**Out of scope:** the command file (unit 8).

### 7. `board_ships_via_installer` — a consuming repository gets the board library and guide on install and update, and the installed entry point runs

**Acceptance criteria:**
- [ ] `SOURCE_FILES` lists every runtime `board/*.mjs` file and `docs/BOARD_BUILD.md`, and no test or fixture file. Checked by `studio/tests/test_install.py`.
- [ ] A fresh install into a scratch repository, then an update, puts every new file in the manifest, and `node .studio/source/board/cli.mjs status --session s` there exits 2 with "no `.studio/board.json`". Checked by `test_install.py`.
- [ ] In the Studio source checkout, `node studio/board/cli.mjs status --session s` exits 2 with the same message. Checked by `test_install.py`.

**Out of scope:** the command; changing installer merge rules.

### 8. `board_command` — a person types `/board`, sees the table, approves writes, and can take a ready note to a draft PR built by /forge

- **Built by hand:** c5b1699 — the spec built this unit by hand as one change, outside /motora:forge.

**Built by hand, not through `/forge`, as one change** that adds `.claude/commands/board.md`, its
`SLASH_COMMANDS` entry and its checks, so the registration tests pass at every commit.

**Acceptance criteria:**
- [ ] `SLASH_COMMANDS` lists `board.md`, and a fresh install then an update into a scratch repository put it at `.claude/commands/board.md` and in the manifest. Checked by `studio/tests/test_install.py`.
- [ ] Install and update register a `PostToolUse` hook on `mcp__.*` in `.claude/settings.local.json` only while `.studio/board.json` exists (an update adds or removes it), running `.studio/source/board/capture.mjs`, keep the repository's own hooks, and restore the hook on an already-current install; `board.md` declares no hook of its own. Checked by `studio/tests/test_install.py`. **Amended 2026-12-07 (owner):** a hook in a command's frontmatter fires only in the turn that invoked the command (checked on Claude Code 2.1.337), and the owner approves and builds in ordinary messages, so the hook is installed instead. The text makes only calls the CLI printed, printing each request's region and reason first. Checked by `studio/board/tests/command.test.mjs`.
- [ ] The text puts these steps in order: `begin`, the status loop, the table first in the final message, `proposals`, a wait, `approve --writes`, and the `next` loop with one write per call that stops on exit 1 until the requested reads are made. Checked by ordered-substring tests in `command.test.mjs`.
- [ ] On "build N" the text orders `select`, `unit`, numbered questions or sizing written to `build-spec.md`, a wait, `approve --build`, `record`, the commit, `publish`; for a feature, `/spec`, a `gh pr edit` writing `spec-pr: <number>` into the draft body, and a stop, then on "resume N" `select`, the branch switch and merge, `forge-plan --approve`, `forge-plan`. Each `/forge` line is followed by a push and a verdict comment, and a non-zero `/forge` exit stops the sequence. Checked by `command.test.mjs`.
- [ ] The neutrality guard from `test_design_board.py` passes on `board.md` after removing one exact host-restriction sentence, defined once as a constant in that test, which must appear exactly once. No `mcp__<vendor>` tool name appears. The privacy scan from unit 6 covers `board.md`. Checked by new cases in `test_design_board.py`.
- [ ] The text states that with no config it reports no board and stops, that the build path makes no board write, and that a person marks the PR ready and merges it. Checked by `command.test.mjs`.

**Out of scope:** the migration and second-repository runs, recorded in
`specs/board-build-path-eval-results.md` under Verification.
