# Studio workflows in Codex

For `/spec`, `/forge`, `/run-phase` and `/run-studio-phase`, follow the matching file under `.claude/commands/`. Use `studio/run_phase.py` in this checkout. Codex starts the advocate or writer and Claude reviews. The CLI handles both directions when a caller chooses the starting runtime. Use the generated `debate-role` instructions for each phase artifact and the `forge` subcommand for builds.
