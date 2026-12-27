---
description: "Use on a board drawn in this repository to see every frame's state and next step, and to build the ready frames. Triggers include 'show the board', 'what is ready to build', 'build the ready frames' and 'build H'. It never draws on the board, and leaves every step that belongs to a person to that person."
argument-hint: '[build [<address>]]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt board`

User arguments: $ARGUMENTS
