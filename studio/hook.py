import json
import os
import re
import subprocess
import sys

ENGINE = os.path.dirname(os.path.abspath(__file__))
GUARD_EVENT = "pre-tool-use"
SKILL_PREFIX = "studio:"
COMMAND_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
GUARDED_LINE = re.compile(r"disable-model-invocation:\s*true\s*")
FRONTMATTER_FENCE = "---"
BLOCKED = 2


def project_root():
    return os.environ.get("STUDIO_PROJECT_ROOT") or os.getcwd()


def project_file(name):
    return os.path.join(project_root(), ".studio", name)


def engine_file(*parts):
    return os.path.join(ENGINE, *parts)


def session_start_command():
    if os.path.exists(project_file("update-check.off")):
        return None
    return [sys.executable, engine_file("run_phase.py"), "check-updates", "--target", project_root()]


def stop_command():
    return [sys.executable, engine_file("finish_check.py")]


def post_tool_use_command():
    if not os.path.isfile(project_file("board.json")):
        return None
    return ["node", engine_file("board", "capture.mjs")]


SILENT_EVENTS = {
    "session-start": session_start_command,
    "stop": stop_command,
    "post-tool-use": post_tool_use_command,
}


def run_silent_event(event):
    command = SILENT_EVENTS[event]()
    if command is None:
        return 0
    try:
        subprocess.call(command)
    except OSError:
        pass
    return 0


def run_guard():
    guard = engine_file("command_guard.py")
    os.execv(sys.executable, [sys.executable, guard])


def frontmatter_lines(path):
    with open(path, encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    if not lines or lines[0].strip() != FRONTMATTER_FENCE:
        return []
    for index, line in enumerate(lines[1:], start=1):
        if line.strip() == FRONTMATTER_FENCE:
            return lines[1:index]
    return []


def is_guarded_command(name):
    if not COMMAND_NAME.fullmatch(name):
        return False
    path = engine_file("commands", name + ".md")
    if not os.path.isfile(path):
        return False
    return any(GUARDED_LINE.fullmatch(line) for line in frontmatter_lines(path))


def requested_skill(text):
    payload = json.loads(text)
    if not isinstance(payload, dict):
        return None
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    skill = tool_input.get("skill")
    return skill if isinstance(skill, str) else None


def run_pre_skill():
    if os.environ.get("STUDIO_ENGINE_SOURCE") == "source-checkout":
        return 0
    try:
        skill = requested_skill(sys.stdin.read())
        if skill is None or not skill.startswith(SKILL_PREFIX):
            return 0
        name = skill[len(SKILL_PREFIX):]
        guarded = is_guarded_command(name)
    except (OSError, ValueError):
        return 0
    if not guarded:
        return 0
    print("Studio: /studio:%s runs only when a person types it." % name, file=sys.stderr)
    return BLOCKED


def main(arguments):
    event = arguments[0] if arguments else ""
    if event == GUARD_EVENT:
        run_guard()
    if event == "pre-skill":
        return run_pre_skill()
    if event in SILENT_EVENTS:
        return run_silent_event(event)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
