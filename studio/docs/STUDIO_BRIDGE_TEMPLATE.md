# Studio ↔ Project Bridge Template

Copy this into a repo that uses Studio, as `docs/studio-bridge.md`. Studio writes it for you on the first run in a new repo, substituting the Studio path; the rest is yours to fill in.

Its job is to hold the two things Studio cannot work out for itself: what this project *is*, and which documents count as canon here. Everything about how to drive Studio lives in the slash commands and in the coding-principles block injected into your `CLAUDE.md` — this file deliberately does not repeat it.

## 1. What this project is
- **Project:** `<PROJECT_NAME>` — one line an outsider would understand.
- **Why it uses Studio:** one line. For example, "we stress-test design decisions before building them."
- **Where the current plan lives:** link the roadmap, milestone or issue an agent should read for recency.

## 2. Studio location
- Studio root: set via the `STUDIO_ROOT` environment variable (e.g., `export STUDIO_ROOT="/path/to/studio"`).
- Use `/studio:run-phase`, `/studio:run-studio-phase`, `/studio:spec`, `/studio:forge` and `/studio:studio-setup` for Claude Code workflows; the Studio plugin supplies them. In Codex, run `studio prompt <name>` and follow what it prints. Studio runs the advocate on the starting host and the reviewer on the opposite host. To build with a Codex writer and Claude editor from a terminal, run `studio forge --runtime codex --spec <slug> --unit <unit_id>`.
- Studio's instructions write every Studio command as `studio <arguments>`. Run it as written when `studio` is on your PATH. Otherwise run `python3 "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher/studio/plugin/claude/bin/studio" <arguments>`. If that file is missing, first run `git clone --depth 1 https://github.com/eladrianovalle/TheStudio.git "${XDG_CACHE_HOME:-$HOME/.cache}/studio/launcher"`.
- The one line in `.studio/VERSION` pins a Studio release tag. `studio` runs that release from a cache in your home directory; `studio where` reports which release runs here. To change release, edit that line.
- Artifacts land in this repo under `.studio/output/`. Override with `STUDIO_ARTIFACT_ROOT` if you need them elsewhere.

## 3. Canon
The documents that count as authoritative here, so an agent has the full picture and does not invent one. Keep this current — a stale canon list is worse than none, because it is trusted.

| Canon doc | Why it matters | Last updated |
| --- | --- | --- |
| `<path>` | `<what it settles>` | `<YYYY-MM-DD>` |

## 4. Maintenance
- Update the Studio path here if the repo moves or `STUDIO_ROOT` changes.
- For the first cross-provider rollout, run `python studio/run_phase.py update --target <project>` from the updated Studio source checkout to install routing and Codex workflow guidance together.
- Each session opens with a short brief, automatically. A SessionStart hook nudges you to run `/studio-update` when your installed Studio falls behind upstream, and names one unit an approved spec under `.studio/specs/` planned that nothing ever built, with the `/forge` command that continues it. Quiet when there is neither. Turn it off with `studio update --no-hook` or an empty `.studio/update-check.off`.
- Studio's specs and their evidence files under `.studio/specs/` are **tracked docs meant to be committed** — unlike `.studio/output/` and `.studio/knowledge/`, which must not be. If your `.gitignore` ignores `.studio/`, git silently refuses to track them, and the obvious one-line fix does not work: git cannot re-include a file whose parent directory is excluded, so `!.studio/specs/` under a `.studio/` rule does nothing. Use this form:

  ```gitignore
  .studio/*
  !.studio/specs/
  ```

  Confirm with `git ls-files .studio/specs/`, which prints the tracked paths. Do **not** use `git check-ignore -v` here: on a negated pattern its output reads as a match either way, and it will tell you the file is ignored when it is not.
