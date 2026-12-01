## `if word == "-C":` at studio/command_guard.py:207 is the only global Git option applied to the lookup directory. High confidence from the parser and probe calls. Explicit `--git-dir` or `--work-tree` options can give Git a different repository context from the one the guard inspects.

out_of_unit_scope

Extend the shared Git command parser to retain explicit repository selectors for the read-only probes. Add a test where the payload directory and selected worktree differ.