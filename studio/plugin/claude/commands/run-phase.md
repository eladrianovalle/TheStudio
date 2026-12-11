---
description: "Use to decide whether something is worth building, or what would make it fun, through a structured advocate/contrarian debate in a single discipline: market, design, or tech. Triggers include 'should we build this' and 'what makes this fun'. Use /motora:run-studio-phase when the question cuts across several disciplines, and /motora:spec when the question is a feature's architecture."
argument-hint: '--phase <market|design|tech> --text "<idea>" [--depth <lite|full>] [--max-iterations N] [--runtime <claude|codex>]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt run-phase`

User arguments: $ARGUMENTS
