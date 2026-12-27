---
feature: One frame model — every piece of game work is a frame on a committed board
slug: frame-model
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: none
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, because every approved spec carries a `## Verification` section.
verification_due: 2027-01-24
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# One Frame Model — Architecture Spec

## In Plain Language

Today one piece of game work lives in several places: a board note tagged as ready to build, a spec, a
unit in that spec's Build Plan, `/motora:forge`'s local record of each build attempt, and a pull request.
Answering "where is this, who decided it, on what evidence?" means opening all of them, and the build
evidence is on one machine only.

This spec replaces them with one shape, the **frame**: a box drawn on the game's design board that can
hold smaller frames, so a feature holds its parts. Every frame has owners (one holds the intent, one
signs off), intent (what is drawn inside it), an optional spec, children, evidence, a conversation and
links, and is in one of six states. A parent's state is worked out from its children, never set by
hand. Approving a frame or sending it back is an owner's act, written down with who and when, and only a
person approves. Owners are seats (Design, Art), and the game says who sits in each. Work that needs no
build is handed in with a note and signed off the same way, and an open question holds a build until its
owner answers.

Once a frame is marked ready, what is drawn in it stays in it. Nothing in it can be edited, removed or
dragged to another frame, nothing joins it, and it stays inside the frame it sits in, until the person
who holds its intent opens a change. They end the change by sending it to be built or by saying it
needs no build. Before anyone has taken the frame, opening a change just takes it back to Draft. Studio
refuses any save that breaks this, whatever tool the drawing was edited in. Moving a frame around the
board is always free.

Nothing new holds the truth. The board is an Excalidraw drawing committed in the game repository. The
spec stays the spec, and its units appear as the smallest frames. `/motora:forge` commits a cleaned record
of each delivered build, and decisions are small committed files. State is computed from those files, so
every clean clone gives the same answer, from the terminal, with no account or service.

## Architecture at a Glance

```mermaid
flowchart TD
    subgraph GAME["Game repository (everything committed)"]
        DRAW[("Drawing<br/>frames, tree, owners, intent")]
        SPEC[("Spec<br/>frame: line + Build Plan units")]
        EVT[("Decision files<br/>one per event")]
        DEL[("Delivery records<br/>one per delivered attempt")]
    end

    subgraph STUDIO["Studio"]
        FORGE["motora forge<br/>inputs unchanged"] --> CHECK["final check, under forge's own lock:<br/>verify tree, test, publish"]
        READER["frames reader<br/>one commit, computed state"]
        CMDS["motora frames<br/>list · show · next · check"]
        WRITE["frame writers<br/>save · say · ready · take · handin · drop<br/>change · send · accept · decide · link"]
        BOARD["/motora:board · /motora:spec"]
    end

    TOOL["Any drawing tool or page<br/>that edits the board"]

    SPEC -->|criteria, as today| FORGE
    CHECK -->|one commit| DEL
    DRAW --> READER
    SPEC --> READER
    EVT --> READER
    DEL --> READER
    READER --> CMDS
    CMDS --> BOARD
    CMDS -->|--json| TOOL
    TOOL -->|a new drawing, or one decision| WRITE
    BOARD --> WRITE
    WRITE --> DRAW
    WRITE --> EVT
    BOARD -->|runs forge lines from next| FORGE
```

Four kinds of committed file hold everything. Only people change the drawing, and a save cannot change a
held frame (section 3). The spec names the drawn frame it plans, and its units show as leaves inside that
frame, read from the spec and never copied into the drawing. Forge's existing final check publishes the
delivery record. The reader joins the four at one commit. The terminal commands, `/motora:board`,
`/motora:spec` and any page someone builds on `--json` are all its clients.

## How It Works (Technical)

**Where it lives.** `motora frames` is a subcommand of `studio/run_phase.py`, in Python beside
`studio/forge.py`. The parser it needs for units (`studio/spec_rules.py`) and the check that publishes
deliveries (`studio/impl_loop.py`) are both Python, so one copy of each rule serves all of them.
`studio/board/config.mjs` learns the new adapter's name only so the older board steps can refuse it.
(2026-12-27: that file and the older board steps were removed; see [`remove-miro-board-path.md`](./remove-miro-board-path.md).)

**Terms.** An **address** names a frame: a drawn frame's is its Excalidraw element id, a unit leaf's is
`unit.<unit_id>`. A **seat** is a discipline a game declares, with the people who hold it; owners are
seats. A **twin** is an agent acting for a seat's holder. A delivery is **reviewable** when it has
committed code and a verified spec (1.4). A frame is **held** from the moment it is marked ready: what is
drawn in it cannot change until its intent owner opens a change (section 3).

### Section 1: What is stored

#### 1.1 The drawing

`.studio/board.json` declares `adapter: "scene"`, the drawing's path and the game's seats. It may also
carry `watch` (`tick` or `manual`) and `notify` (`slack` or `off`), for a tool that starts ready work or
sends messages. Studio checks their values and acts on neither. A frame is an Excalidraw `frame`
element; id and title are the element's id and name. Studio's data sits in `customData`:

```json
"customData": { "studio": { "v": 1, "parent": "<frame id or null>",
  "owners": { "intent": ["design"], "signoff": ["qa"] } } }
```

- **Nesting is an explicit pointer.** Excalidraw v0.18.0 skips frame-like elements when adding elements
  to a frame (`addElementsToFrame` in its `packages/excalidraw/frame.ts`), so the reader never infers the
  tree from position.
- **Owners are seats, and inherit** role by role from the nearest ancestor declaring that role.
  `owners` is a map, so roles can be added. The board declaration lists each seat's holders
  (`"seats": { "design": ["Ana"] }`, git `user.name` values); a holder acts for the seat, and changing
  holders is an ordinary commit to that file. An entry naming no declared seat owns nothing and gives a
  diagnostic.
- **Intent** is every live element in the frame, with bound text read once. Once the frame is held,
  its intent changes only under an open change (section 3). Frame ids match
  `[A-Za-z0-9_-]{1,64}`, as file boards required until 2026-12-27, when they were removed.
- No agent writes the drawing. It holds no state, spec pointer or link.

#### 1.2 The spec

The spec gains a frontmatter line `frame: <frame id>`; each undropped Build Plan unit becomes a leaf
`unit.<unit_id>` inside it (drawn ids cannot contain a dot). One spec per drawn frame: two naming one
frame give a diagnostic naming both, and their units stay `draft`.

#### 1.3 Decision files

One immutable file per event at `.studio/frames/<address>/<event id>.json`:

```json
{ "v": 1, "id": "<uuid>", "frame": "unit.wall", "at": "2026-12-15T01:02:03Z",
  "type": "approved", "text": "Plays right.", "re": null, "by": "Ben", "via": null,
  "authority": { "role": "signoff", "chain": [
    { "frame": "unit.wall", "owners": null }, { "frame": "G", "owners": null },
    { "frame": "F", "owners": ["qa"], "holders": ["Ben"] } ] },
  "on": "<attempt id, or parent digest>", "overrides": [] }
```

| Type | Who may write it | Effect on state |
|---|---|---|
| `ready` | intent owner or twin | a drawn frame becomes `ready` (section 3 says when it is refused); `mode` is `build` (the default) or `hand` |
| `taken` | intent owner or twin | names a `ready` event; the frame becomes `in_progress` |
| `handed_in` | intent owner or twin | requires `text`; the evidence of a frame with no build (section 3) |
| `dropped` | intent owner, in person | requires `text`; section 3 |
| `change_opened` | intent owner, in person | opens a change on a held frame, or takes back the mark of a Ready frame nobody has taken; section 3 |
| `approved` | sign-off owner, in person | section 2 |
| `sent_back` | sign-off owner or twin, limited by section 2 | section 2 |
| `change_sent`, `no_build` | intent owner, in person | ends an open change, sending it to be built or saying it needs no build; section 3 |
| `ruling` | either owner or twin | none |
| `question` | anyone; `authority` is null | holds the frame's steps until answered (section 4) |
| `answer` | anyone; an intent owner's carries `authority` | an intent owner's, in person, closes its question |
| `note`, `link` | anyone; `authority` is null | none, except that a `link` whose `re` names a sent change answers it (section 3) |

An event from a writer its row does not allow is refused when written and ignored when read.

`authority.chain` is the ownership path when the decision was made, from the frame to the one that
declared the role; its last entry names the owning seats and who held them then. `via` names the agent
runtime when a twin acts for `by`, filled from the variables forge already checks
(`starting_runtime` in `studio/run_phase_roles.py`). `at` is display only. `sent_back` requires `text`; a
`link` adds `kind` and `ref`.

- **Questions.** `re` ties an answer to its question. An answer written by an intent owner of the
  question's frame carries `authority`, built and checked like a decision's, so who held the seat then
  survives a handover and a squash. Such an answer with `via` null closes the question. Any other answer
  is kept and closes nothing.
- **Ready marks.** A `dropped` event lists in `drops` every `ready` event on the frame it saw, standing
  or not, or none if the frame was never marked; a `change_opened` lists in `drops` the marks it takes
  back. A mark *stands* unless a `dropped` or `change_opened` event lists it, and a `taken` event counts
  only while the mark it names stands.
- **Hand-ins.** A `handed_in` lists in `replaces` every hand-in on the frame it saw and that nothing had
  replaced. One that nothing replaces is *current*. It also lists in `answers` every sent change waiting
  on the frame that it saw.
- **Snapshots.** A `ready`, `approved`, `no_build` or `change_sent` event on a drawn frame carries a
  *snapshot* of it, as read at the commit the event extends: `intent`, each of the frame's own item ids with
  its text; `parent`, the frame it sits in or null; and `parts`, the ids of its drawn children. A
  `change_sent` or `no_build` also lists in `closes` the open changes it ends.
- **Baselines.** A `change_opened` that opens a change carries in `baseline` the snapshot the change starts
  from: the frame as it stands, or, when it reads changed while held (section 3), the recorded snapshot it
  is closest to. It is written once, so sending the change, or opening a later one, cannot move it.

#### 1.4 The delivery record

One immutable file per attempt forge reports as delivered, `.studio/deliveries/<unit_id>/<attempt>.json`,
named by the UUID the host already creates per run (`state.attempt` in `studio/forge_host.mjs`).

```json
{ "v": 1, "attempt": "<uuid>", "unit_id": "…", "title": "…", "spec": ".studio/specs/x.md or null",
  "branch": "…", "base_sha": "…", "delivered_sha": "<sha or null>", "replaces": ["<attempt id>"],
  "flagged": true, "gate_config_changed": false, "host_exit": 1, "final_version": "writer | editor | none",
  "notes": ["why the writer stopped, or what the editor left unresolved"],
  "tests": [ { "stage": "writer | editor | discarded_edit | restored", "tree": "<sha or null>",
               "command": "…", "host_passed": true, "counted_as_passed": true } ],
  "criteria": [ { "text": "…", "confirmed": false } ],
  "grades": [ { "criterion": "…", "verdict": "pass", "evidence": "…", "describes": "delivered | discarded_edit" } ],
  "check": { "clean": false, "problems": ["…"] } }
```

- **`delivered_sha` is null** when forge reports "delivered, flagged" but committed no code: the writer
  stopped short of the entry gate, so the host made no commit. The base commit never goes there. A writer
  that stopped on purpose has its work committed as `writer(stuck)`, so its record names that commit.
- **`spec` is set only for this repository's committed spec.** Forge accepts a spec from anywhere (an
  absolute `--spec` wins in `resolve_unit`, `studio/forge.py`), and unit ids are unique only per repository. At
  publication, `spec` is the repository-relative path P only if forge's resolved spec lies inside the
  worktree, P is tracked at `base_sha`, and the pinned parser run on P as committed at `base_sha` gives
  the same unit id and criteria forge was given. Otherwise it is null: a title-only run, another
  repository's spec, or an uncommitted spec edit. This runs before `replaces` is computed.
- **Reviewable** means `spec` and `delivered_sha` are both set. Only reviewable records can be decided
  on, replace a record, or be replaced; the rest stay visible as evidence.
- **`replaces`** lists every reviewable record for the unit that was in `HEAD` and not yet replaced; an
  unreviewable record lists none. Being data, it survives a squash merge.
- **Criteria are verbatim.** With `spec` set, `criteria[].text` and `grades[].criterion` are the parser's
  strings exactly as committed, literal paths included, since that text is already in the repository.
  Absolute paths and session ids are scrubbed from everything else kept: title, commands, test output,
  notes, grade evidence, check problems. With `spec` null the criteria are scrubbed too: they may come
  from another repository and are never matched.
- **`tests[].tree`** names the writer commit for the writer's test and the editor commit for a kept
  edit's; a discarded edit's has none. `confirmed` is the answer of forge's own rule
  (`unconfirmedCriteria` in `studio/forge_loop.mjs`) on delivered-tree grades, taken before scrubbing: for
  a criterion with an observe marker that rule needs the full path of a captured frame, which the record
  does not keep.
- **Captures stay local.** Frames, console logs and end state stay under the git directory, where forge
  puts them today. The record keeps the grade that rested on them.
- **Reviewer concerns** move into `notes`; the loose `reviewer-concerns/<unit>.md`, created exclusively
  and not exempt from the host's clean-tree test, is no longer written. The editor already leaves that
  file to the host, so its prompt does not change and its measured results still apply.
- **Retention:** records on merged branches stay; an abandoned branch's last as long as a ref does.

#### 1.5 Ignored folders

Studio's bridge template (`studio/docs/STUDIO_BRIDGE_TEMPLATE.md`) tells a repository to ignore `.studio/*`
and re-include the pin and the specs, so git would ignore every new file here. Commit-one-path (section 6)
writes to the index directly, so an ignore rule cannot lose an event or a record. The template also gains
lines re-including `.studio/board.json`, `.studio/frames/` and `.studio/deliveries/`, so a person's own
`git add` works too.

### Section 2: How a decision counts

**Basis.** A leaf decision names an attempt id; a decision on a handed-in frame names its one current
`handed_in` event id. A parent decision names a digest of its children's evidence: one line per counted
child of `address` (section 3 leaves a dropped frame out), tab, the basis its standing approval names,
newline; sorted by address bytes; UTF-8; SHA-256 in lower-case hex. A child that is a parent
contributes its own digest. An attempt id or a hand-in id is evidence and goes in. Approver names and
the ids of decision events stay out, so a second approval of the same evidence changes nothing. The
public format document carries a three-level test vector.

**Which decision stands.** Take the valid decisions on the current basis; remove each that another
lists in `overrides`. Nothing left → `delivered`, awaiting review; only approvals → `approved`; only
send-backs → `sent_back`; both → `delivered`, shown as a disagreement. Sets, not clocks or file order,
so every merge order agrees. The writer submits the basis it displayed and every standing decision it
replaces; the command refuses and prints the current view if either is stale.

**Who was allowed.** The reader uses only the event file, so every clone agrees after a squash: the
chain starts at the event's frame, only its last entry declares owners, `by` is one of the holders it
lists, and the role fits the type. The chain is checked against committed inputs twice: when written
(the command builds it from the drawing, spec and board declaration in the commit it extends; a caller
cannot supply one), and before merge (`motora frames check --base <ref>` rebuilds each new event's chain
from the parent of the commit that added it, including which frame the spec gave the unit to and who
held the seat; `/motora:board` runs it before every push). A handover, of a frame or of a seat, never
touches existing events.

**Twins.** A twin approves nothing. It may send back a unit leaf's delivery that forge did not flag, and
decides nothing else. Its send-back counts only while no person's approval stands on that delivery.
Whether one stands is worked out from people's decisions alone, so a twin's `overrides` never remove a
person's approval, and a person's approval written later sets the twin's send-back aside. A flagged
delivery needs a person, and so do a hand-in, whose only evidence is its text, and a parent digest, which
is the decision on the whole. A twin's decision outside this is refused when written and ignored when
read. A person can always decide; the record keeps the failed check result after they accept it.

**One act for the same evidence.** When the approval of a unit leaf leaves every counted child of its
frame approved, and the person approving holds the frame's sign-off, `decide` writes the frame's
approval as a second commit under the same lock, on the digest that results. While another child is
still open there is no digest, and when a decision already stands on that digest it is left to stand;
in both cases nothing more is written. If the second commit is refused the unit approval stands and the
frame reads `delivered`.

### Section 3: States

Six for a drawn frame: `draft`, `ready`, `in_progress`, `delivered`, `approved`, `sent_back`. A unit
leaf uses five and is never `in_progress`. `in_progress` says someone took the work, read from a
committed `taken` event or from unit leaves under the frame. A running build is still one machine's fact
and is never committed.

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> ready: intent owner marks ready, or the spec is approved
    ready --> in_progress: taken, or a spec gives the frame a unit
    ready --> draft: dropped, with a reason, or a change opened before anyone took it
    in_progress --> draft: dropped, with a reason
    in_progress --> delivered: handed in, or every unit approved
    ready --> delivered: a reviewable delivery is published
    delivered --> approved: sign-off owner approves
    delivered --> sent_back: sign-off owner sends back
    approved --> sent_back: explicit override
    sent_back --> approved: explicit override
    sent_back --> delivered: new reviewable delivery
    approved --> delivered: new reviewable delivery, or a child's evidence changes
    approved --> ready: criteria changed
    approved --> in_progress: a unit is added, or a child reopens
```

The rules below define the moves; the diagram shows the common ones.

**A unit leaf.** Keep the unit's reviewable records, then drop each one another kept record replaces;
the rest are *current*. Everything else stays visible, labelled "no code to review", "no spec from this
repository" or "replaced". First match wins:

1. More than one current → `delivered`, competing, not decidable. A build that sees both replaces both.
2. One current whose criteria equal the spec's → the rule in section 2.
3. Spec `approved` → `ready`; an older delivery shows as covering older criteria.
4. Otherwise `draft`, with the reason ("spec not approved", "shipped with no delivery record").

Criteria compare as a set of exact strings from forge's parser (`criteria_in` in `studio/spec_rules.py`),
outer edges trimmed as forge's grader does: `Game  Over` and `Game Over` differ; ticking or reordering
changes nothing. Because criteria are verbatim, an unchanged criterion holding a literal path still
matches, and editing the literal needs new evidence.

| What happened | Leaf |
|---|---|
| only a delivery with no code | stays `ready`, failed evidence shown |
| approved or sent back, then a delivery with no code | unchanged |
| reviewable delivery, then a title-only or other-repository run with the same id | unchanged |
| two reviewable deliveries from separate branches | `delivered`, competing |

An approval names the accepted revision; it does not notice a later revert.

**A drawn frame.** It is *dropped* when no mark stands and a `dropped` event lists every mark on it. Its
*counted children* are its unit leaves and its drawn children that are not dropped. First match wins:

1. Dropped → `draft`, shown with the reason. Its unit leaves stay visible and offer no step. It leaves
   its parent's count and digest until it is marked ready again.
2. No counted children and a hand-in → `delivered`, competing and not decidable, if more than one is
   current (a hand-in that sees both replaces both); otherwise the rule in section 2 on the current one.
3. No counted children → `in_progress` if a `taken` event counts; else `ready` if a mark stands; else
   `draft`.
4. Any counted child not approved → `sent_back` if any child is; else `in_progress` if it has a unit
   leaf or a hand-in, or any child is `in_progress`, `delivered` or `approved`; else `draft` if any
   child is; else `ready`. Each comes with a count per child state ("1 of 4 awaiting review").
5. Every counted child approved → section 2's rule on its own digest.

So a drafted spec with an open unit moves its frame forward to `in_progress`, never back to `draft`. A
frame that loses its last counted child reads by its own marks again, under rule 3. Three writer rules
keep this closed. `ready` is refused on a frame that has a counted child and is not dropped. `handed_in`
is refused on a frame with a counted child, and on one with no hand-in yet unless a `hand` mark was
taken. `dropped` is refused once the frame, or anything under it, has a hand-in or a reviewable
delivery; any other drawn frame can be dropped, marked or not. Two branches can leave standing marks
that disagree on `mode`; the mark with the lowest event id then gives the frame its mode.

**Held frames.** A drawn frame is *held* while a mark of its own stands or it reads `in_progress`,
`delivered`, `sent_back` or `approved`, unless a change is open on it. Every other frame is *free*: a
`draft` one, a dropped one, and a container that reads `ready` only because its parts do. A held frame
keeps what an intent snapshot records, which items it holds and their text, and also its parent and
which frames are its parts. None of its items can be added, removed, edited or moved to another frame,
no frame joins or leaves it, it gets no other parent, and neither it nor any part of it can be deleted.
Its position, size, style, title and owners stay free. `motora frames save` enforces this against the
drawing in the commit it extends, because a drawing tool may let anyone drag anything anywhere; a save
that changes a held frame is refused (section 6).

**Opening and ending a change.** A holder of the frame's intent seat, in person, writes `change_opened`
(`motora frames change`). On a frame that reads `ready` by rule 3, which nobody has taken, it lists the
standing marks and takes them back: the frame reads `draft` and is free, and nothing stays open. On any
other held frame it lists none and opens a change, which stays *open* until a `change_sent` or `no_build`
lists it in `closes`. Under an open change the frame keeps its state and its items can be edited and
saved. `change` is refused on a free frame, while a change is open and from a twin, so a twin never opens
a change; `send` and `accept` list every open change and are refused when none is open.

What a change altered is listed as each added, changed and removed item with its earlier text, each part
added or removed, and a new parent. The list runs from the change's own `baseline` to the drawing while the
change is open, and to the snapshot in its `change_sent` once it is sent. So a waiting change still shows
the work it asks for, and a later change shows only its own. The opening is its own
event type because a `ruling` has no effect and a twin may write one, a `question` is anyone's and holds
the build, and `change_sent` and `no_build` end a change with the intent it ends on, so none of them can
say that a change has begun. Kept only in a drawing tool until it is sent, an open change would be
invisible to a second person, a fresh clone and a build.

`no_build` holds the frame again on its new items. `change_sent` holds it again and leaves the change
*waiting* for its work. A frame read by rule 2 is done and handed in again. One read by rule 4 or 5 gets
`/motora:spec` to plan a unit for the changed items, and that command writes a `link` whose `re` names
the change. One read by rule 3 needs no step of its own: its spec handoff or hand-in reads the frame as
it now stands, and the spec handoff writes the same `link`. A sent change stops waiting when a hand-in
lists it in `answers`, when a `link` names it, or when a `no_build` records the same snapshot, which is how
a change that proves unnecessary is closed. Sending moves no state: an approved frame stays approved and
flagged until the change's work arrives, and a unit added for it reopens the frame as below.

**Work under a change.** While a change is open nothing new is built on the frame. `next` gives the frame
only "send the change, or say it needs no build", for its intent owner, gives its unit leaves only their
person steps, and leaves its drawn children their own. `take`, `handin` and an approval of the frame's
own evidence are refused on it. A build already running finishes: it runs in its own checkout from an
earlier commit and cannot see the change, so it delivers what it was given, and that delivery is reviewed
on its own criteria. A review of one of the frame's unit leaves or drawn children goes on, decided on its
own evidence. The frame's own review waits: its approval is refused while a change is open, since it
would record a half-made intent, and while a sent change waits, since its evidence came before the
change; a send-back is accepted at any time.

**Questions.** A question on a held frame is asked and answered without opening a change, since a
conversation is not drawn intent. If an answer means the drawing should change, the intent owner opens
a change.

**Parts.** A held frame holds its own items and which frames are its parts, not what is inside a part.
Each part is held by its own state, so a Draft part inside a held parent can still be edited, though it
cannot leave. A part can be marked ready while its parent is Draft and free. The part is then held, so
the parent cannot be deleted or lose it, while the parent's other items and parts stay free.

**Deleting and dropping.** A held frame cannot be deleted, and an open change does not allow it: a change
lets a frame's contents be edited, never the frame itself removed. A save that removes one is refused
like any other. Its work leaves the board through `dropped`, under the rules above, which leaves it
`draft` and free, so it can then be edited, marked ready again or deleted. A frame with a hand-in or a
reviewable delivery under it cannot be dropped, so it stays.

**What gets past the hold.** A drawing committed outside `save`, by hand in git or by a merge of two
branches, can still change a held frame. Only for this does the reader compare a drawing with what was
recorded; `save` prevents the rest. A held frame is checked when a standing mark or a standing
approval on its current basis carries a snapshot. Its items, parent and parts together must then equal one
snapshot: that of a standing mark, of a person's `approved`, or of a `change_sent` or `no_build` on it. One
with no change open that equals none of them reads *changed while held*: its state does not move, it lists
what differs from the closest snapshot (the fewest differences, ties to the lowest event id), `next` gives
its intent owner "open a change", and `frames check` fails naming it until a change is opened and ended. A
frame with nothing recorded, such as a container never marked and not yet approved, is held as it stands,
and so is one whose only mark carries no snapshot; `frames check` says nothing about either.

A held frame that is gone from the drawing cannot read anything, so `frames check` looks for it from the
other side. An address with no live frame, and not dropped, fails the check when it has a standing mark or a
hand-in, or when a spec with an undropped unit names it. Each of these holds a frame for as long as it
lasts, so a frame that was free to delete has none. An old approval is not such evidence: a container whose
parts all left under changes keeps its approval, reads `draft` and can be deleted. A container removed while
it was held shows through its parts instead: a held part whose parent is not a live frame fails the check,
and one given another parent reads changed while held. No change can bring a missing frame back; it is put
back from an earlier commit. Every other missing frame was deleted properly, and its events are orphans
(section 4).

**Reopening.** Moving a note, renaming, editing intent where the hold allows it, a second approval of the
same evidence or a no-code delivery changes no state. Adding, dropping or reparenting a child, marking a
dropped child ready again, changing criteria, a new hand-in or a new reviewable delivery recomputes the
parent. A reopened child takes every approved ancestor out of `approved`, to the state rule 4 gives it:
`sent_back` if the child was sent back, otherwise `in_progress`, or `draft` or `ready` when the child was
its only counted child and reads that way itself. A frame left with no counted child reads by rule
3. Once the child is approved on new evidence each ancestor's digest has changed, so that ancestor's
earlier approval no longer stands and its sign-off owner decides again. A child sent back and then
approved again on the same evidence restores the digest its ancestors approved, and their approvals
stand again. A parent sent back (all its children approved) has two routes: a child's sign-off owner
overrides that child's approval, or the intent owner adds a unit, or opens a change and adds a child
frame. A sent-back hand-in is
redone and handed in again. Siblings keep their approvals.

### Section 4: Reading and writing frames

`motora frames` needs no network or session. It resolves `HEAD` once, reads everything from that
commit, prints the commit id, and adds one line when uncommitted edits are being ignored. `--json`
serves other tools.

| Call | Result |
|---|---|
| `list` | ids, titles, parents, states, whether each is held, child counts, each In progress frame's age, and last the In progress frames quiet for more than a day |
| `show <address>` | intent items, owners and their source, spec, children, conversation, evidence, links, an open or waiting change with what it altered, diagnostics |
| `next [<address>]` | the next steps (below); with no address, for every root |
| `say`, `ready`, `take`, `handin`, `drop`, `change`, `send`, `accept`, `decide`, `link` / `save` | commit one event (`change` writes `change_opened`, `send` writes `change_sent`, `accept` writes `no_build`) / a new drawing, refused if it changes a held frame |
| `check [--base <ref>]` | fail if an event or delivery file was changed or removed since the base, a chain added since it is false, a held frame reads changed while held, or a held frame is missing |

**The base of a check.** The two history tests cover the commits after the merge base of `HEAD` and
`--base`. Without `--base`, that is the remote's default branch as last fetched (`origin/HEAD`, else
`origin/main`). The command fetches nothing, prints the commit it used, and refuses, asking for `--base`,
when neither exists.

**Age.** Time moves no state and no step. An In progress frame shows how long it has been In progress,
read from the events on it and under it (its unit leaves and every frame inside it): since the oldest
event written after its own newest `approved` event if it was ever approved, otherwise since the oldest
`taken` event that counts; with no such event it shows no age. It is *quiet* for the time since the
newest event of any type on it or under it. Both read events' `at`, so a wrong clock shows a wrong age
and changes nothing else. A delivery record and a spec edit carry no time and do not end a quiet spell;
the `link` the board command writes after building does. `--json` carries the two times rather than ages,
so it reads the same in every clone.

`next` follows the rule that produced the state: each row for a drawn frame names its section 3 rule,
and within one rule the first true row wins. An open question comes first on any frame that is not
dropped, then an open change, then a frame changed while held. A question holds its own frame and that
frame's unit leaves; drawn children keep their own steps.
In `--json` each step carries its kind, its frame, whether a person or an agent takes it, and the
id of what it waits on (a question's event id, a spec's path).

| Rule that applied | `next` prints |
|---|---|
| drawn, rule 1, dropped | "mark it ready", for the intent owner, and nothing for anything under it |
| any, with an open question on it or on the drawn frame that holds it | "answer it", for the intent owner, and nothing else for that frame and its unit leaves |
| drawn, a change open on it | "send the change, or say it needs no build", for the intent owner in person, and only their person steps for its unit leaves |
| drawn, changed while held | "open a change", for the intent owner in person, and each unapproved counted child's steps |
| drawn, rule 3, `draft` | "mark it ready", for the intent owner |
| drawn, rule 3, `ready` | "take it", for a twin or the intent owner |
| drawn, rule 3, `in_progress`, a spec names it | "this spec plans no open unit", for the intent owner |
| drawn, rule 3, `in_progress`, mode `build` | the `/motora:spec` handoff with frame id and title |
| drawn, rule 3, `in_progress`, mode `hand` | "do it, then hand it in", for whoever took it |
| drawn, rule 2, competing hand-ins | "hand it in again, replacing both", for the intent owner or twin |
| drawn, rule 2, a sent change waiting | "do it, then hand it in again", for the intent owner or twin |
| drawn, rule 2, awaiting review or disagreeing | "review", for its sign-off owner in person |
| drawn, rule 2, sent back | "redo it and hand it in again", for the intent owner or twin |
| drawn, rule 4 or 5, a sent change waiting | the `/motora:spec` handoff with the changed items, and under rule 4 each unapproved child's steps |
| drawn, rule 4 | each unapproved child's steps in tree order, nothing for the parent |
| drawn, rule 5, awaiting review or disagreeing | "review", for its sign-off owner in person |
| drawn, rule 5, its own send-back stands | the two routes in section 3 |
| leaf, spec draft | the spec approval step |
| leaf, any other `draft` | no command, with the reason |
| leaf `ready`, `sent_back` or competing, spec approved | `motora forge --spec <path> --unit <id>`, in plan order |
| same, spec shipped | no command, with the reason |
| leaf `delivered`, one current | "review", for its sign-off owner in person |
| either, `approved`, unchanged | nothing |

Generated lines never carry `--allow-draft`. A unit is its repo-unique id, so moving
a spec changes nothing; if two committed specs plan one id, both are named and no line printed. A
deleted frame's events are orphans; a redrawn frame gets a new id. One bad thing hides only itself: a
missing parent makes a root with a diagnostic, a cycle or duplicate id holds the affected frames at
`draft`, a malformed file is named and skipped.

**`/motora:board`** on a drawn board shows `frames list` and builds by following `frames next` from the
roots, doing only the steps marked for an agent. So a frame with an open question is left before anything
is written to it, and is picked up on a later run once the answer is in. The command writes `taken` on a
ready frame and then follows that frame's next step; an unspecced `build` frame goes to `/motora:spec`; a
merged spec still marked `draft` gets its approval commit first on the build branch, as `/motora:spec`
already asks; forge lines run in order and stop at the first non-zero exit; then `frames check`, push,
draft PR, `frames link`, and `frames check` and push again, so the pull request holds its own link. Given
one frame's address, `build <address>` follows `frames next <address>` in the same way, so a person can
build one frame. It takes only that frame and what is under it, and writes nothing when the address is
unknown or the frame has no step for an agent.
File and Miro boards keep today's path.
(2026-12-27: that path was removed; see [`remove-miro-board-path.md`](./remove-miro-board-path.md).)

**`/motora:spec`** reads through `frames list` and `frames show` and writes the `frame:` line. Planning
a frame with a sent change waiting, it writes a `link` whose `re` names that change.

### Section 5: Forge publishes its own record

Forge's arguments and criteria source do not change. Its loop record (`studio-forge.json` in the git
directory) already means "not finished" while `checked_at` is empty: the next launch is refused and told to
run the check (`open_loop_record` in `studio/impl_loop.py`), and an agent's push is denied
(`studio/command_guard.py`). Publication becomes part of that check, and the marker is cleared last.

1. **The host binds the marker to its attempt.** Right after creating its attempt UUID, while holding its
   lock, it writes that id into the loop record. Today the id gets there only with the editor's
   attestation, so a run whose editor never finished has none. The host builds as today; its saved attempt
   (`.studio/output/impl_loop/<unit>/attempt-<uuid>.json`) also keeps the title, criteria, spec path,
   commits and final tip. It releases its lock as today.
2. **`forge.py` runs the final check for every delivered attempt**, flagged ones included; today it exits
   first on a non-zero host code.
3. **`check_loop` takes the lock as today**, waiting a few seconds for a frame writer's brief hold when
   called as the final check. It loads the attempt named by the loop record's id, never by launch time,
   which is stored to the second.
4. **It verifies the tested tree before any test.** For a checkpointed delivery: the launch branch,
   `HEAD` at the delivered tip, and an index and working tree, untracked non-ignored files included,
   that match that tip outside the run-record folders. The gate tests working-tree changes and untracked
   files, so `HEAD` alone does not say what was tested. Then it runs its existing tests. A delivery with no
   `writer:` commit, whether it has no code or a stuck writer's, stops before any test as today
   (`_git_problems`). With no code, the writer's uncommitted files are left alone.
5. **It verifies the tree again**, after the tests, the pack checks, the fact check and the replay and
   immediately before publishing, with the same comparison. A gate that passes but changes a tracked file
   or leaves an unignored one has not shown that the delivered tip passes, so nothing is published.
6. **It commits only the record**, on the delivered tip (or the base, for no code), through the
   publisher's entry in section 6, with the subject `delivery: <unit_id>`.
7. **Then it clears or stamps the loop record.** `forge.py` prints restart instructions naming the
   published tip and returns a non-zero host code unchanged, otherwise the check's code.

**Refusal.** The branch must be at the tip the host left, or already hold that attempt's record; an
ancestor is not enough, or a revert on top would bring removed code back as current. If the tip moved
or a checkpointed delivery's tree differs, nothing is published and no clean result is recorded: the check
names `delivery-not-published` or `tested-tree-differs` with the files, stamps the loop record with that
problem, exits 1 unless the host already failed, and leaves the edits and the saved attempt alone.
Running the check again once tip and tree match publishes it.

| Process dies | What is left | Recovery |
|---|---|---|
| before the host reports a result | a local attempt, not a delivery | as today |
| after the result is saved, before the record commits | loop record unchecked, holding the attempt id | the check the next launch names loads that attempt by id, re-verifies branch, tip and tree, and publishes |
| after the commit, before the marker clears | the record in `HEAD` | with the marker still unchecked, the check finds the identical record for that id, adds nothing, and finishes the marker from its outcome |
| while holding the lock | a stale lock file | today's message, then check |

**A record commit must not look like a change to the unit.** Two existing checks read any commit after the
delivery as one, and both have to step over commits that touch only `.studio/frames/` and
`.studio/deliveries/`:

- **The replay on the base.** `find_unit_base` and `find_pin` in `studio/red_on_base.py` walk the unit's
  commits, and `find_pin` answers `history-ambiguous` at the first one that is not the unit's.
- **The editor's vouches.** `_attested_vouches` in `studio/impl_loop.py` drops every vouch once `HEAD` is not
  the delivered commit. Unchanged, checking a unit again after its record is published would refuse vouches
  the first check accepted.

Both folders join `RUN_RECORD_PREFIXES` in `studio/gate_routes.py`, so a record changes neither the suites a
unit is tested with nor what counts as an uncommitted change.

**Checking again.** When the loop record is stamped with problems and the attempt's record is already
published, the check runs its tests as today and updates only the loop record. The published record keeps
the result of the check that published it.

No recovery launches a role. Checking flagged work costs one more test run when code was committed, and
means a rework line is never refused as "never checked". Restart instructions test `HEAD` against the
stopped tip (`resumeRecipe` in `studio/forge_host.mjs`), so they refuse safely after a decision commit.
Publishing code is loaded before the build, so a unit that edits Studio cannot alter its own publication;
a replayed editor run never publishes.

### Section 6: Writing at the same time

Every commit goes through one operation, **commit one path**: build the commit from a temporary index
holding only that path, as forge's comment check already does; move the branch only if it still points
at the expected tip; refresh that path in the real index and working copy. It takes no lock. Two entries
call it:

- **Frame writers** (`save`, `say`, `ready`, `take`, `handin`, `drop`, `change`, `send`, `accept`,
  `decide`, `link`) use a locking wrapper: refuse if the loop record is unchecked, printing the check
  command; create `studio-forge.lock` exclusively or refuse naming the holder; under it, recheck the loop
  record, branch, tip, ownership and the basis or drawing the caller saw; commit; release.
- **Forge's publisher** calls it directly inside `check_loop`, under the lock that routine already holds,
  and skips the unchecked-marker refusal because clearing that marker is its job. No bypass flag, no
  lock handoff between processes.

A repeated event id with the same content returns the existing commit; different content is refused. A
drawing save names the version it was loaded from, and the committed, staged and working versions must
all match it or it refuses and leaves all three alone; a repeated save whose bytes are already committed
succeeds. A save that changes a held frame (section 3) is refused whole, naming each frame and item, and
commits nothing. Committing only the allowed edits would commit a drawing nobody drew.

**Builds in checkouts of their own.** A tool may run a build in a second checkout while people keep drawing
in the first, the **design checkout**. Neither checkout sees what the other has committed until the build
merges, so a frame could be edited while it is being built, or approved past a change nobody built. The
writers take the other checkouts as inputs:

- **A write in the design checkout** gets `--build <address>=<checkout>` once for every build that has not
  merged, not only for one: a save replaces the whole drawing, so it must respect them all. The address is
  the frame the build was started on. No commit says this. With container P and its ready part C, the same
  commits can belong to a build on P, which holds P, or on C alone, which leaves P free.
- **A write in a build checkout** gets `--design <checkout>`, naming the design checkout.

A build **covers** the frame it names and every drawn frame under it that is not `draft`, with their unit
leaves, as the build checkout's `HEAD` has them. Studio keeps no record of builds and never infers one from
a folder name; the calling tool says which are unmerged. Studio reads the `HEAD` of every checkout it is
given, works out each build's covered frames, holds all of them, and commits only in its own checkout. It
refuses the write, naming the input, when a checkout cannot be read, when its drawing lacks the address, or
when one build's frame is above, below or the same as another's. A person who runs a writer in a terminal
without these inputs gets the rules of one checkout; a change that this lets past is caught after the merge,
as a change still waiting or as "changed while held". Five rules follow:

- **Held.** A covered frame is held in the design checkout, whatever it reads there. `save` refuses a
  change to it, as section 3 says, unless a change is open on that frame. A save that edits frames of
  several builds is refused whole if any one of them is held.
- **Change.** `change` on a covered frame opens a change and takes no mark back, even when the design
  checkout still reads it `ready` and even when the build has not reached it. The build finishes on what
  it was given, and the change is waiting or open when the two meet.
- **Approve.** An approval of a frame's own evidence is refused while the design checkout has a change
  open or waiting on that frame. This holds for each approval `decide` would write: when a person
  approves a frame's last unit, the unit's approval is committed, the frame's is not, and the command
  says that the frame waits for its change.
- **Hand in.** A hand-in on a covered frame is refused while a change is open on it in the design
  checkout, and lists in `answers` the waiting ones it sees there.
- **Drop.** `drop` is refused on a covered frame, or one above or below it.

**Order.** The lock above covers one checkout, and forge can hold the build checkout's for a long time,
so no writer takes both. A writer given other checkouts reads the `HEAD` of each again just before it moves
its own branch, and before each of the two commits when an approval of the last unit would approve the
frame, and starts over if any moved. That leaves the moment between the last read and the move, so a tool
that writes to a design checkout and its builds runs those writes one at a time.

An agent in a build checkout passes no such input. A hand-in it writes lists no change it could not see,
so that change still waits after the merge.

`motora frames` pushes nothing. Two branches editing the drawing is an ordinary git conflict; the reader
validates the merged file.

### Section 7: Several representations become one

| Today | Becomes | Retired on drawn boards |
|---|---|---|
| note with ready tag | intent plus a `ready` event | the tag |
| spec | the same file, naming its frame | nothing |
| Build Plan unit | a leaf shown from the spec | the units ledger (`.studio/board-units.json`) |
| forge attempt record | a committed delivery record; undelivered attempts stay local | verdicts posted as PR comments |
| PR | an optional link | the marker status table |

File boards and Miro boards keep all of these as they are.
(2026-12-27: Studio's support for both was removed; see [`remove-miro-board-path.md`](./remove-miro-board-path.md).)

**Dependencies:** forge, the spec parser, the board commands and git. Excalidraw's file format is read as
JSON; no Excalidraw code is needed. Standard library only.

## Key Decisions

The owner approved these choices before this spec was written here, except the rows marked "New", which come
from reading today's forge and from this document's own review. Merging this spec approves those too.

| Decision | Rejected, and why |
|---|---|
| Drawing holds the tree; one immutable file per event | State in the scene: agent writes race browser saves. A `merge=union` log per frame: no order, no per-event tamper check. |
| Criteria stay in the Build Plan; leaves are read from the spec | Criteria in the leaf frame: two copies and a forge change. |
| Parent has its own sign-off once every child is approved; ordered roll-up before that | Lowest-ranked child: reached `delivered` with a child unreviewed. |
| Parent basis is a digest of child evidence | Digest of approval ids: a second approval would reopen it. |
| Sets plus explicit override | Latest `at` wins: a fast clock overrules a send-back. |
| Authority as of the decision, as a chain audited before merge | Today's owners: a handover rewrites history. A drawing blob id: cannot show which frame held a unit; lost on squash. |
| A twin approves nothing, and sends back only a unit delivery forge did not flag, counted only while no person's approval stands on it; intent edits never reopen | A twin approving a clean, unflagged build: a unit accepted with no person looking. Flagged-only exception; reopening on any intent change. A twin's send-back counting like a person's: it can override a person's approval it saw. |
| Read one commit; never commit `building` | Reading the working checkout: an unsaved edit looks shared. |
| One record per delivered attempt, with `replaces`; no-code recorded, not reviewable | One file per unit, overwritten: evidence lost on squash. |
| A record counts only with this repository's committed spec | Any spec path: another repository's spec under a colliding id replaces a real delivery. |
| Exact criteria, verbatim from the committed spec | Whitespace folding; scrubbing criteria and storing a digest. |
| Publish inside the existing final check, run for every delivery | After the host's exit code is returned: skipped for flagged work. A lock handoff, or a `publish-delivery` command whose ancestor rule republishes reverted code. |
| Attempt found by UUID; tree verified before a clean check | Launch time: per-second. `HEAD` alone: a local edit makes a failing checkpoint look clean. |
| Publisher's own entry under the held lock; writers acquire the lock | The general guard: refuses the unchecked marker or retakes the lock. Testing for a lock file: races a launch. |
| Work with no build is handed in, by an owner or a twin, and signed off by a person | Every frame ends in a build: design and art frames never reach `approved`, nor do their parents. |
| An open question holds the build, in every game | Blocking nothing, as an earlier draft had it: a wrong guess costs a build and a send-back. A per-game switch. |
| A frame is held from Ready on: its items, parent and parts change only under a change its intent owner opens in person and ends by sending it or saying it needs no build; `save` refuses anything else, and comparing the drawing with what was recorded is kept only for what gets past `save`. Sending moves no state, and the frame stays approved and flagged until the change's work arrives | Locked only at Approved: a frame In progress or awaiting review can still be scrambled, so the build and the review read a drawing that moved under them. Held always, items never leave their frame: a draft cannot be rearranged while it is still being worked out, and every move becomes a separate act. Showing an edit after approval with nothing held: it finds the mess afterwards and prevents none of it. Showing nothing: the approval silently covers a drawing it never saw. A twin sending the change unasked. Reopening on send: the frame reads In progress with nothing yet to build. |
| A sixth state, `in_progress`, from a `taken` event or a spec | `draft` while the spec is drafted: forward work reads as backward. `ready` until delivered: taken and untaken work look the same. |
| No time limit on `in_progress`; a frame shows its age, and `frames list` names those quiet for more than a day | A limit: a state moved by a clock, which no two machines need agree on. Showing nothing: a build that has sat for days looks like one taken today. |
| A dropped frame keeps its reason and leaves its parent | Deleting the frame: the reason is lost. Still counting it: the parent can never be approved. |
| A reopened child reopens its ancestors, which are signed again on new evidence only; a child approved again on the same evidence gives them back their approvals | The parent keeping its approval with a flag: it covers a whole that changed. Signing again after every send-back: a second signature on evidence already signed. |
| A person approving the last unit approves the frame | Two approvals of the same evidence every time. |
| A running build finishes when its frame is changed; the frame's approval waits for the change | Stopping the build: a small edit discards nearly finished work. Approving under a change: Approved covers a drawing nobody built. |
| A held frame is dropped, not deleted; a part can be held inside a Draft parent; an answer is not a change | Deleting under a change: the reason is lost and events are orphaned. Holding the whole subtree: no part is built until its parent is settled. A change per answer: a quick answer becomes a process. |
| A save is refused whole; frames already past Ready get no exemption | Saving the allowed part: a drawing nobody drew. Leaving old frames free: the hold would skip the frames that carry work. |
| Of two marks that disagree on `mode`, the lowest event id wins; a frame that loses its last counted child reads by its own marks | Stopping until a person chooses: a rare case gets a step of its own. |
| Two roles, held by seats | A discipline as a third role. Owners as names: a twin has no discipline, and a second person means re-owning frame by frame. |
| One build at a time over any frame, and writers read the other checkout before writing | Two builds over one frame: forge's lock is per checkout, so the same unit is built twice. Checking one checkout only: a frame is approved past a change nobody built. |
| New: a change carries the snapshot it started from | Listing a change against the closest recorded snapshot, as first approved: sending records the new drawing, which is then the closest, so the list goes empty just when the work must be planned. |
| New: a snapshot holds the parent and parts, and the check looks for missing held frames | Items only, as first approved: a held frame moved or deleted by hand in git passes the check. |
| New: `motora frames` is Python, beside forge | Node, beside the older board tool: a second copy of the unit parser, and the final check calling out to publish. |
| New: a record commit is stepped over by the replay and by the vouch check | Publishing outside the branch: a clean clone has no evidence. Leaving them: a second check refuses a unit the first one accepted. |
| New: writers commit past ignore rules, and the bridge template re-includes the folders | Refusing until the ignore rule is fixed: every repository on today's recipe is stopped at its first event. |
| New: a published record keeps its first check result | Rewriting it on a later check: the file is no longer immutable, and two clones can disagree. |
| New: `confirmed` is kept, capture paths are not | Storing the paths: they name a folder on one person's machine. |

## Non-Goals / Cut Scope

- **Drawing:** a drawing page or editor, live co-editing, merging drawings, agent writes to the drawing.
- **Automation:** starting work on a schedule, sending messages, making or pushing build checkouts. Studio
  carries the switches and prints the next steps; another tool may act on them.
- **Trust:** identity or permission enforcement, signatures.
- **Board:** moving an existing file or Miro board to this model; any change to how those two work.
  (2026-12-27: Studio's support for both was removed; see [`remove-miro-board-path.md`](./remove-miro-board-path.md).)
- **Evidence:** recorded frames, console and end state in the record, playable builds, importing old
  attempts, evidence from deleted branches, noticing that approved code was later reverted.
- **State:** a committed "building" state, a per-game choice of whether questions block, a time limit on
  `in_progress`, any GitHub read.

## Risks & Open Questions

- **Studio ships nothing that draws nested frames.** Plain Excalidraw draws the frames, but it cannot set a
  frame's parent or owners. Until a tool does, those go into the drawing file's `customData` by hand or by
  script, and a frame with no owner cannot be marked ready.
- **Sections 5 and 6 have had no contrarian review in this form.** An earlier form was rejected on how forge
  publishes its record. The fixes are folded in here and have not been reviewed since. Unit 3's first build
  is where they are tested.
- **The rules on held frames, changes and hand-ins have had no debate.** Unit 4's table-driven tests are
  their first check in this repository.
- **Unit 4 is much the largest.** Its state rules depend on each other, so a part of them would give wrong
  states. Expect more than one attempt.
- **What gets past `save` is only reported.** A hand edit in git or a merge of two branches can still
  change a held frame; `frames check` fails on it, and its intent owner opens and ends a change. A
  container never marked has nothing recorded until it is approved, so such an edit to it is not seen,
  and neither is one that puts a frame back exactly as an earlier record had it. A container removed by hand
  while a change is open on its part does not fail the check; that change lists the part's new parent.
- **An open change holds the frame's builds.** Left open, nothing new starts on the frame and nothing
  times it out; after a day with no event it is on the quiet list.
- **Every unit waits on a person.** A twin approves nothing, so a frame of eight units needs eight
  approvals by a person. The quiet list is how a waiting review gets seen.
- **`in_progress` can outlive whoever took it.** A `taken` event stays after its process dies; only a
  delivery, a hand-in or a drop moves the frame, and nothing times it out. Its age shows, and a day with
  no event puts it on the quiet list. The age reads the writer's clock, and a forge run outside the
  board command writes no event, so such a frame can read quiet while its units land.
- **Anyone's question holds a build.** Under local trust a stray question stalls a frame until its intent
  owner answers in person, and Studio tells nobody.
- **A hand-in's only evidence is its text.** Sign-off rests on the person looking.
- **Tree verification can leave an attempt unpublished.** Tests that change a tracked file or leave
  unignored ones, or edits made during crash recovery, give `tested-tree-differs`. The marker is stamped,
  so the next launch is not blocked, but the attempt stays local-only until someone tidies the tree and
  re-runs the check.
- **An uncommitted spec edit makes a build unreviewable.** Intended, but it will surprise someone who
  tweaks a criterion and builds without committing.
- **Scrubbing is lossy for display.** Evidence or output quoting a path shows a placeholder; matching is
  unaffected. How authored test literals should display is open.
- **Local trust.** A fabricated authority chain merged past a failing `frames check` is not stopped;
  that needs signatures. Rebasing across a handover fails the check; the message says to merge main in.
- **Excalidraw can change its format.** The nesting rule was read from v0.18.0.

## Verification

- **Pass criterion.** This feature works if and only if a person who did not do the work, given only a clean
  clone of a game repository and Studio, correctly says from `motora frames` alone, for three frames (one
  approved, one sent back and one ready), what state each is in, who decided it and on what evidence; and
  `/motora:board build` then takes the ready one to a delivered unit, whose record a second clean clone shows
  after the branch is squash merged. Neither person opens GitHub, except to merge.
- **Baseline.** The same three questions in the same repository, pinned to the last release without
  `motora frames`. The evidence for a build is in ignored files on the machine that built it and the
  decisions are in pull request comments, so a clean clone cannot answer.
- **Where the evidence goes.** `specs/frame-model-eval-results.md`, created from the skeleton when this
  spec is approved.
- **Stop condition.** While that file still says `FILL_ME`, nobody may call this feature working and this
  spec stays `status: approved`. Once it is filled in, `/motora:sprint-review` flips it to `shipped`
  with the human.

## Build Plan

Five units in dependency order. None changes forge's inputs, and no criterion needs a checkout outside this
repository: tests build any second repository or checkout as a temporary fixture.

### 1. `frame_scene_reader` — list, open and safely save a drawn board from the terminal

Depends on nothing. Adds the scene adapter, the committed-state reader, `frames list`,
`show` and `save`, and commit-one-path with its locking wrapper (section 6).

**Acceptance criteria:**
- [ ] On a fixture drawing, `list` returns every live frame with its parent, title and child count, and `show` returns inherited owner seats with their holders and intent items with stable ids and bound text once, whether or not the frame is ready.
- [ ] A missing parent, a cycle, a duplicate id and a deleted frame each produce the documented result while other frames stay readable.
- [ ] All output comes from one commit: uncommitted edits to the drawing or board declaration change nothing except a one-line notice.
- [ ] `save` commits only the drawing and returns its commit and blob, keeps unrelated staged work, and refuses a stale version, a switched branch, a moved tip, a held lock and an unchecked forge run.
- [ ] A drawing that differs only in its staged version makes `save` refuse with all three versions unchanged, and repeating a save whose bytes are already committed succeeds without a new commit.
- [ ] The board declaration accepts the scene adapter with only a board path, the older board steps refuse it with one line naming `motora frames`, and existing file and Miro board tests still pass.
- [ ] An owner entry naming an undeclared seat owns nothing and gives a diagnostic, and changing a seat's holders changes who `show` names without touching the drawing.
- [ ] The board declaration accepts `watch` and `notify` with their documented values, refuses any other value by name, and no `frames` command does anything different because of them.
- [ ] In a repository that ignores `.studio/*`, a save still commits the drawing wherever its declared path is, and the bridge template's ignore lines re-include the board declaration and both record folders.

**Out of scope:** specs, events, state, any editor dependency.

### 2. `frame_event_log` — hold a frame's conversation and mark it ready from the terminal

Depends on 1. Drawn frames only; unit leaves arrive in unit 4.

**Acceptance criteria:**
- [ ] `say`, `ready`, `take`, `handin`, `drop`, `change`, `send`, `accept` and `link` each commit exactly one new event file and keep other staged work.
- [ ] `show` prints the conversation with who, role, agent runtime and time, places each answer under its question, and lists open questions; a question closes only on an in-person answer from a holder of the intent seat, and stays closed after the seat changes hands and the branch is squash merged in a fresh clone.
- [ ] `ready` is accepted from a holder of the intent seat or their twin, refused from anyone else, and stores the ownership path from the frame to the one that declared the owner, with the seat and its holders.
- [ ] `handin` and `drop` are refused without text; `drop`, `change`, `send` and `accept` are refused from a twin; `drop` is refused once the frame has a hand-in; `take` is refused unless it names a standing `ready` event, and a `taken` event stops counting when its mark is dropped.
- [ ] `ready` records the frame's items, parent and parts; `change` on a taken frame records the same three as its baseline; `change` on a frame whose mark stands and nobody has taken takes the mark back, after which `take` naming it is refused; `send` and `accept` list every open change in `closes` and are refused when none is open.
- [ ] A `ready` event still counts after a later handover of the frame or of the seat and a squash merge in a fresh clone, and one whose path does not start at its frame or end at its author never counts.
- [ ] `check` without `--base` uses the merge base with the last-fetched default branch and prints it, and refuses, asking for `--base`, in a repository with no remote.
- [ ] `check` fails when an event file is edited or removed against a base, or when an added event's path differs from the drawing in the commit before it.
- [ ] In a repository that ignores `.studio/*` with only the pin and the specs re-included, every writer's event is in `HEAD` and in a fresh clone.
- [ ] Repeating an event id with the same content adds no commit and different content is refused, and a write racing a held lock or moved tip leaves no file behind.

**Out of scope:** sign-off, state, identity enforcement.

### 3. `forge_delivery_record` — every delivered build leaves readable evidence in git

Depends on commit-one-path from 1; needs no board. Forge's arguments and criteria
source are unchanged. Implements sections 1.4 and 5 and the publisher's entry in section 6.

**Acceptance criteria:**
- [ ] Through `motora forge` with stand-in roles, clean, flagged, gate-changed and no-code deliveries each add one commit holding only the record, with today's exit codes; the no-code record has a null revision and leaves the writer's files untouched, and an undelivered attempt adds nothing.
- [ ] After a flagged delivery with committed code and editor concerns, the final check publishes the record under the lock it already holds and the same forge line launches again without a manual check or cleanup; the restart instructions work from the published tip and refuse safely after a later decision commit; record-only commits do not change the new-tests-fail-on-base result.
- [ ] A unit whose replay rests on an accepted editor vouch gives the same vouch result when it is checked again after its record is published, and still refuses the vouch when any commit after the delivery touches a file outside the two record folders.
- [ ] Checking a published delivery again after its problem is fixed updates the loop record and leaves the published record's bytes unchanged.
- [ ] Killing the process after the result is saved, during the check, and after the record commits each ends, after the existing check command, with exactly one record and no role launched; two launches in the same second each recover and publish their own attempt id.
- [ ] A gate that passes but edits a tracked file, and one that passes but leaves an unignored new file, each publish nothing and give `tested-tree-differs` naming the file, although the tree matched before the tests ran.
- [ ] If the branch moved, the delivered code was reverted, or a tracked edit or untracked file differs from the delivered tip, nothing is published and no clean result is recorded, the cause is named, the edits and saved attempt are kept, and checking again once the tree matches publishes the record.
- [ ] A criterion containing a literal absolute path is stored byte-for-byte as committed, while no absolute path or session id survives in commands, test output, notes, grade evidence or check problems; kept-edit, reverted-edit and stuck-writer fixtures name the tree behind each test or say it is unknown, and a discarded edit's grade never confirms a criterion; a passing criterion that rests on a captured frame reads `confirmed` while the record holds no path to that frame.
- [ ] A record names its spec only when forge's spec is this repository's file committed at the base with the same unit criteria; a run given a second temporary repository's spec, or an uncommitted spec edit, records a null spec and lists nothing in `replaces`; a redelivery lists the reviewable records it replaces, and every record reads the same after a squash merge.

**Out of scope:** recorded frames, console, end state, playable builds, importing old attempts.

### 4. `frame_state_rollup` — see every frame's state, and approve or send back real evidence

Depends on 1, 2 and 3. Adds derived leaves, state, `decide`, `next` and the hold on `save`.

**Acceptance criteria:**
- [ ] A spec naming a frame yields one leaf per undropped unit; moving the spec file changes nothing, and two specs on one frame or one id in two specs give the documented result.
- [ ] Table-driven tests cover every leaf rule, including no-code, title-only, other-repository and competing deliveries, an unchanged criterion holding a literal path that stays reviewable while an edit to that literal needs new evidence, a criterion changed only by a space inside a quoted string, every pair of the six child states, the empty set and the published three-level digest vector.
- [ ] A delivery built from another repository's spec under a colliding unit id leaves the game's existing approval or send-back unchanged after a squash merge in a fresh clone.
- [ ] Concurrent opposite decisions show as a disagreement under both merge orders and with skewed clocks until one decision overrides both, and a stale basis or an unlisted standing decision is refused.
- [ ] A unit approval counts after a handover, a move of its spec to another frame and a squash merge in a fresh clone; a claim through a frame that did not hold the unit is refused when written and failed by `check` when hand-written; a twin's approval of any delivery, clean and unflagged included, is refused when written and ignored when read, and a twin's send-back counts on an unflagged delivery and not on a flagged one; a twin's send-back never moves a unit out of a person's standing approval, whether it lists that approval in `overrides` or was written beside it, and is refused when written once a person's approval stands.
- [ ] `next` prints the documented step for every row of its table on a three-level fixture, including an inherited send-back, a parent's own send-back through rework to approval, and no forge line for a draft, shipped or dropped unit.
- [ ] A frame reads `in_progress` from a `taken` event or from a unit leaf under it and does not return to `draft` when its spec is drafted; a spec whose every unit is dropped leaves the frame's state to its marks.
- [ ] A dropped frame reads `draft` with its reason, leaves its parent's count and digest, and its undelivered units get no forge line; a frame specced without a ready mark can be dropped; marking a dropped frame ready again restores its units; a parent whose every part is dropped can be marked ready itself; `drop` is refused once a unit has a reviewable delivery.
- [ ] A hand-in makes its frame `delivered` and enters its parent's digest by its id; a twin's decision on it is refused when written and ignored when read; a second hand-in replaces the first and needs a new decision; two hand-ins from separate branches read `delivered`, competing, under both merge orders until one hand-in replaces both; a sent-back hand-in keeps its text and gets the redo step.
- [ ] Two ready marks with different modes from separate branches give the frame one mode, that of the mark with the lowest event id, under both merge orders.
- [ ] A dropped frame with a live drawn child can be marked ready again; `drop` is refused on a frame with a hand-in or a reviewable delivery anywhere under it; a `no_build`, `change_sent` or `dropped` event written by a twin is ignored when read; a twin's decision on a parent digest is refused when written and ignored when read.
- [ ] A drawn child added inside an approved frame, one with a hand-in included, takes that frame and its approved ancestors to `in_progress` and never to `draft`; a container whose every part is dropped can itself be dropped; `handin` is refused on a frame with a unit leaf or an untaken or `build` mark.
- [ ] A save that adds, removes, edits or moves out an item of a frame that is marked ready, In progress, awaiting review, Sent back or Approved, moves an item or a frame into it, gives it another parent, or deletes it, one of its parts or the parent of a held frame, is refused whole with each frame and item named and the drawing unchanged; a save that only moves or resizes such a frame, or that changes a Draft frame, a dropped frame or a container that reads Ready only through its parts, commits.
- [ ] `change` on a frame marked ready that nobody has taken leaves it Draft and free, and a frame dropped, marked again and taken back this way reads Draft, not dropped; on any later state `change` opens a change under which the frame keeps its state and a save of its items commits, until `send` or `accept` ends it; `change` on a free frame, with a change open, or from a twin is refused.
- [ ] With a change open on an approved frame or one with a hand-in, a save that deletes the frame is refused and its evidence stays, while a save that edits its items is accepted.
- [ ] With `--build` naming a second checkout where a build has taken the frame: on a frame the design checkout reads `ready`, `change` opens a change and withdraws no mark; `save` refuses an edit to it with no change open; `drop` is refused. In the build checkout with `--design`, `decide` refuses the frame's own approval while the design checkout has a change open or waiting, and approving its last unit commits the unit's approval alone and says why. No writer commits in a checkout named by an input.
- [ ] With two checkouts at the same commit, before the build has written anything, and a container P holding a ready part C: `--build P=<checkout>` makes `save` refuse an edit to P and to C, and `--build C=<checkout>` refuses the edit to C and accepts the one to P; with no input the one-checkout rules apply; an unreadable checkout, an address its drawing lacks, and P and C both named are refused.
- [ ] With builds on P and on Q, containers beside each other that the design checkout reads as free, and a change open on P only: one save editing both is refused whole, naming Q, and commits nothing; the same save editing only P is accepted; and a change to either build's `HEAD` while the save is checked makes it start over.
- [ ] A change committed in the design checkout after an approval given `--design` has read it, and before the approval commits, makes the approval start over and be refused, both for a direct approval of the frame and for the one that follows from its last unit, whose unit approval stands.
- [ ] A hand-in lists in `answers` the waiting changes it saw; one written where the change could not be seen leaves it waiting after the two branches merge.
- [ ] While a change is open, `take`, `handin` and an approval of the frame's own evidence are refused, `next` gives the frame only the send-or-no-build step and its unit leaves only their person steps, and a review of one of those unit leaves is accepted; after `send`, an approval of the frame's own evidence is refused and a send-back accepted until a new hand-in that lists the change in `answers`, a `link` naming the change or a `no_build` with the same items, parent and parts answers it.
- [ ] An approved frame with a change open or sent keeps its state and lists each added, changed and removed item with its earlier text in a fresh clone after a squash merge, the same under both merge orders; `accept` ends the change, and a later change lists only what it altered; after `send` the frame gets the spec handoff with the changed items, or the hand-in step, and its state moves only when the unit or hand-in arrives.
- [ ] A question on a held frame is asked and answered with no change open; a part marked ready inside a Draft parent is held while the parent's other items still save, and the parent can then be neither deleted nor lose that part; a held frame cannot be deleted, and once dropped it can.
- [ ] A drawing committed outside `save` that changes a held frame with no change open makes it read changed while held, listing what differs from the closest recorded snapshot, gives its intent owner "open a change", and makes `check` fail naming it, and opening and ending a change clears all three; a frame whose only mark carries no intent is held as its items stand, and neither `show` nor `check` reports it.
- [ ] Right after `send`, the waiting change lists every item, part and parent it altered with the earlier text, for the first change on a frame and for a later one after an accepted change, and the spec handoff carries that list; two changes waiting at once each list their own.
- [ ] A held frame given another parent, or gaining or losing a part, in a commit made outside `save` reads changed while held with that difference named, and `check` fails, also after a squash merge in a fresh clone. A held frame deleted that way makes `check` fail naming it when a mark, a hand-in or a spec held it, and a held container with none of these makes `check` fail naming each held part left behind; putting the frame back clears the failure. Deleting a Draft frame, a dropped one (its spec still naming it included), or one whose mark was taken back does not fail, and neither does deleting, through `save`, an approved container whose last part was moved elsewhere under changes that have ended.
- [ ] A unit added for a change takes the frame and every approved ancestor to `in_progress`, and each ancestor needs a new decision once the unit is approved; a child sent back and approved again on the same evidence restores its ancestors' approvals.
- [ ] For a frame with an open question and for its unit leaves, `next` prints only the answer step; a twin's answer does not clear it and an intent owner's does.
- [ ] An approval that leaves every counted child of a frame approved, by a holder of that frame's sign-off, leaves both approved in two commits, including when the frame also holds drawn children; while another child is open it writes one commit, and so it does when the approver does not hold the frame's sign-off, leaving the frame `delivered`.
- [ ] `next --json` with no address returns every root's steps, each with its kind, frame, person or agent, and the id it waits on; every review step is a person's, so a fixture whose open steps are all reviews has no agent step.
- [ ] `list` shows each In progress frame's age and then those with no event for more than a day, by the rule in section 4, including a frame reopened after approval and one with no counting `taken` event; moving the clock changes no state and no step, and `--json` carries times, not ages.

**Out of scope:** any GitHub read, a time limit on `in_progress`.

### 5. `frame_board_commands` — take a ready frame to a built unit with the existing commands

Depends on 4.

**Acceptance criteria:**
- [ ] On a drawn board, the board command shows `frames list`, writes `taken` on a ready frame and hands a `build` frame with no spec to `/motora:spec` with its id and intent, while a container awaiting child review gets the review step, checked by the command-text tests.
- [ ] A frame with an open question gets no `taken` event, no spec handoff and no forge line, the run carries on with the next frame, and a later run picks the frame up once the answer is in.
- [ ] A container that reads `ready` only because its parts do is never taken itself; its ready parts are.
- [ ] `build <address>` on a board with two ready frames takes only the named frame and what is under it and leaves the other untaken, and an unknown address or a frame with no step for an agent writes nothing and says why.
- [ ] A merged spec still marked draft is approved as the first commit on the build branch, and an unmerged one stops with its approval step.
- [ ] In an end-to-end fixture with stand-in roles, units run in plan order, stop at the first non-zero forge exit with its record committed, and `frames check` runs before every push; after the draft pull request is opened, the `link` event is pushed too, so a fresh clone of the branch holds it.
- [ ] The spec command reads through `frames list` then `frames show`, and the spec checker accepts specs with and without a `frame:` line.
- [ ] The spec command, planning a frame with a sent change waiting, writes a `link` naming that change, and a board run reaching a frame with a change open writes nothing to it and runs no forge line under it, checked by the command-text tests.
- [ ] File boards, Miro boards and specs with no frame behave as before.

**Out of scope:** the document mirror on drawn boards; starting the command on a schedule.
