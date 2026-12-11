# Studio workflows in Codex

Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/studio:spec`, `/studio:forge`, `/studio:run-phase` and `/studio:run-studio-phase`, run `studio prompt <name>` and follow what it prints. Studio's instructions write every Studio command as `studio <arguments>`. Run it as written when `studio` is on your PATH. Otherwise run `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher/studio/plugin/claude/bin/studio" <arguments>`. If that file is missing, first run `git clone --depth 1 https://github.com/eladrianovalle/TheStudio.git "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher"`.

This is Studio's own checkout: it has no pin, so `studio` runs the working tree. Codex starts the advocate or writer and Claude reviews. The CLI handles both directions when a caller chooses the starting runtime. Use the generated `debate-role` instructions for each phase artifact and the `forge` subcommand for builds.
