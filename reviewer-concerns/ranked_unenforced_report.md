## `row["rule_key"] is not None and row["rule_key"] not in current_rule_keys` in studio/repeats.py:393 sends unchanged finding text back to the judge after a rule sentence is reworded. High confidence because an existing test asserts that exact behavior, which conflicts with criterion 3 as written.

breaks_green

Specify whether a rule rename permits rejudging unchanged findings, then align criterion 3 or the code and its regression test with that decision.