---
description: "Use when a repo that installed Studio has no scripted way for an agent to launch, drive and capture its running product. Studies the repo, writes a verification skill and a feature map into .claude/skills/verify-<app>/, proves them once end to end, and leaves them uncommitted for review. Triggers include 'make a verify skill for this repo', 'teach agents to drive the app', and /motora:forge editors grading criteria unverifiable because they could not run the product."
disable-model-invocation: true
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt create-verification-skill`

User arguments: $ARGUMENTS
