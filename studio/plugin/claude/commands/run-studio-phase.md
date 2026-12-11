---
description: "Use to decide whether something is worth building, or what would make it fun, when the question cuts across the whole studio rather than one specialty: runs a multi-role advocate/contrarian debate, by default one alignment round across every role followed by an integrator duel. Triggers include 'should we build this' and 'what makes this fun'. Heavier than /motora:run-phase, so reach for that one when a single discipline owns the question."
argument-hint: '--text "<idea>" [--depth <lite|full>] [--roles +role -role] [--role-pack <name>] [--max-iterations N] [--no-scopes] [--runtime <claude|codex>]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt run-studio-phase`

User arguments: $ARGUMENTS
