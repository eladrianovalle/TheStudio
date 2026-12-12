---
description: "Use at the end of a sprint to review every finished spec that still says status: approved with the human, one row each, and flip the ones they say yes to in a single ready-for-review pull request. Triggers include 'run the sprint review', 'which specs are finished', 'flip the finished specs to shipped', and a session brief pointing at /motora:sprint-review. A hold records what would make it a yes instead of flipping anything."
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt sprint-review`

User arguments: $ARGUMENTS
