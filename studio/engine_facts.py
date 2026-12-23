from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
import sys
import warnings
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path, PurePosixPath

from config_loading import tomllib

SHEET = ".studio/engine-facts.toml"
LOCKFILE = "package-lock.json"
OTHER_LOCKFILES = ("pnpm-lock.yaml", "yarn.lock", "bun.lock", "bun.lockb")
SUPPORTED_LOCKFILE_VERSIONS = (2, 3)
GUIDE = Path(__file__).resolve().parent / "packs" / "game" / "ENGINE_FACTS.md"
DEFAULT_MAX_AGE_DAYS = 90
DEFAULT_MANIFEST = "package.json"
SHEET_KEYS = ("max_age_days", "manifest", "packages", "facts")
PACKAGE_KEYS = ("declared", "locked")
FACT_TEXT_KEYS = ("id", "package", "verified_version", "pattern", "replacement", "source")
FACT_KEYS = (*FACT_TEXT_KEYS, "verified", "paths", "exclude")
MANIFEST_DEPENDENCY_TABLES = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
DRIFT_FIX = (
    "Fix: check each named fact against the version now locked, then set its verified date and "
    "verified_version, and record the package's declared and locked versions under its [packages] table."
)


class NotAssessed(Exception):
    def __init__(self, path: str, cause: str) -> None:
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


@dataclass(frozen=True)
class Versions:
    declared: str | None
    locked: str | None


@dataclass(frozen=True)
class Claim:
    key: tuple
    package: str
    field: str
    value: str
    fact_id: str | None


@dataclass(frozen=True)
class Match:
    path: str
    line: int
    text: str
    fact: Fact


def _is_text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _unknown_key(table: dict, known: tuple) -> str | None:
    unknown = sorted(key for key in table if key not in known)
    return unknown[0] if unknown else None


def _glob_list(value: object) -> bool:
    return isinstance(value, list) and all(_is_text(glob) for glob in value)


def _verified_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def _manifest_setting(value: object) -> str:
    if not _is_text(value):
        raise NotAssessed(SHEET, "manifest must be a path to a package.json.")
    manifest = PurePosixPath(value)
    if manifest.is_absolute() or ".." in manifest.parts:
        raise NotAssessed(SHEET, f"manifest {value} must be a path inside the repository.")
    return str(manifest)


def _package_claims(value: object) -> dict:
    if not isinstance(value, dict):
        raise NotAssessed(SHEET, "[packages] must be a table.")
    packages = {}
    for name, table in value.items():
        section = f"[packages.{name}]"
        if not isinstance(table, dict):
            raise NotAssessed(SHEET, f"{section} must be a table.")
        unknown = _unknown_key(table, PACKAGE_KEYS)
        if unknown is not None:
            raise NotAssessed(SHEET, f"{section} has a key it does not take: {unknown}.")
        for key in PACKAGE_KEYS:
            if not _is_text(table.get(key)):
                raise NotAssessed(SHEET, f"{section} needs a non-empty {key}.")
        packages[name] = Versions(table["declared"], table["locked"])
    return packages


def _fact(table: object, position: int, packages: dict, today: date) -> Fact:
    if not isinstance(table, dict):
        raise NotAssessed(SHEET, f"fact #{position} must be a table.")
    fact_id = table.get("id")
    if not _is_text(fact_id):
        raise NotAssessed(SHEET, f"fact #{position} needs a non-empty id.")
    label = f"fact {fact_id}"
    unknown = _unknown_key(table, FACT_KEYS)
    if unknown is not None:
        raise NotAssessed(SHEET, f"{label} has a key it does not take: {unknown}.")
    for key in FACT_TEXT_KEYS:
        if not _is_text(table.get(key)):
            raise NotAssessed(SHEET, f"{label} needs a non-empty {key}.")
    if table["package"] not in packages:
        raise NotAssessed(SHEET, f"{label} names package {table['package']}, which has no [packages] table.")
    verified = _verified_date(table.get("verified"))
    if verified is None:
        raise NotAssessed(SHEET, f"{label} needs a verified date written as YYYY-MM-DD.")
    if verified > today:
        raise NotAssessed(SHEET, f"{label} has a verified date in the future: {verified.isoformat()}.")
    if not _glob_list(table.get("paths")) or not table["paths"]:
        raise NotAssessed(SHEET, f"{label} needs a non-empty paths list.")
    exclude = table.get("exclude", [])
    if not _glob_list(exclude):
        raise NotAssessed(SHEET, f"{label}: exclude must be a list of globs.")
    try:
        pattern = re.compile(table["pattern"])
    except (re.error, OverflowError, RecursionError) as error:
        raise NotAssessed(SHEET, f"{label} has a pattern that does not compile: {error}.") from error
    return Fact(
        id=fact_id,
        package=table["package"],
        verified=verified,
        verified_version=table["verified_version"],
        pattern=pattern,
        paths=tuple(table["paths"]),
        exclude=tuple(exclude),
        replacement=table["replacement"],
        source=table["source"],
    )


def parse_sheet(text: str, today: date) -> Sheet:
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise NotAssessed(SHEET, f"not valid TOML: {error}") from error
    unknown = _unknown_key(data, SHEET_KEYS)
    if unknown is not None:
        raise NotAssessed(SHEET, f"has a key it does not take: {unknown}.")
    max_age_days = data.get("max_age_days", DEFAULT_MAX_AGE_DAYS)
    if isinstance(max_age_days, bool) or not isinstance(max_age_days, int) or max_age_days < 0:
        raise NotAssessed(SHEET, "max_age_days must be a whole number of days, zero or more.")
    manifest = _manifest_setting(data.get("manifest", DEFAULT_MANIFEST))
    packages = _package_claims(data.get("packages", {}))
    fact_tables = data.get("facts", [])
    if not isinstance(fact_tables, list):
        raise NotAssessed(SHEET, "facts must be written as [[facts]] tables.")
    facts = []
    seen_ids = set()
    for position, table in enumerate(fact_tables, start=1):
        fact = _fact(table, position, packages, today)
        if fact.id in seen_ids:
            raise NotAssessed(SHEET, f"fact id {fact.id} appears twice.")
        seen_ids.add(fact.id)
        facts.append(fact)
    return Sheet(max_age_days, manifest, packages, tuple(facts))


def sheet_claims(sheet: Sheet) -> list[Claim]:
    claims = []
    for name, recorded in sheet.packages.items():
        claims.append(Claim(("package", name, "declared"), name, "declared", recorded.declared, None))
        claims.append(Claim(("package", name, "locked"), name, "locked", recorded.locked, None))
    for fact in sheet.facts:
        claims.append(Claim(("fact", fact.package, fact.id), fact.package, "locked", fact.verified_version, fact.id))
    return claims


def _json_object(text: str, path: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError as error:
        raise NotAssessed(path, f"not valid JSON: {error}") from error
    if not isinstance(data, dict):
        raise NotAssessed(path, "not a JSON object.")
    return data


def lockfile_packages(text: str, manifest: str) -> dict:
    data = _json_object(text, LOCKFILE)
    version = data.get("lockfileVersion")
    if isinstance(version, bool) or version not in SUPPORTED_LOCKFILE_VERSIONS:
        raise NotAssessed(
            LOCKFILE,
            f"lockfileVersion is {json.dumps(version)}; only npm lockfileVersion 2 or 3 is read.",
        )
    packages = data.get("packages")
    if not isinstance(packages, dict):
        raise NotAssessed(LOCKFILE, 'has no "packages" table.')
    if not isinstance(packages.get(manifest_directory(manifest)), dict):
        raise NotAssessed(LOCKFILE, f"has no entry for the manifest {manifest}.")
    return packages


def manifest_directory(manifest: str) -> str:
    directory = PurePosixPath(manifest).parent
    return "" if str(directory) == "." else str(directory)


def locked_version(packages: dict, manifest: str, name: str) -> str | None:
    directory_parts = PurePosixPath(manifest).parent.parts
    for depth in range(len(directory_parts), -1, -1):
        key = "/".join((*directory_parts[:depth], "node_modules", name))
        entry = packages.get(key)
        if not isinstance(entry, dict):
            continue
        if entry.get("link") is True and _is_text(entry.get("resolved")):
            entry = packages.get(entry["resolved"])
        if isinstance(entry, dict) and _is_text(entry.get("version")):
            return entry["version"]
        return None
    return None


def declared_version(manifest_data: dict, name: str) -> str | None:
    for table_name in MANIFEST_DEPENDENCY_TABLES:
        table = manifest_data.get(table_name)
        if isinstance(table, dict) and _is_text(table.get(name)):
            return table[name]
    return None


def current_versions(sheet: Sheet, manifest_text: str | None, lockfile_text: str) -> dict:
    if manifest_text is None:
        raise NotAssessed(sheet.manifest, "the manifest the sheet names does not exist.")
    manifest_data = _json_object(manifest_text, sheet.manifest)
    packages = lockfile_packages(lockfile_text, sheet.manifest)
    versions = {}
    for name in sheet.packages:
        declared = declared_version(manifest_data, name)
        if declared is None:
            raise NotAssessed(sheet.manifest, f"does not declare {name}, which the sheet records.")
        locked = locked_version(packages, sheet.manifest, name)
        if locked is None:
            raise NotAssessed(LOCKFILE, f"locks no version of {name} for the manifest {sheet.manifest}.")
        versions[name] = Versions(declared, locked)
    return versions


def base_versions(sheet: Sheet, manifest_text: str | None, lockfile_text: str | None) -> dict:
    manifest_data = {}
    packages = {}
    if manifest_text is not None:
        try:
            manifest_data = _json_object(manifest_text, sheet.manifest)
        except NotAssessed:
            manifest_data = {}
    if lockfile_text is not None:
        try:
            packages = lockfile_packages(lockfile_text, sheet.manifest)
        except NotAssessed:
            packages = {}
    return {
        name: Versions(declared_version(manifest_data, name), locked_version(packages, sheet.manifest, name))
        for name in sheet.packages
    }


def base_claim_values(sheet: Sheet, base_sheet_text: str | None, today: date) -> dict:
    if base_sheet_text is None:
        return {}
    try:
        base_sheet = parse_sheet(base_sheet_text, today)
    except NotAssessed:
        return {}
    if base_sheet.manifest != sheet.manifest:
        return {}
    return {claim.key: claim.value for claim in sheet_claims(base_sheet)}


def _claim_sentence(claim: Claim) -> str:
    if claim.fact_id is not None:
        return f"{claim.fact_id} was verified against {claim.package} {claim.value}"
    return f"[packages.{claim.package}] {claim.field} says {claim.value}"


def _actual_sentence(claim: Claim, actual: str, manifest: str) -> str:
    if claim.field == "declared":
        return f"{manifest} declares {claim.package} as {actual}"
    return f"{LOCKFILE} locks {claim.package} at {actual}"


def judge_claims(sheet: Sheet, current: dict, base: dict, base_claims: dict) -> tuple[list[str], list[str]]:
    failures = []
    warnings = []
    for claim in sheet_claims(sheet):
        actual = getattr(current[claim.package], claim.field)
        if claim.value == actual:
            continue
        actual_at_base = getattr(base[claim.package], claim.field)
        if actual_at_base != actual:
            source_file = sheet.manifest if claim.field == "declared" else LOCKFILE
            old = "nothing at the base" if actual_at_base is None else actual_at_base
            moved = f"this change moved {claim.package} from {old} to {actual} in {source_file}"
            if claim.fact_id is not None:
                failures.append(f"{SHEET}: {_claim_sentence(claim)}, and {moved}; re-verify {claim.fact_id}")
            else:
                failures.append(f"{SHEET}: {_claim_sentence(claim)}, and {moved}")
        elif base_claims.get(claim.key) != claim.value:
            failures.append(
                f"{SHEET}: {_claim_sentence(claim)}, but {_actual_sentence(claim, actual, sheet.manifest)}"
            )
        else:
            warnings.append(
                f"warning: {SHEET}: {_claim_sentence(claim)}, but "
                f"{_actual_sentence(claim, actual, sheet.manifest)}; the base already had this drift"
            )
    return failures, warnings


def age_warnings(sheet: Sheet, today: date) -> list[str]:
    warnings = []
    for fact in sheet.facts:
        if (today - fact.verified).days > sheet.max_age_days:
            warnings.append(
                f"warning: {SHEET}: {fact.id} was verified {fact.verified.isoformat()}, "
                f"more than {sheet.max_age_days} days ago"
            )
    return warnings


def _in_scope(path: str, fact: Fact) -> bool:
    if not any(fnmatch.fnmatchcase(path, glob) for glob in fact.paths):
        return False
    return not any(fnmatch.fnmatchcase(path, glob) for glob in fact.exclude)


def find_matches(root: Path, paths: list[str], facts: tuple) -> list[Match]:
    matches = []
    for path in paths:
        scoped_facts = [fact for fact in facts if _in_scope(path, fact)]
        file_path = root / path
        if not scoped_facts or file_path.is_symlink() or not file_path.is_file():
            continue
        text = file_path.read_bytes().decode("utf-8", errors="replace")
        found = []
        for fact in scoped_facts:
            for hit in fact.pattern.finditer(text):
                line = text.count("\n", 0, hit.start()) + 1
                shown = hit.group(0).splitlines()[0] if hit.group(0) else ""
                found.append(Match(path, line, shown, fact))
        matches.extend(sorted(found, key=lambda match: match.line))
    return matches


def match_lines(match: Match, guide: str) -> list[str]:
    fact = match.fact
    return [
        f"{match.path}:{match.line}: {fact.id} matches {match.text}",
        f"Fix: {fact.replacement} Source: {fact.source} "
        f"(verified {fact.verified.isoformat()} against {fact.package} {fact.verified_version})",
        f"See {guide}",
    ]


def _git(root: Path, *arguments: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *arguments], cwd=root, capture_output=True)


def _toplevel(start: Path) -> Path | None:
    try:
        completed = _git(start, "rev-parse", "--show-toplevel")
    except OSError:
        return None
    toplevel = os.fsdecode(completed.stdout).strip()
    if completed.returncode != 0 or not toplevel:
        return None
    return Path(toplevel).resolve()


def _listed_paths(root: Path) -> list[str]:
    output = _git(root, "ls-files", "--cached", "--others", "--exclude-standard", "-z").stdout
    return list(dict.fromkeys(os.fsdecode(path) for path in output.split(b"\0") if path))


def _text_at_base(root: Path, base: str, path: str) -> str | None:
    completed = _git(root, "show", f"{base}:{path}")
    if completed.returncode != 0:
        return None
    return completed.stdout.decode("utf-8", errors="replace")


def _text_now(root: Path, path: str) -> str | None:
    file_path = root / path
    if not file_path.is_file():
        return None
    return file_path.read_bytes().decode("utf-8", errors="replace")


def _lockfile_now(root: Path) -> str:
    text = _text_now(root, LOCKFILE)
    if text is not None:
        return text
    for other in OTHER_LOCKFILES:
        if (root / other).exists():
            raise NotAssessed(
                other, f"not an npm lockfile; only a root {LOCKFILE} with lockfileVersion 2 or 3 is read."
            )
    raise NotAssessed(LOCKFILE, "no npm lockfile at the repository root.")


def _shown_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def _assess(root: Path, base: str, today: date) -> tuple[list[Match], list[str], list[str]]:
    if _git(root, "rev-parse", "--verify", "--quiet", f"{base}^{{commit}}").returncode != 0:
        raise NotAssessed(f"--base {base}", "not a commit in this repository.")
    sheet_text = _text_now(root, SHEET)
    if sheet_text is None:
        raise NotAssessed(SHEET, "this repository has no fact sheet.")
    sheet = parse_sheet(sheet_text, today)
    current = current_versions(sheet, _text_now(root, sheet.manifest), _lockfile_now(root))
    base_found = base_versions(
        sheet, _text_at_base(root, base, sheet.manifest), _text_at_base(root, base, LOCKFILE)
    )
    base_claims = base_claim_values(sheet, _text_at_base(root, base, SHEET), today)
    failures, warnings = judge_claims(sheet, current, base_found, base_claims)
    warnings.extend(age_warnings(sheet, today))
    matches = find_matches(root, _listed_paths(root), sheet.facts)
    return matches, failures, warnings


def session_note(target: Path) -> str:
    root = Path(target)
    sheet_text = _text_now(root, SHEET)
    if sheet_text is None:
        return ""
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", category=FutureWarning, module=__name__)
        sheet = parse_sheet(sheet_text, date.today())
    current = current_versions(sheet, _text_now(root, sheet.manifest), _lockfile_now(root))
    stale_packages: dict[str, list[str]] = {}
    for claim in sheet_claims(sheet):
        if claim.value == getattr(current[claim.package], claim.field):
            continue
        fact_ids = stale_packages.setdefault(claim.package, [])
        if claim.fact_id is not None:
            fact_ids.append(claim.fact_id)
    if not stale_packages:
        return ""

    package_notes = []
    for name, versions in current.items():
        if name not in stale_packages:
            continue
        fact_ids = stale_packages[name]
        sentence = f"{name}: {LOCKFILE} locks {versions.locked} and {sheet.manifest} declares {versions.declared}"
        if fact_ids:
            package_notes.append(f"{sentence}; facts to re-verify: {', '.join(fact_ids)}.")
        else:
            package_notes.append(f"{sentence}; only its [packages.{name}] table is out of date.")
    return " ".join([
        f"Engine facts: {SHEET} is behind the versions this repository installs.",
        *package_notes,
        f"Read {_shown_path(GUIDE, root)} before changing code that uses these packages.",
    ])


def check_engine_facts(base: str = "HEAD", cwd: Path | None = None) -> int:
    start = Path.cwd() if cwd is None else Path(cwd)
    root = _toplevel(start)
    if root is None:
        print(f"check-engine-facts: not assessed: {start}: not inside a git work tree.", file=sys.stderr)
        return 2
    try:
        matches, failures, warnings = _assess(root, base, date.today())
    except NotAssessed as error:
        print(f"check-engine-facts: not assessed: {error}", file=sys.stderr)
        return 2
    guide = _shown_path(GUIDE, root)
    for warning in warnings:
        print(warning)
    for match in matches:
        for line in match_lines(match, guide):
            print(line)
    if failures:
        for failure in failures:
            print(failure)
        print(DRIFT_FIX)
        print(f"See {guide}")
    if matches or failures:
        return 1
    print("check-engine-facts: no fact matches, and no recorded version drifted in this change.")
    return 0
