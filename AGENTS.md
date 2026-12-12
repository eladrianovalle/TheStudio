# Studio workflows in Codex

Read `CLAUDE.md` first: its rules apply to Codex too. For Studio's `/motora:spec`, `/motora:forge`, `/motora:run-phase` and `/motora:run-studio-phase`, run `motora prompt <name>` and follow what it prints. Studio's instructions write every Studio command as `motora <arguments>`. Run it as written when `motora` is on your PATH. Otherwise run `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher/studio/plugin/claude/bin/motora" <arguments>`. If that file is missing, first run `git clone --depth 1 https://github.com/eladrianovalle/TheStudio.git "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher"`.

This is Studio's own checkout: it has no pin, so `motora` runs the working tree. Codex starts the advocate or writer and Claude reviews. The CLI handles both directions when a caller chooses the starting runtime. Use the generated `debate-role` instructions for each phase artifact and the `forge` subcommand for builds.
