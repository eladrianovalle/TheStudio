# Integration Guide

This doc explains how to use Studio from other repos. There is no importable Python API or hosted service. Treat Studio as a shared instructions generator plus artifact log.

---

## Recommended: the plugin and a pin

Install the Studio plugin, `motora`, once at user scope:

```bash
claude plugin marketplace add eladrianovalle/TheStudio
claude plugin install motora@motora
```

Then run `/motora:studio-setup` in a new repository: it pins the repository to a release with `motora init` and configures it. A repository the old installer set up runs `motora migrate` instead; see [Migrating a legacy install](./CLAUDE_CODE_USAGE.md#migrating-a-legacy-install).

---

## 1. Setting Up a Repository

### Checklist for Every Repo

1. **Fill in the bridge doc**
   - The first run writes `docs/studio-bridge.md` from [`STUDIO_BRIDGE_TEMPLATE.md`](./STUDIO_BRIDGE_TEMPLATE.md).
   - Fill in the project summary, canon table and prompt stub.
2. **Check the pin**
   - `.studio/VERSION` holds one release tag and is tracked in git. `motora where` reports which release runs here.
3. **Define canon**  
   - List the docs/data required for useful runs.  
   - Keep it updated so the assistant can reload context without guesswork.
4. **Decide where runs live**  
   - If you run from your project repo, artifacts default to `<project>/.studio/output/<phase>/run_*`.  
   - If you run inside Studio, artifacts stay in `<studio>/output/<phase>/run_*`.  
   - You can force a target repo with `STUDIO_ARTIFACT_ROOT=/absolute/path/to/repo`.

No other setup is required: zero API keys, zero services.

---

## 2. Integrating the Workflow

### Step A: Prepare from your repo

```bash
motora prepare --phase <market|design|tech|studio> \
  --text "Describe the idea or question" \
  --max-iterations 3 \
  --budget "$0-20/mo" \
  --role-pack studio_core \
  --roles +product +engineering +qa
```

**Inputs you can override**

| Flag | Description |
| --- | --- |
| `--phase` | One of `market`, `design`, `tech`, `studio`. |
| `--text` | The prompt/brief you want evaluated. |
| `--budget` | Only used by the studio phase (default `$0-20/mo`). |
| `--max-iterations` | Advocate↔Contrarian loops (default 3). |
| `--role-pack` | Studio-only pod presets stored in `role_packs/*.json`. |
| `--roles` | Studio-only overrides: `+role` to add, `-role` to drop from the selected pack. |

`--roles` supports both styles:
- `--roles +product +engineering +qa`
- `--roles=+product --roles=+engineering --roles=+qa`

Use `-role` tokens only when you explicitly need to remove a role from the selected pack.

**Outputs (always absolute paths)**  
```
<origin_repo>/.studio/output/<phase>/run_<phase>_<timestamp>/   # default when run outside Studio
<studio>/output/<phase>/run_<phase>_<timestamp>/                # when run inside Studio
  instructions.md        # what to paste into your assistant
  run.json               # metadata
  advocate_<n>.md / contrarian_<n>.md / implementation.md (non-studio)
  advocate--<role>--<n>.md / contrarian--<role>--<n>.md / integrator.md (studio)
```

Capture the printed `run_id` and `instructions.md` path; your prompts should reference them directly.

### Step B: Execute via your assistant

Use the prompt stub in your bridge doc. Remind the assistant to:
1. Read the bridge doc to understand canon + expectations.
2. Open the `instructions.md` file.
3. Follow the **Role Menu** in instructions:
   - Non-studio phases → write `advocate_<n>.md`, `contrarian_<n>.md`, then `implementation.md`.
   - Studio phase → write `advocate--<role>--NN.md` / `contrarian--<role>--NN.md` for every invited role until each contrarian returns `VERDICT: APPROVED`, then run the Integrator duel sections (`### Integrator Advocate`, `### Integrator Contrarian (VERDICT)`, `### Integrated Plan`) inside `integrator.md`.
4. Summarize the run in `summary.md` and flag any missing roles in `roles_needed.md` (optional) before you finalize.
5. Tell you when it’s finished so you can run finalize.

### Step C: Finalize + log

```bash
motora finalize --phase <phase> \
  --run-id run_<phase>_<timestamp> \
  --status completed
```

Finalize will fail with a checklist if required files are missing (see README). For Studio phase it also reports which roles never produced both advocate and contrarian files; close those loops or note a follow-up before calling the run complete. Once finalize passes, the active artifact root gets refreshed indexes/logs (`<active_output_root>/index.md`, `<active_knowledge_root>/run_log.md`).

---

## 3. Running Commands Outside Claude Code

In a terminal, CI or Codex, `motora` is not on `PATH`. Run Studio commands through the `motora` convention in [`STUDIO_BRIDGE_TEMPLATE.md`](./STUDIO_BRIDGE_TEMPLATE.md): it names the launcher's path in your cache, and the launcher downloads the pinned release on first use.

---

## 4. Automation Ideas

| Need | Approach |
| --- | --- |
| Run Studio on every feature branch | Include “Prepare Studio run” in your PR checklist; attach run folder + summary link in PR template. |
| Slack/Teams share-outs | Link to `<artifact_root>/output/<phase>/run_*/summary.md` (or `<repo>/.studio/output/...` when run outside Studio). The assistant can paste highlights into chat if you give it the path. |
| Rehydrating context | Add a section to each repo’s bridge doc summarizing recent run IDs and verdicts so the assistant can jump straight in. |

---

## 5. Troubleshooting Integration

| Problem | Fix |
| --- | --- |
| Team member doesn’t have Studio | Install the plugin (`claude plugin install motora@motora`). Outside Claude Code, the `motora` convention downloads the pinned release on first use. |
| Assistant forgets to save artifacts | Update the bridge prompt stub to explicitly say “save outputs to `<run_dir>/advocate_1.md` etc.” and remind the assistant after each iteration. |
| Run folders piling up | Use `.studio/output/index.md` (project-local) or `output/index.md` (Studio-local) to prune stale runs or create a clean-up task that archives old directories (never delete active ones). |
| Need a different expert voice | Add/override roles via `studio.manifest.json` in your repo and remind the assistant to read it. |

---

## 6. Reference Docs

- [README.md](../../README.md): top-level overview and testing notes.
- [CLAUDE_CODE_USAGE.md](./CLAUDE_CODE_USAGE.md): Claude Code slash commands and agent workflow.
- [API.md](./API.md): command/JSON schema for `run_phase.py`, metadata, and logs.
- [STUDIO_BRIDGE_TEMPLATE.md](./STUDIO_BRIDGE_TEMPLATE.md): copy/paste contract for every repo.

Keep these documents synchronized whenever the workflow changes.
