## High confidence. `if kind == "deleted": continue` in `studio/tests/test_comment_purge_proof.py:249` accepts deleting a Bash comment-only line after an active line continuation. I ran a two-command example through the proof and Bash. The proof returned `[]`, while Bash joined the second command into the first and changed stdout. This unit changed only Python and JavaScript files.

load_bearing

Before the source purge, amend Check 5 to require a blank replacement for a Bash comment-only line after an active continuation. Add a planted control that rejects collapsing the command boundary.

Resolved before the source purge: the proof now requires a blank line in place of a bash comment line that follows a continued line, with planted controls for both directions, and the spec's check 5 says so.
