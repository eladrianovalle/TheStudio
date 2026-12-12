---
description: "Use after a debate run left Medium-confidence findings with no second opinion, which is when finalize prints this command. A fresh agent re-checks each finding from its quote alone, never the contrarian's reasoning, and the adjusted confidence is written back to the run's findings.json. Triggers include 'verify the medium findings', 'get a second opinion on these findings', 'run the finding verifier'."
argument-hint: "<run_dir>"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt finding-verifier`

User arguments: $ARGUMENTS
