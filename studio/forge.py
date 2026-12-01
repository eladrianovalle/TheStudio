"""Resolve one portable Forge unit before starting its Node orchestration host."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

from run_phase_roles import RUNTIMES, opposite_runtime, starting_runtime
from gate_routes import file_digest
from impl_loop import (check_command, gate_command, load_knobs, load_loop_config, open_loop_record,
                       pack_check_command, project_config_root, runtime_knobs, validate_work_dir)
from stats import build_plan_section, parse_build_plan, parse_frontmatter, UNIT_OPENER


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


def resolve_unit(args, cwd):
    title = " ".join(args.title)
    if not args.spec:
        if not title:
            raise ValueError("Supply a unit title or --spec")
        return {"unit_id": args.unit or re.sub(r"[^a-z0-9]+", "_", title.lower()).strip("_"),
                "title": title, "acceptance_criteria": [], "instructions": title}

    path = cwd / args.spec
    if not path.is_file() and not args.spec.endswith(".md"):
        path = cwd / (args.spec + ".md")
    if not path.is_file() and "/" not in args.spec:
        path = spec_for_slug(cwd, path.name)
    units = []

    def refusal(reason):
        found = ", ".join(u.unit_id for u in units) or "none"
        return ValueError(f"{reason} at {path}. Units found: {found}. Add criteria or run "
                          "without --spec and provide a title.")

    if not path.is_file():
        raise refusal("missing file")
    spec = path.read_text()
    section = build_plan_section(spec)
    if section is None:
        raise refusal("no Build Plan")
    units = parse_build_plan(spec, path.stem, str(path))
    matches = [u for u in units if not args.unit or u.unit_id == args.unit]
    if len(matches) != 1:
        raise refusal("ambiguous unit" if matches else "unknown unit")
    unit = matches[0]
    entry = next(m for m in UNIT_OPENER.finditer(section) if m[1] == unit.unit_id)
    following = section[entry.end():]
    following = re.split(r"(?m)^ {0,3}#{1,3}\s|" + UNIT_OPENER.pattern, following, maxsplit=1)[0]
    # Preserve wrapped Markdown sentences, including their punctuation and inline markup.
    criteria = []
    current = []
    for line in following.splitlines():
        bullet = re.match(r"^( *)[-*][ \t]+\[[ xX]\][ \t]+(\S.*)", line.expandtabs())
        if bullet:
            if current:
                criteria.append(" ".join(current))
            current = [bullet[2].strip()]
            continuation_indent = bullet[1] + " "
        elif current and line.strip() and line.expandtabs().startswith(continuation_indent):
            current.append(line.strip())
        elif current:
            criteria.append(" ".join(current))
            current = []
    if current:
        criteria.append(" ".join(current))
    if not criteria:
        raise refusal("empty criteria list")
    status = parse_frontmatter(spec).get("status", "unknown")
    if status != "approved" and not args.allow_draft:
        raise ValueError(f"{path} has status {status}; acknowledge with --allow-draft")
    return {"unit_id": unit.unit_id, "title": unit.title, "acceptance_criteria": criteria,
            "spec": str(path), "instructions": f"Implement only {unit.unit_id} in {path}. {title}".strip()}


def editor_model(runtime, override, config_path=None, test_command_fallback=None):
    if override:
        return override
    config = load_loop_config(config_path, test_command_fallback=test_command_fallback)
    return runtime_knobs(config)["editor_models"][runtime]


def run(args):
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    cwd = validate_work_dir(args.work_dir or root, root)
    if Path(subprocess.check_output(["git", "-C", cwd, "rev-parse", "--show-toplevel"], text=True).strip()) != cwd:
        raise ValueError("--work-dir must name the worktree root")
    unit = resolve_unit(args, cwd)
    if not re.fullmatch(r"[a-z0-9][a-z0-9_]*", unit["unit_id"]):
        raise ValueError("Expected an alphanumeric snake_case unit id")
    config = project_config_root(cwd) / ".studio/implementation_loop.toml"
    knobs = load_knobs(config, test_command_fallback=args.test)
    gate_config = knobs.pop("gate_config")
    gate = {"test_command": knobs["test_command"], "suites": knobs.pop("suites"), "gate_config": gate_config,
            "gate_config_sha256": file_digest(cwd / gate_config) if gate_config is not None else None}
    # The portable CLI has no predicted paths. Apply tokenized checks after files are known.
    branch = subprocess.check_output(["git", "-C", cwd, "branch", "--show-current"], text=True).strip()
    if not branch:
        raise ValueError("Detached HEAD; check out a feature branch first")
    target = args.branch or (f"impl/{unit['unit_id']}" if branch in ("main", "master") else branch)
    if target in ("main", "master") or subprocess.run(
            ["git", "check-ref-format", "--branch", target], capture_output=True).returncode:
        raise ValueError(f"Invalid or protected branch: {target}")
    base_sha = subprocess.check_output(["git", "-C", cwd, "rev-parse", "HEAD"], text=True).strip()
    writer = args.writer_runtime or args.runtime
    if writer is None:
        writer = opposite_runtime(args.editor_runtime) if args.editor_runtime else starting_runtime()
    editor = args.editor_runtime or opposite_runtime(writer)
    if editor == writer:
        raise ValueError("Forge requires different writer and editor runtimes.")
    if not knobs["editor_enabled"]:
        raise ValueError("Forge requires an independent editor. Set [editor] mandate to 'contrarian'.")
    plan = {**knobs, **unit, "test_command": args.test or gate_command(config.resolve(), base_sha), "gate": gate,
            "branch": target, "starting_branch": branch, "work_dir": str(cwd),
            "base_sha": base_sha,
            "launched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "check_command": check_command(cwd),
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
        gate_config_sha256=gate["gate_config_sha256"])
    host = Path(__file__).with_name("forge_host.mjs")
    result = subprocess.run([node, host], input=json.dumps(plan), text=True, cwd=cwd,
                            env={**os.environ, "STUDIO_FORGE_PYTHON": sys.executable})
    raise SystemExit(result.returncode)
