import contextlib
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

from run_phase_roles import RUNTIMES, opposite_runtime, starting_runtime
from gate_routes import file_digest
from claude_paths import studio_owned_claude_paths
import delivery_record
from impl_loop import (CheckError, FINAL_CHECK_LOCK_WAIT_SECONDS, check_command, check_loop, delivered_attempt,
                       fact_check_command, gate_command, load_knobs, load_loop_config,
                       no_grader_message, open_loop_record, pack_check_command, project_config_root, replay_command,
                       runtime_knobs, validate_work_dir, PROJECT_ROOT_ENV)
import editor_results
import pin
import spec_drift
import spec_rules
from stats import parse_frontmatter


UNBOUND_IN_THE_HOST = ("STUDIO_ARTIFACT_ROOT", "STUDIO_ROOT")
TAGLESS_TARGETS = {
    pin.NO_PIN: ("has no pin", "merge the commit that pinned Studio into its branch"),
    pin.LEGACY_PIN: ("still has the legacy install",
                     "merge the commit that pinned Studio into its branch, or run `motora migrate` there"),
    pin.BAD_PIN: ("has a .studio/VERSION that is not one release tag", "make it one line naming one tag"),
}


def add_parser(subparsers):
    parser = subparsers.add_parser("forge", help="Build and grade one implementation unit.")
    parser.add_argument("title", nargs="*")
    parser.add_argument("--spec")
    parser.add_argument("--unit")
    parser.add_argument("--allow-draft", action="store_true")
    parser.add_argument("--branch")
    parser.add_argument("--work-dir")
    parser.add_argument("--test")
    parser.add_argument("--runtime", choices=RUNTIMES, help="Starting runtime for the writer.")
    for role in ("writer", "editor"):
        parser.add_argument(f"--{role}-runtime", choices=["codex", "claude"],
                            help=f"Override the runtime for the {role} only.")
        parser.add_argument(f"--{role}-model", help=f"Pin the {role} model on its selected runtime.")
    parser.add_argument("--plan", action="store_true")


def spec_for_slug(cwd, filename):
    found = [cwd / folder / filename for folder in (".studio/specs", "specs") if (cwd / folder / filename).is_file()]
    if len(found) > 1:
        raise ValueError(f"ambiguous spec: both {found[0].relative_to(cwd)} and {found[1].relative_to(cwd)} exist. "
                         "Pass the path you mean to --spec.")
    if found:
        return found[0]
    folder = ".studio/specs" if (cwd / ".studio").is_dir() else "specs"
    return cwd / folder / filename


def committed_spec_path(cwd, base_sha, path, content):
    try:
        relative = path.resolve().relative_to(cwd).as_posix()
    except ValueError:
        return None
    base = subprocess.run(["git", "-C", cwd, "cat-file", "blob", f"{base_sha}:{relative}"], capture_output=True)
    return relative if base.returncode == 0 and base.stdout == content else None


def resolve_unit(args, cwd, base_sha):
    title = " ".join(args.title)
    if not args.spec:
        if not title:
            raise ValueError("Supply a unit title or --spec")
        return {"unit_id": args.unit or re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_"),
                "title": title, "acceptance_criteria": [], "acceptance_captures": [], "instructions": title}

    path = cwd / args.spec
    if not path.is_file() and not args.spec.endswith(".md"):
        path = cwd / (args.spec + ".md")
    if not path.is_file() and "/" not in args.spec:
        path = spec_for_slug(cwd, path.name)
    try:
        if not path.is_file():
            raise spec_rules.UnitRefusal(spec_rules.MISSING_FILE, f"nothing at {path}.")
        content = path.read_bytes()
        spec = content.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
        unit = spec_rules.unit_criteria(spec, args.unit)
    except spec_rules.UnitRefusal as refusal:
        fix = ("Fix the marker in the spec." if refusal.reason == spec_rules.BAD_OBSERVE_MARKER
               else "Add criteria or run without --spec and provide a title.")
        raise ValueError(f"{refusal} Spec: {path}. {fix}") from refusal
    status = parse_frontmatter(spec).get("status", "unknown")
    if status != "approved" and not args.allow_draft:
        raise ValueError(f"{path} has status {status}; acknowledge with --allow-draft")
    return {"unit_id": unit.unit_id, "title": unit.title, "acceptance_criteria": unit.acceptance_criteria,
            "acceptance_captures": unit.acceptance_captures, "spec": str(path),
            "committed_spec": committed_spec_path(cwd, base_sha, path, content),
            "instructions": f"Implement only {unit.unit_id} in {path}. {title}".strip()}


def editor_model(runtime, override, config_path=None, test_command_fallback=None):
    if override:
        return override
    config = load_loop_config(config_path, test_command_fallback=test_command_fallback)
    return runtime_knobs(config)["editor_models"][runtime]


def suspended_editor_refusal(editor):
    results = editor_results.read_results(editor_results.DATASET / "results.json")
    suspension = editor_results.editor_suspension(results, editor)
    if suspension is None:
        return None
    other = opposite_runtime(editor)
    if editor_results.measured_on_the_current_editor(results, editor, suspension["run_ids"]):
        when_measured = ""
    else:
        when_measured = ", measured on an earlier editor prompt,"
    return (f"suspended-editor: the {editor} editor is suspended because it is over its measured mark: "
            f"runs {', '.join(suspension['run_ids'])}{when_measured} missed {suspension['missed']} cases in all "
            f"against an allowance of {suspension['allowed_missed']}, and raised {suspension['false_alarms']} "
            f"false alarms against an allowance of {suspension['allowed_false_alarms']}.\n"
            f"  Fix: use the {other} editor (--editor-runtime {other}, or --runtime {editor} to write with {editor}), "
            f"or measure {editor} within its mark again with "
            f"`python studio/editor_measure.py run --provider {editor}` in a Studio checkout and lift its suspension "
            f"in studio/evals/forge_editor/results.json.")


def studio_entry_point(work_dir):
    if pin.is_source_checkout(work_dir):
        return work_dir / "studio" / "run_phase.py"
    return Path(__file__).with_name("run_phase.py")


def host_environment(work_dir):
    environment = {name: value for name, value in os.environ.items() if name not in UNBOUND_IN_THE_HOST}
    environment[PROJECT_ROOT_ENV] = str(work_dir)
    environment["STUDIO_FORGE_PYTHON"] = sys.executable
    return environment


def pin_mismatch(running, target):
    identity = pin.pinned_identity(target)
    if identity == running:
        return None
    if identity in TAGLESS_TARGETS:
        if running == pin.SOURCE_CHECKOUT:
            return None
        problem, fix = TAGLESS_TARGETS[identity]
        return f"running {running}, target {target} {problem}; {fix}"
    return f"running {running}, target pins {identity}; run /motora:forge from {target}"


def run(args):
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    cwd = validate_work_dir(args.work_dir or root, root)
    if Path(subprocess.check_output(["git", "-C", cwd, "rev-parse", "--show-toplevel"], text=True).strip()) != cwd:
        raise ValueError("--work-dir must name the worktree root")
    mismatch = pin_mismatch(pin.engine_identity(Path(__file__).resolve().parent), cwd)
    if mismatch is not None:
        print(f"motora: pin_mismatch: {mismatch}", file=sys.stderr)
        raise SystemExit(2)
    base_sha = subprocess.check_output(["git", "-C", cwd, "rev-parse", "HEAD"], text=True).strip()
    unit = resolve_unit(args, cwd, base_sha)
    try:
        spec_rules.require_runnable_unit_id(unit["unit_id"])
    except spec_rules.UnitRefusal as refusal:
        raise ValueError(str(refusal)) from refusal
    if "spec" in unit:
        sentence = spec_drift.launch_sentence(cwd, unit["spec"])
        if sentence is not None:
            print(sentence, file=sys.stderr)
    config = project_config_root(cwd) / ".studio/implementation_loop.toml"
    knobs = load_knobs(config, test_command_fallback=args.test)
    gate_config = knobs.pop("gate_config")
    gate = {"test_command": knobs["test_command"], "suites": knobs.pop("suites"), "gate_config": gate_config,
            "gate_config_sha256": file_digest(cwd / gate_config) if gate_config is not None else None}
    branch = subprocess.check_output(["git", "-C", cwd, "branch", "--show-current"], text=True).strip()
    if not branch:
        raise ValueError("Detached HEAD; check out a feature branch first")
    target = args.branch or (f"impl/{unit['unit_id']}" if branch in ("main", "master") else branch)
    if target in ("main", "master") or subprocess.run(
            ["git", "check-ref-format", "--branch", target], capture_output=True).returncode:
        raise ValueError(f"Invalid or protected branch: {target}")
    writer = args.writer_runtime or args.runtime
    if writer is None:
        writer = opposite_runtime(args.editor_runtime) if args.editor_runtime else starting_runtime()
    editor = args.editor_runtime or opposite_runtime(writer)
    if editor == writer:
        raise ValueError("Forge requires different writer and editor runtimes.")
    refusal = suspended_editor_refusal(editor)
    if refusal is not None:
        raise ValueError(refusal)
    if not knobs["editor_enabled"]:
        raise ValueError(no_grader_message(config))
    relaunch = [sys.executable, str(Path(__file__).with_name("run_phase.py")), "forge",
                "--work-dir", str(cwd), "--unit", unit["unit_id"], "--branch", target,
                "--writer-runtime", writer, "--editor-runtime", editor]
    for flag, value in (("--spec", args.spec), ("--writer-model", args.writer_model),
                        ("--editor-model", args.editor_model), ("--test", args.test)):
        if value is not None:
            relaunch.extend([flag, value])
    if args.allow_draft:
        relaunch.append("--allow-draft")
    relaunch.extend(["--", *args.title])
    plan = {**knobs, **unit, "test_command": args.test or gate_command(config.resolve(), base_sha), "gate": gate,
            "branch": target, "starting_branch": branch, "work_dir": str(cwd),
            "base_sha": base_sha,
            "studio_owned": sorted(studio_owned_claude_paths(cwd)),
            "launched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "check_command": check_command(cwd), "replay_command": replay_command(cwd),
            "resume_command": shlex.join(relaunch),
            "studio_entry_point": str(studio_entry_point(cwd)),
            "roles": {"writer": {"runtime": writer, "model": args.writer_model},
                      "editor": {"runtime": editor,
                                 "model": editor_model(editor, args.editor_model, config, args.test)}}}
    if args.plan:
        print(json.dumps(plan, indent=2))
        return
    node = shutil.which("node")
    if not node:
        raise ValueError("Forge host requires Node.js")
    plan["launched_at"] = open_loop_record(
        cwd, unit_id=unit["unit_id"], branch=target, base_sha=base_sha, test_command=gate["test_command"],
        pack_check=pack_check_command(config), suites=gate["suites"], gate_config=gate_config,
        gate_config_sha256=gate["gate_config_sha256"],
        fact_check=fact_check_command(knobs["static_checks"], base_sha))
    host = Path(__file__).with_name("forge_host.mjs")
    result = subprocess.run([node, host], input=json.dumps(plan), text=True, cwd=cwd, env=host_environment(cwd))
    attempt = delivered_attempt(cwd)
    if result.returncode and attempt is None:
        raise SystemExit(result.returncode)
    check_code = final_check(cwd)
    if result.returncode:
        print_restart_instructions(cwd, attempt)
        raise SystemExit(result.returncode)
    raise SystemExit(check_code)


def final_check(tree):
    try:
        with contextlib.redirect_stdout(sys.stderr):
            return check_loop(tree, FINAL_CHECK_LOCK_WAIT_SECONDS)
    except CheckError as error:
        print(error, file=sys.stderr)
        return 2


def print_restart_instructions(tree, attempt):
    lines = delivery_record.restart_instructions(tree, attempt)
    if lines:
        print("/motora:forge stopped. Fix the cause above, then start the unit again:\n" + "\n".join(lines),
              file=sys.stderr)
