# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Offloaded References

| Read when | Doc |
|---|---|
| Running or changing a phase debate | `studio/docs/CLAUDE_CODE_USAGE.md` |
| Running or changing `/motora:forge` | `studio/docs/IMPLEMENTATION_LOOP_SPEC.md` |
| Using a CLI subcommand other than the tests | `studio/docs/API.md` |
| Adding or changing a module or config file | `studio/docs/ARCHITECTURE.md` |

## Coding Principles

Behavioral guidelines to reduce common LLM coding mistakes. These apply to ALL work in this repository, not just Studio runs.

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

### 1. Think Before Coding

**Don't assume silently. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly, then keep going. Naming an assumption is not a reason to stop.
- If two readings would produce genuinely different work, ask. If one is clearly likelier, take it and say which you took.
- If a simpler approach exists, say so. Push back when warranted.
- Stop and ask only when proceeding would be unsafe, or would waste the work if the guess turns out wrong. Otherwise: pick, say what you picked, and finish the task.

### 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you wrote 200 lines of machinery for a 50-line problem, cut it down, but remove *concepts*, not characters. Aim for fewer moving parts, never the same logic squeezed into denser code (that's what "Write Code for Humans" guards).

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify. Overcomplicated means too many moving parts, not too many characters.

### 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it, don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

### 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

When you are corrected, fix the mistake and write its rule in a tracked file. If the rule was already written there and nothing enforces it, the correction is a repeat: encode it as a check (a test, a lint rule, a hook) in the same change, not a memory note or another written rule. A check catches the next slip by itself; a note only works if someone reads it at the right moment.

### 5. Git & PR Etiquette

**Draft means the work is still moving — not "I haven't said it's done yet."**

Open a PR as a **draft** when you intend to keep pushing to it. That guards two real failure modes: a half-finished branch getting merged by mistake, and a reviewer spending attention on a target that's still changing. When the unit is complete and its tests pass, open it **ready for review** — or flip it the moment it gets there. A finished PR sitting in draft buys nothing and costs the reviewer a round trip.

Draft is a signal about the state of the work, not a ceremony every PR passes through. Re-check the call on every push: if you thought a branch was finished and then pushed to it again, it goes back to draft.

**Every pull request targets the main branch.** Never open one into another pull request's branch. A fix to code on an open pull request is a **commit on that pull request's branch**, not a second pull request aimed at it. Stacked pull requests are only for when a human asks for them by name — otherwise the moment the base branch merges or closes, the work stacked on top is orphaned, and that has already happened here.

**A pull request does not name another pull request.** It stands on what is in the branch it merges into, so its title, body and commits describe this change alone. A mention of another pull request goes stale as soon as that one merges or closes. Keep one only when this change cannot be understood without it, which should almost never happen.

**A pull request that changes what a person sees shows it.** Put a picture of the same view before the change and one after it in the description, so the reviewer can check it at a glance without checking out or running anything. That covers a screen, a rendered frame, a web page and a document's pictures. Commit the pictures to a `records/pr-screenshots` branch, never to the pull request's own branch, and embed each by its commit: `![before](https://github.com/<owner>/<repo>/raw/<commit>/<path>)`. The link also works in a private repository, for anyone who can read it.

**One pull request per feature, not per commit-sized piece.** A pull request should carry a complete MVI unit — something usable on its own — and when a spec's units only make sense together, one pull request carries the whole spec. Splitting a feature across several pull requests makes a reviewer judge half a thing, and it strands the later halves when the earlier ones merge.

**"The PR got rejected" means a review comment, not a GitHub state.**

The loop here is: an agent builds the work and opens a pull request; an agentic reviewer reads the diff and leaves a comment whose verdict is **APPROVED** or **REJECTED**, with its reasoning split into **Must fix** and **Consider**; an agentic responder addresses what it can and pushes to the same branch; a human merges. GitHub has no "rejected" state — the verdict lives in the comment text, so read the comments, not the PR's review status.

Two things follow. A rejection is answered **on that pull request**, never by opening a fresh one: push to the same branch and the reviewer looks again. And **Must fix is blocking while Consider is a judgment call** — a responder may decline a Consider back to the human with its reasoning, and an APPROVED review can still carry Considers worth acting on.

Mind the word collision. Studio's contrarian also ends with `VERDICT: APPROVED` or `VERDICT: REJECTED`, but that one judges a *debate* and lives in a run directory under `output/`. A verdict in a pull request comment judges code. Same words, different subject.

**Merging is the human's step.** An approved pull request waits for a person. An agent does not merge its own work, or anyone else's, unless it is asked to. Before an agent tells a person a pull request is ready to merge, it reads the latest verdict and checks that it reviewed the branch's current commit: a push after an approval, or after a rejection the push answers, leaves the pull request waiting for the reviewer's next look.

### 6. Write for Humans

**Your docs, your code, and your updates are all read by a person. Write for that person.**

**Docs, commit messages, PR descriptions.**
- Use plain language. If a term of art is unavoidable, define it the first time or pick a simpler word.
- Cut the tells of machine-written prose: inflated phrasing, filler, hedging, and padding add length without adding meaning.
- Say what a thing does and why it matters, not just its name. "Refuses to overwrite your local edits" beats "enforces the clobber-guard precondition."
- Match the voice already in the file instead of importing your own.
- **Prose about the code says nothing the code can stop backing.** It is the counterpart of the zero-comments rule below, for PR descriptions, commit messages, docs and handoff notes. Say what changed, why, and how to check it: the command, not its output. State a figure only when a test holds it, or when it is a dated measurement someone will judge or compare against, like a performance number a rule requires. Leave out every other count, tally, timing and status, and never describe behavior the code does not have. Prose like that goes stale on the next push, and a reviewer then spends a round reconciling text with code that is fine.
- Match the length of a file to what it actually has to say — no filler sections, no restating one point three ways. CLAUDE.md and architecture docs drift toward bloat because appending is easier than editing, so prefer editing a line over appending a section.
- The test: could a teammate who is new to the code read it once and understand it, without asking you to translate?

**Code.** Its first reader is a person, not the compiler, so write code for humans. Simple and readable are not the same thing: simple code has few moving parts, readable code spells those parts out. Aim for both, and never trade readability away to save lines.
- **Agents write zero comments in code, including tests.** This includes inline comments, block comments, documentation comments, and explanatory docstrings. Put any rationale worth keeping in the project documentation.
- Name things in full, for what they are. `remaining_budget` over `rb`, `resolve_source_dir` over `rsd`.
- Reach for the plain, conventional form a reader expects: explicit and a little verbose over compact and clever, one obvious thing per line rather than a dense expression to decode. Cleverness is a cost paid again by everyone who reads the code later.
- The test: could a teammate seeing this file for the first time read it top to bottom and follow it, without you narrating over their shoulder?

**Updates to a person: progress, questions, decisions.** They haven't opened the files you changed or the notes you kept, so nothing you name explains itself.
- Lead with what changed for them and why it matters, not the mechanism you used to get there. Keep it short and information-dense: skip preamble, restated context, and a play-by-play of work the diff already shows.
- Don't drop internal handles — file names, section numbers, config keys, ticket or PR IDs, function names — as if they carry meaning on their own. Say in plain words what the thing is, and keep the identifier only when it's something they'll act on: a link to click, a command to run, a PR to review.
- When you flag a decision or a question, give enough context and a recommendation that they can answer without digging. Say what's at stake and which way you'd lean.
- Check a status before you state it. A count, a roster or a "nobody uses X" that comes from a memory, a note or an earlier session is a lead, not a fact: read the repository, its run records or its tracker in this session first, or say the claim is remembered and unchecked. A remembered "no repository uses the design board" went to the owner as fact while another repository was already building from its board.
- Don't narrate self-corrections. Fix the error, note it in one line only if it changes a decision the reader has to make, then move on.
- End a long update with a `## TL;DR`: one to three sentences or bullets covering what changed, anything that needs their attention, and what's next. Skip it when the update is already short enough to read at a glance.
- Plain and a little warm beats a dense status log. A person is reading this, not a build server.
- The test: could the reader act on your update — approve the call, answer the question, trust the "it's done" — without opening a single file or asking you to translate?

### 7. Spec Before Build

**A non-trivial feature gets an approved architecture spec before you build it.**

Building without a spec means the architecture gets decided implicitly, one commit at a time, with no place to see it whole and no record of why. A spec pulls the design forward: it surfaces the unknowns while they're still cheap to change, pressure-tests the structure, and gives everyone one source of truth to build against.

- Before implementing a real feature, write (or ask for) a spec — the `/motora:spec` command runs the discovery + advocate/contrarian pass and produces one. It explains the feature in plain language *and* build-ready technical detail, with a diagram.
- The spec is the source of truth only once a human approves it. Then the build follows it; changes to the architecture go back through the spec, not around it.
- Track the spec with its feature: commit it under the specs directory — `.studio/specs/` in a repo that pins Studio, `specs/` in the Studio source repo itself — and link it to the ticket/issue it belongs to, so the design and the work stay tied together.
- Every spec also writes down how you would know the feature works where people use it, which
  passing tests do not show: a pass criterion agreed before the build, and a results file beside the
  spec that has to be filled in before anyone calls the feature done — with a `verification_due`
  date 30 days out, so the promise of evidence cannot sit unkept forever.
- This is for features and meaningful changes, not every task. A one-line fix or an obvious tweak doesn't need a spec — use judgment, the same as everywhere else.

The test: if someone asked "what are we building and why is it shaped this way?", is there an approved document that answers it — or does the answer only exist in your head and the diff?

### Design board

If this repository keeps a design board, the discipline for reading from it and writing to it lives in
`studio/docs/DESIGN_BOARD.md`: locate before you read, source every claim to a region you read this turn,
and propose the exact item and destination before you write. A repository with no board can ignore it.

---

*Adapted from [Andrej Karpathy's coding principles](https://github.com/forrestchang/andrej-karpathy-skills).*

## What This Is

TheGameStudio is an **instruction generator** for structured advocate/contrarian debates in game development workflows. It prepares run instructions and dispatches advocates and contrarians in separate Claude Code and Codex sessions. Use the generated `debate-role` commands for proposals and reviews, and the portable `forge` host for code.

## Running a Studio Phase (Claude Code)

**Before running or changing a phase debate** (`/motora:run-phase`, `/motora:run-studio-phase`), read
`studio/docs/CLAUDE_CODE_USAGE.md` for the scope tiers, decision points, the launch gate on
unanswered questions and the contrarian's editor mandate. A run driven from memory skips steps it depends on.

## Implementation Loop (Claude Code)

`/motora:forge` builds one MVI unit through a writer/editor loop. **Before running or changing it**, read
`studio/docs/IMPLEMENTATION_LOOP_SPEC.md` for how the loop works and its config, and the `/motora:forge`
section of `studio/docs/CLAUDE_CODE_USAGE.md` for acceptance criteria via `--spec`. The loop
commits real code, so a wrong assumption lands in git.

## CLI Commands

`studio/run_phase.py` is the single entrypoint. Tests run from `studio/`:

```bash
cd studio && python -m pytest tests/ -v
cd studio && python -m pytest tests/test_run_phase.py::TestClassName::test_name -v
```

A test that drives a real Claude or Codex session goes in `studio/tests/live/`, named `probe_*.py`, so neither the suite nor `/motora:forge`'s base replay picks it up (a replayed file whose cases all skip is `all-skipped`). Run one by hand, with its switch: `cd studio && STUDIO_LIVE_CODEX=1 python -m pytest tests/live/probe_codex_network.py`.

**Before running any other subcommand**, check `python studio/run_phase.py --help` and
`studio/docs/API.md` for its arguments. Guessed flags give misleading results.

## Architecture

All source lives under `studio/`, slash command bodies included: edit them under
`studio/commands/`. The Studio plugin under `studio/plugin/claude/` gives each body a
`/motora:<name>` command that prints it from the release a repository pins; this checkout has no pin
and runs its working tree. **Before adding, moving or changing a module or config file**,
read `studio/docs/ARCHITECTURE.md` for the per-module reference, how per-repo overrides combine
with shipped defaults (it differs by file), and the run-directory layout. A wrong guess about
override behavior breaks consuming repos.

## Important Conventions

- **Python 3.11+** required for the engine, which reads TOML with the built-in `tomllib`. The launcher `studio/plugin/claude/bin/motora` runs on any `python3` from 3.8.
- **No heavy dependencies**: stdlib only. `run_phase.py` has grown large; a decomposition is planned in `studio/docs/RUN_PHASE_SPLIT_PLAN.md`.
- **MVI (Minimum Viable Interaction)**: every task, sprint, and milestone must end in something usable. "Build a skateboard, not a wheel." Product, Engineering, and Design contrarians enforce this. See `studio/docs/MVI_METHODOLOGY.md`.
- **AI-TDD discipline** is mandatory for tech phase implementations. AI writes scenarios and boilerplate; humans own assertions. See `studio/docs/AI_TDD_METHODOLOGY.md` for the full methodology (scenario-first, stack boundary, mutation verification, anti-pattern detection).
- **No comments in tracked code, whoever writes them.** `studio/tests/test_no_code_comments.py` checks Python, JavaScript and bash. It allows Python `# noqa` (optionally with `until=YYYY-MM-DD reason`), Python `# type: ignore`, and line-1 shebangs for supported interpreters. Patches, TOML, YAML and `.gitignore` are exempt.
- `/motora:correct`'s rule table is `studio/tests/test_enforced_rules.py` (`ENFORCED`, `NOT_YET_ENFORCED`, `JUDGED`); judgment calls are in Appendix A of `specs/judged-rules.md` and `specs/correct-rules.md`.
- **Documentation contract**: changes to workflow must update README, CLAUDE_CODE_USAGE.md, and affected bridge docs simultaneously.
- **Working directories**: `.scratch/` for temp files, `.private/` for sensitive data (both gitignored). Never commit `studio/output/` or `studio/knowledge/`.
- Where artifacts land: runs from this repo go to `studio/output/`; runs from a repo that pins Studio go to that repo's `.studio/output/`, and its first run writes a bridge doc there. Override with `--artifact-root` flag or `STUDIO_ARTIFACT_ROOT` env var, or name the project with `STUDIO_PROJECT_ROOT`. Priority: flag > `STUDIO_ARTIFACT_ROOT` > `STUDIO_PROJECT_ROOT` > cwd detection. Full resolution chain: `studio/docs/ARCHITECTURE.md`.
