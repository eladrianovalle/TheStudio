from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple
from uuid import uuid4

from decision_points import TOO_BROAD_THRESHOLD, open_questions
from design_mandate import GROUNDING_FILENAME, GROUNDING_HEADING
from question_mode import is_question_mode
from role_overrides import apply_role_overrides


MANIFEST_FILENAME = "studio.manifest.json"
ROLE_PACKS_DIRNAME = "role_packs"


@dataclass(frozen=True)
class RoleDetails:
    name: str
    title: str
    advocate_focus: str
    contrarian_focus: str
    prompt_doc: str
    deliverables: List[str]
    escalate_on: List[str]


class RoleConfigError(RuntimeError):
    pass


def _manifest_path(studio_root: Path) -> Path:
    return studio_root / MANIFEST_FILENAME


def _packs_dir(studio_root: Path) -> Path:
    return studio_root / ROLE_PACKS_DIRNAME


def load_manifest(studio_root: Path) -> Dict:
    path = _manifest_path(studio_root)
    if not path.exists():
        raise RoleConfigError(f"Expected manifest at {path}, but it was not found.")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RoleConfigError(f"Manifest at {path} is not valid JSON: {exc}") from exc


def get_role_spec(manifest: Dict, role_name: str) -> RoleDetails:
    roles = manifest.get("roles") or {}
    data = roles.get(role_name)
    if not data:
        raise RoleConfigError(f"Role '{role_name}' is not defined in the manifest.")
    return RoleDetails(
        name=role_name,
        title=data.get("title", role_name.title()),
        advocate_focus=data.get("advocate_focus", ""),
        contrarian_focus=data.get("contrarian_focus", ""),
        prompt_doc=data.get("prompt_doc", ""),
        deliverables=list(data.get("deliverables") or []),
        escalate_on=list(data.get("escalate_on") or []),
    )


def default_role_pack_name(manifest: Dict) -> str:
    defaults = manifest.get("defaults") or {}
    pack = defaults.get("studio_role_pack")
    if not pack:
        raise RoleConfigError("Manifest is missing defaults.studio_role_pack.")
    return pack


def load_role_pack(studio_root: Path, pack_name: str) -> Dict:
    pack_path = _packs_dir(studio_root) / f"{pack_name}.json"
    if not pack_path.exists():
        raise RoleConfigError(f"Role pack '{pack_name}' not found at {pack_path}.")
    try:
        return json.loads(pack_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise RoleConfigError(f"Role pack '{pack_name}' is invalid JSON: {exc}") from exc


def _get_role_dependencies(manifest: Dict) -> Dict[str, List[str]]:
    defaults = manifest.get("defaults") or {}
    return dict(defaults.get("role_dependencies") or {})


def resolve_role_list(
    manifest: Dict,
    pack_data: Dict,
    overrides: Sequence[str] | None = None,
) -> List[str]:
    overrides = overrides or []
    allowed_roles = set((manifest.get("roles") or {}).keys())
    selected = list(pack_data.get("roles") or [])
    explicitly_removed: set[str] = set()
    for token in overrides:
        token = token.strip()
        if not token:
            continue
        if token[0] not in {"+", "-"}:
            raise RoleConfigError(
                f"Role override '{token}' must start with '+' (include) or '-' (exclude)."
            )
        role = token[1:]
        if role not in allowed_roles:
            raise RoleConfigError(f"Role '{role}' is not defined in the manifest.")
        if token[0] == "+":
            if role not in selected:
                selected.append(role)
        else:
            explicitly_removed.add(role)
            selected = [existing for existing in selected if existing != role]

    deps = _get_role_dependencies(manifest)
    injected: List[str] = []
    for role in selected:
        injected.append(role)
        for dep in deps.get(role, []):
            if dep not in selected and dep not in injected and dep not in explicitly_removed and dep in allowed_roles:
                injected.append(dep)
    return injected


def build_role_details(
    manifest: Dict,
    role_names: Sequence[str],
    overrides: Optional[Dict[str, Dict]] = None,
) -> List[RoleDetails]:
    if overrides:
        manifest = {**manifest, "roles": apply_role_overrides(manifest.get("roles") or {}, overrides)}
    return [get_role_spec(manifest, name) for name in role_names]


def normalize_role_filename(
    role: str, iteration: int, kind: str, scope: str | None = None
) -> str:
    slug = role.replace(" ", "-")
    if scope:
        return f"{kind}--{slug}--{scope}-{iteration:02d}.md"
    return f"{kind}--{slug}--{iteration:02d}.md"


def parse_role_filename(filename: str) -> Tuple[str, str, str | None, int]:
    stem = filename.split("/")[-1]
    parts = stem.split("--")
    if len(parts) < 3:
        return ("", "", None, 0)
    kind = parts[0]
    role = parts[1]
    iter_part = parts[-1].split(".")[0]
    scope: str | None = None
    if "-" in iter_part:
        scope, iter_str = iter_part.rsplit("-", 1)
    else:
        iter_str = iter_part
    try:
        iteration = int(iter_str)
    except ValueError:
        iteration = 0
    return (kind, role, scope, iteration)


def parse_iteration_from_filename(filename: str) -> int:
    return parse_role_filename(filename)[3]


def collect_role_artifacts(run_dir: Path, role: str, kind: str) -> List[Path]:
    slug = role.replace(" ", "-")
    pattern = f"{kind}--{slug}--*.md"
    return sorted(run_dir.glob(pattern))


RUNTIMES = ("claude", "codex")


def agent_runtime():
    if os.environ.get("CLAUDECODE"):
        return "claude"
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SESSION_ID"):
        return "codex"
    return None


def starting_runtime():
    return agent_runtime() or "claude"


def opposite_runtime(runtime):
    if runtime not in RUNTIMES:
        raise ValueError(f"Unknown runtime: {runtime}")
    return "codex" if runtime == "claude" else "claude"


def add_debate_parser(subparsers):
    parser = subparsers.add_parser("debate-role", help="Run a fresh debate role with a prompt on stdin.")
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--output", required=True, help="Role artifact filename from the run instructions.")


def _stance_for_artifact(name):
    if name == "polish--consolidated--S3-01.md":
        return "polish"
    match = re.fullmatch(
        r"(?:integrator-)?(advocate|contrarian)(?:_[0-9]+|--[\w-]+--(?:S[0-9]+-)?[0-9]+)\.md", name)
    if not match:
        raise ValueError(f"Invalid debate role filename: {name}")
    return match[1]


def _body_digest(body):
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _publish_artifact(path, text):
    with tempfile.TemporaryDirectory(dir=path.parent) as staging:
        temp_path = Path(staging) / "artifact"
        temp_path.write_bytes(text.encode("utf-8"))
        os.link(temp_path, path)


def _read_role_record(run_dir, name, author):
    record_path = run_dir / ".roles" / (name + ".json")
    if not record_path.is_file():
        raise ValueError(f"Missing provider record for {name}. Run debate-role for this artifact.")
    record = json.loads(record_path.read_text(encoding="utf-8"))
    runtime = author if _stance_for_artifact(name) == "advocate" else opposite_runtime(author)
    if (record.get("run_id") != run_dir.name or record.get("artifact") != name
            or record.get("runtime") != runtime or not record.get("session_id")
            or not isinstance(record.get("body"), str) or not record["body"].strip()):
        raise ValueError(f"Invalid {runtime} execution record for {name}")
    return record


def _reviewed_proposal(run_dir, name, author):
    proposal = name.replace("contrarian", "advocate", 1)
    record = _read_role_record(run_dir, proposal, author)
    if (run_dir / proposal).read_bytes() != record["body"].encode("utf-8"):
        raise ValueError(f"Proposal changed after dispatch: {proposal}")
    return record["body"]


@contextmanager
def _exclusive_lock(lock_path):
    with lock_path.open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _append_attempt(records, identity, event, **details):
    with _exclusive_lock(records / "attempts.lock"):
        with (records / "attempts.jsonl").open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps({**identity, "event": event, **details}) + "\n")


def _attempt_outcomes(records):
    ledger_path = records / "attempts.jsonl"
    if not ledger_path.is_file():
        return {}
    with _exclusive_lock(records / "attempts.lock"):
        lines = ledger_path.read_text(encoding="utf-8").splitlines()
    outcomes_by_artifact = {}
    for line in lines:
        if not line.strip():
            continue
        entry = json.loads(line)
        outcomes = outcomes_by_artifact.setdefault(entry["artifact"], {})
        if entry["event"] == "started":
            outcomes.setdefault(entry["attempt"], None)
        elif entry["event"] == "ended":
            outcomes[entry["attempt"]] = entry.get("outcome")
    return outcomes_by_artifact


SCOPED_ROLE_FILE = re.compile(r"(advocate|contrarian)--[\w-]+--S([0-9]+)-([0-9]+)\.md")


def _parallel_peers(name, other, scopes):
    first = SCOPED_ROLE_FILE.fullmatch(name)
    second = SCOPED_ROLE_FILE.fullmatch(other)
    if not first or not second:
        return False
    if first.groups() != second.groups():
        return False
    scope_index = int(first[2]) - 1
    if scope_index < 0 or scope_index >= len(scopes):
        return False
    return scopes[scope_index].get("debate_mode") == "all_roles"


def running_roles(run_dir, artifact, meta):
    scopes = (meta.get("scopes") or {}).get("scopes") or []
    running = []
    for name, outcomes in _attempt_outcomes(run_dir / ".roles").items():
        if name == artifact or (run_dir / name).exists():
            continue
        if all(outcome == "failed" for outcome in outcomes.values()):
            continue
        if artifact is not None and _parallel_peers(artifact, name, scopes):
            continue
        running.append(name)
    return sorted(running)


def _load_run_meta(run_dir):
    meta_path = run_dir / "run.json"
    if not meta_path.is_file():
        return {}
    return json.loads(meta_path.read_text(encoding="utf-8"))


def gate_report(run_dir, artifact):
    meta = _load_run_meta(run_dir)
    question_mode = is_question_mode(meta.get("output_type"))
    running = [] if question_mode else running_roles(run_dir, artifact, meta)
    held, optional = open_questions(run_dir)
    if question_mode:
        held = []
    return {
        "too_broad": len(held) >= TOO_BROAD_THRESHOLD,
        "running": running,
        "held": [entry.to_dict() for entry in held],
        "optional": [entry.to_dict() for entry in optional],
    }


def launch_refusal(run_dir, artifact):
    report = gate_report(run_dir, artifact)
    if report["held"] or report["running"]:
        return report
    return None


def refusal_message(report, run_dir):
    phase = _load_run_meta(run_dir).get("phase")
    command_name = "run-studio-phase" if phase == "studio" else "run-phase"
    lines = []
    if report["held"]:
        lines.append(f"This run has {len(report['held'])} unanswered owner question(s) (P0/P1).")
    if report["running"]:
        lines.append("Waiting on running role(s): " + ", ".join(report["running"]) + ".")
        lines.append("Fix: wait for active roles to publish or retry an interrupted role.")
    if report["held"]:
        lines.append(
            "Fix: ask the owner every held question in one batch, save the held list with "
            "the answers filled in as answers.json, and run:"
        )
    lines.append(f"See studio/commands/{command_name}.md (`motora prompt {command_name}` prints it)")
    if report["held"]:
        lines.append(shlex.join([
            sys.executable, str(Path(__file__).resolve().with_name("run_phase.py")), "record-decisions",
            "--run-dir", str(run_dir), "--decisions-file", "answers.json",
        ]))
    return "\n".join(lines)


def design_grounding(run_dir, meta):
    if meta.get("phase") != "design" or is_question_mode(meta.get("output_type")):
        return None
    path = run_dir / GROUNDING_FILENAME
    grounding = path.read_text(encoding="utf-8").strip("\n") if path.is_file() else ""
    if not grounding.strip():
        raise ValueError(
            f"Write {path} before launching a design role: the board region or game files you read "
            "and the excerpt, or what evidence is missing and why."
        )
    return grounding


def run_debate_role(args):
    run_dir = args.run_dir.resolve()
    name = args.output
    stance = _stance_for_artifact(name)
    meta = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    author = meta.get("advocate_runtime")
    if author not in RUNTIMES:
        raise ValueError("Prepare a new run to select the advocate runtime.")
    runtime = author if stance == "advocate" else opposite_runtime(author)
    records = run_dir / ".roles"
    records.mkdir(exist_ok=True)
    path = run_dir / name
    record_path = records / (name + ".json")
    proposal = _reviewed_proposal(run_dir, name, author) if stance == "contrarian" else None
    if not record_path.exists():
        if meta["status"] != "PENDING":
            raise ValueError("Prepare a new run to add roles after finalization.")
        if path.exists():
            raise ValueError(f"Unrecorded artifact already exists: {path}")
        grounding = design_grounding(run_dir, meta)
        prompt = sys.stdin.read().strip()
        if not prompt:
            raise ValueError("Supply the role prompt, context and deliverables on stdin.")
        prompt = (f"You are the {stance}. Objective: {meta['input']}\nRun directory: {run_dir}\n"
                  f"{prompt}\nReturn the complete Markdown artifact in the structured response. "
                  "The host writes it to disk.")
        if grounding is not None:
            prompt += f"\n\n## {GROUNDING_HEADING}\n\n{grounding}"
        if proposal is not None:
            prompt += "\n\nAdvocate output for this review:\n" + proposal
        host = Path(__file__).with_name("forge_host.mjs")
        identity = {"artifact": name, "attempt": uuid4().hex}
        outcome = "failed"
        usage = None
        with _exclusive_lock(records / "launch.lock"):
            if json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["status"] != "PENDING":
                raise ValueError("Prepare a new run to add roles after finalization.")
            refusal = launch_refusal(run_dir, name)
            if refusal is not None:
                raise ValueError(refusal_message(refusal, run_dir) + "\n" + json.dumps(refusal, indent=2))
            _append_attempt(records, identity, "started")
        try:
            result = subprocess.run(["node", host, "debate-role", runtime], input=prompt, text=True, stdout=subprocess.PIPE)
            record = json.loads(result.stdout) if result.stdout else {}
            usage = record.get("usage")
            if result.returncode or not record.get("body"):
                raise ValueError(f"{runtime} {stance} failed for {name}")
            outcome = "ok"
        finally:
            _append_attempt(records, identity, "ended", outcome=outcome, usage=usage)
        record.update(run_id=meta["run_id"], artifact=name)
        if proposal is not None:
            record["reviewed_sha256"] = _body_digest(proposal)
        try:
            _publish_artifact(record_path, json.dumps(record, ensure_ascii=False))
        except FileExistsError:
            pass
    record = _read_role_record(run_dir, name, author)
    if proposal is not None and record.get("reviewed_sha256") != _body_digest(proposal):
        raise ValueError(f"Review does not match its proposal: {name}")
    with _exclusive_lock(records / "launch.lock"):
        try:
            _publish_artifact(path, record["body"])
        except FileExistsError:
            if path.read_bytes() != record["body"].encode("utf-8"):
                raise ValueError(f"Artifact differs from its provider record: {path}")
    print(f"{record['runtime']} {stance} ({record['session_id']}): {path}")


def verify_roles(run_dir, meta):
    author = meta["advocate_runtime"]
    patterns = ("advocate_*.md", "contrarian_*.md", "advocate--*--*.md", "contrarian--*--*.md",
                "integrator-advocate_*.md", "integrator-contrarian_*.md", "polish--consolidated--S3-01.md")
    names = {path.name for pattern in patterns for path in run_dir.glob(pattern)}
    names.update(path.stem for path in (run_dir / ".roles").glob("*.md.json"))
    integrated_plan = ""
    if meta["phase"] == "studio":
        integrated_plan = (run_dir / "integrator.md").read_text(encoding="utf-8")
        if meta.get("output_type") != "questions":
            names.update(("integrator-advocate_1.md", "integrator-contrarian_1.md"))
    for name in sorted(names):
        stance = _stance_for_artifact(name)
        record = _read_role_record(run_dir, name, author)
        if (run_dir / name).read_bytes() != record["body"].encode("utf-8"):
            raise ValueError(f"Artifact differs from its provider record: {name}")
        if stance == "advocate" and name.replace("advocate", "contrarian", 1) not in names:
            raise ValueError(f"Missing independent review for {name}")
        if stance == "contrarian":
            proposal = _reviewed_proposal(run_dir, name, author)
            if record.get("reviewed_sha256") != _body_digest(proposal):
                raise ValueError(f"Review does not match its proposal: {name}")
        if name.startswith("integrator-") and record["body"].strip() not in integrated_plan:
            raise ValueError(f"Include {name} verbatim in integrator.md")
