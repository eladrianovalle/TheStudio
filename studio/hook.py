import os
import runpy
import sys

ENGINE = os.path.dirname(os.path.abspath(__file__))
GUARD_EVENT = "pre-tool-use"


def project_root():
    return os.environ.get("STUDIO_PROJECT_ROOT") or os.getcwd()


def project_file(name):
    return os.path.join(project_root(), ".studio", name)


def main_worktree(project):
    import subprocess
    try:
        listing = subprocess.run(["git", "-C", project, "worktree", "list", "--porcelain", "-z"],
                                 capture_output=True, text=True).stdout
    except OSError:
        return None
    first = listing.split("\0", 1)[0]
    if not first.startswith("worktree "):
        return None
    return first[len("worktree "):]


def control_file(name):
    path = project_file(name)
    if os.path.exists(path) or not os.path.isfile(os.path.join(project_root(), ".git")):
        return path
    main = main_worktree(project_root())
    return os.path.join(main, ".studio", name) if main else path


def engine_file(*parts):
    return os.path.join(ENGINE, *parts)


def run_script(script, *arguments):
    sys.argv = [script, *arguments]
    runpy.run_path(script, run_name="__main__")


def run_session_start():
    if os.path.exists(control_file("update-check.off")):
        return
    run_script(engine_file("run_phase.py"), "check-updates", "--target", project_root())


def run_stop():
    run_script(engine_file("finish_check.py"))


def run_post_tool_use():
    if not os.path.isfile(project_file("board.json")):
        return
    import subprocess
    try:
        subprocess.call(["node", engine_file("board", "capture.mjs")])
    except OSError:
        pass


SILENT_EVENTS = {
    "session-start": run_session_start,
    "stop": run_stop,
    "post-tool-use": run_post_tool_use,
}


def run_silent_event(event):
    try:
        SILENT_EVENTS[event]()
    except SystemExit:
        pass
    except Exception:
        import traceback
        traceback.print_exc()
    return 0


def main(arguments):
    event = arguments[0] if arguments else ""
    if event == GUARD_EVENT:
        run_script(engine_file("command_guard.py"))
        return 0
    if event in SILENT_EVENTS:
        return run_silent_event(event)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
