---
description: "Use to decide whether something is worth building, or what would make it fun, through a structured advocate/contrarian debate in a single discipline: market, design, or tech. Triggers include 'should we build this' and 'what makes this fun'. Use /run-studio-phase when the question cuts across several disciplines, and /spec when the question is a feature's architecture."
argument-hint: '--phase <market|design|tech> --text "<idea>" [--depth <lite|full>] [--max-iterations N] [--runtime <claude|codex>]'
---

# Studio Phase Run

Execute a structured advocate/contrarian debate for game development decisions. By default it runs
lite: the alignment scope only, ending in a summary that names the next step.

## Arguments

- `$ARGUMENTS`: Required. Format: `--phase <market|design|tech> --text "your idea or objective"`
- Optional: `--depth <lite|full>`. This command runs `lite` unless you pass it. `full` adds the depth and polish scopes and an Implementer step.
- Optional: `--max-iterations N` (default 3)
- Optional: `--runtime <claude|codex>`: the provider that writes the proposals. It defaults to the tool you are running in. The contrarian always runs on the other provider.

## Instructions

You are executing a Studio phase run. Follow these steps exactly:

### Step 1: Prepare

Run the prepare command to create a run directory and instructions:

**Studio path:** Use `.studio/source/run_phase.py` for all commands below. If that file does not exist but `studio/run_phase.py` does, use `studio/run_phase.py` instead (you are in the Studio source repo).

```bash
python ".studio/source/run_phase.py" prepare $ARGUMENTS --depth lite --json
```

Leave out `--depth lite` when `$ARGUMENTS` already carries `--depth` or `--no-scopes`.

If running from a repo that is NOT the Studio repo itself, artifacts will automatically land in the current repo under `.studio/output/`. A bridge doc will be created on first use.

`--json` prints a machine-readable object as the **final line of stdout**. Parse it for
`run_id`, `run_dir`, `instructions` and `depth` rather than scraping prose:
`{"run_id": "...", "run_dir": "...", "instructions": "...", "phase": "...", "depth": "lite", ...}`.

### Step 2: Read Instructions

Read the generated `instructions.md` file in the run directory. It contains the phase-specific advocate/contrarian personas, iteration rules, and deliverable requirements. **`instructions.md` is the authority on run procedure**: follow the steps it lists, in order, even if they aren't repeated here.

For deliverable runs, include the Decision Point Protocol from `instructions.md` in every role prompt. The first advocate opens its file with the open questions; there is no separate pre-flight pass. Question-mode runs bypass the gate below.

**Design phase: ground the debate before the first launch.** Write `{run_dir}/grounding.md` from evidence about the game as it is. If this repo keeps a design board, read the region that bears on the question, following `.studio/source/docs/DESIGN_BOARD.md` (`studio/docs/DESIGN_BOARD.md` in the Studio source repo). Otherwise read the game files that bear on it. Write the region name or the file paths, then the excerpt. If there is no evidence to read, write what is missing and why. `debate-role` refuses a design launch while this file is missing or blank, and hands its text to every role.

### When the gate refuses

`debate-role`, `held-decisions` and `finalize` refuse while a role is still running or a P0 or P1 lacks the owner's answer. The refusal ends with JSON naming `running`, `held`, `optional` and `too_broad`. Handle it in this order:

1. **Running roles.** Wait for each role in `running` to publish its file, or relaunch an interrupted one with its same `debate-role` command. Then retry.
2. **Too broad.** When `too_broad` is true, first ask the owner one question: is the objective too broad? If they say answer them all, go to step 3. If they say narrow it, write the reason under `## Hand-off` at the end of `{run_dir}/summary.md`, run `finalize --phase {phase} --run-id {run_id} --status stopped --handoff none`, and start the narrower objective as a new run.
3. **Held questions.** Ask the owner every `held` question in one message, with the `optional` P2s listed as optional. Fill in each entry's `answer` with the owner's own words, keep `answered_by` as `user`, add any P2 they answered, and save the list to `{run_dir}/answers.json`. Record it and retry:

   ```bash
   python ".studio/source/run_phase.py" record-decisions --run-dir {run_dir} --decisions-file {run_dir}/answers.json
   ```

Only the owner's answer releases a P0 or P1. Never record an assumption, or an answer the owner did not give, as theirs.

### Step 3: Execute Advocate/Contrarian Loop

Run every role with the `debate-role` command in `instructions.md`. Pass the assembled prompt on stdin and its filename to `--output`. The CLI saves each response. When a scope's debate mode is all roles, launch that round's advocates together, then its contrarians together; otherwise launch one role at a time. For each iteration (up to max_iterations):

**a. Advocate:** Run `debate-role --output advocate_{N}.md` with this prompt:

> You are the **Advocate** for this Studio run. Your role: {advocate role from instructions.md}.
>
> Input/objective: {the user's text}
>
> {If iteration > 1, include: "Previous contrarian feedback to address:" followed by the rejection reasons from the prior contrarian output.}
>
> {If `{run_dir}/decisions.md` exists: "Read `{run_dir}/decisions.md` for settled constraints from prior iterations. Treat these as hard constraints; do not re-litigate."}
>
> {If `{run_dir}/clarity.json` exists, run `python ".studio/source/run_phase.py" show-clarity` and include the output here. Tell the agent: "**Clarity context:** Topics marked Settled are constraints; do not re-litigate. For topics marked Needs work, actively surface decision points. For Settling topics, only flag genuine new gaps."}
>
> Write a thorough advocate proposal. Structure it with clear sections, concrete recommendations, and actionable details. Save your output to `{run_dir}/advocate_{N}.md`.

**b. Contrarian:** Run `debate-role --output contrarian_{N}.md` with this prompt:

> You are the **Contrarian** for this Studio run. Your role: {contrarian role from instructions.md}.
>
> {If `{run_dir}/decisions.md` exists: "Read `{run_dir}/decisions.md` first. Treat settled decisions as hard constraints; do not re-litigate them. Focus your critique on everything else."}
>
> {If clarity data exists, include the same clarity context from the advocate prompt above: settled topics are constraints, unsettled topics should be explored.}
>
> Read the advocate's proposal at `{run_dir}/advocate_{N}.md`.
>
> Critically evaluate the proposal. Look for fatal flaws, unrealistic assumptions, missing considerations, and risks. Be rigorous but fair.
>
> End your response with exactly `VERDICT: APPROVED` or `VERDICT: REJECTED`.
> If REJECTED, list specific numbered reasons that must be addressed.
>
> Save your output to `{run_dir}/contrarian_{N}.md`.

**c. Check verdict:** Read the contrarian output. If `VERDICT: APPROVED`, proceed to Step 4. If `VERDICT: REJECTED` and iterations remain, loop back to (a) with the rejection feedback. If iterations run out on a rejection, proceed to Step 4 anyway; the summary then hands off `none` with the reason, or the owner re-prepares with `--depth full`.

### Step 4: Check held questions

After the closing contrarian, run:

```bash
python ".studio/source/run_phase.py" held-decisions --run-dir {run_dir}
```

Handle a refusal as in **When the gate refuses**. Go on only once it exits 0.

### Step 5: Implementation (full runs only)

A lite run has no Implementer step: go straight to Step 6. For a full deliverable run that was approved, use the Implementer checklist in `instructions.md` and save to `{run_dir}/implementation.md`.

### Step 6: Summary and hand-off

Write a summary of the entire run (inputs, iterations, verdict, key recommendations) and save it to `{run_dir}/summary.md`. End it with a `## Hand-off` section naming the run's next step, as exactly one of these kinds:

- **`spec`**: the debate found something worth building whose architecture still needs settling. The section's first line is the objective to pass to `/spec`.
- **`note`**: the next step belongs to a person, such as a proposal for the design board or a decision to share. The section is that note, written for them. Studio does not post the note; the person decides where it goes.
- **`none`**: nothing here is worth building, or the run ended early. The section is the reason.

### Step 7: Finalize

```bash
python ".studio/source/run_phase.py" finalize --phase {phase} --run-id {run_id} --status completed --handoff <spec|note|none>
```

Pass the kind you chose in Step 6. `finalize` records the verdict the last contrarian file ends with, and refuses a `--verdict` that
differs from it. It also refuses a run with no advocate file or no contrarian file, any run with no
`summary.md` or no `## Hand-off` section in it, and any run the gate would refuse, which can only
close with `--status stopped --handoff none`.

## Key Rules

- **Advocate and Contrarian run in separate provider sessions**: this prevents the contrarian from being influenced by having generated the advocate's arguments.
- The contrarian must ONLY read the advocate's written file, not share context.
- Each iteration produces exactly one `advocate_N.md` and one `contrarian_N.md`.
- Stop iterating when APPROVED or when max iterations are exhausted.
- **`decisions.md` accumulates across the full run**: decisions settled in iteration 1 carry forward as constraints for all subsequent iterations.
- **Every run ends with a hand-off**: `spec`, `note` or `none`, written under `## Hand-off` in `summary.md` and passed to `finalize --handoff`.
