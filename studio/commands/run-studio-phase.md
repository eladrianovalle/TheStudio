---
description: "Use for a question that cuts across the whole studio rather than one specialty: runs a multi-role advocate/contrarian debate through three scoped tiers, alignment then depth then polish, and ends with an integrator duel. Triggers include 'get the whole team on this' and 'debate this across roles'. Heavier than /run-phase, so reach for that one when a single discipline owns the question."
argument-hint: '--text "<idea>" [--roles +role -role] [--role-pack <name>] [--max-iterations N] [--no-scopes] [--runtime <claude|codex>]'
---

# Studio Phase Run (Multi-Role)

Execute a multi-role advocate/contrarian debate across disciplines using a three-tier scoped debate: alignment → depth → polish.

## Arguments

- `$ARGUMENTS`: Required. Format: `--text "your idea or objective"`
- Optional: `--role-pack <name>` (default: studio_core), `--roles +role -role`, `--max-iterations N` (default 6 across all scopes)
- Optional: `--runtime <claude|codex>`: the provider that writes the proposals. It defaults to the tool you are running in. The contrarian always runs on the other provider.
- Optional: `--no-scopes` to use flat mode (all roles at full depth, no tiers)

## Instructions

Read the prepared run's `instructions.md`. Dispatch every advocate, contrarian, polish reviewer and both integrator roles through its `debate-role` command. Supply the full assembled prompt on stdin and the indicated artifact filename to `--output`. Studio writes the Markdown from the provider response. Keep each pair sequential, including when multiple roles run in parallel.

### Step 1: Prepare

**Studio path:** Use `.studio/source/run_phase.py` for all commands below. If that file does not exist but `studio/run_phase.py` does, use `studio/run_phase.py` instead (you are in the Studio source repo).

```bash
python ".studio/source/run_phase.py" prepare --phase studio $ARGUMENTS
```

If running from a repo that is NOT the Studio repo itself, artifacts will automatically land in the current repo under `.studio/output/`.

Note the run_id and run directory path from the output.

### Step 2: Read Instructions and Role Menu

Read the generated `instructions.md` file. **It is the authority on run procedure**: follow the steps it lists, in order, even if they aren't repeated here. Pay attention to:
- The **Role Menu** table listing each invited role
- The **Scope-Based Iteration Plan** (if scopes are enabled)
- File naming convention

For deliverable runs, the first advocates open their files with the open questions.

### Decision Point Handling (applies to ALL scopes)

If `debate-role` or `finalize` refuses, use the recovery steps in `instructions.md` to clear running roles and unanswered P0s and P1s. P2 answers are optional. Question-mode runs bypass the gate.

Use `inject-context` to include scope guidance and settled decisions in each scoped role prompt. For deliverable roles without injected context, include the Decision Point Protocol from `instructions.md` and ask them to read `{run_dir}/decisions.md` for settled constraints if it exists.

### Step 3: Execute Scoped Debate

If `instructions.md` contains a **Scope-Based Iteration Plan**, follow the three-tier flow below. If `--no-scopes` was used, skip to the **Flat Mode** section at the bottom.

---

#### Scope 1: ALIGNMENT (all roles, short, parallel)

**Goal:** Directional alignment. "Should we go this way at all?"

Launch the advocates for all roles in parallel. Once they finish and any held decisions are answered, launch their contrarians in parallel.

**Before each agent**, generate its context:
```bash
python ".studio/source/run_phase.py" inject-context --run-dir {run_dir} --scope alignment --role {role} --stance advocate
```

**Advocate prompt:**
> You are the **{role_title} Advocate** for this Studio run.
>
> {Paste the inject-context output here: it contains scope guidance, word cap, decision point protocol, and settled decisions.}
>
> Save to `{run_dir}/advocate--{role}--S1-01.md`.

**Contrarian:** generate context with `--stance contrarian`, then dispatch the matching contrarian on the opposite runtime:
> You are the **{role_title} Contrarian** for this Studio run.
>
> {Paste the inject-context output here.}
>
> Read the advocate's alignment stance at `{run_dir}/advocate--{role}--S1-01.md`.
>
> End with `VERDICT: APPROVED` or `VERDICT: REJECTED` with numbered reasons.
> Save to `{run_dir}/contrarian--{role}--S1-01.md`.

**After all S1 roles complete (before proceeding to S2):**
1. Recompute clarity: `python ".studio/source/run_phase.py" recompute-clarity --phase studio --run-id {run_id}`

**Read all contrarian verdicts.**
- If all APPROVED → proceed to Scope 2 with alignment context
- If any REJECTED → note the rejection reasons. Proceed to Scope 2 anyway (the depth pass will address them), but include rejection context in each rejected role's depth prompt
- If `max_iterations` for alignment scope allows iteration 2, loop rejected roles only (still with 500-word cap)

---

#### Scope 2: DEPTH (per-role, sequential, with briefs and scoped reads)

**Goal:** Detailed analysis per discipline. "How exactly should we do this?"

Process each role **sequentially** (later roles benefit from earlier outputs).

**Token optimization (summarize-then-delegate):** After every 2-3 completed roles, write a condensed 1-page brief (`{run_dir}/S2-brief.md`) summarizing key decisions, concerns, and conditions from completed S2 roles. Update this brief as more roles complete. Later roles read the brief instead of all individual files.

**Scoped reads (each role only reads what's relevant):**

| Role | Must read (S2 files) | Brief sufficient |
|------|---------------------|-----------------|
| Product | (runs first) | S1 alignment only |
| Marketing | Product S2 | S1 alignment |
| Design | Product S2, Marketing S2 | S1 alignment |
| Art | Design S2 | Brief for others |
| Engineering | Design S2, Art S2 | Brief for others |
| Test Engineer | Engineering S2, Design S2 | Brief for others |
| QA | Engineering S2, Test Engineer S2 | Brief for others |

Adjust based on the specific proposal. If a role clearly depends on another's output, add it.

**Before each S2 agent**, generate its context:
```bash
python ".studio/source/run_phase.py" inject-context --run-dir {run_dir} --scope depth --role {role} --stance advocate
```

**Advocate prompt:**
> You are the **{role_title} Advocate** for this Studio run.
>
> {Paste the inject-context output here: it contains scope guidance, deliverables, decision point protocol, settled decisions, clarity context, and prior-scope file lists.}
>
> **Context from prior Depth roles (SCOPED, read only these):**
> - {List specific S2 files this role needs per the dependency map}
> - Condensed brief of all other roles: `{run_dir}/S2-brief.md`
>
> {If this role has a prompt doc (the `prompt_doc` shown in the Role Menu), read it at that path. It is relative to the repo root (a doc that lives in THIS project), not the Studio snapshot.}
>
> Write a thorough proposal covering all required deliverables. No word cap. This is the full analysis.
> Save to `{run_dir}/advocate--{role}--S2-01.md`.

**Contrarian:** generate context with `--stance contrarian`, then dispatch the matching contrarian on the opposite runtime:
> You are the **{role_title} Contrarian** for this Studio run.
>
> {Paste the inject-context output here.}
>
> Read the advocate's depth proposal at `{run_dir}/advocate--{role}--S2-{NN}.md`.
>
> **Scoped reads (only these, do NOT read all S2 files):**
> - {1-2 S2 files most relevant per dependency map}
> - Condensed brief: `{run_dir}/S2-brief.md`
>
> Critically evaluate against your focus area with full rigor. Check for:
> - Fatal flaws, unrealistic assumptions, missing considerations
> - Whether alignment-scope concerns were actually addressed
> - Risks that haven't been mitigated
>
> **Escalation triggers** (flag immediately): {escalate_on from Role Menu}
>
> End with `VERDICT: APPROVED` or `VERDICT: REJECTED` with numbered reasons.
> Save to `{run_dir}/contrarian--{role}--S2-{NN}.md`.

**Brief update cadence (MANDATORY):** After every 2-3 roles complete:
1. Run `python ".studio/source/run_phase.py" extract-decisions --run-dir {run_dir}` to gather all decisions
2. Write/update `{run_dir}/S2-brief.md` with key decisions and conditions from completed roles
3. Include a "Settled Decisions" summary referencing `decisions.md`. Keep under 1 page.
4. Run `python ".studio/source/run_phase.py" recompute-clarity --phase studio --run-id {run_id}` to update clarity scores

**Loop:** If REJECTED and iterations remain (up to 3), feed rejection back to advocate. If APPROVED, move to next role.

---

#### Scope 3: POLISH (single consolidated agent)

**Goal:** Cross-discipline gut-check. "Anything still broken across disciplines?"

After all roles in Scope 2 are approved, run **one consolidated agent**, not per-role pairs.

**Consolidated polish prompt (ONE agent):**
> You are the **Cross-Discipline Polish Reviewer** for this Studio run.
>
> Read these files:
> - Condensed S2 brief: `{run_dir}/S2-brief.md`
> - All S2 contrarian files: `{run_dir}/contrarian--*--S2-*.md` (for conditions attached to each approval)
>
> Produce a single document covering:
> 1. **Unresolved cross-discipline conflicts:** where one role's decision contradicts another's
> 2. **Conditions that overlap or conflict:** where two contrarians demanded incompatible things
> 3. **Gaps between roles:** concerns that fell between disciplines and no one owns
> 4. **Consolidated open items:** deduplicated list of all conditions, grouped by priority
>
> {If `{run_dir}/decisions.md` exists: "**Settled decisions:** Read `{run_dir}/decisions.md`. These are user-confirmed constraints. Flag in your review if any cross-discipline conflict involves a settled decision."}
>
> Do NOT introduce new proposals or repeat S2 analysis.
> **Keep under 800 words.** End with `VERDICT: APPROVED` or `VERDICT: REJECTED` with numbered reasons.
> Save to `{run_dir}/polish--consolidated--S3-01.md`.

**No iteration:** single pass. If REJECTED, note concerns for integrator but proceed.

---

### Step 4: Integrator Duel (after Scope 3)

Run the duel as `integrator-advocate_1.md` then `integrator-contrarian_1.md`. Assemble both returned texts verbatim under the corresponding headings in `integrator.md`.

#### a. Integrator Advocate

> You are the **Integrator Advocate**, a Systems Integrator & Ops Lead.
>
> Read these artifacts (briefs over full files):
> - S2 condensed brief: `{run_dir}/S2-brief.md` (primary context)
> - S3 consolidated polish: `{run_dir}/polish--consolidated--S3-01.md` (cross-discipline conflicts and open items)
> - S1 alignment verdicts: skim `{run_dir}/*--S1-*.md` for rejected roles and key flags
>
> You do NOT need to read every individual S2 advocate/contrarian file. The brief and polish doc contain the distilled decisions.
>
> {If `{run_dir}/decisions.md` exists: "**Settled decisions:** Read `{run_dir}/decisions.md`. Incorporate all settled constraints into your unified plan."}
>
> Synthesize a unified plan. Return the Integrator Advocate section.

#### b. Integrator Contrarian

> You are the **Integrator Contrarian**, Director of Live Service Operations.
>
> Read the supplied Integrator Advocate proposal. Critique for feasibility, sequencing, and missing concerns.
> End with `VERDICT: APPROVED` or `VERDICT: REJECTED`.
> Return the Integrator Contrarian section.

#### c. Integrated Plan

Append `### Integrated Plan` to `{run_dir}/integrator.md`.

### Step 5: Summary

Write `{run_dir}/summary.md` covering:
- Original input/objective
- Scope progression (what was caught at each tier)
- Which roles participated and their verdicts per scope
- The integrated plan highlights
- Concrete next actions

### Step 6: Finalize

```bash
python ".studio/source/run_phase.py" finalize --phase studio --run-id {run_id} --status completed
```

`finalize` records the verdict `integrator.md` ends with, and refuses a `--verdict` that differs
from it. It also refuses a studio run with no `integrator.md`, and one in which no role completed both
stances (an advocate file and a contrarian file).

---

## Flat Mode (--no-scopes)

When `--no-scopes` is used, fall back to the original single-tier flow:

For each role sequentially:
1. Dispatch the advocate (full depth, no word cap)
2. Dispatch the contrarian on the opposite runtime
3. If REJECTED and iterations remain, loop
4. If APPROVED, next role

Then run integrator duel and summary as above.

## Key Rules

- **Advocate and Contrarian run in separate provider sessions**: no shared context.
- **Scope 1 runs all roles in parallel**: short enough to parallelize.
- **Scope 2 runs roles sequentially** with scoped reads and rolling briefs (`S2-brief.md`).
- **Scope 3 is a single consolidated agent**: one cross-discipline check, not per-role pairs.
- **Briefs over full reads**: later roles and integrator read `S2-brief.md` instead of all individual files.
- **Word caps are instruction-enforced**: include them in the agent prompt, not as runtime truncation.
- **`decisions.md` is the single source of truth** for settled constraints, accumulating throughout the run.
- File naming: `advocate--marketing--S1-01.md`, `contrarian--engineering--S2-02.md`, `polish--consolidated--S3-01.md`
