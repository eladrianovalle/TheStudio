#!/usr/bin/env python3

import hashlib
import json
import os
import stat
import sys
import tempfile
import time

UID = getattr(os, "getuid", lambda: 0)()
O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)

MARKER_DIR = os.path.join(tempfile.gettempdir(), "studio-finish-check-%d" % UID)

MARKER_MAX_AGE_SECONDS = 600

SHORT_MESSAGE_CHARS = 600

OVERRIDE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "finish-check.txt"
)

OFF_SWITCH_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "finish-check.off"
)

OVERRIDE_MAX_BYTES = 4096

DEFAULT_REASON = """FINISH-CHECK (automatic, not the user speaking). Re-read your message: anything you deferred that follows from your change or the ask, do now; delete observations that need no action from anyone; keep only genuine decisions and blockers, each with a recommendation. Rewording is not passing. If it is all done, stop again and this lets you through without comment."""


def marker_path(session_id):
    digest = hashlib.sha256(str(session_id).encode("utf-8", "replace")).hexdigest()
    return os.path.join(MARKER_DIR, "%s.fired" % digest)


def marker_dir_is_private():
    try:
        os.makedirs(MARKER_DIR, mode=0o700, exist_ok=True)
        info = os.lstat(MARKER_DIR)
    except OSError:
        return False
    return (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == UID
        and stat.S_IMODE(info.st_mode) & 0o077 == 0
    )


def sweep_stale_markers():
    try:
        names = os.listdir(MARKER_DIR)
    except OSError:
        return
    cutoff = time.time() - MARKER_MAX_AGE_SECONDS
    for name in names:
        stale_path = os.path.join(MARKER_DIR, name)
        try:
            if os.lstat(stale_path).st_mtime < cutoff:
                os.remove(stale_path)
        except OSError:
            pass


def already_fired_this_turn(path):
    try:
        age = time.time() - os.path.getmtime(path)
    except OSError:
        return False
    return age < MARKER_MAX_AGE_SECONDS


def main_worktree(project):
    import subprocess
    try:
        listing = subprocess.run(
            ["git", "-C", project, "worktree", "list", "--porcelain", "-z"],
            capture_output=True,
            text=True,
        ).stdout
    except OSError:
        return None
    first = listing.split("\0", 1)[0]
    if not first.startswith("worktree "):
        return None
    return first[len("worktree "):]


def pinned_control_path(name):
    project = os.environ.get("STUDIO_PROJECT_ROOT")
    if not project:
        return None
    if not os.path.isfile(os.path.join(project, ".studio", "VERSION")):
        return None
    path = os.path.join(project, ".studio", name)
    if os.path.exists(path) or not os.path.isfile(os.path.join(project, ".git")):
        return path
    main = main_worktree(project)
    return os.path.join(main, ".studio", name) if main else path


def reason_text():
    path = pinned_control_path("finish-check.txt") or OVERRIDE_PATH
    try:
        if os.path.getsize(path) > OVERRIDE_MAX_BYTES:
            return DEFAULT_REASON
        with open(path, encoding="utf-8") as override_file:
            override = override_file.read()
    except (OSError, ValueError, UnicodeDecodeError):
        return DEFAULT_REASON
    return override if override.strip() else DEFAULT_REASON


def allow_stop(path):
    try:
        os.remove(path)
    except OSError:
        pass
    sys.exit(0)


def block_stop(path):
    try:
        flags = os.O_CREAT | os.O_WRONLY | os.O_TRUNC | O_NOFOLLOW
        with os.fdopen(os.open(path, flags, 0o600), "w") as marker:
            marker.write(str(time.time()))
    except OSError:
        sys.exit(0)
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "Stop",
                    "additionalContext": reason_text(),
                }
            }
        )
    )
    sys.exit(0)


def main():
    raw_text = sys.stdin.read()
    if os.path.exists(pinned_control_path("finish-check.off") or OFF_SWITCH_PATH):
        sys.exit(0)

    try:
        payload = json.loads(raw_text)
    except (ValueError, TypeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}

    session_id = str(payload.get("session_id") or "unknown-session")
    path = marker_path(session_id)
    if not marker_dir_is_private():
        sys.exit(0)
    sweep_stale_markers()

    if payload.get("stop_hook_active") is True:
        allow_stop(path)
    if already_fired_this_turn(path):
        allow_stop(path)
    last_message = payload.get("last_assistant_message")
    if isinstance(last_message, str) and len(last_message) < SHORT_MESSAGE_CHARS:
        allow_stop(path)

    block_stop(path)


def run():
    try:
        main()
    except Exception:
        pass
    sys.exit(0)


if __name__ == "__main__":
    run()
