---
description: "Use to configure this project's Studio installation: role packs, personas, the /forge gate commands for tests, linting and mutation, and the unstale and smoke profiles. Triggers include 'configure Studio', 'set up the forge gates', and /forge refusing to run because this repo has no gate configuration. Run it after installing Studio somewhere new, and again whenever the wizard's version changes."
argument-hint: "[--status] [--defaults]"
---

# Studio Setup Wizard

Configure this project's Studio installation: role packs, role/phase-persona customization, unstale and smoke profiles, the `/forge` gate commands, cleanup settings.

## Arguments

- `$ARGUMENTS`: Optional. Pass `--status` to check current config, or `--defaults` to apply all defaults without prompts.

## Instructions

You are running the Studio setup wizard. This walks the user through configuring their Studio installation. Follow these steps exactly:

**Studio path:** Use `.studio/source/run_phase.py` for all commands below. If that file does not exist but `studio/run_phase.py` does, use `studio/run_phase.py` instead (you are in the Studio source repo).

### Step 0: Check Arguments

If the user passed `--defaults`, apply defaults and stop:

```bash
python ".studio/source/run_phase.py" setup --target . --defaults
```

Report what was applied and stop.

If the user passed `--status`, show status and stop:

```bash
python ".studio/source/run_phase.py" setup --target . --status
```

### Step 1: Verify Installation

Check that `.studio/VERSION` exists in this project. If not, tell the user:

> Studio isn't installed in this project. Install it from a checkout of the Studio source repo: `python studio/run_phase.py init --target /path/to/this/project`.

And stop.

### Step 2: Check Current Setup Status

```bash
python ".studio/source/run_phase.py" setup --target . --status
```

If all steps are already configured, tell the user their setup is complete. Ask if they want to reconfigure anything. If not, stop.

If steps are pending, tell the user which ones need configuration and proceed.

### Step 3: Role Pack Selection

Read the available role packs:

```bash
ls ".studio/source/role_packs/"
```

Read each pack file to get names, descriptions, and roles. Present them as a numbered list:

```
Available role packs:
1. studio_core — Default pod: marketing, product, design, art, engineering, test_engineer, qa
2. studio_core_with_ml — Core + ML and PMM
```

Ask the user: **"Which role pack fits your project? (pick a number, or type a pack name)"**

After they choose, read the full role catalog from the manifest:

```bash
python -c "import json; m=json.load(open('.studio/source/studio.manifest.json')); [print(f'  {k}: {v[\"title\"]}') for k,v in m['roles'].items()]"
```

Ask: **"Want to add (+) or remove (-) any individual roles? (e.g., '+ml -art', or 'none')"**

Apply the choice:

```bash
python ".studio/source/run_phase.py" setup --target . --role-pack <name> --roles <overrides>
```

### Step 4: Role Customization (Optional)

Ask: **"Do you want to customize any role's focus areas or deliverables? Most users skip this; the defaults are solid."**

If the user says no/skip, apply empty customization to mark the step complete:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"role_customizations": {}}'
```

If yes, for each role the user wants to customize:

1. Read the role's current definition from the manifest and show it:
   - Title
   - Advocate focus
   - Contrarian focus
   - Deliverables
   - Escalation triggers

2. Ask what they want to change. Valid fields: `title`, `advocate_focus`, `contrarian_focus`, `deliverables`, `escalate_on`.

3. Build a JSON answers file with the customizations and apply:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '<json with role_customizations>'
```

### Step 5: Phase Persona Customization (Optional)

The single-phase advocate / contrarian / implementer / integrator personas ship as
stack-neutral defaults (e.g. tech advocate = "Technical Architect"). A project can
tailor them per phase, writing `.studio/personas.toml`, so a Rust repo gets a
"Rust Systems Architect" instead.

Ask: **"Do you want to tailor the phase personas to your tech stack? Most users skip this; the neutral defaults are fine."**

If the user says no/skip, apply empty customization to mark the step complete (no file written, neutral defaults stand):

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"persona_customizations": {}}'
```

If yes, for each phase the user wants to customize (`market`, `design`, `tech`, `studio`):

1. Valid string keys per phase: `advocate`, `contrarian`, `notes`. `integrator` is allowed **only** under `studio`. A nested `implementer` table (keys `title`, `deliverables`) is allowed for `market`/`design`/`tech` only, not `studio`.

2. Build a JSON answers file with the customizations and apply:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '<json with persona_customizations>'
```

### Step 6: Unstale Audit Configuration (Optional)

The `/unstale` staleness audit self-detects your stack (Rust / Unity / Node / Python / Go) from marker files at run time, so this step is optional. Pin exact commands and file globs only when detection isn't precise enough. It writes `.studio/unstale.toml`.

Ask: **"Want to pin the `/unstale` audit's commands and file globs for this repo? Most users skip this; `/unstale` auto-detects the stack."**

If the user says no/skip, mark the step complete (no file written, self-detection stands):

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"unstale_config": {}}'
```

If yes, sniff the stack to get a starting point and show it:

```bash
python -c "import sys; sys.path.insert(0, '.studio/source'); import json, setup; print(json.dumps(setup.suggest_unstale_from_stack('.'), indent=2))"
```

Present the suggested `snapshot` commands and `audit` globs. Let the user edit any of: `snapshot.test_count`, `snapshot.module_inventory`, `snapshot.cli_help`, `audit.doc_globs`, `audit.source_globs`, `audit.cross_refs`. If the sniff returns `{}` (unknown stack), ask the user for the test command and source globs directly, or let them skip. Then apply:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '<json with unstale_config>'
```

### Step 6.5: Smoke Test Configuration (Optional)

`/smoke` stands up a live, running version of what this repo builds so the user can hand-test it (a web app on a URL, a game in Play mode, a service on a port, a CLI). It self-detects the stack from marker files, so this step is optional. Pin exactly what "live" means for the repo only when detection isn't precise enough. It writes `.studio/smoke.toml`.

Ask: **"Want to pin how `/smoke` stands up a live version of this project? Most users skip this; `/smoke` auto-detects how to run it."**

If the user says no/skip, mark the step complete (no file written, self-detection stands):

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"smoke_config": {}}'
```

If yes, sniff the stack to get a starting point and show it:

```bash
python -c "import sys; sys.path.insert(0, '.studio/source'); import json, setup; print(json.dumps(setup.suggest_smoke_from_stack('.'), indent=2))"
```

Present the suggested profile. Let the user edit any of: `kind` (`web`/`game`/`service`/`cli`/`desktop`/`library`/`custom`), `setup`, `build`, `launch`, `url`, `ready_probe`, `ready_log`, `golden_path`, `teardown`. If the sniff returns `{}` (unknown stack), ask the user how they normally run the project, or let them skip. Then apply:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '<json with smoke_config>'
```

### Step 6.75: Forge Gate Commands (no questions)

`/forge` checks every unit it builds by running this repo's tests, its linter and its mutation
tool. This step always leaves `.studio/implementation_loop.toml` behind, so those commands are in a
file you can read and edit instead of being invisible. It guesses a starting point from the marker
files at the repo root: when it recognises the stack the file arrives filled in, and when it does
not it arrives blank, with every key present and a note saying which one to write. Either way the
first line says setup wrote it, and setup never touches a file that is already there.

Ask nothing here. Just run it:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"implementation_loop_config": {}}'
```

Then relay what it printed:

- **It wrote the file filled in.** Tell the user which test command it detected and that they can
  edit the file if it's wrong.
- **It wrote a blank template** ("Wrote … as a blank template"). Studio recognised nothing at this
  root, or two stacks at once, so it wrote the file with every key empty. The file itself says what
  was found and why it is no help. Offer to fill in `gate.test_command` once the user says what
  runs this repo's tests; `/forge` refuses to start until that line has a command in it.
- **It kept an existing file.** The user already has an override; setup never overwrites one.

### Step 7: Cleanup Settings

Show the defaults:

```
Artifact cleanup defaults:
  TTL: 30 days (runs older than this are automatically deleted)
  Size limit: 900 MB (oldest runs deleted when exceeded)
```

Ask: **"Want to change artifact retention settings? (yes/no)"**

If no, apply defaults:

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"cleanup": {"ttl_days": 30, "size_limit_mb": 900}}'
```

If yes, ask for TTL (days) and size limit (MB), then apply.

### Step 8: Project commands and skills

Run the preview and show the user the paths it lists.

```bash
python ".studio/source/run_phase.py" setup --target . --list-claude-sources
```

Show the candidates and excluded paths. Explain that project commands and skill directories move to `claude-sources/` and relative links keep them available under `.claude/`. If the preview lists temporary links, explain that conversion also checks them for an interrupted move.

Ask **"Move these project commands and skills to claude-sources/?"** Wait for the user's answer. For yes, run

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"claude_sources": {"convert": true}}'
```

For no or skip, record the default choice with

```bash
python ".studio/source/run_phase.py" setup --target . --answers '{"claude_sources": {"convert": false}}'
```

Relay the result. If conversion fails, show the reported paths, explain that the step is pending, and stop there.

### Step 9: Summary

Show the final configuration:

```bash
python ".studio/source/run_phase.py" setup --target . --status
```

Tell the user:

> Setup complete! You can re-run `/studio-setup` anytime to reconfigure, or `/studio-setup --status` to check your current config.

## Key Rules

- **Always show defaults** and explain what each setting does before asking
- **Accept "defaults" or "skip"** for any step; never force the user through every question
- **One step at a time:** don't dump all questions at once
- **Apply each step immediately** via CLI; don't batch them. This way partial completion is preserved if the user stops mid-wizard
- **Never skip a pending step silently:** always at least mention it and offer the default
- When showing roles, include their title so the user knows what each one does
