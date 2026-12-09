---
description: "Use to pressure-test one decision through a structured advocate/contrarian debate in a single discipline: market, design, or tech. Triggers include 'debate this', 'pressure-test this idea', and 'what are we missing about X'. Use /run-studio-phase when the question cuts across several disciplines, and /spec when the question is a feature's architecture, which is this machinery already aimed at producing a spec."
argument-hint: '--phase <market|design|tech> --text "<idea>" [--max-iterations N] [--runtime <claude|codex>]'
---

# Studio Phase Run

Execute a structured advocate/contrarian debate for game development decisions.

## Arguments

- `$ARGUMENTS`: Required. Format: `--phase <market|design|tech> --text "your idea or objective"`
- Optional: `--max-iterations N` (default 3)
- Optional: `--runtime <claude|codex>`: the provider that writes the proposals. It defaults to the tool you are running in. The contrarian always runs on the other provider.

## Instructions

You are executing a Studio phase run. Follow these steps exactly:

### Step 1: Prepare

Run the prepare command to create a run directory and instructions:

**Studio path:** Use `.studio/source/run_phase.py` for all commands below. If that file does not exist but `studio/run_phase.py` does, use `studio/run_phase.py` instead (you are in the Studio source repo).

```bash
python ".studio/source/run_phase.py" prepare $ARGUMENTS --json
```

If running from a repo that is NOT the Studio repo itself, artifacts will automatically land in the current repo under `.studio/output/`. A bridge doc will be created on first use.

`--json` prints a machine-readable object as the **final line of stdout**. Parse it for
`run_id`, `run_dir`, and `instructions` rather than scraping prose:
`{"run_id": "...", "run_dir": "...", "instructions": "...", "phase": "...", ...}`.

### Step 2: Read Instructions

Read the generated `instructions.md` file in the run directory. It contains the phase-specific advocate/contrarian personas, iteration rules, and deliverable requirements. **`instructions.md` is the authority on run procedure**: follow the steps it lists, in order, even if they aren't repeated here.

For deliverable runs, include the Decision Point Protocol from `instructions.md` in every role prompt. The first advocate opens its file with the open questions. If `debate-role` or `finalize` refuses, use the recovery steps in `instructions.md` to clear running roles and unanswered P0s and P1s. P2 answers are optional. Question-mode runs bypass the gate.

### Step 3: Execute Advocate/Contrarian Loop

Run every role with the `debate-role` command in `instructions.md`. Pass the assembled prompt on stdin and its filename to `--output`. The CLI saves each response. For each iteration (up to max_iterations):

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

**c. Check verdict:** Read the contrarian output. If `VERDICT: APPROVED`, proceed to Step 4. If `VERDICT: REJECTED` and iterations remain, loop back to (a) with the rejection feedback.

### Step 4: Implementation (if approved)

For market/design/tech deliverable runs, run `python ".studio/source/run_phase.py" held-decisions --run-dir {run_dir}` after approval and resolve any refusal before starting implementation. Use the Implementer checklist in `instructions.md` and save to `{run_dir}/implementation.md`.

### Step 5: Summary

Write a summary of the entire run (inputs, iterations, verdict, key recommendations, next actions) and save to `{run_dir}/summary.md`.

### Step 6: Finalize

```bash
python ".studio/source/run_phase.py" finalize --phase {phase} --run-id {run_id} --status completed
```

`finalize` records the verdict the last contrarian file ends with, and refuses a `--verdict` that
differs from it. It also refuses a run with no advocate file or no contrarian file, and any run with no
`summary.md`.

## Key Rules

- **Advocate and Contrarian run in separate provider sessions**: this prevents the contrarian from being influenced by having generated the advocate's arguments.
- The contrarian must ONLY read the advocate's written file, not share context.
- Each iteration produces exactly one `advocate_N.md` and one `contrarian_N.md`.
- Stop iterating when APPROVED or when max iterations are exhausted.
- **`decisions.md` accumulates across the full run**: decisions settled in iteration 1 carry forward as constraints for all subsequent iterations.
