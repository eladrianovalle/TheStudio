---
description: "Use to see where every design-board note marked ready to build stands, to approve status comments and the document mirror back to the board, and to take a ready note to a draft PR built by /motora:forge. Triggers include 'show the board', 'what is ready to build', 'build 3', 'resume 3' and 'post the statuses'. It reads the board only through calls the board tool prints, and writes nothing without a yes."
argument-hint: '[build N | resume N]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt board`

User arguments: $ARGUMENTS
