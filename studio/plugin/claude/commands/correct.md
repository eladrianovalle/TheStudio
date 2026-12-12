---
description: "Use when you have just corrected an agent and want the mistake made impossible next time, or with no argument to find the mistakes that keep happening. Triggers include 'that's the same mistake again' and 'make this a check'."
argument-hint: "[the correction, in your words]"
disable-model-invocation: true
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt correct`

User arguments: $ARGUMENTS
