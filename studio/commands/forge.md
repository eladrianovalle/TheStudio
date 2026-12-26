---
description: "Use to build one complete, usable unit of work through the writer/editor loop, which commits a passing state and then has a fresh editor cut and grade it. Point it at an approved spec with --spec <slug> --unit <id> and it grades the result against that unit's acceptance criteria one at a time. Triggers include 'implement X', 'build the next unit', and 'run the writer-editor loop on X'. Writes and commits real code. If the feature has no approved design yet, use /motora:spec first."
argument-hint: "<unit description> [--spec <slug>] [--unit <id>] [--branch <name>] [--work-dir <path>] [--test <cmd>] [--runtime <host>] [--writer-runtime <host>] [--editor-runtime <host>] [--writer-model <model>] [--editor-model <model>] [--plan]"
---

# Forge (Writer/Editor Loop)

Build one MVI unit through the implementation writer/editor loop: a writer agent builds a
complete, usable unit and commits its passing state; a fresh editor agent (carrying the
`CONTRARIAN_MANDATE`) cuts/refines it, reverting if an edit breaks green; then it's delivered.
Point it at an approved spec with `--spec` and the editor also grades the unit against that spec's
acceptance criteria, one at a time. See `"$(motora where --engine-dir)/docs/IMPLEMENTATION_LOOP_SPEC.md"` for the full design.

This command is the **authorized, unequivocal trigger** for the loop. Invoking it is explicit
opt-in to run the portable Forge host (which spawns multiple agents). When the user
asks in natural language to "implement X with the loop" / "run the writer-editor loop on X",
treat that as an invocation of this command.

## Arguments

- Supply a unit description, or `--spec <slug-or-path>` and `--unit <id>` for a graded build.
- `--branch <name>` selects the feature branch. `--work-dir <path>` selects its worktree.
- `--test <command>` sets the in-loop test command. The host also runs the configured gate.
- `--runtime <claude|codex>` selects the writer. Optionally set `--writer-runtime`, `--editor-runtime`, `--writer-model` or `--editor-model`.
- `--plan` previews the branch, roles and criteria.

## Run Forge

Pass the user's arguments literally. First run the preview, `motora forge <the user's arguments> --plan`, and show the writer, editor, branch, work directory and criteria. If the user requested `--plan`, stop there. Otherwise run the same command without the preview flag: `motora forge <the user's arguments>`.

The starting host writes and the opposite host edits. Use `--runtime claude` or `--runtime codex` to select the writer explicitly. Role-specific selectors and model pins also work. Both CLIs must be authenticated. A provider error stops the build. Keep the host's attempt record and report its last verified checkpoint.

For unit IDs and acceptance criteria, use the Build Plan template in the body that `motora prompt spec` prints. If the plan reports an unapproved spec, surface the P1 decision and wait for the user's choice. Pass `--allow-draft` only when the user agrees to build against those criteria. For a title-only unit, describe the smallest usable outcome.

The host validates `--work-dir`, protects `main` and `master`, checks for existing edits, and runs the repository's configured gates. Use a linked worktree to limit the blast radius of edits. Report any preflight refusal and the remedy printed by the command.

The check after the loop also runs the unit's new tests on the commit it started from, where they must fail. A unit is not clean when its new tests all pass there (`tests-pass-on-base`), when Studio could not run them there (`tests-not-replayed`, which names each file and why, such as no `[gate.replay]` runner covering it), when a new test could not even load there and the editor neither vouched for the test text that was replayed nor cut the test from the delivered tree (`load-failure-not-vouched`, which names each test and why), or when its spec entry declares `- **No new behavior:** <reason>` and a new test fails there anyway (`declared-no-behavior-tests-red`). The declaration counts only from the approved spec as it stood when the unit started. A test file changed after the first writer commit is listed for the user to read; it does not hold the unit.

With `--spec`, the launch may print one sentence on stderr saying how many of the files the spec names differ from the commit that approved it, or that Studio cannot tell, with the `spec-drift` command that lists them. It never stops the launch. Run the command, and tell the user before you build if a change makes the spec's design wrong. The check's `spec` block is also for the user to read and holds nothing: `unnamed_drift` lists files this unit changed that had also changed since approval and that the spec does not name, and `grade_baseline` is `graded` only when the portable editor graded exactly the delivered commit.

The check also reads the lines the unit added to its test files. A unit is not clean when one of them skips a test or runs only some of them (`test-markers-added`, which names the file, line and marker, such as `pytest.mark.skip`, `.only(` or `[Ignore`). Remove the marker; if the skip is right, tell the user, who decides. New or changed Python tests that assert nothing (`no-assertion`) or only that a mock was called (`mock-only`) are listed for the user to read; they do not hold the unit.

Report the writer's escalation if present, the editor's edits and MVI verdict, the grade and evidence for each acceptance criterion, reverted edits and reviewer concerns. Point to the attempt record under `.studio/output/impl_loop/<unit_id>/` and to the delivery record committed under `.studio/deliveries/<unit_id>/`. Lead with any change to the gate configuration or failed gate. A flagged unit needs the user's judgment.
