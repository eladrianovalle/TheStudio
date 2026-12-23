---
feature: Engine facts and web game gates
slug: engine-facts-and-web-gates
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261211_023633
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-11
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# Engine Facts and Web Game Gates — Architecture Spec

## In Plain Language

Agents write code for the engine version they remember, not the one a game pins, and engines such
as three.js rename and remove APIs between releases. Another failure passes every gate Studio runs
today: an asset optimizer can merge, rename or drop the named parts of a model ("nodes") that game
code looks up.

A **fact sheet** in the game repository lists superseded APIs, each with a code pattern, the
replacement, a source, and the version and date it was checked against. A check fails matching code
and prints the replacement, so the agent learns the fact when it needs it. A change that bumps a
pinned package must re-check its facts; drift someone else left only warns.

Studio's game pack gains a **measuring tool** that counts required node names missing from
optimized models. Studio's pack check judges its numbers, and a check that could not run fails and
says why.

## Architecture at a Glance

```mermaid
flowchart TD
    subgraph Repo["Consuming repo"]
        Sheet[".studio/engine-facts.toml"]
        Lock["package.json and package-lock.json"]
        AssetCmd["its asset command<br/>runs the tool, passes its report on"]
        Names["required-nodes list"]
    end
    subgraph Studio["Studio"]
        Facts["engine_facts.py<br/>check-engine-facts"]
        Gltf["gltf_named_nodes.mjs"]
        Judge["packs.py<br/>check-packs"]
        Final["final check after the editor"]
        Brief["session brief"]
    end
    Gate["/forge writer gate"] --> Facts
    Gate --> Judge
    Sheet --> Facts
    Lock --> Facts
    Judge -->|runs| AssetCmd
    AssetCmd -->|runs| Gltf
    Names --> Gltf
    AssetCmd -->|merged report on stdout| Judge
    Final --> Facts
    Final --> Judge
    Sheet --> Brief
```

The fact check is a static-check line in the repository's config. It fails on a match, or on drift
this change caused. The asset path reuses `check-packs`: the repository's command runs the tool and
passes its report fragment on intact, and `check-packs` judges every number. The final check reruns
both checks on the tree the editor kept.

## How It Works (Technical)

### Components

| File | Change |
|---|---|
| `studio/packs/game/pack.json` | kind `gltf_nodes` (unit 1) |
| `studio/packs/game/tools/gltf_named_nodes.mjs` | new, no dependencies (unit 1) |
| `studio/packs.py` | department key `required_kinds` (unit 1) |
| `studio/packs/game/ASSET_PIPELINE.md` | the kind and the amended pack rule (unit 1) |
| `studio/engine_facts.py`, `studio/packs/game/ENGINE_FACTS.md` | new: the fact checker and its guide (unit 2) |
| `studio/run_phase.py` | `check-engine-facts` (unit 2) and a session-brief block (unit 3) |
| `studio/impl_loop.py`, `studio/forge.py` | record field `fact_check`, run by the final check (unit 3) |

No prompt, persona, wizard step or line of `forge_host.mjs` changes.

### Pack changes

```toml
[packs.game.art]
asset_command = "node tools/measure-assets.mjs"
routes = ["code-built", "hand-authored"]
required_kinds = ["gltf_nodes"]
```

`required_kinds` is optional: a report with no asset of a listed kind fails, naming the kind.
`report_problems` passes `{"assets": []}`, so without it a skipped tool would read as clean. A
tool's `--route` must be one of the repository's routes; a repository that commits `.glb` files
needs `hand-authored` anyway, for the code-only rule.

The tool exits 0 with a report fragment on stdout, or 3 when not assessed: empty stdout, and
`not assessed:` with the cause and the affected input on stderr. The asset command forwards a
non-zero exit, and `check-packs` fails it.

### Named nodes in optimized glTF

```
node <studio>/packs/game/tools/gltf_named_nodes.mjs --required art/required-nodes.json --root build/optimized --route hand-authored
```

The list maps model paths under `--root`, the optimizer's output, to the names the code looks up:
`{"models/hero.glb": ["Muzzle", "Hand_R"]}`. The tool reads each model's glTF JSON, takes the scene
that `scene` names or the only scene, and walks its roots and children. A name found only elsewhere
counts as missing. With `Hand_R` dropped, stderr names it and stdout gets:

```json
{"assets": [{"id": "gltf_nodes:build/optimized/models/hero.glb", "kind": "gltf_nodes",
  "route": "hand-authored", "metrics": {"missing_named_nodes": {"value": 1, "max": 0}}}]}
```

### Engine fact sheet

The sheet is always `.studio/engine-facts.toml`. The fact below is a placeholder, not a claim about
three.js.

```toml
max_age_days = 90
manifest = "package.json"

[packages.three]
declared = "0.187.0"
locked = "0.187.0"

[[facts]]
id = "three-old-thing"
package = "three"
verified = "2026-12-10"
verified_version = "0.187.0"
pattern = 'THREE\.OldThing\b'
paths = ["src/*"]
exclude = ["src/vendor/*"]
replacement = "Use NewThing from 'three'."
source = "https://example.com/three/migration-guide"
```

`max_age_days` and `manifest` are optional, defaulting as shown. `declared` is the manifest's string,
a range or an exact pin, and `locked` the resolved version; a package with no facts records versions
but no dated API review. Each fact needs every key but `exclude`, a `verified` date not in the
future, and a `pattern` that compiles as a Python regular expression, searched over each whole file.
Globs are `fnmatch`, where `*` crosses `/`. Unknown keys are refused.

**`check-engine-facts [--base REV]`** runs from the git top level over the files
`git ls-files --cached --others --exclude-standard -z` lists. `--base` defaults to `HEAD`, the
unit's base while the writer's change is uncommitted; CI passes the unit start or the merge base. A
match prints:

```
src/loop.js:14: three-old-thing matches THREE.OldThing
Fix: Use NewThing from 'three'. Source: https://example.com/three/migration-guide (verified 2026-12-10 against three 0.187.0)
See <engine>/packs/game/ENGINE_FACTS.md
```

`<engine>` is the pinned engine's directory, printed in full, the way `check-packs` prints a pack doc.

Exit 0 is clean or warnings only. Exit 1 is a match or drift this change caused. Exit 2 is not
assessed, with the path and the cause: no sheet or an invalid one, a missing or unsupported
lockfile, a manifest the lockfile lacks, a bad `--base`, or no git tree.

**Fail or warn.** Each claim is judged alone: a package's `declared` and `locked`, and each fact's
`verified_version`. "This change" runs from `--base` to the working tree; a file absent at base
counts as changed. A claim that is wrong now fails if this change moved its package's version
(naming old and new versions and each fact to re-verify) or wrote the claim itself (naming the claim
and the locked version, never saying the package moved). A claim already wrong at base warns, even
when this change edits other facts, as does a fact older than `max_age_days`.

**Reading the lockfile.** Only a root `package-lock.json` with `lockfileVersion` 2 or 3. The consumer
entry, `packages[<manifest directory relative to the lockfile's>]`, must exist. The version comes
from the nearest `node_modules/<name>` entry, walking up from the manifest's directory as npm nests
packages. A `link` entry is read from the entry its `resolved` names. A nearest entry with no version
exits 2 rather than borrow one from higher up, and so does a manifest missing from the lockfile
rather than borrow a same-named root dependency.

**At the final check.** When a `static_checks` entry's last word is `check-engine-facts`, both launch
paths (`forge.py` and `impl_loop.py --branch`) record `fact_check`: Studio's own
`check-engine-facts --base <base_sha>`, quoted as `pack_check_command` quotes. Older records read it
as `null`. `_check_record` runs it on the kept tree and adds `facts-failed` on a non-zero exit, so a
bump the editor kept fails the unit.

**At session start.** `engine_facts.session_note(target)`, in its own `try` block after the pack
block, reads the three files, runs nothing, and names each package behind its lockfile with its fact
ids.

### Installed paths

A repository runs the pinned engine (`specs/pinned-engine.md`), so the commands are
`motora check-engine-facts` and `node "$(motora where --engine-dir)/packs/game/tools/<tool>.mjs"`.
Every file under `studio/` except the tests ships in the engine, so no file list changes.

## Key Decisions

- **A fact is a checkable rule** (owner). The failure message delivers it, and each repository scopes
  its patterns because one can misfire. A prose sheet was rejected: its date check only proves
  someone edited a date.
- **The pack ships the tool, and Studio only judges** (owner). This amends `specs/pack-mechanism.md`'s
  "Shipped as data. No pack-specific Python." to: no pack-specific logic in Studio's own code, but a
  pack may carry a measuring tool. Rejected: a contract each game implements, which the owner
  doubted could be enforced.
- **Not assessed fails** (owner). The host counts only exit 0 as passed, so a silent skip would read
  as clean.
- **Block only the bump** (owner), judged per claim, so editing one package's fact never turns
  another's inherited drift into a failure.
- **npm lockfile versions 2 and 3 only**, settled by fact: on 2026-12-10 every current adopter used npm
  `package-lock.json` with `lockfileVersion` 3. Version 1 keeps its tree under `dependencies`, and
  pnpm and yarn lockfiles need parsers the standard library lacks. Any other lockfile exits 2 as not
  assessed, with the path and the reason.
- **Explicit registration, rerun at the end.** `load_knobs` adds only the pack check to
  `static_checks`. A deleted sheet then exits 2 instead of going quiet, and the final check runs
  Studio's own checker rather than the repository's commands.
- **The lockfile, never `node_modules`**, since yesterday's install can match the sheet after today's
  lockfile change. A date and version on each fact stop one refreshed fact vouching for its siblings.
- **New kinds go inside `art`**, because `packs.py` requires every department of a used pack.
- **The fact guide is a pack doc.** An `ENFORCED` row for code that runs in installed repositories may
  cite only `CLAUDE.md`, a shipped command file or a pack doc (`unshipped_stated_in_problems`). The
  guide applies to any repository with a sheet.
- **Clean reimplementation** from described behavior. No third-party code is copied, including from
  the public skill collections the ideas came from. The owner asked for checks and tools, not
  personas or prose skills.
- **A Verification section, added at approval.** A test computes every verdict, but passing tests do
  not show that the holds help in a real game, so the spec also asks for evidence from one.
- **The WebGL page smoke is its own spec** (owner, 2026-12-11), `specs/webgl-page-smoke.md`. It was
  this spec's riskiest unit: Studio's suite has no browser, and the sandboxed writer may not start
  Chromium. Splitting it lets the fact check and the node check be approved without it.

## Non-Goals / Cut Scope

- The WebGL page smoke, now `specs/webgl-page-smoke.md`.
- Other lockfiles, and lockfiles outside the repository root.
- `--sheet`, a lockfile path setting, fixed refusal sentences, and a mandated internal structure for
  the tool.
- A wizard step or automatic registration for the fact check.
- Any permissions change for the writer.
- Shipped facts, a seeding helper, and a registry of model training cutoffs.
- One `ENFORCED` row per unit. The existing pack row covers broken pack reports.

## Risks & Open Questions

- **Facts can be wrong or missing.** Take them from the installed package's own notices, never a
  model's memory; the checker only sees that a source was written down.
- **Known gaps.** Aliased imports escape patterns, loaders can rename nodes, and the node list can
  lag the code.
- **A bump committed outside `/forge`** only warns afterwards, as the owner intends.
- **The pinned engine moves the paths**, since its served-body check covers pack docs.

## Verification
Added on 2026-12-12, when the owner approved the spec for building.

- **Pass criterion.** In one web game repository that pins Studio, with a fact sheet holding at least three real facts for its engine and a list of the node names its code looks up: a `/motora:forge` unit asked to change code next to a superseded API, and one that re-optimizes a model the code reads names from, are each held by these checks with a message the writer acts on in the same run; and across the next ten ordinary units there, no hold is one a person who reads it calls wrong.
- **Where the evidence goes.** `specs/engine-facts-and-web-gates-eval-results.md`.
- **Stop condition.** While that file says `FILL_ME`, this spec stays `approved`; once it is filled in,
  the next `/motora:sprint-review` brings it back.

## Build Plan

### 1. `gltf_named_nodes_kind` — a game that lists the node names its code looks up is blocked when its optimized model loses one

What gets built: the kind, the tool, `required_kinds`, the amended rule, the `check-packs` rows in
`API.md` and `ARCHITECTURE.md`, and tests.

**Acceptance criteria:**
- [ ] Shipped-pack tests expect kinds `animation`, `gltf_nodes` (requiring `missing_named_nodes`) and `mesh`, and the unknown-kind message lists all three.
- [ ] Through `check-packs` and a fixture asset command, with no optimizer, a test-built model whose optimized copy lacks one required name exits 1 naming that copy's path and the missing node; config, `--route` and report share one declared route.
- [ ] In `.gltf` and `.glb` fixtures, a required child node in the target scene is present, and a name reachable only from another scene is missing.
- [ ] A missing or empty list, a model absent under `--root`, a non-glTF file, and several scenes with no `scene` each exit 3 with empty stdout and `not assessed:`, the cause and the path on stderr.
- [ ] `required_kinds` refuses an unknown kind naming the config file, and a report lacking a required kind, `{"assets": []}` included, gets a problem naming it; without the key, results are unchanged.
- [ ] The pinned engine's copy runs with a temporary consuming repo as its working directory, and `ASSET_PIPELINE.md` and `specs/pack-mechanism.md` state the amended pack rule.

**Out of scope:** running an optimizer; finding lookups in source; animation, material or mesh names; loader renames.

### 2. `engine_fact_sheet_check` — a repository with a fact sheet fails a change that uses a superseded API or bumps a package without re-verifying its facts, and only warns about drift it inherited

What gets built: `engine_facts.py`, the subcommand, the guide, one `ENFORCED` row, the `API.md`,
`ARCHITECTURE.md` and `CLAUDE_CODE_USAGE.md` entries, and tests.

**Acceptance criteria:**
- [ ] A match in a file inside a fact's `paths` and outside `exclude`, tracked or untracked, exits 1 printing path, line, fact id, a `Fix:` line with replacement, source, date and version, and a `See` line naming the guide; excluded, out-of-scope and ignored files pass.
- [ ] Against `--base` in temporary repositories: an unrecorded bump exits 1 naming the package's facts; a fully re-verified bump exits 0; re-verifying one of two sibling facts exits 1 naming the other.
- [ ] A sheet edit that makes a claim false with identical lockfile versions exits 1 without saying the package moved; drift present at base warns and exits 0, even when the change edits another package's fact; a fact older than `max_age_days` warns and exits 0.
- [ ] Versions are read from npm `lockfileVersion` 2 and 3, nested and hoisted; a manifest missing from the lockfile exits 2 even when the root has a same-named dependency.
- [ ] A version 1, missing or non-npm lockfile and a missing or invalid sheet each exit 2 with `not assessed:`, the path and the cause.
- [ ] `motora check-engine-facts` runs from the pinned engine in a temporary consuming repo, and a new `ENFORCED` row cites the guide with a proof asserting the `Fix:` and `See` lines, leaving `REFUSALS_WITHOUT_FIX_COUNT` unchanged.

**Out of scope:** the rerun after the editor and the session brief (unit 3); other package managers' lockfiles; lockfiles outside the root; reading `node_modules`; shipped facts; automatic registration.

### 3. `fact_check_reruns_on_kept_tree` — a bump the editor adds fails the unit, and a session starts knowing which facts have drifted

Depends on unit 2. What gets built: the `fact_check` record field in both launch paths, its run in
the final check, the session-brief block, their `CLAUDE_CODE_USAGE.md` entries, and tests.

**Acceptance criteria:**
- [ ] A launch with a `static_checks` entry ending in `check-engine-facts` records `fact_check` on both launch paths; a launch without one records none.
- [ ] In a portable-host test a fake editor adding the only bump makes `/forge` exit non-zero with `facts-failed`.
- [ ] A bump committed before the unit only warns at the final check, and a record without the field checks as before.
- [ ] `check-updates` adds nothing without a sheet, and names the package and fact ids when a claim is wrong.
- [ ] `check-updates` exits 0 on a malformed sheet and keeps its other lines.

**Out of scope:** rerunning any other static check after the editor; a refusal at session start; changes to `forge_host.mjs`.
