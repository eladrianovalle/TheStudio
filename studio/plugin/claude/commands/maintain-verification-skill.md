---
description: "Use to keep a repo's verification skill and feature map honest as the product changes, by hand or on a daily schedule. Reads every feature from source, drives every feature live from a fresh worktree of the default branch, and opens at most one PR of proven corrections to the skill's own directory. Triggers include 'audit the verify skill', 'is the feature map still right', and a scheduled daily maintenance run."
disable-model-invocation: true
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/studio prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/studio" prompt maintain-verification-skill`

User arguments: $ARGUMENTS
