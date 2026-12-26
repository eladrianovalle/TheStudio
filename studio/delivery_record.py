from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

import frames
import spec_rules


RECORD_VERSION = 1
DELIVERIES_DIRECTORY = ".studio/deliveries"
ATTEMPTS_DIRECTORY = ".studio/output/impl_loop"
PUBLISHED_TIP_PLACEHOLDER = "{published_tip}"
TEST_STAGES = ("writer", "editor", "discarded_edit", "restored")
FINAL_VERSIONS = ("writer", "editor")
ATTEMPT_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
ANY_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
SLASH_COMMAND = re.compile(r"/[a-z][a-z0-9-]*:[a-z][a-z0-9-]*")
PATH_CHARACTER = r"[^\s/\\'\"`<>()\[\]{},;|]"
URL_OR_ABSOLUTE_PATH = re.compile(
    r"(?P<scheme>[A-Za-z][A-Za-z0-9+.-]*)://[^\s'\"`<>]*"
    rf"|(?:(?<![\w.~/\\-])|(?<=\s-[A-Za-z]))~?/{PATH_CHARACTER}+(?:/{PATH_CHARACTER}*)*"
    rf"|(?<![\w.~/\\-])[A-Za-z]:[/\\]{PATH_CHARACTER}+(?:[/\\]{PATH_CHARACTER}*)*"
)
REPOSITORY_STAND_IN = "\0repository\0"
OUTSIDE_STAND_IN = "\0outside\0"
PATH_UNDER_OUTSIDE = re.compile(rf"{OUTSIDE_STAND_IN}(?:[/\\]{PATH_CHARACTER}*)*")
SCRUBBED_PATH = "<path>"
SCRUBBED_SESSION = "<session>"
SCRUBBED_ID = "<id>"


def record_path(unit_id, attempt):
    return f"{DELIVERIES_DIRECTORY}/{unit_id}/{attempt}.json"


def subject(unit_id):
    return f"delivery: {unit_id}"


def _git(root, *arguments, stdin=None):
    return subprocess.run(["git", "-C", str(root), *arguments], input=stdin, capture_output=True)


def load_attempt(root, unit_id, attempt):
    if not isinstance(attempt, str) or ATTEMPT_ID.fullmatch(attempt) is None:
        return None
    path = Path(root) / ATTEMPTS_DIRECTORY / unit_id / f"attempt-{attempt}.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(state, dict) or state.get("attempt") != attempt or state.get("unit_id") != unit_id:
        return None
    return state


def is_delivered(state):
    result = state.get("result")
    if state.get("error") is not None or not isinstance(result, dict) or result.get("delivered") is not True:
        return False
    return all(isinstance(state.get(name), str) for name in ("branch", "base_sha", "final_sha"))


def delivered_sha(state):
    if state["final_sha"] == state["base_sha"]:
        return None
    return state["final_sha"]


def published_bytes(root, unit_id, attempt, commit="HEAD"):
    shown = _git(root, "cat-file", "blob", f"{commit}:{record_path(unit_id, attempt)}")
    if shown.returncode != 0:
        return None
    return shown.stdout


def published_commit(root, unit_id, attempt):
    if published_bytes(root, unit_id, attempt) is None:
        return None
    logged = _git(
        root, "--literal-pathspecs", "log", "-1", "--format=%H", "--diff-filter=A", "HEAD", "--",
        record_path(unit_id, attempt),
    )
    commit = logged.stdout.decode("utf-8").strip()
    return commit or None


def unit_records(root, unit_id, commit="HEAD"):
    folder = f"{DELIVERIES_DIRECTORY}/{unit_id}/"
    listed = _git(root, "--literal-pathspecs", "ls-tree", "-r", "-z", "--name-only", commit, "--", folder)
    if listed.returncode != 0:
        return []
    records = []
    for path in sorted(entry for entry in listed.stdout.decode("utf-8", "replace").split("\0") if entry):
        shown = _git(root, "cat-file", "blob", f"{commit}:{path}")
        try:
            record = json.loads(shown.stdout)
        except ValueError:
            continue
        if isinstance(record, dict) and isinstance(record.get("attempt"), str):
            records.append(record)
    return records


def is_reviewable(record):
    return isinstance(record.get("spec"), str) and isinstance(record.get("delivered_sha"), str)


def records_to_replace(records):
    replaced = set()
    for record in records:
        if isinstance(record.get("replaces"), list):
            replaced.update(record["replaces"])
    return [record["attempt"] for record in records if is_reviewable(record) and record["attempt"] not in replaced]


def committed_spec(root, state):
    spec = state.get("spec")
    if not isinstance(spec, str) or not spec:
        return None
    try:
        path = Path(spec).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return None
    shown = _git(root, "cat-file", "blob", f"{state['base_sha']}:{path}")
    if shown.returncode != 0:
        return None
    try:
        unit = spec_rules.unit_criteria(shown.stdout.decode("utf-8"), state["unit_id"])
    except (UnicodeDecodeError, spec_rules.UnitRefusal):
        return None
    if unit.unit_id != state["unit_id"] or list(unit.acceptance_criteria) != list(state.get("criteria") or []):
        return None
    return path


def _spellings(directory):
    spelled = {str(directory), os.path.realpath(str(directory))}
    return {spelling.rstrip("/") for spelling in spelled if spelling.rstrip("/")}


def _session_ids(value):
    found = set()
    if isinstance(value, dict):
        session = value.get("session_id")
        if isinstance(session, str) and session:
            found.add(session)
        for inner in value.values():
            found.update(_session_ids(inner))
    elif isinstance(value, list):
        for inner in value:
            found.update(_session_ids(inner))
    return found


def _scrubbed_token(match):
    token = match.group(0)
    if match.group("scheme") is not None:
        return SCRUBBED_PATH if match.group("scheme").lower() == "file" else token
    if SLASH_COMMAND.fullmatch(token) is not None:
        return token
    return SCRUBBED_PATH


def scrubber(root, state):
    outside = set()
    for arguments in (("--absolute-git-dir",), ("--path-format=absolute", "--git-common-dir")):
        answered = _git(root, "rev-parse", *arguments)
        if answered.returncode == 0:
            outside.update(_spellings(answered.stdout.decode("utf-8").strip()))
    outside.update(_spellings(Path.home()))
    repository = _spellings(root)
    resolved_root = os.path.realpath(str(root))
    for inside in [spelling for spelling in outside if spelling.startswith(resolved_root + "/")]:
        outside.update(other + inside[len(resolved_root):] for other in repository)
    stand_ins = [(spelling, OUTSIDE_STAND_IN) for spelling in outside]
    stand_ins.extend((spelling, REPOSITORY_STAND_IN) for spelling in repository)
    stand_ins.sort(key=lambda entry: len(entry[0]), reverse=True)
    sessions = sorted(_session_ids(state.get("roles")), key=len, reverse=True)

    def scrub(text):
        for session in sessions:
            text = text.replace(session, SCRUBBED_SESSION)
        for spelling, stand_in in stand_ins:
            text = text.replace(spelling, stand_in)
        text = PATH_UNDER_OUTSIDE.sub(SCRUBBED_PATH, text)
        text = text.replace(REPOSITORY_STAND_IN + "/", "").replace(REPOSITORY_STAND_IN, ".")
        text = URL_OR_ABSOLUTE_PATH.sub(_scrubbed_token, text)
        return ANY_UUID.sub(SCRUBBED_ID, text)

    return scrub


def _notes(result, scrub):
    notes = []
    writer = result.get("writer") if isinstance(result.get("writer"), dict) else {}
    stuck = writer.get("stuck")
    if isinstance(stuck, str) and stuck.strip():
        notes.append(f"The writer stopped: {stuck.strip()}")
    elif result.get("editorRan") is False and result.get("flagged"):
        tests = writer.get("tests") if isinstance(writer.get("tests"), dict) else {}
        notes.append(
            "The writer's work did not pass the entry gate, so nothing was committed and no editor ran: "
            f"mvi_claimed={json.dumps(writer.get('mvi_claimed'))}, "
            f"tests passed={json.dumps(tests.get('passed'))}, static_ok={json.dumps(writer.get('static_ok'))}."
        )
    concerns = result.get("reviewerConcerns")
    for concern in concerns if isinstance(concerns, list) else []:
        if not isinstance(concern, dict) or not isinstance(concern.get("concern"), str):
            continue
        note = f"Editor concern left unresolved ({concern.get('why_unresolved')}): {concern['concern'].strip()}"
        followup = concern.get("suggested_followup")
        if isinstance(followup, str) and followup.strip():
            note += f" Suggested follow-up: {followup.strip()}"
        notes.append(note)
    return [scrub(note) for note in notes]


def _tests(state, scrub):
    tests = []
    for entry in state.get("tests") or []:
        if not isinstance(entry, dict) or entry.get("stage") not in TEST_STAGES:
            continue
        tests.append({
            "stage": entry["stage"],
            "tree": entry.get("tree") if isinstance(entry.get("tree"), str) else None,
            "command": scrub(entry["command"]) if isinstance(entry.get("command"), str) else "",
            "host_passed": entry.get("host_passed") is True,
            "counted_as_passed": entry.get("counted_as_passed") is True,
        })
    return tests


def _criteria(state, verbatim, scrub):
    texts = [text for text in state.get("criteria") or [] if isinstance(text, str)]
    confirmed = state.get("criteria_confirmed")
    if not isinstance(confirmed, list) or len(confirmed) != len(texts):
        confirmed = [False] * len(texts)
    return [
        {"text": text if verbatim else scrub(text), "confirmed": answer is True}
        for text, answer in zip(texts, confirmed)
    ]


def _grades(state, result, verbatim, scrub):
    committed = {}
    if verbatim:
        committed = {text.strip(): text for text in state.get("criteria") or [] if isinstance(text, str)}
    editor = result.get("editor") if isinstance(result.get("editor"), dict) else {}
    describes = "discarded_edit" if editor.get("reverted") else "delivered"
    grades = []
    verdicts = result.get("criteriaVerdicts")
    for entry in verdicts if isinstance(verdicts, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("criterion"), str):
            continue
        criterion = committed.get(entry["criterion"].strip())
        grades.append({
            "criterion": criterion if criterion is not None else scrub(entry["criterion"]),
            "verdict": entry.get("verdict") if isinstance(entry.get("verdict"), str) else "",
            "evidence": scrub(entry["evidence"]) if isinstance(entry.get("evidence"), str) else "",
            "describes": describes,
        })
    return grades


def build(root, state, problems):
    result = state["result"]
    scrub = scrubber(root, state)
    spec = committed_spec(root, state)
    code = delivered_sha(state)
    record = {"spec": spec, "delivered_sha": code}
    replaces = records_to_replace(unit_records(root, state["unit_id"])) if is_reviewable(record) else []
    final_version = result.get("finalVersion")
    return {
        "v": RECORD_VERSION,
        "attempt": state["attempt"],
        "unit_id": state["unit_id"],
        "title": scrub(state["title"]) if isinstance(state.get("title"), str) else "",
        "spec": spec,
        "branch": state["branch"],
        "base_sha": state["base_sha"],
        "delivered_sha": code,
        "replaces": replaces,
        "flagged": bool(result.get("flagged")),
        "gate_config_changed": bool(state.get("gate_config_changed")),
        "host_exit": state.get("host_exit") if isinstance(state.get("host_exit"), int) else 1,
        "final_version": final_version if final_version in FINAL_VERSIONS else "none",
        "notes": _notes(result, scrub),
        "tests": _tests(state, scrub),
        "criteria": _criteria(state, spec is not None, scrub),
        "grades": _grades(state, result, spec is not None, scrub),
        "check": {"clean": not problems, "problems": [scrub(problem) for problem in problems]},
    }


def encode(record):
    return (json.dumps(record, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def publish(root, branch, tip, record):
    content = encode(record)
    hashed = _git(root, "hash-object", "--stdin", stdin=content)
    if hashed.returncode != 0:
        raise ValueError(f"git could not hash the record: {hashed.stderr.decode('utf-8', 'replace').strip()}")
    path = record_path(record["unit_id"], record["attempt"])
    return frames.commit_one_path(
        root, branch, tip, path, hashed.stdout.decode("utf-8").strip(), content, subject(record["unit_id"]),
    )


def restart_instructions(root, state):
    after_record = state.get("resume_after_record")
    tip = published_commit(root, state["unit_id"], state["attempt"])
    if tip is not None and isinstance(after_record, list):
        return [line.replace(PUBLISHED_TIP_PLACEHOLDER, tip) for line in after_record if isinstance(line, str)]
    stopped = state.get("resume")
    return [line for line in stopped if isinstance(line, str)] if isinstance(stopped, list) else []
