---
description: "Use to audit and fix this repo's tests against the AI-TDD methodology: scenario-first tests, human-owned assertions, mutation verification, anti-pattern detection. Triggers include 'audit the tests', 'are these tests any good', and 'the tests pass but they do not test anything'. It is /motora:unstale aimed at the test suite, so it changes test code rather than documentation."
argument-hint: "[--focus unit|integration|<path>]"
allowed-tools: Bash(${CLAUDE_PLUGIN_ROOT}/bin/motora prompt:*)
---
!`"${CLAUDE_PLUGIN_ROOT}/bin/motora" prompt detest`

User arguments: $ARGUMENTS
