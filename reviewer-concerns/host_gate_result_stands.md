## "if (!gateRuns.length) return ''" (studio/forge_host.mjs:96). High confidence. The reference render in studio/editor_results.py:113 omits gate_runs, so edits confined to the gate-run block can escape the measurement fingerprint check. A render probe confirmed the omission for Claude and Codex.

load_bearing

Include a fixed gate run in the reference render and rerun the editor measurements for both providers.