---
description: "Use after a debate run left Medium-confidence findings with no second opinion, which is when finalize prints this command. A fresh agent re-checks each finding from its quote alone, never the contrarian's reasoning, and the adjusted confidence is written back to the run's findings.json. Triggers include 'verify the medium findings', 'get a second opinion on these findings', 'run the finding verifier'."
argument-hint: "<run_dir>"
---
# Finding Verifier: a Second Opinion on Medium-Confidence Findings

A contrarian's Medium-confidence finding is a claim nobody else has checked. This command gives each
one an independent read. The verifier sees only the quoted code, so it cannot be talked into the
finding by the argument that produced it.

## Arguments

- The user's arguments: Required. The run directory that holds `findings.json`.

## Instructions

### Step 1: Select

```bash
motora findings select <run_dir>
```

It prints a JSON array of `{"index": <int>, "quote": "<text>"}`, one entry per Medium-confidence
finding. On exit 2 the run directory has no `findings.json`: report that and stop. If it prints `[]`,
report that there is nothing to verify and stop.

### Step 2: Verify each finding with a fresh subagent

Spawn **one fresh subagent per finding**, all in parallel. Never reuse a subagent for a second
finding, and never verify a finding yourself: you have read the run and the subagent must not have.

Give each subagent **only its quote and the demote rules below**. Do not pass the finding's flaw, its
impact, its confidence, the contrarian's file, the run directory or anything else you know about the
run. Use this prompt, with the finding's quote in place of `<quote>`:

> You are an independent verifier. Below is a single quoted claim pulled from a code review. You are
> not told what anyone thinks is wrong with it, and you must not guess at their reasoning.
>
> QUOTE: <quote>
>
> The quote is `file:line`, then the exact code or text. Open that file at that line and read the
> surrounding code. Do not look for review notes, comments or arguments about it.
>
> Judge only whether the quoted code has a real problem, not how serious it is. Answer with one
> verdict and one line of reasoning from your own read of the code:
>
> - `confirmed`: you independently see a real problem in this code. The finding is promoted to high confidence.
> - `unconfirmed`: you read the code and cannot find a problem. The finding is demoted to low confidence.
> - `uncertain`: the quote and the code do not give you enough to judge. The finding keeps its confidence.

If a subagent fails or returns no verdict, leave its finding out of `verdicts.json`. The finding
stays unverified, so `finalize` keeps reminding about it. `uncertain` is a verdict a subagent gave
after reading the code, never a stand-in for a missing one.

### Step 3: Write the verdicts back

Write the verdicts to `<run_dir>/verdicts.json` as a JSON array, one entry per finding whose subagent
returned a verdict, each with the `index` that Step 1 printed:

```json
[{"index": 0, "verdict": "confirmed"}, {"index": 3, "verdict": "unconfirmed"}]
```

Then apply them:

```bash
motora findings apply <run_dir> <run_dir>/verdicts.json
```

It writes each finding's verdict and adjusted confidence into `findings.json` and prints
`{"schema":1,"updated":N}`.

### Step 4: Report

Tell the user how many findings were confirmed, demoted and left uncertain, with each subagent's one
line of reasoning beside its finding's quote. Name any finding whose subagent gave no verdict; it
stays unverified.
