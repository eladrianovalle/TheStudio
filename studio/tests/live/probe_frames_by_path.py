import json
import os
from pathlib import Path
import secrets
import shutil
import struct
import subprocess
import zlib

import pytest

STUDIO = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["handoff", "changes"],
    "properties": {
        "handoff": {
            "type": "object", "additionalProperties": False,
            "required": ["first_frame_color", "second_frame_color", "console_token"],
            "properties": {"first_frame_color": {"type": "string"}, "second_frame_color": {"type": "string"},
                           "console_token": {"type": "string"}},
        },
        "changes": {"type": "array", "items": {"type": "string"}},
    },
}

DRIVER = """
import {runClaude} from %(claude)s
import {runCodex} from %(codex)s
import {roleGuardCommand} from %(host)s
const {runtime, readOnly, prompt, schema, unit, evidenceDir} = JSON.parse(process.env.FRAME_PROBE)
const call = {cwd: process.cwd(), prompt, schema, model: null, evidenceDir,
  execution: {observed_models: [], reroutes: [], confirmed_aliases: []}}
let reply
if (runtime === 'claude' && readOnly) reply = await runClaude({...call, readOnly: true})
else if (runtime === 'claude') {
  reply = await runClaude({...call, guardCommand: roleGuardCommand(unit)})
} else reply = await runCodex({...call, readOnly})
console.log(JSON.stringify(reply))
"""


def git(folder, *arguments):
    return subprocess.run(["git", *arguments], cwd=folder, check=True, capture_output=True, text=True).stdout.strip()


def write_png(path, red_green_blue, side=96):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = (b"\x00" + bytes(red_green_blue) * side) * side
    header = struct.pack(">IIBBBBB", side, side, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


@pytest.fixture
def recorded_run(tmp_path):
    main = tmp_path / "main"
    main.mkdir()
    git(main, "init", "-q", "-b", "main")
    git(main, "-c", "user.name=Studio", "-c", "user.email=studio@example.test", "commit", "-q", "--allow-empty", "-m", "base")
    linked = tmp_path / "linked"
    git(main, "worktree", "add", "-q", "-b", "impl/probe", str(linked))
    evidence = Path(git(linked, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "studio-captures" / "probe" / "writer-1"
    evidence.mkdir(parents=True)
    write_png(evidence / "frame-000.png", (255, 0, 0))
    write_png(evidence / "frame-001.png", (0, 0, 255))
    token = secrets.token_hex(4)
    (evidence / "console.log").write_text(f"[boot] ready\n[score] token={token}\n", encoding="utf-8")
    assert linked not in evidence.parents
    return linked, evidence, token


LIVE = [
    pytest.param(runtime, read_only, id=f"{runtime}-{'assessment' if read_only else 'editor'}",
                 marks=pytest.mark.skipif(os.environ.get(switch) != "1" or NODE is None,
                                          reason=f"set {switch}=1 to use a signed-in {runtime} CLI"))
    for runtime, switch in (("claude", "STUDIO_LIVE_CLAUDE"), ("codex", "STUDIO_LIVE_CODEX"))
    for read_only in (False, True)
]


@pytest.mark.parametrize(("runtime", "read_only"), LIVE)
def test_a_live_role_in_a_linked_worktree_reads_two_frames_by_path_in_order_and_the_console_log(
        recorded_run, runtime, read_only):
    linked, evidence, token = recorded_run
    prompt = (
        "The host recorded a run of the product as two frames and a console log, outside this checkout.\n"
        f"- frame at 0 ms: {evidence / 'frame-000.png'}\n"
        f"- frame at 1500 ms: {evidence / 'frame-001.png'}\n"
        f"- console log: {evidence / 'console.log'}\n"
        "Open each frame by its absolute path, in that order, and read the console log. Change no file. "
        "Reply with handoff.first_frame_color and handoff.second_frame_color, the one colour that fills each frame, "
        "and handoff.console_token, the value after token= in the console log. If you could not open a file, "
        "put the exact error in its field instead of guessing. Return changes as an empty list."
    )
    probe = {"runtime": runtime, "readOnly": read_only, "prompt": prompt, "schema": SCHEMA,
             "unit": {"work_dir": str(linked), "test_command": "true"}, "evidenceDir": str(evidence.parent)}
    driver = DRIVER % {name: json.dumps((STUDIO / f"forge_{name}.mjs").as_uri()) for name in ("claude", "codex", "host")}
    completed = subprocess.run([NODE, "--input-type=module", "-e", driver], cwd=linked, capture_output=True, text=True,
                               timeout=900, env={**os.environ, "FRAME_PROBE": json.dumps(probe)})
    assert completed.returncode == 0, completed.stdout + completed.stderr
    reply = json.loads(completed.stdout.strip().splitlines()[-1])
    answer = reply.get("handoff", reply)
    assert "red" in answer["first_frame_color"].lower(), answer
    assert "blue" in answer["second_frame_color"].lower(), answer
    assert answer["console_token"].strip() == token, answer
    assert git(linked, "status", "--porcelain") == ""
