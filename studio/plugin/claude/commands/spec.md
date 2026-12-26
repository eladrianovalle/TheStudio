---
description: "Use before building any non-trivial feature, to settle its architecture before code exists. Runs a discovery plus advocate/contrarian debate and writes the tracked spec the build then follows, with acceptance criteria /motora:forge reads directly. Triggers include 'map out the architecture for X', 'write the spec for X', 'how should we build X', and noticing that a plan contains a feature nobody has designed yet. Produces a document, not code. Skip it for one-line fixes and obvious tweaks; use /motora:forge to build what it specifies."
argument-hint: '"<feature>" [--ticket <id>] [--id <slug>] [--max-iterations N] [--runtime <claude|codex>] [--frame <frame id>] [--plan]'
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt spec`

User arguments: $ARGUMENTS
