---
description: "Use when someone needs to hand-test the running product rather than watch tests pass. Detects what the repo builds and stands up a live version of it, then hands over the entry point and a short golden path to click through. Triggers include 'let me try it', 'can I see it running', and 'stand it up'. This is not an automated test; it exists for the checks only a person at the screen can make."
argument-hint: "[--focus <target>] [--teardown]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt smoke`

User arguments: $ARGUMENTS
