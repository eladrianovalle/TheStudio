# Studio ↔ Project Bridge Template

Copy this into a repo that uses Studio, as `docs/studio-bridge.md`. Studio writes it for you on the first run in a new repo, and it is yours to fill in.

Its job is to hold the two things Studio cannot work out for itself: what this project *is*, and which documents count as canon here. Everything about how to drive Studio lives in the slash commands — this file deliberately does not repeat it.

## 1. What this project is
- **Project:** `<PROJECT_NAME>` — one line an outsider would understand.
- **Why it uses Studio:** one line. For example, "we stress-test design decisions before building them."
- **Where the current plan lives:** link the roadmap, milestone or issue an agent should read for recency.

## 2. Running Studio
- Use `/motora:run-phase`, `/motora:run-studio-phase`, `/motora:spec`, `/motora:forge` and `/motora:studio-setup` for Claude Code workflows; the Studio plugin supplies them. In Codex, run `motora prompt <name>` and follow what it prints. Studio runs the advocate on the starting host and the reviewer on the opposite host. To build with a Codex writer and Claude editor from a terminal, run `motora forge --runtime codex --spec <slug> --unit <unit_id>`. Forge refuses an editor whose provider is over its measured mark, and says which editor to use instead.
- Studio's instructions write every Studio command as `motora <arguments>`. Run it as written when `motora` is on your PATH. Otherwise let `<tag>` be the one line of the repository's `.studio/VERSION`, or `main` where there is none, and run `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>/studio/plugin/claude/bin/motora" <arguments>`. If that file is missing, first delete the folder `${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>` if it is there, then run `git clone --depth 1 --branch <tag> https://github.com/eladrianovalle/TheStudio.git "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launchers/<tag>"`.
- The one line in `.studio/VERSION` pins a Studio release tag. `motora` runs that release from a cache in your home directory; `motora where` reports which release runs here. To change release, edit that line.
- Artifacts land in this repo under `.studio/output/`. Override with `STUDIO_ARTIFACT_ROOT` if you need them elsewhere.

## 3. Canon
The documents that count as authoritative here, so an agent has the full picture and does not invent one. Keep this current — a stale canon list is worse than none, because it is trusted.

| Canon doc | Why it matters | Last updated |
| --- | --- | --- |
| `<path>` | `<what it settles>` | `<YYYY-MM-DD>` |

## 4. Maintenance
- To move to a newer Studio release, edit the tag in `.studio/VERSION` and commit it.
- Each session opens with a short brief, automatically, when the Studio plugin is installed. It names one unit an approved spec under `.studio/specs/` planned that nothing ever built, with the `/motora:forge` command that continues it. Quiet when there is nothing to say. Turn it off with an empty `.studio/update-check.off`.
- The pin `.studio/VERSION`, and Studio's specs and their evidence files under `.studio/specs/`, are **tracked files meant to be committed** — unlike `.studio/output/` and `.studio/knowledge/`, which must not be. If your `.gitignore` ignores `.studio/`, git silently refuses to track them, and the obvious one-line fix does not work: git cannot re-include a file whose parent directory is excluded, so `!.studio/VERSION` under a `.studio/` rule does nothing, and `motora init` refuses to write a pin git would ignore. Use this form:

  ```gitignore
  .studio/*
  !.studio/VERSION
  !.studio/specs/
  !.studio/board.json
  !.studio/frames/
  !.studio/deliveries/
  ```

  The last three lines matter only with a drawn board (`motora frames`): they keep its declaration, its decision files and its delivery records tracked, so your own `git add` works on them.

  Confirm with `git ls-files .studio/VERSION .studio/specs/`, which prints the tracked paths. Do **not** use `git check-ignore -v` here: on a negated pattern its output reads as a match either way, and it will tell you the file is ignored when it is not.
