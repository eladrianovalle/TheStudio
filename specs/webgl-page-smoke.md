---
feature: WebGL page smoke
slug: webgl-page-smoke
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: approved
studio_run: studio/output/tech/run_tech_20261211_023633
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due: 2027-01-12
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact:
shipped_changed:
---

# WebGL Page Smoke — Architecture Spec

## In Plain Language

A built web game can throw at startup, draw nothing, or stay blank after WebGL context loss, when
the browser takes away the page's GPU drawing context and the game must rebuild it. Every gate
Studio runs today passes such a build.

Studio's game pack gains a **measuring tool** that opens the built page in the game's own headless
browser, checks it drew, forces a context loss and checks that drawing resumes. Studio's pack check
judges its numbers, and a check that could not run fails and says why.

This was the fourth unit of `specs/engine-facts-and-web-gates.md`, and it came out of that spec's
debate. It is split out because it carries that spec's biggest unknowns: Studio's suite has no
browser, and the sandboxed `/forge` writer may not be able to start Chromium.

## Architecture at a Glance

```mermaid
flowchart TD
    subgraph Repo["Consuming repo"]
        AssetCmd["its asset command<br/>builds, serves, stops the server"]
        PW["its Playwright and Chromium"]
    end
    subgraph Studio["Studio"]
        Smoke["webgl_smoke.mjs"]
        Judge["packs.py<br/>check-packs"]
        Final["final check after the editor"]
    end
    Gate["/forge writer gate"] --> Judge
    Judge -->|runs| AssetCmd
    AssetCmd -->|runs on the ready URL| Smoke
    PW --> Smoke
    AssetCmd -->|report on stdout| Judge
    Final --> Judge
```

The smoke rides the pack check that already runs in the writer gate and in the final check. The
repository's asset command builds and serves the page and passes the tool's report fragment on
intact; `check-packs` judges every number.

## How It Works (Technical)

### Components

| File | Change |
|---|---|
| `studio/packs/game/pack.json` | kind `webgl_page` with five metrics |
| `studio/packs/game/tools/webgl_smoke.mjs` | new, runs on the game's Playwright |
| `studio/packs/game/ASSET_PIPELINE.md` | a section for the kind |
| `studio/install.py` | the tool in `SOURCE_FILES` |

It needs, from unit 1 of `specs/engine-facts-and-web-gates.md`, the department key `required_kinds`
and the amended pack rule that lets a pack carry a measuring tool. No prompt, persona, wizard step or
line of `forge_host.mjs` changes.

### Pack config

```toml
[packs.game.art]
asset_command = "node tools/measure-assets.mjs"
routes = ["code-built", "hand-authored"]
required_kinds = ["webgl_page"]
```

The tool exits 0 with a report fragment on stdout, or 3 when not assessed: empty stdout, and
`not assessed:` with the cause and the affected input on stderr. The asset command forwards a
non-zero exit, and `check-packs` fails it.

### The tool

```
node <studio>/packs/game/tools/webgl_smoke.mjs --url <ready url> --route code-built [--canvas <selector>]
```

The repository's command builds this checkout, serves it, runs the tool on the ready URL, forwards
its exit and always stops the server. The tool resolves `playwright` from the working directory,
and Chromium comes from that same install: the repository's setup provisions it, Studio never does.
Before navigation the tool installs a page-error listener and an init script that records each WebGL
context's canvas, draws and context events. The target is the only page canvas with a WebGL
context, or the single match of `--canvas`. After a draw on the target, the tool forces a loss with
`WEBGL_lose_context` and never calls `preventDefault()` on the lost event, since recovery is the
game's job. Once that event's dispatch finishes, it requests a restore and counts only the target's
draws after the restored event. Every wait has one fixed deadline, and the browser closes on every
exit path.

```json
{"assets": [{"id": "webgl_page", "kind": "webgl_page", "route": "code-built",
  "metrics": {"page_errors": {"value": 0, "max": 0},
              "draw_calls_before_loss": {"value": 3, "min": 1},
              "context_lost_events": {"value": 1, "min": 1},
              "context_restored_events": {"value": 1, "min": 1},
              "draw_calls_after_restore": {"value": 2, "min": 1}}}]}
```

Exit 0 means measured, whatever the numbers. The tool reads the renderer name once through
`WEBGL_debug_renderer_info`: SwiftShader, llvmpipe or Microsoft Basic Render Driver is a software
renderer, and any other name, or no name, is capable. A capable renderer that drew nothing by the
deadline reports 0 and fails the judge. A software renderer that drew nothing is not assessed.

**Writer and host verdict.** On the portable host a writer's change commits only if the host's run
of every static check passes and the writer reported none failing. The writer runs `check-packs`
too, so a writer sandbox that cannot start Chromium holds the unit even when the host's smoke passes.

### Installed paths

Today the command is `node .studio/source/packs/game/tools/webgl_smoke.mjs`. Under the pinned engine
(`specs/pinned-engine.md`) it becomes `node "$(studio where --engine-dir)/packs/game/tools/webgl_smoke.mjs"`.
A repository may also print the smoke numbers through its observe command, where exit 0 means
measured, a measured zero included.

## Key Decisions

- **The repository builds and serves**, so launching keeps one owner.
- **Not assessed fails** (owner). The host counts only exit 0 as passed, so a silent skip would read
  as clean.
- **The game's own Playwright and Chromium.** Studio installs no browser and adds no dependency.
- **Recovery is the game's job.** The probe never calls `preventDefault()` on the lost event, so a
  game that does not handle loss is caught rather than rescued by the test.
- **Split from the engine facts spec** (owner, 2026-12-11), so the fact check and the node check can
  be approved without this unit's unknowns.
- **Clean reimplementation** from described behavior. No third-party code is copied.

## Non-Goals / Cut Scope

- Pixi, Phaser, WebGPU and worker canvases.
- Pixel checks, and a real browser in Studio's suite.
- Building or serving the page; the smoke's `--id` and timeout flags.
- A Studio launcher or server, a new observe key, changes to `/smoke` or the verification skill, a
  renderer string for Doctor, and any permissions change for the writer.

## Risks & Open Questions

- **Live recovery is unverified.** Studio's suite has no browser, so the first consuming repo to adopt
  the smoke settles it, under the real writer and host. The smoke passes if and only if the healthy
  built page has zero page errors, draws on the selected canvas before loss, delivers both context
  events and draws again on that canvas after restore. On the same build and runtime, a planted
  startup throw, a disabled draw loop and suppressed drawing after restore must each produce the
  matching failure. Run the disabled-loop arm on a known-capable renderer, so its zero is not
  confused with a slow software renderer's not-assessed result. Record the actual exits and reports,
  including the feature-off baseline. How the existing gate responds to the planted faults is a
  measurement to make, not an outcome to presume.
- **The sandboxed writer may not start Chromium.** Then record the adoption as blocked, with the
  reason.
- **Known gaps.** A draw count is not a picture, a command that probes a stale build passes, and
  three.js may draw through a method the wrapper misses, which the live run settles.
- **Cost.** The smoke runs twice per writer pass and again in the final check.
- **The pinned engine moves the paths**, since its served-body check covers pack docs.

## Verification
Added on 2026-12-13, when the owner approved the spec for building. The criterion is the live run that
"Live recovery is unverified" below already asks for.

- **Pass criterion.** In the first consuming repository to adopt the smoke, under the real writer and host: the healthy built page has zero page errors, draws on the selected canvas before loss, delivers both context events and draws again on that canvas after restore; and on the same build and runtime, a planted startup throw, a disabled draw loop run on a known-capable renderer, and suppressed drawing after restore each produce the matching failure.
- **Where the evidence goes.** `specs/webgl-page-smoke-eval-results.md`, with the actual exits and reports
  of every arm and the feature-off baseline.
- **Stop condition.** While that file says `FILL_ME`, this spec stays `approved`; once it is filled in,
  the next `/motora:sprint-review` brings it back.

## Build Plan

### 1. `webgl_page_smoke_kind` — a three.js game's gate fails when its built page throws, draws nothing, or stops drawing after a context loss

Depends on unit 1 of `specs/engine-facts-and-web-gates.md`. What gets built: the kind, the tool, its
`ASSET_PIPELINE.md` section, and tests on a fake browser and fake canvases.

**Acceptance criteria:**
- [ ] Shipped-pack tests expect kind `webgl_page` with its five metrics, and the unknown-kind message lists every shipped kind.
- [ ] Against a fake browser, a recovering page prints the healthy fragment, a throwing page reports `page_errors` 1, a page that never restores reports `context_restored_events` and `draw_calls_after_restore` 0, and a capable renderer that never draws reports `draw_calls_before_loss` 0; each exits 0 with the browser closed, and `check-packs` fails the last three.
- [ ] With a decoy and a target canvas interleaving draws, suppressing only the target's recovery reports `draw_calls_after_restore` 0; instrumentation and the page-error listener precede navigation, the probe never calls `preventDefault()` on the lost event, and it requests restore only after that event's dispatch completes. The fake browser fires the restored event only when the page cancelled the lost event, as `WEBGL_lose_context` requires, and a page that does not cancel it reports `context_restored_events` 0.
- [ ] Several eligible canvases without `--canvas`, a selector matching zero or two, no Playwright from the working directory, no Chromium, a URL not loaded by the deadline, no `WEBGL_lose_context`, and a software renderer, named as above, with zero draws each exit 3 with empty stdout, `not assessed:` and the cause on stderr, and the browser closed.
- [ ] An installed copy run from a temporary consuming repo resolves a stub `playwright` from its `node_modules`, and in a portable-host test a writer reporting a failing static check that the host's run passes leaves the change uncommitted.
- [ ] `ASSET_PIPELINE.md` says the repository's command builds, serves and stops the page, the tool takes a ready URL with a fixed deadline per wait, version one covers three.js on WebGL only, a draw count is not a picture, and a writer's failing check holds the unit.

**Out of scope:** Pixi, Phaser, WebGPU and worker canvases; pixel checks; building or serving the page; changes to the observe command, `/smoke` or the verification skill; a real browser in Studio's suite.
