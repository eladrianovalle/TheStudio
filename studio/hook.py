import os
import subprocess
import sys

ENGINE = os.path.dirname(os.path.abspath(__file__))
GUARD_EVENT = "pre-tool-use"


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


def main(arguments):
    event = arguments[0] if arguments else ""
    if event == GUARD_EVENT:
        run_guard()
    if event in SILENT_EVENTS:
        return run_silent_event(event)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
