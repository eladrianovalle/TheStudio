# Saved editor sessions

Real `/forge` editor sessions, recorded with `forge_host.mjs replay-editor` on a throwaway tree in
`~/.studio/checkouts/` on 2026-12-01 (Claude Code 2.1.333, Codex CLI 0.172.0). Each file sits at its
path relative to the provider's home: `claude/` for `~/.claude`, `codex/` for `~/.codex`.

| Session | Provider | What it shows |
|---|---|---|
| `claude/projects/*donS3Z/25023c9a-….jsonl` | Claude | A replay with tool-result turns |
| `claude/projects/*jcIgeU/c4f40548-….jsonl` and its `tool-results/` folder | Claude | A replay whose long test output spilled to a file in the session's own folder |
| `codex/sessions/2026/12/01/rollout-…-01a231d6-….jsonl` | Codex | A replay |

`launch/` holds the host state each replay printed, which carries the `request_sha256` and session id.

Personal details were replaced before checking in: home paths, names, email, account and
organisation ids, and the text of the global `CLAUDE.md` (kept as an empty instructions entry). The
Codex session also had its saved approved-command list emptied and its installed tool servers
replaced with one `mcp__example` entry. Every record and field is otherwise as the CLI wrote it.
