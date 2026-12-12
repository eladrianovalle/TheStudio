# Engine facts

**This document applies only if this repository has a `.studio/engine-facts.toml`.** Without that
file nothing here is in force, and `check-engine-facts` exits 2 saying the sheet is missing.

Agents write code for the engine version they remember, not the one this repository pins, and
engines rename and remove APIs between releases. The fact sheet lists the superseded APIs this
repository has met. Each fact is a rule the check can run: a code pattern, what to use instead, where
that is written down, and the version and date it was checked against. Code that matches fails the
check, and the failure prints the replacement.

## The sheet

The sheet is always `.studio/engine-facts.toml`. The fact below shows the format; it is not a claim
about three.js.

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

- `max_age_days` and `manifest` are optional and default to the values shown. `manifest` is the
  `package.json` whose dependencies the sheet describes.
- `[packages.<name>]` records two claims: `declared`, the string the manifest gives the package (a
  range or an exact pin), and `locked`, the version `package-lock.json` resolved it to. A package
  may have no facts; its versions are still checked.
- Each fact needs every key except `exclude`. `package` must have a `[packages.<name>]` table,
  `verified` is a date written `YYYY-MM-DD` that is not in the future, and ids are unique.
- `pattern` is a Python regular expression, searched over each whole file, so it can span lines. A
  pattern that matches empty text is refused.
- `paths` and `exclude` are `fnmatch` globs matched against the path from the top of the repository.
  `*` crosses `/`, so `src/*` covers every file below `src`. Scope each pattern to the code it is
  true for: a pattern can misfire on vendored or generated files.
- An unknown key anywhere in the sheet is refused, so a misspelt key never reads as a missing one.

Take a fact from the installed package's own migration notes or changelog, never from memory. The
check only sees that a source was written down, not that it says what the fact says.

## Running the check

```bash
motora check-engine-facts [--base REV]
```

It runs from the top of the git repository over every file git tracks and every untracked file git
does not ignore. `--base` is the commit this change started from and defaults to `HEAD`, which is
right while the change is still uncommitted. In CI pass the merge base.

A match prints the file, the line, the fact and the matched text, then the fix, then this document:

```
src/loop.js:14: three-old-thing matches THREE.OldThing
Fix: Use NewThing from 'three'. Source: https://example.com/three/migration-guide (verified 2026-12-10 against three 0.187.0)
See <this document's path>
```

| Exit | Meaning |
|---|---|
| 0 | No match and no drift this change caused. Warnings may have been printed. |
| 1 | Code matches a fact, or this change left a claim in the sheet wrong. |
| 2 | Not assessed. Stderr has `not assessed:`, the path and the cause. |

Exit 2 covers a missing or invalid sheet, a missing `package-lock.json`, a lockfile that is not npm's
or whose `lockfileVersion` is not 2 or 3, a manifest the lockfile has no entry for, a package the
manifest does not declare or the lockfile does not resolve, a `--base` that is not a commit, and a
directory outside git. Nothing was checked, so treat it as a failure, not a pass.

## When a version moves

Every claim is judged by itself: each package's `declared` and `locked`, and each fact's
`verified_version`, which must equal the locked version. A claim that is wrong now is treated by who
made it wrong, comparing `--base` with the working tree:

- **This change moved the package.** The check fails, names the old and new versions and lists every
  fact still recorded against the old one. Re-verify each listed fact against the new version: read
  the package's notes for that release, confirm the pattern and replacement still hold, then set the
  fact's `verified` date and `verified_version`. Updating one fact does not cover its siblings.
- **This change wrote the claim.** The check fails and names the claim and the version the lockfile
  locks. Record what the lockfile says.
- **The claim was already wrong at `--base`.** The check warns and passes, even when this change
  edits other facts. Someone else left the drift; it is worth fixing, but it does not block this change.

A file that did not exist at `--base` counts as changed. A fact whose `verified` date is more than
`max_age_days` old also warns and passes.

## Reading the lockfile

Only a `package-lock.json` at the top of the repository, with `lockfileVersion` 2 or 3, is read.
`node_modules` is never read: yesterday's install can agree with the sheet after today's lockfile
change. The lockfile must have an entry for the manifest's directory. A package's version is the
first `node_modules/<name>` entry with a version, starting in the manifest's directory and walking
up to the root, the way npm nests packages. A manifest the lockfile does not list is not assessed,
even when the root has a dependency of the same name.

## At the `/motora:forge` gate

The check is not registered for you. Add it to the repository's `.studio/implementation_loop.toml`:

```toml
[gate]
static_checks = ["motora check-engine-facts"]
```

It then runs on the writer's uncommitted change as one more static check, and a non-zero exit fails
the unit the way a failing linter does. Because registration is explicit, deleting the sheet makes
the check exit 2 instead of going quiet.

## What it does not catch

An API reached through an aliased import escapes a pattern written for the usual name. A bump
committed outside `/motora:forge`, with no check in CI, only warns afterwards.
