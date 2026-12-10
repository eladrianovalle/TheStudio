---
feature: Purge code comments and keep them out
slug: purge-code-comments
ticket: none
# status: draft → approved (a human approved it) → shipped (built AND verified)
status: shipped
studio_run: studio/output/tech/run_tech_20261202_143224
# verification_due: the date the evidence is due (YYYY-MM-DD). Required once this spec is
# `approved`, and only if it carries a `## Verification` section — no section, no deadline.
verification_due:
# Leave the two below EMPTY until this spec flips to `shipped`, and keep their notes on
# comment lines like these. An inline `# ...` after the colon is read as the VALUE, and
# `shipped_changed` has no vocabulary check to catch it — so a spec could otherwise
# satisfy the gate having edited nothing.
# shipped_impact: one of none | minor | major — how much it changed downstream
# shipped_changed: one line, in plain words, on what this actually changed
shipped_impact: minor
shipped_changed: Studio's code holds no comments, and a test fails on any new comment in tracked code.
---

# Purge Code Comments and Keep Them Out — Architecture Spec

## In Plain Language

Agents working in Studio may not write comments in code, and the comment gate enforces that. The gate cannot tell a new comment from an edited old one, so it also stops an agent from fixing an old comment that has gone wrong. PR 344 ran into this. The module description at the top of `finish_check_tally.py` says a graded window ends at "the next real prompt", but the code also ends it at a queued turn or a finish-check message. That description is also the script's `--help` text, and no agent was allowed to correct it.

Studio's code holds 8,183 comment lines in 99 files, so this will keep happening. This feature deletes those comments and moves any reasoning worth keeping into the project docs, where an agent can edit it. It then adds a test that fails whenever a comment appears in tracked code, whoever wrote it. The only comments allowed are the markers tools read: `# noqa`, `# type: ignore` and the `#!` line at the top of a script.

Nothing the code does may change. Each deletion unit runs under a temporary proof test that compares the file before and after and rejects anything beyond removed comments. That covers a changed string, a lost `#!` line or file permission, and a merged line.

## Architecture at a Glance

```mermaid
flowchart TD
    Tree[Tracked code<br/>git ls-files] --> Guard
    Base[Unit base commit<br/>.git/studio-forge.json] --> Proof
    Candidate[Candidate working tree] --> Proof
    Proof[Temporary proof test<br/>test_comment_purge_proof.py] --> Parser
    Guard[Permanent guard<br/>test_no_code_comments.py] --> Parser
    Gate[Comment gate<br/>check_trees, per /forge unit] --> Parser
    Parser[code_comments.py<br/>language, marked_lines, syntax_nodes] --> AstGrep[ast-grep 0.51.3<br/>JS and bash]
    Proof --> Help[finish_check_tally --help<br/>editor_measure fingerprint]
    RuleTable[ENFORCED row<br/>test_enforced_rules.py] --> Guard
    Purge[Source purge] --> Docs[ARCHITECTURE.md,<br/>IMPLEMENTATION_LOOP_SPEC.md, specs/]
```

There is a single parser, `code_comments.py`. The comment gate, the proof and the guard all use it, so they cannot disagree about what counts as a comment.

The proof is temporary:
- It compares the unit's recorded base commit with the candidate bytes. That covers the writer's committed change and anything the editor has changed but not yet committed.
- It lives only in units 2 and 3. Unit 4 deletes it.

The guard is permanent. It scans every tracked code file. Where a reason has to stay, it goes into the docs.

## How It Works (Technical)

### Scope

- **In scope:** code files, meaning files that `code_comments.language()` classifies as `python`, `javascript` or `bash`. At the base commit a1be355 that is 103 Python files, 13 JS/MJS files and the `studio/studio` launcher.
- **Not in scope:** TOML, YAML and `.gitignore` keep their comments. The shipped TOML comments are how a repo that installs Studio learns what each setting does.

### Comment inventory

All counts were measured at the base with `marked_lines`.

| Kind | Lines |
|---|---|
| Python docstrings and other standalone strings, source | 3,050 |
| Python docstrings and other standalone strings, tests | 3,127 |
| Python `#` comments, source | 1,029 |
| Python `#` comments, tests | 1,250 |
| JavaScript | 443 |
| Shell | 5 |

Note that `marked_lines` marks **every** standalone string statement, not only docstrings. Only two of them are not docstrings: `cleanup.py:40-50` and `cleanup.py:72-77`. `ARCHITECTURE.md:42` already says what they say.

### What stays

- **Python tool directives,** each one bare:
  - `run_phase.py:666`, `# type: ignore[name-defined]`;
  - `# noqa: F401` in `tests/test_cli_e2e.py:599` and `tests/test_setup.py:304`;
  - `# noqa: E402` in `tests/test_command_descriptions.py:23` (`test_exception_expiry.py:61` reads that exact line) and `tests/test_python_gate_profile.py:21-22`;
  - seven `# type: ignore[...]` in `tests/test_impl_loop.py:104-174`;
  - six bare `# type: ignore` in `tests/test_setup.py`.
- **Shebangs,** the `#!` line on line 1:
  - 22 Python files;
  - `studio/studio`, which is bash with mode `100755`.
- **The mixed directive.** `config_loading.py:23` reads `# type: ignore[no-redefine]  # Python 3.10 fallback`. Prep deletes the whole comment:
  - Deleting it whole passes the gate. Trimming off only the prose does not.
  - Nothing reads the directive, because this repo runs no type checker.
  - `ARCHITECTURE.md:49` already explains the fallback.

### Code that reads comments at runtime

| Reader | How it is handled |
|---|---|
| `finish_check_tally.py:352` passes `description=__doc__` | Prep replaces it with an explicit string literal and corrects the passage about where a window ends. |
| `forge_host.mjs:171-173` hashes `toString()` of two functions in `forge_loop.mjs` | Both function bodies are comment-free. The proof also compares `editor_measure.py fingerprint` between base and candidate, so stored editor results stay valid. |
| `tests/test_workflow_shells.py:400` ends a source slice at `src.index("// Orchestration")` | Prep moves the end of the slice to `function wasLaunched`, the next declaration after `editorPrompt` in `forge_loop.mjs`. All three existing assertions pass on that slice with and without comments. |
| `generate_forge.py` writes the `// Generated from…` header into `implementation-loop.js` | Prep drops the header. `test_portable_forge.py:183` already fails on any hand edit to the generated file. |
| `test_packs.py:536`, `host_replay.test.mjs:390`, `workflow-shells.test.mjs:683`, `portable-forge.test.mjs:11`, `test_editor_rendering.py:50` | Each compares copies or searches for code text. None of them reads a comment. |

### Proof contract: `studio/tests/test_comment_purge_proof.py` (temporary)

The proof is a pytest file, so the /forge test command already configured in `studio/.studio/implementation_loop.toml` runs it in both roles and in the host gate. It needs no config change. `--test` is not an option, because a configured `test_command` takes precedence over it.

**Base commit.** It is the first of these that applies:
1. `COMMENT_PURGE_BASE`, if set;
2. otherwise `base_sha` from `$(git rev-parse --git-dir)/studio-forge.json`, when that record's `unit_id` is `purge_test_comments` or `purge_source_comments`.

If neither applies, the test fails with a `Fix:` line saying to set `COMMENT_PURGE_BASE`.

It does not default to `HEAD`. The portable host commits a green writer before the editor starts (`forge_host.mjs:504`), so `HEAD` would compare the writer's tree with itself.

**Changed set.** The union of `git diff --raw -z --no-renames <base>` (working tree against base, with modes) and `git ls-files --others --exclude-standard -z`, limited to code files.

**Checks on each changed code file:**

1. **Status and mode.**
   - The status must be `M` and the mode must not change.
   - An added, untracked, deleted, renamed or mode-changed code file fails.
   - The proof's own path is exempt while it is untracked or added.
2. **Shebang.**
   - If old line 1 matches `INTERPRETER`, new line 1 must be byte-identical.
   - If old line 1 has no shebang, new line 1 must not gain one.
   - The shebang is then left out of the comment comparison in both languages.
3. **Python behaviour.**
   - Parse both sides with `ast.parse`.
   - On both sides, drop every `Expr` whose value is a `str` `Constant`, and every `Pass`.
   - `ast.dump(..., include_attributes=False)` must be equal.
   - So a docstring-only body may become `pass`, and a module may become empty.
   - It fails on `...`, a changed literal, a changed f-string, a changed argparse `description=` or an indentation change.
4. **Python directives.**
   - The new file's non-shebang `COMMENT` tokens must equal, in order, the old file's tokens that contain `noqa` or `type: ignore`.
   - Each kept token's whole line must be byte-identical.
5. **JS and bash, line by line.** The old comment spans are ast-grep `range.byteOffset` values on the base bytes. Any `ERROR` node fails.

   | Old line | The new file must have |
   |---|---|
   | Comment-only | Deleted. In bash, when the line before it ends in a line-continuation backslash, it becomes a blank line instead, because deleting it would join two commands into one. |
   | Blank, in a run touching a deleted comment-only line | Deleted or kept. Either is safe: no string, template or heredoc can have a blank line next to a comment-only line. |
   | Code followed by a comment to the end of the line | The code, with trailing whitespace stripped. |
   | Code, then an inline block comment, then code | `left.rstrip() + w + right.lstrip()`, where `w` is at least one whitespace character, so no two tokens are ever joined. So `catch { /* x */ }` → `catch { }` passes, while `a/* x */b` → `ab` and `a +/* c */++b` → `a +++b` fail. That last one would still parse but run differently (`a + ++b` becomes `a++ + b`). |
   | A comment that crosses a line break with code on its first and last line | Unchanged. None exist at the base. |
   | Anything else | Byte-identical. |

   A final newline that was added or removed is ignored.
6. **Syntax.**
   - Bash: `bash -n`.
   - `.mjs`: `node --check`.
   - `.claude/workflows/*.js`: compiled as an `AsyncFunction` body with `export const meta` rewritten to `const meta`, the way `portable-forge.test.mjs:12-13` does it.

**Checks on the whole tree:**

7. **Completeness.**
   - Every tracked code file under `studio/tests/` and `.claude/workflows/tests/` may hold only Python `noqa` or `type: ignore` tokens and a line-1 shebang.
   - The whole tree is held to the same rule once the recorded `unit_id` is `purge_source_comments`, or once any code file outside those two directories differs from the base.
8. **Help and fingerprint.**
   - Extract `git archive <base>` into `tmp_path`.
   - Run `COLUMNS=100 python finish_check_tally.py --help` and `python editor_measure.py fingerprint` in `studio/` of both trees.
   - Both outputs must be byte-identical between the two trees.
9. **Node suites.** `node --test .claude/workflows/tests/*.test.mjs`, run from the repository root.

**Planted controls.** These are parametrized pure-function cases on `(old, new, language, modes)`, with no git involved.

The proof must accept:
- a docstring-only body becoming `pass`;
- a module that becomes empty;
- the bash launcher with its shebang kept, its comment lines deleted and a trailing comment stripped;
- `catch { /* x */ }` → `catch { }`;
- a three-line JS heading deleted, with its blank neighbours kept or dropped;
- a JSDoc block deleted;
- a `//` at the end of the file with no final newline, deleted;
- a template literal containing `//` text, left intact;
- a bash comment line after a continued line, replaced by a blank line.

The proof must reject:
- a removed Python shebang;
- a removed bash shebang;
- a mode change from `100755` to `100644`;
- a dropped `# noqa: E402`;
- a changed Python string;
- `x(); // c` → empty;
- `a/* x */b` → `ab`;
- `a +/* c */++b` → `a +++b`;
- `return /* r\n */ 1` → `return 1`;
- a blank line removed inside a template literal;
- a changed heredoc line;
- a bash comment line after a continued line, deleted.

### Guard contract: `studio/tests/test_no_code_comments.py` (permanent)

**Keep-list.** One constant. It applies only to Python, and a comment passes only if the whole comment matches (`fullmatch`):

```
# (?:noqa(?:: [A-Z]+\d+(?:, ?[A-Z]+\d+)*)?(?: until=\d{4}-\d{2}-\d{2} \S.*)?|type: ignore(?:\[[a-z-]+(?:, ?[a-z-]+)*\])?)
```

The `until=` tail is /correct's dated exception, which only a person writes (`.claude/commands/correct.md:25`). `test_exception_expiry.py` already fails the suite once the date passes. The tail is accepted on `noqa` only. A dated `type: ignore` is not accepted, because Studio runs no type checker (`specs/correct-rules.md:393`).

**`comments_outside_keep_list(files: list[tuple[str, bytes]]) -> list[str]`**

1. Call `language(path, data)`.
   - If it raises `ValueError` and line 1 matches `INTERPRETER`, report `path:1: shebang names an interpreter the comment checker cannot read`.
   - If it raises `ValueError` otherwise, skip the file. That covers `.patch` and `setup.cfg`.
   - The `try` wraps only `language()`. A missing ast-grep or a parse error in `marked_lines` must fail the test.
2. Skip every language except `python`, `javascript` and `bash`.
3. For each part that `marked_lines` returns:
   - Python: the part passes only on a full keep-list match.
   - JS and bash: every part is a finding.
4. Each finding reads `path:line: comment outside the keep-list`. The output ends with `  Fix: delete the comment and put any reasoning worth keeping in the project documentation.` and then `  See CLAUDE.md`.

**`test_tracked_code_has_no_comments`**
- Runs `git -C <root> ls-files -z` from the repository root, so it is not limited to `studio/`, where CI runs.
- Reads only the paths where `is_file()` is true, as `test_exception_expiry.py:53` does. That way a tracked file whose deletion is not yet committed does not crash the scan.

**`test_a_planted_comment_fails_with_fix_and_see`**
- This is the rule table's proof row.
- Dated fixtures use `date.today() + timedelta(days=30)`, so no literal date ever expires.

### Where reasons go

- **Source comments.** Before deleting a source comment, the writer checks the doc that owns the topic:
  - `studio/docs/ARCHITECTURE.md` (the module table);
  - `studio/docs/IMPLEMENTATION_LOOP_SPEC.md` for `forge_*.mjs`;
  - the module's spec under `specs/`.

  If that doc lacks the reason, the writer edits the doc's existing line, and adds a new line only when none fits.
- **Tests.** Comments and docstrings in tests are deleted outright. That includes the description at the top of `test_enforced_rules.py`, whose contract `specs/enforcement-layer.md` also carries.
- **Review.** There is no ledger. The editor reviews the docs diff and a sample of the deletions. Git history keeps every deleted comment.

### Dependencies

- ast-grep 0.51.3. CI installs it at `.github/workflows/ci.yml:29`, and `test_code_comments.py` already needs it.
- `node` and `bash` on `PATH`.
- `/forge`'s loop record at `.git/studio-forge.json`.

## Key Decisions

- **Code only. Config files keep their comments.** Settled by the owner. Shipped TOML comments are user-facing settings docs.
- **Reasons from source comments move to the docs. Test comments are deleted.** Settled by the owner. A test's name and assertions carry its scenario, and git history keeps the rest.
- **The guard also blocks comments a person writes.** Settled by the owner. Otherwise human comments pile up, go stale, and no agent may fix them, which is the problem this feature removes.
- **The comment gate is not changed.** A pure deletion already passes it (`added_comments` flags only comment text that is absent from the old side).
- **The mixed directive is deleted whole.** A person trimming it before /forge was the alternative. Deleting it costs nothing, because no type checker runs.
- **The proof is a temporary pytest file.** It is the only route that reaches both editors and the host gate without editing the gate config. Rejected alternatives:
  - an embedded spec command passed as `--test`, which the configured `test_command` overrides;
  - a config edit, which flags the gate config as changed;
  - an uncommitted scratch script, which the writer could weaken without anyone seeing.
- **The proof reads the base from the /forge record, not `HEAD`.** The writer's green commit lands before the editor runs.
- **The JS/bash proof checks line by line, not against an exact byte layout.** An exact byte comparison rejected valid purges, such as a trailing comment's leftover spaces. Removing an inline block comment always leaves at least one space, because a JS tokenizer can join two punctuators into a different operator (`+` and `++` become `++` and `+`). Its blank-line collapsing could also join lines in a way that changes what a `return` returns.
- **Writers may drop blank lines that touch a deleted comment-only line.** This was assumed, and it is safe for payloads (shown above). Forbidding it would leave double blank lines throughout the tests.
- **A script whose interpreter the checker can't read fails the guard.** No such file exists today. Skipping it would leave a silent hole for human commits.
- **The `until=` tail is allowed on `noqa` only.** Without it, /correct's person-owned exception would be impossible to use in Studio.
- **The guard lands last, with no allow-list.** A shrinking ratchet list would protect almost nothing while the purge runs, because the gate already blocks agents from adding comments.

## Non-Goals / Cut Scope

- TOML, YAML and `.gitignore` comments.
- Any change to `studio/code_comments.py`.
- A ruff docstring rule. It would duplicate the guard.
- Scanning repos that install Studio. They receive the purged source on their next `update`, and their own gate passes it because it is pure deletion.
- A per-comment triage ledger.
- A committed proof CLI or importable API.
- An exact byte-layout check for JS and bash.
- Dated `type: ignore`.
- JS or bash directives, and TypeScript.
- The dead `studio_cli.py` reference at `studio/studio:18`. It is noticed, not touched.

## Risks & Open Questions

- **The fingerprint might depend on the checkout path.** Check 8 assumes `editor_measure.py fingerprint` gives the same output in an extracted copy. The stored fingerprints in `results.json` rely on that already. If it is wrong, the proof fails loudly on every run, never silently. The fix is then to compare inside the worktree at both commits.
- **The sample can miss a reason.** The editor samples deleted source comments, so a reason only a comment carried can still be lost. Git history keeps it, and a comment that hid a real "why" can be found with `git log -S`.
- **Unit 2's diff is about 4,300 lines of deletion.** The proof, not the editor's reading, is what makes it trustworthy. The editor grades the proof's output and the planted controls.
- **Local test runs need ast-grep.** Running the suite on a machine without it fails, as `test_code_comments.py` already does.

## Build Plan

### 1. `comment_purge_prep` — `--help` and ARCHITECTURE.md describe the real window boundaries, and the changes that aren't deletions land first

What gets built:
- `finish_check_tally.py` loses its module docstring and gains an explicit `description=` string with the corrected passage.
- ARCHITECTURE.md's tally line is corrected in place.
- `generate_forge.py` drops the generated header, and `implementation-loop.js` is regenerated.
- `config_loading.py:23` loses its comment.
- `test_workflow_shells.py:400` ends its slice at `function wasLaunched`.

**Acceptance criteria:**
- [ ] `studio/finish_check_tally.py` has no module docstring, passes an explicit string literal as argparse `description=`, and `git grep -n __doc__ -- '*.py'` prints nothing.
- [ ] In the diff, the new `description=` literal matches the removed module docstring in every passage except the one saying where a graded window ends, which now names a real user prompt, a queued turn, the next finish-check record in either the block or the context channel, and the end of the transcript.
- [ ] A test in `studio/tests/test_finish_check_tally.py` runs `--help` and asserts that it names each of those four boundaries, and the existing recorded queued-turn test still passes.
- [ ] The `finish_check_tally.py` row in `studio/docs/ARCHITECTURE.md` is edited in place to name the same four boundaries instead of "the next real prompt".
- [ ] `.claude/workflows/implementation-loop.js` does not start with `//` and equals `generate_forge.render()`, `studio/config_loading.py` reads `import tomli as tomllib` with no comment on that line, and `test_editor_must_not_report_a_noisy_suite_as_clean` slices up to `function wasLaunched` and passes.
- [ ] `cd studio && python -m pytest tests/ -q` and `ruff check studio` pass.

**Out of scope:** deleting any other comment; the proof; the guard.

### 2. `purge_test_comments` — every test file holds only Python directives, and the proof test shows nothing else changed

What gets built: `studio/tests/test_comment_purge_proof.py`, and every comment and docstring deleted under `studio/tests/` and `.claude/workflows/tests/`.

**Acceptance criteria:**
- [ ] `studio/tests/test_comment_purge_proof.py` exists, holds no comment, implements checks 1 to 9 of the proof contract, and takes its base from `COMMENT_PURGE_BASE` or else the `base_sha` of `.git/studio-forge.json` when that record's `unit_id` is a purge unit, failing with a `Fix:` line when neither is available.
- [ ] The proof's planted controls accept the `pass` body, the empty module, the bash launcher purge, `catch { /* x */ }` to `catch { }`, the heading deleted with blank neighbours kept or dropped, the JSDoc deletion, the end-of-file comment without a final newline, and the template literal holding `//` text.
- [ ] The proof's planted controls reject a removed Python shebang, a removed bash shebang, a `100755` to `100644` mode change, a dropped `# noqa: E402`, a changed Python string, `x(); // c` to empty, `a/* x */b` to `ab`, `a +/* c */++b` to `a +++b`, `return /* r\n */ 1` to `return 1`, a blank line removed inside a template literal, and a changed heredoc line.
- [ ] `cd studio && python -m pytest tests/ -q` passes with the proof reading this unit's recorded base, and the line `from install import SLASH_COMMANDS  # noqa: E402` in `studio/tests/test_command_descriptions.py` is byte-identical to the base.
- [ ] Every path changed since the unit base is under `studio/tests/` or `.claude/workflows/tests/`, and `ruff check studio` passes.

**Out of scope:** source files; docs; any edit to a test's code or assertions.

### 3. `purge_source_comments` — Studio's source holds only Python directives, with its reasons in the docs

What gets built: every comment deleted from the remaining Python, `.mjs`, `.claude/workflows/*.js` and `studio/studio`, `implementation-loop.js` regenerated, and the reasons moved into existing docs.

**Acceptance criteria:**
- [ ] `cd studio && python -m pytest tests/ -q` passes with the proof reading this unit's recorded base, so the whole-tree completeness, help, fingerprint and Node checks all ran against this candidate, and `studio/tests/test_comment_purge_proof.py` is unchanged since the unit base.
- [ ] No path under `studio/tests/` or `.claude/workflows/tests/` changed since the unit base, and every changed path that is not code is under `studio/docs/` or `specs/`.
- [ ] `.claude/workflows/implementation-loop.js` equals `generate_forge.render()`, and `ruff check studio` passes.
- [ ] Every docs hunk is an in-place line edit, or a line added to an existing doc, that carries reasoning from a comment deleted in this unit.
- [ ] The editor's evidence names at least 10 deleted multi-line source comment blocks from at least 5 files, each with the doc line that carries its reasoning or "restates the code".

**Out of scope:** TOML, YAML and `.gitignore` comments; the dead `studio_cli.py` reference; any behaviour change.

### 4. `no_code_comments_guard` — a comment anywhere in tracked code fails the suite, whoever wrote it

What gets built: `studio/tests/test_no_code_comments.py`, an `ENFORCED` row, one CLAUDE.md bullet, and the proof test deleted.

**Acceptance criteria:**
- [ ] `studio/tests/test_no_code_comments.py` passes on the tree, reads only tracked paths that exist as files, and its inventory comes from `git ls-files` at the repository root and includes `.claude/workflows/implementation-loop.js` and `studio/studio`.
- [ ] Each of these fails `comments_outside_keep_list` with `Fix:` and `See CLAUDE.md` in the output: the original mixed `config_loading.py:23` line, a module docstring, `# noqa: E402  # why`, a JS `//` comment, a JS `/* */` comment, a bash `# noqa: F401`, a bash prose comment, a dated `# type: ignore[arg-type] until=` line, and a `task.sh` starting `#!/bin/zsh`.
- [ ] Each of these produces no finding: Python `# noqa: F401`, `# noqa: E402`, `# type: ignore[arg-type]`, bare `# type: ignore`, `# noqa: E501 until=<today plus 30 days> reason`, Python and bash line-1 shebangs, a `.patch` file, and `.toml`, `.yml` and `.gitignore` files full of comments.
- [ ] A new `ENFORCED` row in `studio/tests/test_enforced_rules.py` cites the guard's function and planted test, CLAUDE.md's "Important Conventions" gains one bullet stating the rule and the keep-list, and `python -m pytest studio/tests/test_enforced_rules.py -q` passes.
- [ ] The path `studio/tests/test_comment_purge_proof.py` does not exist, and `cd studio && python -m pytest tests/ -q` and `ruff check studio` pass.

**Out of scope:** changing `studio/code_comments.py`; a ruff docstring rule; scanning installed repos; JS or bash directives; TypeScript.
