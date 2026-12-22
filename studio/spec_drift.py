from __future__ import annotations

import hashlib
import json
import re
import shlex
import subprocess
import sys
from pathlib import Path, PurePosixPath

import gate_routes
import red_on_base
import spec_rules
from stats import build_plan_section, parse_frontmatter, strip_fenced_blocks

STUDIO_ROOT = Path(__file__).resolve().parent

DRAFT = "draft"
APPROVED = "approved"
UNKNOWN = "unknown"
GRADED = "graded"
APPROVED_STATUSES = ("approved", "shipped")

UNCHANGED = "unchanged"
CHANGED = "changed"
NEW = "new"
GONE = "gone"
NAMED = "named"
DIFFERING_STATUSES = (CHANGED, NEW, GONE)

PATTERN = "pattern"
AMBIGUOUS = "ambiguous"
NO_SUCH_PATH = "no such path"

NATIVE_RUN = "native-run"
NO_EDITOR_PASS = "no-editor-pass"
REVERTED_EDIT = "reverted-edit"
HOST_TEST_FAILED = "host-test-failed"
WORK_AFTER_GRADE = "work-after-grade"

MAINLINE_REFERENCES = (("refs/remotes/origin/HEAD", "origin/HEAD"), ("main", "main"))
SPEC_DIRECTORIES = ("specs", ".studio/specs")

FRONTMATTER = re.compile(r"\A---\n.*?\n---[^\n]*\n?", re.DOTALL)
CODE_SPAN = re.compile(r"`([^`\n]+)`")
FILE_EXTENSION = re.compile(r"\.[A-Za-z][A-Za-z0-9]{0,9}$")
SLASH_COMMAND = re.compile(r"/[\w:-]+")
LINE_SUFFIX = re.compile(r":\d+$")
SURROUNDING_PUNCTUATION = "\"'(),;"
PATTERN_CHARACTERS = "*?[]<>{}"
ATTEMPT_ID = re.compile(r"[0-9a-f-]{36}")

SECTION_NAME = "studio:spec-paths"
SECTION_CLOSING = f"<!-- /{SECTION_NAME} -->"
BLANK_LINE_AT_THE_END = re.compile(r"\n\r?\n\Z")


class SpecDriftError(RuntimeError):
    pass


def _run_git(root: Path, *arguments: str) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["git", *arguments], cwd=str(root), capture_output=True)
    except OSError as error:
        raise SpecDriftError(f"git could not run in {root}: {error}") from error


def _git(root: Path, *arguments: str) -> str:
    completed = _run_git(root, *arguments)
    if completed.returncode != 0:
        why = completed.stderr.decode("utf-8", errors="replace").strip()
        raise SpecDriftError(f"`git {' '.join(arguments)}` failed in {root}: {why}")
    return completed.stdout.decode("utf-8", errors="surrogateescape")


def _git_succeeds(root: Path, *arguments: str) -> bool:
    return _run_git(root, *arguments).returncode == 0


def _null_separated(text: str) -> list[str]:
    return [entry for entry in text.split("\0") if entry]


def _short(root: Path, rev: str) -> str:
    return _git(root, "rev-parse", "--short", f"{rev}^{{commit}}").strip()


def _text_at(root: Path, rev: str, path: str) -> str | None:
    completed = _run_git(root, "show", f"{rev}:{path}")
    if completed.returncode != 0:
        return None
    return completed.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")


def below_frontmatter(spec_text: str) -> str:
    return FRONTMATTER.sub("", spec_text, count=1)


def named_tokens(spec_text: str) -> list[str]:
    body = strip_fenced_blocks(below_frontmatter(spec_text))
    names = []
    for span in CODE_SPAN.findall(body):
        for token in span.split():
            name = token.strip(SURROUNDING_PUNCTUATION).split("::")[0]
            name = LINE_SUFFIX.sub("", name)
            if not name.strip("/") or SLASH_COMMAND.fullmatch(name):
                continue
            if "/" not in name and FILE_EXTENSION.search(name) is None:
                continue
            if name not in names:
                names.append(name)
    return names


def tracked_paths(root: Path, rev: str) -> set[str]:
    files = _null_separated(_git(root, "ls-tree", "-r", "-z", "--name-only", rev))
    paths = set(files)
    for file in files:
        for parent in PurePosixPath(file).parents:
            if str(parent) != ".":
                paths.add(str(parent))
    return paths


def resolve(name: str, tracked: set[str]) -> dict:
    if any(character in name for character in PATTERN_CHARACTERS):
        return {"name": name, "path": None, "kind": PATTERN, "matches": 0}
    wanted = name.strip("/")
    if wanted.startswith("./"):
        wanted = wanted[2:]
    if wanted in tracked:
        return {"name": name, "path": wanted, "kind": None, "matches": 1}
    matches = [path for path in tracked if path.endswith("/" + wanted)]
    if len(matches) == 1:
        return {"name": name, "path": matches[0], "kind": None, "matches": 1}
    if matches:
        return {"name": name, "path": None, "kind": AMBIGUOUS, "matches": len(matches)}
    return {"name": name, "path": None, "kind": NO_SUCH_PATH, "matches": 0}


def _resolve_all(spec_text: str, tracked: set[str]) -> tuple[list[str], list[dict]]:
    paths = []
    unresolved = []
    for name in named_tokens(spec_text):
        resolution = resolve(name, tracked)
        if resolution["path"] is None:
            unresolved.append({"name": name, "kind": resolution["kind"], "matches": resolution["matches"]})
        elif resolution["path"] not in paths:
            paths.append(resolution["path"])
    return paths, unresolved


def objects_at(root: Path, rev: str, paths: list[str]) -> dict:
    if not paths:
        return {}
    listing = _git(root, "--literal-pathspecs", "ls-tree", "-z", rev, "--", *paths)
    objects = {}
    for entry in _null_separated(listing):
        meta, _, path = entry.partition("\t")
        objects[path] = meta
    return objects


def _status(before: str | None, after: str | None) -> str:
    if before is None:
        return NEW
    if after is None:
        return GONE
    return UNCHANGED if before == after else CHANGED


def mainline(root: Path) -> tuple[str, str] | None:
    for reference, shown in MAINLINE_REFERENCES:
        if _git_succeeds(root, "rev-parse", "--verify", "--quiet", f"{reference}^{{commit}}"):
            return reference, shown
    return None


def _changed_below_frontmatter(root: Path, commit: str, spec_path: str) -> bool:
    after = _text_at(root, commit, spec_path)
    before = _text_at(root, f"{commit}^", spec_path)
    after_body = None if after is None else below_frontmatter(after)
    before_body = None if before is None else below_frontmatter(before)
    return after_body != before_body


def find_approval(root: Path, spec_path: str, rev: str) -> tuple[str | None, str | None]:
    if _git(root, "rev-parse", "--is-shallow-repository").strip() == "true":
        return None, "no history: this clone is shallow, so the commit that approved the spec may be missing"
    found = mainline(root)
    if found is None:
        return None, "no mainline: this repository has neither origin/HEAD nor main"
    reference, shown = found
    listing = _git(root, "--literal-pathspecs", "log", "--first-parent", "--format=%H", reference, "--", spec_path)
    for commit in listing.split():
        if not _git_succeeds(root, "merge-base", "--is-ancestor", commit, rev):
            continue
        if _changed_below_frontmatter(root, commit, spec_path):
            return commit, None
    return None, (
        f"no history: no commit on {shown} that {rev} descends from changed {spec_path} below its frontmatter"
    )


def report(root: Path, spec_path: str, rev: str = "HEAD", as_draft: bool = False) -> dict:
    result = {
        "spec": spec_path, "rev": _short(root, rev), "status": UNKNOWN, "approval": None, "reason": None,
        "paths": [], "unresolved": [],
    }
    spec_text = _text_at(root, rev, spec_path)
    if spec_text is None:
        result["reason"] = f"no tracked spec: {spec_path} is not tracked at {rev}"
        return result
    if as_draft or parse_frontmatter(spec_text).get("status") not in APPROVED_STATUSES:
        paths, unresolved = _resolve_all(spec_text, tracked_paths(root, rev))
        return {
            **result, "status": DRAFT, "unresolved": unresolved,
            "paths": [{"status": NAMED, "path": path} for path in paths],
        }
    approval, reason = find_approval(root, spec_path, rev)
    if approval is None:
        result["reason"] = reason
        return result
    paths, unresolved = _resolve_all(spec_text, tracked_paths(root, approval) | tracked_paths(root, rev))
    before = objects_at(root, approval, paths)
    after = objects_at(root, rev, paths)
    return {
        **result, "status": APPROVED, "approval": _short(root, approval), "unresolved": unresolved,
        "paths": [{"status": _status(before.get(path), after.get(path)), "path": path} for path in paths],
    }


def _unresolved_line(entry: dict) -> str:
    kind = entry["kind"]
    if kind == AMBIGUOUS:
        kind = f"{AMBIGUOUS}, {entry['matches']} matches"
    return f"unresolved ({kind}): {entry['name']}"


def lines(result: dict) -> list[str]:
    if result["status"] == UNKNOWN:
        return [f"{result['spec']} approval: unknown ({result['reason']})"]
    if result["status"] == DRAFT:
        heading = f"{result['spec']} draft at {result['rev']}"
    else:
        heading = f"{result['spec']} approved at {result['approval']}"
    return [
        heading,
        *(f"{entry['status']:<10} {entry['path']}" for entry in result["paths"]),
        *(_unresolved_line(entry) for entry in result["unresolved"]),
    ]


def pr_body_section(root: Path, spec_path: str, rev: str = "HEAD") -> str:
    result = report(root, spec_path, rev, as_draft=True)
    if result["status"] == UNKNOWN:
        raise SpecDriftError(result["reason"])
    blob = _git(root, "rev-parse", f"{rev}:{spec_path}").strip()
    listing = "\n".join(lines(result))
    return f"<!-- {SECTION_NAME} {spec_path} {blob} -->\n{listing}\n{SECTION_CLOSING}\n"


def _earlier_section(spec_path: str) -> re.Pattern:
    opening = rf"<!-- {re.escape(SECTION_NAME)} {re.escape(spec_path)} [^\n]*?-->"
    return re.compile(rf"{opening}\r?\n.*?{re.escape(SECTION_CLOSING)}(?:\r?\n)?", re.DOTALL)


def write_pr_body(body_file: Path, spec_path: str, section: str) -> None:
    existing = ""
    if body_file.exists():
        with open(body_file, encoding="utf-8", newline="") as handle:
            existing = handle.read()
    earlier = _earlier_section(spec_path)
    if earlier.search(existing) is not None:
        updated = earlier.sub(lambda _match: section, existing, count=1)
    elif not existing:
        updated = section
    elif BLANK_LINE_AT_THE_END.search(existing) is not None:
        updated = existing + section
    elif existing.endswith("\n"):
        updated = existing + "\n" + section
    else:
        updated = existing + "\n\n" + section
    with open(body_file, "w", encoding="utf-8", newline="") as handle:
        handle.write(updated)


def drift_command(spec_path: str) -> str:
    return shlex.join([sys.executable, str(STUDIO_ROOT / "run_phase.py"), "spec-drift", spec_path])


def _repository_path(root: Path, spec_file: str | Path) -> str:
    absolute = Path(spec_file).resolve()
    own_root = Path(_git(absolute.parent, "rev-parse", "--show-toplevel").strip()).resolve()
    for top in (root.resolve(), own_root):
        try:
            return absolute.relative_to(top).as_posix()
        except ValueError:
            continue
    raise SpecDriftError(f"{spec_file} is not inside a git worktree")


def launch_sentence(tree: Path, spec_file: str | Path) -> str | None:
    try:
        root = Path(_git(Path(tree), "rev-parse", "--show-toplevel").strip())
        spec_path = _repository_path(root, spec_file)
        result = report(root, spec_path)
    except (SpecDriftError, OSError) as error:
        return f"Studio could not tell what changed since {spec_file} was approved ({error})."
    command = drift_command(spec_path)
    if result["status"] == UNKNOWN:
        return (
            f"Studio cannot tell what changed since {spec_path} was approved ({result['reason']}); "
            f"read its named files before you build, and see: {command}"
        )
    differing = [entry for entry in result["paths"] if entry["status"] in DIFFERING_STATUSES]
    if result["status"] != APPROVED or not differing:
        return None
    noun = "path" if len(differing) == 1 else "paths"
    verb = "differs" if len(differing) == 1 else "differ"
    return (
        f"{len(differing)} {noun} that {spec_path} names {verb} from the commit that approved it, "
        f"{result['approval']}; read what changed before you build: {command}"
    )


def _specs_planning(root: Path, commit: str, unit_id: str) -> list[str]:
    listing = _git(root, "ls-tree", "-r", "-z", "--name-only", commit, "--", *SPEC_DIRECTORIES)
    planning = []
    for path in _null_separated(listing):
        if str(PurePosixPath(path).parent) not in SPEC_DIRECTORIES or not path.endswith(".md"):
            continue
        text = _text_at(root, commit, path) or ""
        if parse_frontmatter(text).get("status") != APPROVED:
            continue
        build_plan = build_plan_section(text) or ""
        if any(entry.unit_id == unit_id for entry in spec_rules.unit_entries(build_plan)):
            planning.append(path)
    return planning


def _covered(path: str, named: list[str]) -> bool:
    return any(path == name or path.startswith(name + "/") for name in named)


def _unnamed_drift(root: Path, record: dict) -> dict:
    unit_base = red_on_base.find_unit_base(root, record["base_sha"], record["unit_id"])
    planning = _specs_planning(root, unit_base, record["unit_id"])
    if len(planning) != 1:
        found = "no approved spec" if not planning else f"{len(planning)} approved specs"
        return {"reason": f"{found} at {unit_base[:7]} plan{'s' if not planning else ''} this unit"}
    spec_path = planning[0]
    result = report(root, spec_path, unit_base)
    if result["status"] != APPROVED:
        return {"path": spec_path, "reason": result["reason"]}
    full_approval = _git(root, "rev-parse", f"{result['approval']}^{{commit}}").strip()
    since_approval = set(_null_separated(
        _git(root, "diff", "--name-only", "--no-renames", "-z", full_approval, unit_base, "--")
    ))
    named = [entry["path"] for entry in result["paths"]]
    delivered = gate_routes.changed_files(root, unit_base)
    return {
        "path": spec_path,
        "approval": result["approval"],
        "unnamed_drift": [
            path for path in delivered
            if path in since_approval and path != spec_path and not _covered(path, named)
        ],
    }


def _read_json_object(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _run_directory(root: Path, unit_id: str) -> Path:
    return root / ".studio" / "output" / "impl_loop" / unit_id


def _attempt_record(root: Path, record: dict) -> dict | None:
    directory = _run_directory(root, record["unit_id"])
    attestation = record.get("editor_attestation")
    if isinstance(attestation, dict):
        attempt_id = attestation.get("attempt")
        if isinstance(attempt_id, str) and ATTEMPT_ID.fullmatch(attempt_id):
            return _read_json_object(directory / f"attempt-{attempt_id}.json")
        return None
    if not directory.is_dir():
        return None
    for candidate in sorted(directory.glob("attempt-*.json")):
        attempt = _read_json_object(candidate)
        if attempt is not None and _attempt_of_this_launch(root, record, attempt):
            return attempt
    return None


def _attempt_of_this_launch(root: Path, record: dict, attempt: dict) -> bool:
    if not isinstance(attempt.get("roles"), dict):
        return False
    if attempt.get("base_sha") != record["base_sha"] or attempt.get("branch") != record.get("branch"):
        return False
    verified = attempt.get("last_verified_sha")
    if not isinstance(verified, str) or verified == record["base_sha"]:
        return False
    return (
        _git_succeeds(root, "merge-base", "--is-ancestor", record["base_sha"], verified)
        and _git_succeeds(root, "merge-base", "--is-ancestor", verified, "HEAD")
    )


def _host_written_handoff(root: Path, record: dict, attestation: dict) -> dict | None:
    path = _run_directory(root, record["unit_id"]) / f"impl--{record['unit_id']}--editor.json"
    try:
        handoff_bytes = path.read_bytes()
    except OSError:
        return None
    if hashlib.sha256(handoff_bytes).hexdigest() != attestation.get("handoff_sha256"):
        return None
    try:
        handoff = json.loads(handoff_bytes)
    except ValueError:
        return None
    return handoff if isinstance(handoff, dict) else None


def _uncommitted_paths(root: Path) -> list[str]:
    entries = _null_separated(_git(root, "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"))
    paths = [entry[3:] for entry in entries]
    return [path for path in paths if not path.startswith(gate_routes.RUN_RECORD_PREFIXES)]


def grade_baseline(root: Path, record: dict) -> tuple[str, str | None]:
    attempt = _attempt_record(root, record)
    if attempt is None:
        return UNKNOWN, f"{NATIVE_RUN}: the portable host left no attempt record for this launch"
    roles = attempt.get("roles")
    editor = roles.get("editor") if isinstance(roles, dict) else None
    attestation = record.get("editor_attestation")
    if not isinstance(editor, dict) or editor.get("status") != "completed" or not isinstance(attestation, dict):
        return UNKNOWN, f"{NO_EDITOR_PASS}: the attempt record shows no completed editor"
    handoff = _host_written_handoff(root, record, attestation)
    if handoff is None:
        return UNKNOWN, f"{NO_EDITOR_PASS}: the editor's handoff is not the one the host wrote"
    if handoff.get("reverted") is not False or attestation.get("disposition") == "reverted":
        return UNKNOWN, f"{REVERTED_EDIT}: the host put the writer's commit back, so the editor's edit was not kept"
    host_test = editor.get("host_test")
    if not isinstance(host_test, dict) or host_test.get("passed") is not True:
        return UNKNOWN, f"{HOST_TEST_FAILED}: the host's own test run after the editor did not pass"
    head = _git(root, "rev-parse", "HEAD").strip()
    graded_sha = attempt.get("last_verified_sha")
    if graded_sha != head:
        return UNKNOWN, (
            f"{WORK_AFTER_GRADE}: HEAD is {head[:7]}, and the editor graded {str(graded_sha)[:7]}"
        )
    uncommitted = _uncommitted_paths(root)
    if uncommitted:
        return UNKNOWN, f"{WORK_AFTER_GRADE}: the tree holds uncommitted changes to {', '.join(uncommitted)}"
    return GRADED, None


def not_assessed(reason: str) -> dict:
    return {
        "path": None, "approval": UNKNOWN, "reason": reason, "unnamed_drift": [],
        "grade_baseline": UNKNOWN, "grade_baseline_reason": reason,
    }


def check_block(root: Path, record: dict) -> dict:
    block = not_assessed("not assessed")
    try:
        block["grade_baseline"], block["grade_baseline_reason"] = grade_baseline(root, record)
    except Exception as error:
        block["grade_baseline_reason"] = f"the attempt record could not be read: {error}"
    try:
        block.update({"reason": None, **_unnamed_drift(root, record)})
    except Exception as error:
        block["reason"] = f"spec drift could not be read: {error}"
    return block


def _find_spec(root: Path, spec: str, rev: str) -> str:
    file_name = spec if spec.endswith(".md") else f"{spec}.md"
    candidates = list(dict.fromkeys([spec, file_name, f"specs/{file_name}", f".studio/specs/{file_name}"]))
    for candidate in candidates:
        if Path(candidate).is_absolute():
            try:
                candidate = Path(candidate).resolve().relative_to(root.resolve()).as_posix()
            except ValueError:
                continue
        if _text_at(root, rev, candidate) is not None or (root / candidate).is_file():
            return PurePosixPath(candidate).as_posix()
    raise SpecDriftError(f"no spec at any of: {', '.join(candidates)}")


def add_parser(subparsers) -> None:
    parser = subparsers.add_parser(
        "spec-drift",
        help="List the files a spec names and, for an approved spec, which of them changed since it was approved.",
    )
    parser.add_argument("spec", help="A spec's slug or its path.")
    parser.add_argument("--rev", default="HEAD", help="The commit to read the spec and its files at. Defaults to HEAD.")
    parser.add_argument(
        "--pr-body", type=Path,
        help="Write the draft listing into this pull request body file, between Studio's markers.",
    )


def run(args) -> int:
    try:
        root = Path(_git(Path.cwd(), "rev-parse", "--show-toplevel").strip())
        _short(root, args.rev)
        spec_path = _find_spec(root, args.spec, args.rev)
        if args.pr_body is not None:
            section = pr_body_section(root, spec_path, args.rev)
            write_pr_body(args.pr_body, spec_path, section)
            print(section, end="")
            return 0
        print("\n".join(lines(report(root, spec_path, args.rev))))
    except (SpecDriftError, OSError) as error:
        print(f"spec-drift: {error}", file=sys.stderr)
        return 2
    return 0
