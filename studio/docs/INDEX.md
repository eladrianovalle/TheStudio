# Studio Documentation Index

## Getting Started
- **[README.md](../../README.md)** - Overview, quick start, and workflow

## Architecture & Reference
- **[ARCHITECTURE.md](./ARCHITECTURE.md)** - System design and extensibility
- **[AGENTS_REFERENCE.md](./AGENTS_REFERENCE.md)** - Agent roles and personas
- **[API.md](./API.md)** - CLI reference for `run_phase.py`
- **[CODING_PRINCIPLES.md](./CODING_PRINCIPLES.md)** - Karpathy-inspired coding principles (copy them into a project's CLAUDE.md by hand)
- **[DESIGN_BOARD.md](./DESIGN_BOARD.md)** - Working against a design board: locate before you read, source every claim to a region read this turn (shipped to consuming repos; inert in a repo that names no board)
- **[BOARD_BUILD.md](./BOARD_BUILD.md)** - Take a tagged design note through approval, a draft pull request and implementation
- **[FRAME_DIGEST.md](./FRAME_DIGEST.md)** - The digest a decision on a drawn board's parent frame names, with a three-level test vector
- **[DESIGN_LEDGER.md](./DESIGN_LEDGER.md)** - The design ledger a board-built game keeps: one entry per design call, the board's words verbatim, and what a tool reading it may assume (shipped to consuming repos)
- **[RUN_PHASE_SPLIT_PLAN.md](./RUN_PHASE_SPLIT_PLAN.md)** - Deferred plan for decomposing `run_phase.py` (config_loading + stats already extracted)
- **[SESSION_ANALYTICS_PLAN.md](./SESSION_ANALYTICS_PLAN.md)** - Auto session-health metrics: design + status (first slice shipped: `session.json` at finalize and the `stats` session-health block; `studio outcome` + session linking still deferred)
- **[GSTACK_COMPARISON.md](./GSTACK_COMPARISON.md)** - Study of garrytan/gstack: what Studio borrowed, why, and the (completed) roadmap
- **[GSTACK_SCORECARD.md](./GSTACK_SCORECARD.md)** - The gstack retrospective + how we'll measure whether the borrowings improve or degrade Studio output (per-mechanism triggers, top-line metrics, exit rule)
- **[SUPERPOWERS_COMPARISON.md](./SUPERPOWERS_COMPARISON.md)** - Study of obra/superpowers: 6 proposed borrowings that survived adversarial vetting, 25 rejected with reasons, and a phased plan that starts by capturing a baseline
- **[specs/](../../specs/)** - Tracked architecture specs (the source of truth a feature is built against; e.g. `contrarian-finding-verifier.md`, `doc-parity-tests.md`). An approved spec also has a `<slug>-eval-results.md` sibling holding the evidence for its pass criterion, which has to be filled in before the spec may be called `shipped`

## Workflow Features
- **[SCOPES_GUIDE.md](./SCOPES_GUIDE.md)** - Scope-based iteration allocation
- **[VALIDATION_GUIDE.md](./VALIDATION_GUIDE.md)** - Document and code validation
- **[TEST_DRIVEN_GUIDE.md](./TEST_DRIVEN_GUIDE.md)** - Test-driven discipline for tech phase
- **[AI_TDD_METHODOLOGY.md](./AI_TDD_METHODOLOGY.md)** - Full AI-TDD methodology (scenario-first, stack boundary, mutation verification)
- **[MVI_METHODOLOGY.md](./MVI_METHODOLOGY.md)** - Minimum Viable Interaction: every milestone ends in something usable
- **[REPLAY_RUNNERS.md](./REPLAY_RUNNERS.md)** - Writing a `[gate.replay.<name>]` runner table: fields, presets, the strict `junit` report for a custom engine, and `red_on_base.py try`
- **[IMPLEMENTATION_LOOP_SPEC.md](./IMPLEMENTATION_LOOP_SPEC.md)** - Writer/editor implementation loop (`/motora:forge`): design, gate semantics, config knobs
- **[STORAGE_MANAGEMENT.md](./STORAGE_MANAGEMENT.md)** - Cleanup, TTL, and storage budgets

## Integration
- **[INTEGRATIONS.md](./INTEGRATIONS.md)** - Slack / n8n run-digest webhooks (config, payloads, security)
- **[INTEGRATION_GUIDE.md](./INTEGRATION_GUIDE.md)** - Using Studio from other repos
- **[STUDIO_BRIDGE_TEMPLATE.md](./STUDIO_BRIDGE_TEMPLATE.md)** - Bridge doc template for downstream repos

## Execution Guides
- **[CLAUDE_CODE_USAGE.md](./CLAUDE_CODE_USAGE.md)** - Claude Code slash commands and agent workflow

## Available Phases

| Phase | Advocate | Contrarian | Focus |
|-------|----------|------------|-------|
| market | Growth Strategist | Reality Check | Viability |
| design | Systems Designer | Scope Police | Gameplay |
| tech | Technical Architect | SRE | Feasibility |
| studio | Multi-role pod | Multi-role pod | Cross-discipline |
