---
description: "Use to draft a message a person will paste and send: a chat reply, an update to a channel, a PR or issue comment, an email. Puts the point and the ask first, keeps only what supports them, checks it with a linter, and saves it to a file whose path it hands over, so a copy never breaks lines. Triggers include 'draft a message to X', 'write me the reply', 'write that up so I can paste it', and naming a platform such as Slack, Discord, GitHub or email. Never sends anything itself."
argument-hint: "<who it's for and what it's about> [--to slack|discord|github|plain]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/studio prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/studio" prompt message-draft`

User arguments: $ARGUMENTS
