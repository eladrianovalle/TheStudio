---
description: "Use to see where every design-board note marked ready to build stands, to approve status comments and the document mirror back to the board, and to take a ready note to a draft PR built by /motora:forge. On a drawn board, use it to see every frame's state and next step and to build the ready frames. Triggers include 'show the board', 'what is ready to build', 'build 3', 'resume 3', 'build the ready frames' and 'post the statuses'. It reads a board that is not drawn only through calls the board tool prints, and writes nothing to it without a yes."
argument-hint: '[build N | resume N | build [<address>]]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt board`

User arguments: $ARGUMENTS
