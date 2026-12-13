from __future__ import annotations

import fnmatch
import json
import os
import posixpath
import re
import subprocess
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, NamedTuple

from config_loading import tomllib

SHEET_PATH = ".studio/engine-facts.toml"
LOCKFILE = "package-lock.json"
UNSUPPORTED_LOCKFILES = ("pnpm-lock.yaml", "yarn.lock")
SUPPORTED_LOCKFILE_VERSIONS = (2, 3)
GUIDE = Path(__file__).resolve().parent / "packs" / "game" / "ENGINE_FACTS.md"
DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_MANIFEST = "package.json"
SHEET_KEYS = ("max_age_days", "manifest", "packages", "facts")
PACKAGE_KEYS = ("declared", "locked")
FACT_TEXT_KEYS = ("id", "package", "verified", "verified_version", "pattern", "replacement", "source")
FACT_KEYS = (*FACT_TEXT_KEYS, "paths", "exclude")
MANIFEST_DEPENDENCY_TABLES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
MOVED = "moved"
WRITTEN = "written"
INHERITED = "inherited"


class NotAssessed(Exception):
    def __init__(self, path: str, cause: str):
        super().__init__(f"{path}: {cause}")


@dataclass(frozen=True)
class Fact:
    id: str
    package: str
    verified: date
    verified_version: str
    pattern: re.Pattern
    paths: tuple
    exclude: tuple
    replacement: str
    source: str


@dataclass(frozen=True)
class Sheet:
    max_age_days: int
    manifest: str
    packages: dict
    facts: tuple


class Versions(NamedTuple):
    declared: str | None
    locked: str | None


def _refuse_sheet(cause: str):
    raise NotAssessed(SHEET_PATH, cause)


def _refuse_unknown_keys(table: dict, allowed: tuple, where: str) -> None:
    unknown = sorted(set(table) - set(allowed))
    if unknown:
        _refuse_sheet(f"{where} has the unknown key {unknown[0]}; its keys are {', '.join(allowed)}")


def _text(table: dict, key: str, where: str) -> str:
    value = table.get(key)
    if not isinstance(value, str) or not value.strip():
        _refuse_sheet(f"{where} needs {key} as a non-empty string")
    return value


def _globs(table: dict, key: str, where: str) -> tuple:
    value = table.get(key)
    if not isinstance(value, list) or not all(isinstance(glob, str) and glob for glob in value):
        _refuse_sheet(f"{where} needs {key} as a list of glob strings")
    return tuple(value)


def _parse_manifest(data: dict) -> str:
    if "manifest" not in data:
        return DEFAULT_MANIFEST
    manifest = posixpath.normpath(_text(data, "manifest", "the sheet"))
    if posixpath.isabs(manifest) or manifest == ".." or manifest.startswith("../"):
        _refuse_sheet(f"manifest {manifest} is not a path inside the repository")
    return manifest


def _parse_packages(data: dict) -> dict:
    packages = data.get("packages", {})
    if not isinstance(packages, dict):
        _refuse_sheet("packages must be a table of [packages.<name>] tables")
    parsed = {}
    for name, entry in packages.items():
        where = f"[packages.{name}]"
        if not isinstance(entry, dict):
            _refuse_sheet(f"{where} must be a table")
        _refuse_unknown_keys(entry, PACKAGE_KEYS, where)
        parsed[name] = {key: _text(entry, key, where) for key in PACKAGE_KEYS}
    return parsed


def _parse_fact(entry: object, position: int, packages: dict, today: date) -> Fact:
    if not isinstance(entry, dict):
        _refuse_sheet(f"facts entry {position} must be a [[facts]] table")
    identifier = entry.get("id")
    where = f"fact {identifier}" if isinstance(identifier, str) and identifier.strip() else f"facts entry {position}"
    _refuse_unknown_keys(entry, FACT_KEYS, where)
    text = {key: _text(entry, key, where) for key in FACT_TEXT_KEYS}
    if text["package"] not in packages:
        _refuse_sheet(f"{where} names the package {text['package']}, which has no [packages.{text['package']}] table")
    verified_text = text["verified"]
    try:
        verified = date.fromisoformat(verified_text)
    except ValueError:
        verified = None
    if verified is None or verified.isoformat() != verified_text:
        _refuse_sheet(f"{where} needs verified as a date written YYYY-MM-DD, not {verified_text}")
    if verified > today:
        _refuse_sheet(f"{where} has the verified date {verified.isoformat()}, which is in the future")
    try:
        pattern = re.compile(text["pattern"])
    except (re.error, OverflowError) as error:
        _refuse_sheet(f"{where} has a pattern that is not a regular expression: {error}")
    if pattern.search(""):
        _refuse_sheet(f"{where} has a pattern that matches empty text, so it would match every file")
    return Fact(
        id=text["id"],
        package=text["package"],
        verified=verified,
        verified_version=text["verified_version"],
        pattern=pattern,
        paths=_globs(entry, "paths", where),
        exclude=_globs(entry, "exclude", where) if "exclude" in entry else (),
        replacement=text["replacement"],
        source=text["source"],
    )


def parse_sheet(text: str, today: date) -> Sheet:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        _refuse_sheet(f"is not valid TOML: {error}")
    _refuse_unknown_keys(data, SHEET_KEYS, "the sheet")
    packages = _parse_packages(data)
    entries = data.get("facts", [])
    if not isinstance(entries, list):
        _refuse_sheet("facts must be a list of [[facts]] tables")
    facts = []
    for position, entry in enumerate(entries, start=1):
        fact = _parse_fact(entry, position, packages, today)
        if any(fact.id == earlier.id for earlier in facts):
            _refuse_sheet(f"two facts share the id {fact.id}")
        facts.append(fact)
    max_age_days = data.get("max_age_days", DEFAULT_MAX_AGE_DAYS)
    if type(max_age_days) is not int or max_age_days < 1:
        _refuse_sheet("max_age_days must be a whole number of days, 1 or more")
    return Sheet(
        max_age_days=max_age_days,
        manifest=_parse_manifest(data),
        packages=packages,
        facts=tuple(facts),
    )


def _json_object(text: str, path: str, kind: str) -> dict:
    try:
        document = json.loads(text)
    except ValueError:
        document = None
    if not isinstance(document, dict):
        raise NotAssessed(path, f"is not {kind}")
    return document


def declared_string(manifest_document: dict, name: str) -> str | None:
    for table_name in MANIFEST_DEPENDENCY_TABLES:
        table = manifest_document.get(table_name)
        if isinstance(table, dict) and isinstance(table.get(name), str):
            return table[name]
    return None


def locked_version(lock_packages: dict, manifest_directory: str, name: str) -> str | None:
    directory = manifest_directory
    while True:
        entry = lock_packages.get(posixpath.join(directory, "node_modules", name))
        if isinstance(entry, dict) and isinstance(entry.get("version"), str) and entry["version"]:
            return entry["version"]
        if not directory:
            return None
        directory = posixpath.dirname(directory)


def read_versions(read: Callable[[str], str | None], manifest: str, names: list) -> dict:
    lock_text = read(LOCKFILE)
    if lock_text is None:
        for other in UNSUPPORTED_LOCKFILES:
            if read(other) is not None:
                raise NotAssessed(other, f"is not an npm lockfile; only a root {LOCKFILE} is read")
        raise NotAssessed(LOCKFILE, "is missing")
    lock = _json_object(lock_text, LOCKFILE, "an npm lockfile")
    lockfile_version = lock.get("lockfileVersion")
    if lockfile_version not in SUPPORTED_LOCKFILE_VERSIONS:
        raise NotAssessed(LOCKFILE, f"has lockfileVersion {lockfile_version}; only versions 2 and 3 are read")
    lock_packages = lock.get("packages")
    if not isinstance(lock_packages, dict):
        raise NotAssessed(LOCKFILE, "is not an npm lockfile: it has no packages table")
    manifest_directory = posixpath.dirname(manifest)
    if not isinstance(lock_packages.get(manifest_directory), dict):
        raise NotAssessed(LOCKFILE, f"has no entry for the manifest {manifest}, so its versions cannot be read")
    manifest_text = read(manifest)
    if manifest_text is None:
        raise NotAssessed(manifest, "is missing")
    manifest_document = _json_object(manifest_text, manifest, "a package manifest")
    return {
        name: Versions(
            declared=declared_string(manifest_document, name),
            locked=locked_version(lock_packages, manifest_directory, name),
        )
        for name in names
    }


def current_versions(read: Callable[[str], str | None], sheet: Sheet) -> dict:
    versions = read_versions(read, sheet.manifest, list(sheet.packages))
    for name, found in versions.items():
        if found.declared is None:
            raise NotAssessed(sheet.manifest, f"does not declare {name}")
        if found.locked is None:
            raise NotAssessed(LOCKFILE, f"has no version for {name}")
    return versions


def claim_cause(claimed: str, base_claimed: str | None, actual: str, base_actual: str | None) -> str:
    if base_actual is not None and base_actual != actual:
        return MOVED
    if base_claimed != claimed:
        return WRITTEN
    if base_actual is None:
        return MOVED
    return INHERITED


def _was(value: str | None) -> str:
    return "nothing" if value is None else value


def _declared_drift(name: str, sheet: Sheet, base_sheet: Sheet | None, now: Versions, before: Versions):
    claimed = sheet.packages[name]["declared"]
    if claimed == now.declared:
        return [], []
    claim = f"[packages.{name}] declared"
    base_claimed = base_sheet.packages.get(name, {}).get("declared") if base_sheet else None
    cause = claim_cause(claimed, base_claimed, now.declared, before.declared)
    if cause == INHERITED:
        return [], [
            f"{SHEET_PATH}: {claim} says {claimed}, and {sheet.manifest} has declared {now.declared} "
            f"since before this change."
        ]
    fix = f'Fix: set {claim} = "{now.declared}".'
    if cause == MOVED:
        problem = (
            f"{SHEET_PATH}: {sheet.manifest} moved {name} from {_was(before.declared)} to {now.declared}, "
            f"and {claim} still says {claimed}."
        )
    else:
        problem = (
            f"{SHEET_PATH}: {claim} says {claimed}, but {sheet.manifest} declares {now.declared} "
            f"and {LOCKFILE} locks {name} at {now.locked}."
        )
    return [f"{problem}\n{fix}"], []


def _locked_drift(name: str, sheet: Sheet, base_sheet: Sheet | None, now: Versions, before: Versions):
    failures = []
    warnings = []
    moved_steps = []
    facts_to_reverify = []
    claimed = sheet.packages[name]["locked"]
    if claimed != now.locked:
        claim = f"[packages.{name}] locked"
        base_claimed = base_sheet.packages.get(name, {}).get("locked") if base_sheet else None
        cause = claim_cause(claimed, base_claimed, now.locked, before.locked)
        if cause == MOVED:
            moved_steps.append(f'set {claim} = "{now.locked}"')
        elif cause == WRITTEN:
            failures.append(
                f"{SHEET_PATH}: {claim} says {claimed}, but {LOCKFILE} locks {name} at {now.locked}.\n"
                f'Fix: set {claim} = "{now.locked}".'
            )
        else:
            warnings.append(
                f"{SHEET_PATH}: {claim} says {claimed}, and {LOCKFILE} has locked {name} at {now.locked} "
                f"since before this change."
            )
    base_facts = base_sheet.facts if base_sheet else ()
    base_fact_versions = {fact.id: fact.verified_version for fact in base_facts if fact.package == name}
    for fact in sheet.facts:
        if fact.package != name or fact.verified_version == now.locked:
            continue
        cause = claim_cause(fact.verified_version, base_fact_versions.get(fact.id), now.locked, before.locked)
        if cause == MOVED:
            facts_to_reverify.append(fact.id)
        elif cause == WRITTEN:
            failures.append(
                f"{SHEET_PATH}: fact {fact.id} says verified_version {fact.verified_version}, "
                f"but {LOCKFILE} locks {name} at {now.locked}.\n"
                f"Fix: verify the fact against {name} {now.locked}, then record that version and today's date."
            )
        else:
            warnings.append(
                f"{SHEET_PATH}: fact {fact.id} was verified against {name} {fact.verified_version}, "
                f"and {LOCKFILE} has locked {now.locked} since before this change."
            )
    if facts_to_reverify:
        moved_steps.append(
            f"re-verify against {name} {now.locked}, then update verified and verified_version on: "
            f"{', '.join(facts_to_reverify)}"
        )
    if moved_steps:
        failures.insert(
            0,
            f"{SHEET_PATH}: {LOCKFILE} moved {name} from {_was(before.locked)} to {now.locked}, "
            f"and the sheet has not caught up.\n"
            f"Fix: {'; '.join(moved_steps)}.",
        )
    return failures, warnings


def drift_findings(sheet: Sheet, now: dict, base_sheet: Sheet | None, before: dict):
    failures = []
    warnings = []
    for name in sheet.packages:
        package_before = before.get(name, Versions(None, None))
        for judge in (_declared_drift, _locked_drift):
            found_failures, found_warnings = judge(name, sheet, base_sheet, now[name], package_before)
            failures.extend(found_failures)
            warnings.extend(found_warnings)
    return failures, warnings


def age_warnings(sheet: Sheet, today: date) -> list:
    return [
        f"{SHEET_PATH}: fact {fact.id} was verified on {fact.verified.isoformat()}, "
        f"more than {sheet.max_age_days} days ago."
        for fact in sheet.facts
        if (today - fact.verified).days > sheet.max_age_days
    ]


def in_scope(fact: Fact, path: str) -> bool:
    if any(fnmatch.fnmatchcase(path, glob) for glob in fact.exclude):
        return False
    return any(fnmatch.fnmatchcase(path, glob) for glob in fact.paths)


def fix_line(fact: Fact) -> str:
    return (
        f"Fix: {fact.replacement} Source: {fact.source} "
        f"(verified {fact.verified.isoformat()} against {fact.package} {fact.verified_version})"
    )


def match_failures(root: Path, facts: tuple, paths: list) -> list:
    lines_by_fact = {fact.id: [] for fact in facts}
    for path in paths:
        facts_in_scope = [fact for fact in facts if in_scope(fact, path)]
        file = root / path
        if not facts_in_scope or not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="replace")
        for fact in facts_in_scope:
            for match in fact.pattern.finditer(text):
                line_number = text.count("\n", 0, match.start()) + 1
                matched_text = match.group(0) or "<empty match>"
                matched_line = matched_text.splitlines()[0]
                lines_by_fact[fact.id].append(f"{path}:{line_number}: {fact.id} matches {matched_line}")
    return [
        "\n".join([*lines_by_fact[fact.id], fix_line(fact)])
        for fact in facts
        if lines_by_fact[fact.id]
    ]


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(["git", *arguments], cwd=root, capture_output=True)


def listed_paths(root: Path) -> list:
    completed = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    if completed.returncode != 0:
        raise NotAssessed(str(root), f"git could not list its files: {os.fsdecode(completed.stderr).strip()}")
    return sorted({os.fsdecode(path) for path in completed.stdout.split(b"\0") if path})


def _working_tree_reader(root: Path) -> Callable[[str], str | None]:
    def read(path: str) -> str | None:
        file = root / path
        if not file.is_file():
            return None
        try:
            return file.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise NotAssessed(path, "is not valid UTF-8") from None

    return read


def _base_reader(root: Path, base_commit: str) -> Callable[[str], str | None]:
    def read(path: str) -> str | None:
        completed = _git(root, "show", f"{base_commit}:{path}")
        if completed.returncode != 0:
            return None
        try:
            return completed.stdout.decode("utf-8")
        except UnicodeDecodeError:
            return None

    return read


def _base_state(read: Callable[[str], str | None], sheet: Sheet, today: date):
    base_sheet = None
    base_sheet_text = read(SHEET_PATH)
    if base_sheet_text is not None:
        try:
            base_sheet = parse_sheet(base_sheet_text, today)
        except NotAssessed:
            base_sheet = None
        if base_sheet is not None and base_sheet.manifest != sheet.manifest:
            base_sheet = None
    try:
        before = read_versions(read, sheet.manifest, list(sheet.packages))
    except NotAssessed:
        before = {}
    return base_sheet, before


def assess(start: Path, base: str, today: date):
    toplevel = _git(start, "rev-parse", "--show-toplevel") if start.is_dir() else None
    if toplevel is None or toplevel.returncode != 0 or not toplevel.stdout.strip():
        raise NotAssessed(str(start), "is not inside a git work tree")
    root = Path(os.fsdecode(toplevel.stdout).rstrip("\r\n")).resolve()
    base_commit = _git(root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{base}^{{commit}}")
    if base_commit.returncode != 0:
        raise NotAssessed(f"--base {base}", "is not a commit in this repository")
    read = _working_tree_reader(root)
    sheet_text = read(SHEET_PATH)
    if sheet_text is None:
        raise NotAssessed(SHEET_PATH, "is missing")
    sheet = parse_sheet(sheet_text, today)
    now = current_versions(read, sheet)
    base_sheet, before = _base_state(_base_reader(root, base_commit.stdout.decode("ascii").strip()), sheet, today)
    failures = match_failures(root, sheet.facts, listed_paths(root))
    drift_failures, warnings = drift_findings(sheet, now, base_sheet, before)
    failures.extend(drift_failures)
    warnings.extend(age_warnings(sheet, today))
    return root, failures, warnings


def shown_guide(root: Path) -> str:
    try:
        return str(GUIDE.relative_to(root))
    except ValueError:
        return str(GUIDE)


def _behind_lockfile(name: str, sheet: Sheet, locked: str) -> str | None:
    steps = []
    if sheet.packages[name]["locked"] != locked:
        steps.append(f"update [packages.{name}] locked")
    stale_fact_ids = [
        fact.id for fact in sheet.facts if fact.package == name and fact.verified_version != locked
    ]
    if stale_fact_ids:
        steps.append(f"re-verify {', '.join(stale_fact_ids)}")
    if not steps:
        return None
    return f"{name} is locked at {locked}, which the sheet does not record: {' and '.join(steps)}."


def session_note(target: Path) -> str:
    root = Path(target)
    read = _working_tree_reader(root)
    try:
        sheet_text = read(SHEET_PATH)
        if sheet_text is None:
            return ""
        sheet = parse_sheet(sheet_text, date.today())
        now = current_versions(read, sheet)
    except NotAssessed:
        return ""
    sentences = []
    for name in sheet.packages:
        sentence = _behind_lockfile(name, sheet, now[name].locked)
        if sentence is not None:
            sentences.append(sentence)
    if not sentences:
        return ""
    return f"{SHEET_PATH} is behind {LOCKFILE}. {' '.join(sentences)} See {shown_guide(root)}."


def check_engine_facts(base: str = "HEAD", cwd: Path | None = None, today: date | None = None) -> int:
    start = Path.cwd() if cwd is None else Path(cwd)
    try:
        root, failures, warnings = assess(start, base, date.today() if today is None else today)
    except NotAssessed as error:
        print(f"not assessed: {error}", file=sys.stderr)
        return 2
    for warning in warnings:
        print(f"warning: {warning}")
    for failure in failures:
        print(failure)
    if failures:
        print(f"See {shown_guide(root)}")
        return 1
    return 0
