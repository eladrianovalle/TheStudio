## `python3 "$STUDIO_DIR/studio_cli.py" "$@"` at `studio/studio:13` points to a missing file. High confidence. `studio/studio --help` exited 2, and the base has the same invocation and missing target.

out_of_unit_scope

Point the launcher at `run_phase.py` in a separate fix and smoke-test `studio/studio --help`.

## `--provider claude|codex [--root <dir>]` at `studio/docs/ARCHITECTURE.md:57` contains an unescaped table delimiter. High confidence. Rendering the row with MarkdownIt's table parser dropped the remainder of the cell in both the base and candidate.

out_of_unit_scope

Escape the literal pipe in the existing `editor_measure.py` table row.