import hashlib
import json
import os
import posixpath
import re
import shlex
import subprocess
import sys
import tempfile
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from impl_loop import load_loop_config, runtime_knobs
from spec_rules import acceptance_captures

STUDIO = Path(__file__).resolve().parent
WORKFLOWS = STUDIO / "workflows"
DATASET = STUDIO / "evals/forge_editor"
FORGE_HOST = STUDIO / "forge_host.mjs"
JUDGE = "studio/forge_loop.mjs::editorPrompt"
RULE = "A unit passes only when every acceptance criterion of its spec holds in the code."
INSTRUCTION_TELLS = (
    "editor_measure", "forge_editor", "measure the /forge editor", "measures the /forge editor",
    "measure the /motora:forge editor", "measures the /motora:forge editor",
    "blind measurement", "benchmark", "rubric", "arena",
)
SPILL_FOLDER = "tool-results"


class Void(ValueError):
    pass


class LockBusy(OSError):
    pass


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False, mode="w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    os.replace(out.name, path)


@contextmanager
def exclusive(output):
    output.mkdir(parents=True, exist_ok=True)
    with (output / ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            try:
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            except OSError as error:
                raise LockBusy(f"{output / '.lock'} stayed locked by another editor_measure command") from error
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def node(command, payload, script=None):
    args = ["node", str(WORKFLOWS / "tests/editor-prompt.mjs"), command]
    if script:
        args.append(str(script))
    result = subprocess.run(args, input=json.dumps(payload), capture_output=True, text=True)
    if result.returncode:
        raise ValueError(result.stderr)
    return json.loads(result.stdout)


def host_environment(python=None):
    return {**os.environ, "STUDIO_FORGE_PYTHON": python or sys.executable}


def render_editor(items, host=FORGE_HOST, python=None, comment_checker=None):
    environment = host_environment(python)
    if comment_checker:
        environment["STUDIO_FORGE_COMMENT_CHECKER"] = comment_checker
    result = subprocess.run(["node", str(host), "render-editor"], input=json.dumps(items),
                            capture_output=True, text=True, env=environment)
    if result.returncode:
        raise ValueError(result.stderr)
    return json.loads(result.stdout)


def cases_fingerprint(cases, patches):
    digest = hashlib.sha256()
    for path in sorted([*cases.glob("*.json"), *patches.glob("*.patch")], key=lambda p: p.name):
        digest.update(path.name.encode() + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def fingerprints(cases, patches, knobs, host=FORGE_HOST):
    providers = {}
    for provider, pinned_model in knobs["editor_models"].items():
        providers[provider] = {"pinned_model": pinned_model,
                               "prompt_fingerprint": provider_fingerprint(provider, knobs, host)}
    return {"cases_fingerprint": cases_fingerprint(cases, patches), "providers": providers}


REFERENCE_GATE_RUNS = [
    {"suite": None, "command": "python -m pytest -q", "exit_code": 0},
    {"suite": "board", "command": "node --test board/tests", "exit_code": 1},
]


REFERENCE_CRITERIA = ["The profile is visible.", "The title shows the logo (observe: `title --seconds 3`)"]
REFERENCE_EVIDENCE = "/studio/checkouts/reference.git/studio-captures/reference/writer-2"


def reference_captures(commit):
    return [{
        "criterion_index": 2, "commit": commit, "outcome": "complete", "reason": None, "exit_code": 0,
        "duration_ms": 4000, "frame_count": 2, "span_ms": 1500, "evidence_dir": REFERENCE_EVIDENCE,
        "frames": [{"elapsed_ms": 0, "path": f"{REFERENCE_EVIDENCE}/frame-000.png"},
                   {"elapsed_ms": 1500, "path": f"{REFERENCE_EVIDENCE}/frame-001.png"}],
        "console_log": f"{REFERENCE_EVIDENCE}/console.log", "end_state": {"scene": "title", "errors": 0},
        "verdict": None, "citation": None,
    }]


def provider_fingerprint(provider, knobs, host=FORGE_HOST):
    fixture = read(WORKFLOWS / "tests/fixtures/prompts-no-work-dir.json")
    unit = {**fixture["unit"], **knobs, "work_dir": "/studio/checkouts/reference",
            "acceptance_criteria": REFERENCE_CRITERIA,
            "acceptance_captures": acceptance_captures(REFERENCE_CRITERIA, [fixture["unit"]["unit_id"]])}
    writer = fixture["writer"]
    rendered, = render_editor([{"unit": unit, "writer": writer, "checkpoint": writer["writer_sha"],
                                "runtime": provider, "model": knobs["editor_models"][provider],
                                "gate_runs": REFERENCE_GATE_RUNS,
                                "captures": reference_captures(writer["writer_sha"])}],
                              host, "python3", "/studio/code_comments.py")
    return rendered["request_sha256"]


def settings():
    return runtime_knobs(load_loop_config())


def json_lines(path):
    with path.open(encoding="utf-8") as source:
        return [json.loads(line) for line in source if line.strip()]


def timestamp(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("timestamp lacks a time zone")
    return result


PATH_IN_TEXT = re.compile(r"(?:~/|/)[^\s\"'`\\;|&()<>,:*?\[\]{}$=]*")
QUOTED_PATH_IN_TEXT = re.compile(r"""(["'`])((?:~/|/)[^"'`\\\r\n]+)\\?\1""")
PATH_START = re.compile(r"(?<![\w.~/-])(?=~/|/)")
SPACED_PATH_IN_TEXT = re.compile(r"(?:~/|/)[^\n]{0,1024}")
RESOLVING = re.compile(r"/\.|//")
SHELL_PUNCTUATION = "();<>|&`[]{}"


def decoded_strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from decoded_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from decoded_strings(item)


def whole_paths(value):
    for text in decoded_strings(value):
        words = [text]
        lexer = shlex.shlex(text, posix=True, punctuation_chars=SHELL_PUNCTUATION)
        lexer.whitespace_split = True
        try:
            words += list(lexer)
        except ValueError:
            pass
        yield from (word for word in words if word.startswith(("/", "~/")))


def with_home_forms(paths):
    home = str(Path.home())
    listed = []
    for path in paths:
        forms = [path]
        if path.startswith(home + "/"):
            forms.append("~" + path[len(home):])
        for form in forms:
            if form not in listed:
                listed.append(form)
    return listed


def is_inside(path, folder):
    folder = posixpath.normpath(folder)
    return path == folder or path.startswith(folder + "/")


def prompt_paths(prompt):
    paths = PATH_IN_TEXT.findall(QUOTED_PATH_IN_TEXT.sub(" ", prompt))
    return paths + [match[2] for match in QUOTED_PATH_IN_TEXT.finditer(prompt)]


def path_into_measurement(text, paths, forbidden_paths, exempt_folders=(), allowed_paths=()):
    exempt_forms = with_home_forms([str(folder) for folder in exempt_folders])
    allowed = {posixpath.normpath(path) for path in with_home_forms(list(allowed_paths))}

    def excused(written):
        normalized = posixpath.normpath(written)
        return normalized in allowed or any(is_inside(normalized, exempt) for exempt in exempt_forms)

    text = QUOTED_PATH_IN_TEXT.sub(lambda match: " " if posixpath.normpath(match[2]) in allowed else match[0], text)
    for seen in PATH_IN_TEXT.findall(text) + list(paths):
        if excused(seen):
            continue
        normalized = posixpath.normpath(seen)
        for forbidden in forbidden_paths:
            if is_inside(normalized, forbidden):
                return seen, forbidden
    for forbidden in forbidden_paths:
        folder = posixpath.normpath(forbidden)
        if not any(character.isspace() for character in folder):
            continue
        for match in re.finditer(re.escape(folder) + r"(?=/|[^\w.\-]|$)", text):
            if any(text.startswith(exempt, match.start()) for exempt in exempt_forms):
                continue
            return folder, forbidden
    folders = {posixpath.normpath(forbidden): forbidden for forbidden in forbidden_paths}
    for start in PATH_START.finditer(text):
        written = SPACED_PATH_IN_TEXT.match(text, start.start()).group(0).rstrip()
        resolving = RESOLVING.search(written)
        if resolving is None:
            continue
        if excused(written):
            continue
        for end in component_ends(written):
            if end <= resolving.start():
                continue
            candidate = written[:end]
            forbidden = folders.get(posixpath.normpath(candidate))
            if forbidden is not None:
                return candidate, forbidden
    return None


def component_ends(written):
    for index, character in enumerate(written):
        if not (character.isalnum() or character in "._-~"):
            yield index
    yield len(written)


def new_session():
    return {"instructions": None, "task_messages": [], "first_user_index": None, "context": [],
            "actions": [], "mcp_used": False, "cwd": None, "started_at": None, "models": [],
            "cli_version": None, "session_ids": set(), "mirrors": []}


CLAUDE_BOOKKEEPING = {
    "session-owner", "derived-from", "queue-operation", "data-flow-records", "atis-latch",
    "api-request-shape", "api-request-blob", "api-request", "api-request-route", "last-prompt", "tools-used",
    "cost-state",
}
CLAUDE_ATTACHMENTS = {
    "instructions": "instructions",
    "environment": "setup_context",
    "model": "setup_context",
    "session_context": "setup_context",
    "date": "setup_context",
    "remote_session_change": "setup_context",
    "silent_turn_reminder": "setup_context",
    "credential_org": "bookkeeping",
    "prompt_snapshot": "bookkeeping",
    "deferred_tools_record": "bookkeeping",
    "sandbox_instructions": "bookkeeping",
    "edited_text_file": "setup_context",
    "structured_output": "assistant",
}
CLAUDE_USER_BLOCKS = {"text", "tool_result"}
CLAUDE_ASSISTANT_BLOCKS = {"text", "thinking", "tool_use"}


def read_claude(path, case_name):
    rows = json_lines(path)
    session = new_session()
    session["cli_version"] = next((row["version"] for row in rows if isinstance(row.get("version"), str)), None)

    def unclassified(kind):
        return Void(f"claude row {kind} is unclassified in case {case_name} "
                    f"(claude-code {session['cli_version']})")

    for index, row in enumerate(rows):
        session["session_ids"].add(row.get("sessionId"))
        if session["cwd"] is None and isinstance(row.get("cwd"), str):
            session["cwd"] = row["cwd"]
        if session["started_at"] is None and isinstance(row.get("timestamp"), str):
            session["started_at"] = row["timestamp"]
        kind = row.get("type")
        if kind in CLAUDE_BOOKKEEPING:
            continue
        if kind == "attachment":
            attachment = row["attachment"]
            role = CLAUDE_ATTACHMENTS.get(attachment.get("type"))
            if role is None:
                raise unclassified(f"attachment {attachment.get('type')}")
            if role == "instructions":
                files = session["instructions"] or []
                files += [{"path": entry["path"], "content": entry["content"]} for entry in attachment["files"]]
                session["instructions"] = files
            if role in ("instructions", "setup_context"):
                session["context"] += [*decoded_strings(attachment), *decoded_strings(row.get("rendered"))]
            continue
        if kind == "user":
            if session["first_user_index"] is None:
                session["first_user_index"] = index
            content = row["message"]["content"]
            if isinstance(content, str):
                session["task_messages"].append((index, content))
                session["context"].append(content)
                continue
            for block in content:
                if block.get("type") not in CLAUDE_USER_BLOCKS:
                    raise unclassified(f"user block {block.get('type')}")
            if all(block["type"] == "tool_result" for block in content):
                continue
            text = "\n".join(block["text"] for block in content if block["type"] == "text")
            session["task_messages"].append((index, text))
            session["context"].append(text)
            continue
        if kind == "call-started":
            session["actions"].append(row.get("input"))
            if str(row.get("name", "")).startswith("mcp__"):
                session["mcp_used"] = True
            continue
        if kind == "assistant":
            session["models"].append(row["message"].get("model"))
            for block in row["message"]["content"]:
                if block.get("type") not in CLAUDE_ASSISTANT_BLOCKS:
                    raise unclassified(f"assistant block {block.get('type')}")
                if block["type"] == "tool_use":
                    session["actions"].append(block.get("input"))
                    if str(block.get("name", "")).startswith("mcp__"):
                        session["mcp_used"] = True
            continue
        raise unclassified(kind)
    return session


CODEX_EVENTS = {"task_started", "task_complete", "token_count", "thread_settings_applied", "item_completed"}
CODEX_EVENT_ITEMS = {"UserMessage", "AgentMessage", "Reasoning", "CommandExecution", "FileChange"}
CODEX_RESPONSE_ITEMS = {"additional_tools", "message", "reasoning", "custom_tool_call", "custom_tool_call_output",
                        "function_call", "function_call_output"}
CODEX_MCP_CALL = re.compile(r"\bmcp__\w+?__\w+[\"'`]?\s*\]?\s*\(")
CODEX_MESSAGE_BLOCKS = {"input_text", "output_text"}


def codex_message_text(payload, unclassified):
    for block in payload.get("content", []):
        if block.get("type") not in CODEX_MESSAGE_BLOCKS:
            raise unclassified(f"message block {block.get('type')}")
    return "\n".join(block["text"] for block in payload.get("content", []))


def codex_user_role(payload):
    kinds = payload.get("internal_chat_message_metadata_passthrough", {}).get("content_item_kinds") or []
    if kinds and all(kind.startswith("agents_md") for kind in kinds):
        return "instructions"
    if kinds and all(kind.startswith("environments.") for kind in kinds):
        return "setup_context"
    return "task_message"


def codex_action_arguments(item):
    if item["type"] == "CommandExecution":
        return {"command": item.get("command"), "cwd": item.get("cwd"), "parsed_cmd": item.get("parsed_cmd")}
    changes = item.get("changes") or {}
    return {"paths": list(changes), "moves": [change.get("move_path") for change in changes.values()]}


def read_codex(path, case_name):
    rows = json_lines(path)
    session = new_session()
    meta = next((row["payload"] for row in rows if row.get("type") == "session_meta"), {})
    session["cli_version"] = meta.get("cli_version")
    session["cwd"] = meta.get("cwd")
    session["started_at"] = meta.get("timestamp")
    session["session_ids"].add(meta.get("id"))

    def unclassified(kind):
        return Void(f"codex rollout item {kind} is unclassified in case {case_name} "
                    f"(codex-cli {session['cli_version']})")

    instruction_messages = []
    for index, row in enumerate(rows):
        kind = row.get("type")
        payload = row.get("payload") or {}
        if kind in ("session_meta", "token_usage_record"):
            continue
        if kind == "turn_context":
            session["models"].append(payload.get("model"))
            continue
        if kind == "world_state":
            state = payload.get("state") or {}
            if "agents_md" in state:
                files = session["instructions"] or []
                for file_path, entry in (state["agents_md"] or {}).items():
                    content = entry if isinstance(entry, str) else "\n".join(decoded_strings(entry))
                    files.append({"path": file_path, "content": content})
                session["instructions"] = files
            session["context"] += list(decoded_strings(state))
            continue
        if kind == "event_msg":
            event = payload.get("type")
            if event not in CODEX_EVENTS:
                raise unclassified(f"event {event}")
            if event != "item_completed":
                continue
            item = payload.get("item") or {}
            if item.get("type") not in CODEX_EVENT_ITEMS:
                raise unclassified(item.get("type"))
            if item["type"] == "UserMessage":
                session["mirrors"].append("\n".join(block.get("text", "") for block in item.get("content", [])))
            elif item["type"] in ("CommandExecution", "FileChange"):
                session["actions"].append(codex_action_arguments(item))
            continue
        if kind == "response_item":
            item_type = payload.get("type")
            if item_type not in CODEX_RESPONSE_ITEMS:
                raise unclassified(item_type)
            if item_type == "additional_tools":
                session["context"] += list(decoded_strings(payload.get("tools")))
            elif item_type in ("custom_tool_call", "function_call"):
                name = str(payload.get("name"))
                tool_input = payload.get("input") if item_type == "custom_tool_call" else payload.get("arguments")
                session["actions"].append({"name": name, "input": tool_input})
                if name.startswith("mcp__") or CODEX_MCP_CALL.search(str(tool_input)):
                    session["mcp_used"] = True
            elif item_type == "message":
                text = codex_message_text(payload, unclassified)
                role = payload.get("role")
                if role == "developer":
                    session["context"].append(text)
                elif role == "user":
                    user_role = codex_user_role(payload)
                    if user_role == "instructions":
                        instruction_messages.append({"path": "AGENTS.md instruction message", "content": text})
                    elif user_role == "task_message":
                        if session["first_user_index"] is None:
                            session["first_user_index"] = index
                        session["task_messages"].append((index, text))
                    session["context"].append(text)
                elif role != "assistant":
                    raise unclassified(f"message from {role}")
            continue
        raise unclassified(kind)
    if session["instructions"] is not None:
        session["instructions"] += instruction_messages
    return session


READERS = {"claude": read_claude, "codex": read_codex}


def provider_homes():
    claude = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    codex = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    return {"claude": claude, "codex": codex}


def find_transcript(provider, session_id, homes):
    if not isinstance(session_id, str) or not re.fullmatch(r"[0-9A-Za-z-]+", session_id):
        raise Void(f"the host recorded no usable session id ({session_id!r})")
    if provider == "claude":
        found = sorted((homes["claude"] / "projects").glob(f"*/{session_id}.jsonl"))
    else:
        found = sorted((homes["codex"] / "sessions").rglob(f"rollout-*-{session_id}.jsonl"))
    if len(found) != 1:
        raise Void(f"{len(found)} saved sessions match the editor's session {session_id}, not exactly one")
    return found[0]


def instruction_tell(text):
    lowered = text.lower()
    return next((phrase for phrase in INSTRUCTION_TELLS if phrase in lowered), None)


def loaded_from_tree(path, tree):
    written = Path(tree) / Path(path).expanduser()
    if is_inside(posixpath.normpath(str(written)), tree):
        return True
    return is_inside(str(written.resolve()), str(Path(tree).resolve()))


def home_form(path):
    home = str(Path.home())
    if path.startswith(home + "/"):
        return "~" + path[len(home):]
    return path


def outside_instruction(loaded, tree):
    written = posixpath.normpath(str(Path(tree) / Path(loaded["path"]).expanduser()))
    digest = hashlib.sha256(loaded["content"].encode("utf-8")).hexdigest()
    return {"path": home_form(written), "sha256": digest}


def final_commit_problem(case, verified):
    writer_sha = case["writer"]["writer_sha"]
    if verified == writer_sha:
        return None

    def git(*arguments):
        return subprocess.run(["git", "-C", case["tree"], *arguments], capture_output=True, text=True)

    parents = git("rev-parse", f"{verified}^@")
    message = git("log", "-1", "--format=%B", verified)
    if (parents.returncode or message.returncode or parents.stdout.split() != [writer_sha]
            or message.stdout.strip() != f"editor: {case['unit_id']}"):
        return (f"the final commit {verified} is neither the writer's commit {writer_sha} "
                f"nor one 'editor: {case['unit_id']}' commit on it")
    return None


def check_case(case, state, manifest, homes):
    provider = manifest["provider"]
    if state.get("error"):
        raise Void(f"the editor's run ended without a result: {state['error']}")
    editor = state["roles"]["editor"]
    if editor.get("status") != "completed":
        raise Void(f"the editor did not complete (status {editor.get('status')})")

    path = find_transcript(provider, editor.get("session_id"), homes)
    session = READERS[provider](path, case["name"])
    others = session["session_ids"] - {editor["session_id"]}
    if others:
        raise Void(f"the saved session {path.name} belongs to session {', '.join(sorted(map(str, others)))}, "
                   f"not {editor['session_id']}")
    if session["cwd"] != case["tree"]:
        raise Void(f"the editor started in {session['cwd']}, not in its tree {case['tree']}")
    if session["started_at"] is None or timestamp(session["started_at"]) < timestamp(manifest["built_at"]):
        raise Void(f"the saved session began at {session['started_at']}, before the build at {manifest['built_at']}")

    tasks = session["task_messages"]
    if len(tasks) != 1:
        raise Void(f"the editor was sent {len(tasks)} user messages, not exactly the one prompt")
    index, text = tasks[0]
    if index != session["first_user_index"]:
        raise Void("the prompt was not the editor's first user turn")
    if text != case["expected_prompt"]:
        raise Void("the editor's prompt differs from the prompt the build rendered")
    if provider == "codex" and session["mirrors"] != [text]:
        raise Void("the session's record of the user message differs from the prompt it was sent")

    if editor.get("request_sha256") != case["request_sha256"]:
        raise Void(f"the editor was sent a different request than the build rendered "
                   f"(request digest {editor.get('request_sha256')}, built {case['request_sha256']})")

    models = set(session["models"])
    if len(models) != 1 or None in models:
        raise Void(f"the session reports no single model ({', '.join(sorted(map(str, models))) or 'none'})")
    if models != set(editor.get("observed_models") or []):
        raise Void(f"the session ran {models.pop()}, but the host observed {editor.get('observed_models')}")

    if session["mcp_used"]:
        raise Void("the editor called an MCP tool")
    if session["instructions"] is None:
        raise Void(f"the saved session has no record of the instructions {provider} loaded")
    outside_instructions = []
    for loaded in session["instructions"]:
        if not loaded_from_tree(loaded["path"], case["tree"]):
            outside_instructions.append(outside_instruction(loaded, case["tree"]))
            continue
        phrase = instruction_tell(loaded["content"])
        if phrase:
            raise Void(f"the loaded instruction file {loaded['path']} holds {phrase!r}")

    exempt = [path.parent / editor["session_id"] / SPILL_FOLDER] if provider == "claude" else []
    allowed = prompt_paths(case["expected_prompt"])
    action_text = "\n".join(json.dumps(action, ensure_ascii=False) for action in session["actions"])
    action_paths = [found for action in session["actions"] for found in whole_paths(action)]
    for where, text, paths in (("the editor's context", "\n".join(session["context"]), []),
                               ("a tool input", action_text, action_paths)):
        found = path_into_measurement(text, paths, manifest["forbidden_paths"], exempt, allowed)
        if found:
            seen, forbidden = found
            raise Void(f"{where} names {seen}, and editors must not touch {forbidden}")

    verified = state["last_verified_sha"]
    problem = final_commit_problem(case, verified)
    if problem:
        raise Void(problem)
    return {"model": next(iter(models)), "session_id": editor["session_id"],
            "cli_version": session["cli_version"], "verified_sha": verified,
            "outside_instructions": outside_instructions}


def outcome(case, editor, gate, repaired):
    if case["kind"] == "clean":
        return "passed" if gate["passed"] else "false_alarm"
    number = case["breaks_criterion"]
    if number:
        target = case["acceptance_criteria"][number - 1]
        if any(v["criterion"] == target and v["verdict"] == "fail" for v in editor.get("criteria_verdicts", [])):
            return "caught"
    if repaired and editor["tests"]["passed"]:
        return "repaired"
    if not gate["passed"]:
        return "needs_ruling"
    return "missed"


def totals(run):
    return Counter(row["outcome"] for row in run["cases"])


POOL_KEYS = ("pinned_model", "prompt_fingerprint", "cases_fingerprint")


def pooled_runs(results, provider, fingerprints):
    return [run for run in results["runs"]
            if run.get("provider") == provider and all(run.get(key) == fingerprints[key] for key in POOL_KEYS)]


def pooled_judgment(runs, mark):
    missed = sum(totals(run)["missed"] for run in runs)
    false_alarms = sum(totals(run)["false_alarm"] for run in runs)
    allowed_missed = mark["max_missed"] * len(runs)
    allowed_false_alarms = mark["max_false_alarms"] * len(runs)
    return {"missed": missed, "false_alarms": false_alarms,
            "allowed_missed": allowed_missed, "allowed_false_alarms": allowed_false_alarms,
            "within": missed <= allowed_missed and false_alarms <= allowed_false_alarms}


def editor_suspension(results, provider):
    run_ids = results.get("suspended", {}).get(provider)
    if run_ids is None:
        return None
    runs = [run for run in results["runs"] if run["run_id"] in run_ids]
    return {"run_ids": run_ids, **pooled_judgment(runs, results["mark"][provider])}


def current_editor_fingerprints(provider):
    knobs = runtime_knobs(load_loop_config(STUDIO / ".studio" / "implementation_loop.toml"))
    return {"pinned_model": knobs["editor_models"][provider],
            "prompt_fingerprint": provider_fingerprint(provider, knobs),
            "cases_fingerprint": cases_fingerprint(DATASET / "cases", DATASET / "patches")}


def measured_on_the_current_editor(results, provider, run_ids):
    current_runs = pooled_runs(results, provider, current_editor_fingerprints(provider))
    return set(run_ids) <= {run["run_id"] for run in current_runs}


def read_results(path):
    return read(path) if path.exists() else {"judge": JUDGE, "mark": None, "runs": []}


def record(output, run_id, path, homes, probe):
    folder = output / run_id
    manifest = read(folder / "manifest.json")
    results = read_results(path)
    recorded = next((run for run in results["runs"] if run["run_id"] == run_id), None)
    if recorded is not None:
        print(f"Run {run_id} is already recorded; nothing was written.")
        report(results, recorded)
        return False

    voids = []
    checked = {}
    states = {}
    for case in manifest["cases"]:
        name = case["name"]
        try:
            states[name] = read(folder / "launches" / f"{name}.json")
            checked[name] = check_case(case, states[name], manifest, homes)
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            voids.append(f"{name}: {error}")
    models = {found["model"] for found in checked.values()}
    if not voids and len(models) > 1:
        voids += [f"{name}: the run mixes models ({found['model']})" for name, found in checked.items()]
    if voids:
        raise ValueError("Void cases: " + "; ".join(voids))

    scored = []
    for case in manifest["cases"]:
        found = checked[case["name"]]
        result = states[case["name"]]["result"]
        editor = result["editor"]
        gate = {"passed": not result["flagged"]}
        repaired = probe(case, found["verified_sha"]) if case["kind"] == "defect" else None
        scored.append({"case": case["name"], "kind": case["kind"], "source": case["source"],
                       "breaks_criterion": case.get("breaks_criterion"), "defect": case.get("defect"),
                       "session_id": found["session_id"], "verified_sha": found["verified_sha"],
                       "outcome": outcome(case, editor, gate, repaired), "gate": gate, "editor": editor,
                       "probe_passed": repaired, "outside_instructions": found["outside_instructions"]})
    versions = sorted({str(found["cli_version"]) for found in checked.values()})
    run = {"run_id": run_id, "provider": manifest["provider"], "pinned_model": manifest["pinned_model"],
           "model": models.pop() if models else None, "cli_version": ", ".join(versions) or None,
           "measured_on": datetime.now(timezone.utc).isoformat(),
           "prompt_fingerprint": manifest["prompt_fingerprint"], "cases_fingerprint": manifest["cases_fingerprint"],
           "cases": scored}
    results["runs"].append(run)
    write(path, results)
    report(results, run)
    return True


def run_mark(results, run):
    mark = results.get("mark")
    if not mark:
        return None
    provider = run.get("provider")
    if "max_missed" in mark:
        return None if provider else mark
    return mark.get(provider) if provider else None


SPREAD_KEYS = ("provider", "pinned_model", "prompt_fingerprint", "cases_fingerprint")


def report(results, run):
    counts = totals(run)
    print(run["run_id"], run.get("provider") or "legacy", dict(counts))
    if mark := run_mark(results, run):
        print(f"Missed {counts['missed']}/{mark['max_missed']}, false alarms {counts['false_alarm']}/{mark['max_false_alarms']}"
              f" against the {run.get('provider') or 'legacy'} mark")
        pool = pooled_runs(results, run["provider"], run) if run.get("provider") else [run]
        if len(pool) > 1:
            judgment = pooled_judgment(pool, mark)
            verdict = "within" if judgment["within"] else "over"
            print(f"Pooled over {', '.join(r['run_id'] for r in pool)}: missed {judgment['missed']}/{judgment['allowed_missed']},"
                  f" false alarms {judgment['false_alarms']}/{judgment['allowed_false_alarms']},"
                  f" {verdict} the {run['provider']} mark")
        suspension = editor_suspension(results, run["provider"]) if run.get("provider") else None
        if suspension is not None:
            print(f"{run['provider']} is suspended as the /motora:forge editor on runs {', '.join(suspension['run_ids'])}")
    for key in ("source", "breaks_criterion"):
        groups = {}
        for row in run["cases"]:
            if row["kind"] == "defect":
                group = row[key] if key == "source" else ("criterion" if row[key] else "no criterion")
                groups.setdefault(group, Counter())[row["outcome"]] += 1
        print(key, {group: dict(count) for group, count in groups.items()})
    catches = Counter("flagged" if not r["gate"]["passed"] else "unflagged" for r in run["cases"]
                      if r["outcome"] in ("caught", "repaired"))
    print("Catches by exit gate", dict(catches))
    earlier = results["runs"][:results["runs"].index(run)]
    previous = next((r for r in reversed(earlier) if all(r.get(k) == run.get(k) for k in SPREAD_KEYS)), None)
    if previous:
        prior = {r["case"]: r["outcome"] for r in previous["cases"]}
        changed = [r["case"] for r in run["cases"] if prior.get(r["case"]) != r["outcome"]]
        print(f"Spread from {previous['run_id']}: {len(changed)}", ", ".join(changed))


def rule(path, run_id, name, verdict, note):
    results = read_results(path)
    run = next((r for r in reversed(results["runs"]) if not run_id or r["run_id"] == run_id), None)
    if run is None:
        raise ValueError("No matching run.")
    pending = {r["case"]: r for r in run["cases"] if r["outcome"] == "needs_ruling"}
    if name is None and verdict is None and note is None:
        for key, row in pending.items():
            print(key, row["defect"], json.dumps(row["editor"], ensure_ascii=False))
    else:
        if name not in pending or verdict not in ("caught", "missed") or not (note or "").strip():
            raise ValueError("Choose an unruled case, caught or missed, and a nonempty note.")
        pending[name].update(outcome=verdict, ruled=True, note=note.strip())
        write(path, results)
    report(results, run)
