---
description: "Use when the documentation no longer matches what the code does, which is most often right after shipping something. Audits the whole project for stale docs, outdated references, wrong counts, dead links and missing coverage, then fixes them in one pass. Triggers include 'the docs are out of date', 'update the README', 'bring the docs back in line', and finishing work that changed documented behavior. Use /detest for the test suite and /offload when CLAUDE.md is merely too long."
argument-hint: "[--focus docs|memory|<path>]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/studio prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/studio" prompt unstale`

User arguments: $ARGUMENTS
