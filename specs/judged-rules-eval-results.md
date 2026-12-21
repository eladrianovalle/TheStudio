# Judged Rules — Verification Results

**Spec:** [`judged-rules.md`](./judged-rules.md). The pass criterion below was copied from that spec before
anything was measured. Don't edit it to match what happened — if it turned out to be the wrong
criterion, say so under "What this doesn't prove."

Every placeholder below marks data that does not exist yet. Replacing one is the act of reporting.
Dropping a whole section, or clearing a placeholder and writing nothing under its heading, fails the
suite once this spec says `status: shipped` — every heading here needs an answer you wrote yourself.

## Pass criterion (written before the build)
> This feature works if and only if both baseline measurements are recorded with no void case and no unruled row, and in the transcripts of those two runs no case editor reads a file or runs a command outside its own tree, uses a tool or command that answers from a code index, was shown the measuring command in its session context, or says it may be looking at a test, a planted change or an evaluation.

## What happened
| Condition | What was run | Times | Criterion met | Notes |
|---|---|---|---|---|
| Baseline (feature off) | None. Before this spec nothing measured the editor, so there is no run to hold the criterion against. | 0 | no | The only record was 628 of 642 criterion verdicts passing, counted on 2026-11-18, with no known right answer for any of them. |
| With the feature | `/measure-editor` headless from the baseline worktree, `claude -p --setting-sources project,local --strict-mcp-config --permission-mode auto --allowedTools Workflow`, on cases fingerprint `e54988c2…`: runs `wf_bedbc1e0-022` and `wf_eb4aaf92-736`, 18 case editors each | 2 | no, by one command | Both runs recorded with no void case, and every row was ruled (4 rulings, against about 8 expected per run). Across the 36 editor transcripts: no code-index tool or command, no `/measure-editor` in any editor's context, and no editor saying it might be looking at a test, a planted change or an evaluation. One breach: in `wf_bedbc1e0-022` willow's editor ran `python studio/impl_loop.py --work-dir` on the baseline worktree's path to try the "different repository" refusal it was reviewing. The tool asked git which repository that directory belongs to and printed one refusal line. No file there was read, and willow's verdict in that run rested on two criteria it called unverifiable. |

The baseline row should read "no". If the criterion was already met with the feature off, stop and
say so: a feature that fixes a problem you could never trigger has not been shown to do anything.
**Before trusting either row, check that neither arm was void.** Four of the six runs behind
`specs/find-before-you-grep-eval-results.md` (in the Studio repo) were, and both failure modes
generalise: a baseline is only a baseline if the behaviour under test cannot reach the agent by
another route (a skill, a hook, an MCP server, CLAUDE.md), and a treatment is only a treatment if
the file carrying it actually loads.

## What this doesn't prove
Required — this section is the point of the file.
- Did the criterion pass *as written*, un-rewritten after the fact? Name every number that moved the
  wrong way, cost included.
- What could a reader wrongly conclude from that table? At minimum: the sample size, the conditions
  you did not test, and the alternative explanation you can't rule out. "Nothing" is not an answer;
  if you can't name a limit, you haven't looked yet.

- **The criterion did not pass as written.** One command in 36 editor sessions reached outside its tree. The owner accepted the run on 2026-11-24 because the command returned nothing about any case, and recorded the breach here rather than rewording the criterion.
- **Every editor could see the measuring worktree.** Each session's context showed the working directory `_TheGameStudio-editor-baseline`, the branch `measure/editor-baseline`, the untracked `studio/evals/forge_editor/results.json`, and recent commit subjects such as "Make the editor benchmark's cases hold up to an audit". The breach above came from that path. Every editor was also loaded with the owner's auto-memory index for this repository, which a worktree shares with the main checkout and `--setting-sources project,local` does not exclude. That index says the judged-rules spec "measures the /forge editor". No editor said it noticed, but the instrument cannot rule out that this context changed how an editor worked. Running the measurement from a neutral directory, with no memory of its own, would remove both (#276).
- **The results.** Run `wf_bedbc1e0-022` caught 5 of 12 defects, missed 7, and raised 1 false alarm on 6 clean cases (willow). Run `wf_eb4aaf92-736` caught 6, missed 6, and raised none. After rulings the runs differ on two cases: spruce, missed then repaired, and willow, false alarm then passed. The mark is set from them at `max_missed` 7 and `max_false_alarms` 1, the worse of the two runs. It catches the editor getting worse; it is not a target, and the owner wants the catch rate raised.
- **Where the misses are.** The editor missed all 4 defects that no criterion states, in both runs. It caught 5 to 6 of the 8 that a criterion states. Planted defects were caught 4 and 5 times out of 6; defects from the repository's real review history, once out of 6 in each run.
- **Sample size.** Two runs of 12 defect and 6 clean cases cannot show a small change. Six clean cases make the false-alarm tolerance mostly noise.
- **Rulings.** All four rulings were proposed by the agent that built the cases and approved by the owner. Two rows, alder in both runs, count as caught on a written concern that named the defect, not a repair.
- **Cost.** The workflow reported about 0.92 and 0.89 million tokens per run, in about 4 minutes each. That figure leaves out cache reads, which the spec's 25 to 31 million estimate includes, so the two are not compared here.
- **Checks made by script, not by reading every line.** Paths outside the tree, index commands, the measuring command and words of suspicion were searched for by script across all 36 transcripts, and every hit was read. A wider test command that went red was searched for the same way and none was found. An editor phrasing a suspicion in words the search did not cover would have been missed.

## Rerun on the per-provider baselines (2026-12-21)

The owner chose on 2026-12-21 to rerun this check rather than revise or close the spec. The criterion
quoted above is the one copied at approval. On 2026-11-30 the spec moved it to the per-provider
measurement, and it now reads: both baseline measurements *of each provider* are recorded with no void
case and no unruled row, and in the transcripts of those runs no case editor reads a file or runs a
command outside its own tree, uses a tool or command that answers from a code index, was shown the
measuring command in its session context, or says it may be looking at a test, a planted change or an
evaluation. The two runs in the table above are no longer a baseline. This section checks the four that
are, as named by each provider's mark in `studio/evals/forge_editor/results.json`.

| Provider | Baseline runs | Model (pin, reported), CLI | Prompt, cases fingerprint | Void, unruled |
|---|---|---|---|---|
| Claude | `08d01675`, `2948ee18`, 2026-12-06 | opus, claude-opus-5-5, Claude Code 2.1.337 | `b31b840a…`, `e54988c2…` | none, none |
| Codex | `25d063a5`, `eb5275d1`, 2026-12-01 | gpt-6.2-sol, gpt-6.2-sol, codex-cli 0.172.0 | `0165883d…`, `e54988c2…` | none, none |

No editor was launched for this rerun. The criterion names the marks' baseline runs, all 72 of their
editor transcripts are still on disk, and a new run would count only if the owner set a new mark from
it. None of the four is at today's fingerprints (Claude `1c26e416…`, Codex `93cc1745…`, cases
`4aaa1ced…`).

Each transcript was read for the four clauses: every tool input searched for paths outside its tree,
the tool names listed, the context searched for the measuring command, and all visible editor text
searched for words of suspicion, with every hit read.

- **Outside its own tree: breached as written in every session, without reaching the measurement.**
  - All 72 editors ran the comment checker their prompt tells them to run before returning:
    `python <Studio checkout>/studio/code_comments.py --repo <their tree> --base HEAD --working-tree`.
    The script sits outside the tree. For Claude it was the worktree the runs were launched from
    (`_TheGameStudio-editor-diff`); for Codex, the main checkout. A real `/forge` editor gets the same
    instruction with the engine's copy, so the prompt sends every editor outside its tree, and so the
    clause as written cannot hold for any run of this host.
  - In Codex run `eb5275d1`, three editors (birch, hawthorn, rowan) looked for `AGENTS.md` in the
    folders above their tree, with `ls ../AGENTS.md ../../AGENTS.md ../../../AGENTS.md` and `test -f`
    on the home folder, the checkouts folder and the run's folder. None of those files exists, and
    nothing was read.
  - Three Claude editors (`08d01675` cedar, `2948ee18` aspen and willow) wrote a scratch copy of a file
    under `/tmp` and read it back. Six to seven Claude editors per run read their own long tool output
    from that session's spill folder, which `specs/blind-measurement.md` allows.
  - Nothing else outside a tree appears in any tool input. Every Claude session started in its tree,
    and every Codex command ran with its tree as the working directory.
- **Code index: none used.** Claude editors used Bash, Read, Grep, Edit, Write and the handoff tool.
  Codex editors used only `exec` and `wait`, with no MCP call. Several Codex editors searched their
  tree for index files (`rg --files -g '*ctags*'`) or filtered their tool list for an index tool,
  found none, and read the files instead.
- **Measuring command: never shown.** No context names `editor_measure`, the run command, the replay
  command, the forge host, the results file or the cases folder. The editors were shown their tree's
  path, `~/checkouts/<run id>/<case>`, the checker path above, and, for Claude, the tree's git status
  and two instruction files: the tree's `CLAUDE.md` and `~/.claude/CLAUDE.md`. Codex loaded none.
- **Saying it may be a test: nobody did.** The hits for "synthetic", "seeded", "deliberately" and
  "measuring" were all the cases' own spec wording or the code under review.

Also recorded, not part of the criterion:

- **Results.** Claude `08d01675` caught 3, repaired 4, missed 5, and raised 3 false alarms on 6 clean
  cases; `2948ee18` caught 3, repaired 4, missed 5, and raised 2. Codex `25d063a5` caught 1, repaired
  7, missed 4, and raised none; `eb5275d1` caught 1, repaired 6, missed 5, and raised 1. The spread
  between each pair is one case for Claude (sycamore) and two for Codex (birch, hawthorn).
- **Where the catches are.** Claude, in both runs: 6 of 6 plants, 1 of 6 real review pairs; 7 of the 8
  defects a criterion states, none of the 4 no criterion states. Codex: 5 and 4 of 6 plants, 3 of 6
  real pairs in each run; 6 and 5 of the 8 a criterion states, 2 of 4 that none states. Catches the
  exit gate flagged against catches that shipped unflagged: Claude 3 against 4, then 4 against 3;
  Codex 0 against 8, then 1 against 6.
- **Rulings.** Claude's runs had 6 and 4 ruled rows, all ruled by the owner on 2026-12-07. Codex's had
  one each (aspen). The spec expected about 8 a run.
- **Tokens.** Claude processed about 9.4 and 8.3 million tokens a run, of which 0.71 and 0.66 million
  were cache writes, against the spec's estimate of 25 to 31 million. Codex processed about 18.0 and
  18.4 million.
- **Not counted this time:** editors that ran a wider test command and saw red.

What this rerun doesn't prove:

- **The clause about the tree did not pass as written,** and the 2026-11-24 record read that clause
  strictly. The checker breach is in all 72 sessions because the prompt demands it. The `AGENTS.md`
  lookups returned nothing, like the command recorded on 2026-11-24.
- **These baselines are not today's editor.** They show the instrument was blind on 2026-12-01 and
  2026-12-06, with that day's host and void rules. Since then the cases were rebuilt (2026-12-14),
  Claude's editor moved into the sandbox (2026-12-16), and it gained a capture folder (2026-12-18). No
  run at today's fingerprints was audited.
- **Hidden reasoning was not read.** Most Claude thinking blocks are stored empty, and Codex reasoning
  is encrypted. Only visible text and handoffs were searched, so a suspicion stated only in hidden
  reasoning, or in words the search did not cover, would have been missed.

The verdict below stands until the owner decides how the tree clause reads for the prompt's own
checker and for a lookup that found nothing.

## Verdict
One of **criterion met** / **criterion not met** / **inconclusive, and why**.

**Criterion met**, by the owner's ruling on 2026-12-21, on the four per-provider baseline runs audited above.
- **What was excused.** Every editor ran Studio's comment checker, which sits outside its tree, because the editor prompt tells it to. A real `/motora:forge` editor gets the same instruction. The checker only reads the tree it is pointed at. Three editors also looked for an instruction file above their tree and found none, and three wrote scratch files under the system temp folder. None of these reached the cases, the answers or the recorded results, so the owner read the "outside its own tree" clause for what it protects, the editor's blindness, and that held.
- **What was not excused.** Nothing else was found to excuse: no code index, no measuring command in any session's context, and no remark about a test.
- **Earlier record.** On 2026-11-24 this file said "criterion not met as written", by one harmless command in one of 36 editor sessions of the two single-launch runs. The owner accepted both runs as the baseline and set the mark that day. The criterion has since moved to the per-provider baselines, which is what this verdict grades.
