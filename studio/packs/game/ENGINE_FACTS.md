# Engine facts

**This document applies only if this repository has a `.studio/engine-facts.toml`.** If it has none,
nothing here changes how the repository works.

Agents write code for the engine version they remember, not the one this repository pins, and
engines rename and remove APIs between releases. The fact sheet lists the superseded APIs this
repository has met. Each fact is a rule a check can run: a code pattern, the replacement, where the
replacement is documented, and the version and date it was checked against. `motora
check-engine-facts` fails code that matches a fact and prints the replacement, so you learn the fact
when you need it.

## When the check stops you

A match prints three lines:

```
src/loop.js:14: three-old-thing matches THREE.OldThing
Fix: Use NewThing from 'three'. Source: https://example.com/three/migration-guide (verified 2026-12-10 against three 0.187.0)
See <this file>
```

Do what the `Fix:` line says and open its source if the replacement is not obvious. If the match is
wrong for that file, such as vendored code, narrow the fact's `paths` or add the file to its
`exclude`. Do not delete the fact to get past it.

## The sheet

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

- `max_age_days` and `manifest` are optional and default to the values shown.
- `[packages.<name>]` records the string the manifest declares, a range or an exact pin, and the
  version the lockfile resolved. A package with no facts records its versions and nothing else.
- Each fact needs every key except `exclude`. `verified` cannot be in the future, and `package` must
  have a `[packages]` table.
- `pattern` is a Python regular expression, searched over each whole file.
- `paths` and `exclude` are `fnmatch` globs matched against the path from the repository root, and
  `*` crosses `/`.
- A key the sheet does not know is refused, so a typo cannot switch a fact off.

Take a fact from the installed package's own migration notes and deprecation warnings, never from
memory. The check only sees that a source was written down, not that it is right.

## Bumping a package

The check compares the sheet with `package.json` and the root `package-lock.json`, never with
`node_modules`. It judges each recorded value alone: a package's `declared` and `locked`, and each
fact's `verified_version`.

- **You moved a package's version.** Every value the move made wrong fails, and the message names
  the old and new versions and each fact to re-verify. Check each named fact against the new
  version, set its `verified` date and `verified_version`, and record the new `declared` and
  `locked`. Re-verifying one fact does not vouch for its siblings.
- **You wrote a value that is not true.** It fails, and the message names the value and what the
  files hold.
- **The drift was there before your change.** It only warns, even when your change edits other
  facts. So does a fact older than `max_age_days`. Fixing either is welcome and never required.

"Your change" runs from `--base` to the working tree. `--base` defaults to `HEAD`, which is right
while the change is uncommitted. A file that did not exist at the base counts as changed.

## When it says `not assessed:`

Exit 2 means the check could not judge the repository, and it names the path and the cause. That is
a failure, never a pass:

- no sheet, or one that is invalid;
- no root `package-lock.json`, or one that is not npm `lockfileVersion` 2 or 3 (pnpm, yarn and bun
  lockfiles are not read);
- a manifest the lockfile has no entry for, or a recorded package the manifest or lockfile lacks;
- a recorded package whose nearest lockfile entry has no version, such as a link to a workspace
  package that declares none;
- a `--base` that is not a commit, or a directory outside git.

## Turning it on

Add the check to the repository's static checks in `.studio/implementation_loop.toml`:

```toml
[gate]
static_checks = ["motora check-engine-facts"]
```

Nothing registers it for you. Once it is registered, deleting the sheet fails the check instead of
silencing it.

Keep `check-engine-facts` the last word of the entry. `/motora:forge` then runs the check once more
after the editor, from the commit the unit started on, and a version bump the editor added fails
the unit with `facts-failed`. An entry that ends in anything else, such as a `--base`, is not run
again.
