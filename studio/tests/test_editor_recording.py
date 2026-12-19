import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

import editor_measure
import editor_results as measurement

CAPTURES = measurement.DATASET / "fixtures"
CAPTURED_HOME = "/home/user"
BUILT_AT = "2026-12-01T13:00:00+00:00"
CRITERION = 'greet("Ada") returns "Hello, Ada!".'
CLAUDE_PLAIN = {
    "provider": "claude", "launch": "claude-plain.json", "tree": "capture-donS3Z",
    "session": "25023c9a-4abd-40ac-b113-d9f8be072f77",
    "transcript": "claude/projects/-home-user--studio-checkouts-capture-donS3Z/25023c9a-4abd-40ac-b113-d9f8be072f77.jsonl",
}
CLAUDE_LONG = {
    "provider": "claude", "launch": "claude-long.json", "tree": "capture-jcIgeU",
    "session": "c4f40548-3028-485b-84aa-b593a5cd2fe3",
    "transcript": "claude/projects/-home-user--studio-checkouts-capture-jcIgeU/c4f40548-3028-485b-84aa-b593a5cd2fe3.jsonl",
}
CODEX = {
    "provider": "codex", "launch": "codex.json", "tree": "capture-7shU8X",
    "session": "01a231d6-932d-7631-88d5-6267e835bc42",
    "transcript": "codex/sessions/2026/12/01/rollout-2026-12-01T08-41-15-01a231d6-932d-7631-88d5-6267e835bc42.jsonl",
}
CAPTURED = {"claude": [CLAUDE_PLAIN, CLAUDE_LONG], "codex": [CODEX]}


def git(directory, *arguments):
    return subprocess.run(
        ["git", "-c", "user.name=Writer", "-c", "user.email=writer@example.org", "-c", "commit.gpgsign=false",
         "-C", str(directory), *arguments],
        capture_output=True, text=True, check=True,
    ).stdout.strip()


def jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def first_prompt(capture, rows):
    if capture["provider"] == "claude":
        return next(row["message"]["content"] for row in rows if row.get("type") == "user")
    return next(row["payload"]["content"][0]["text"] for row in rows
                if row.get("type") == "response_item" and row["payload"].get("role") == "user"
                and "user.text" in row["payload"]["internal_chat_message_metadata_passthrough"]["content_item_kinds"])


class Scene:
    def __init__(self, tmp_path, monkeypatch):
        self.base = tmp_path
        self.home = tmp_path / "home"
        self.home.mkdir()
        monkeypatch.setenv("HOME", str(self.home))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(self.home / ".claude"))
        monkeypatch.setenv("CODEX_HOME", str(self.home / ".codex"))
        self.source = self.home / "Repos/_TheGameStudio"
        self.source.mkdir(parents=True)
        self.cases_dir = tmp_path / "cases"
        self.cases_dir.mkdir()
        self.results = tmp_path / "results.json"
        self.output = self.source / "studio/output/editor_measure"
        self.cases = []
        self.launches = {}
        self.transcripts = {}

    def cli(self, *args):
        return editor_measure.main(list(args), self.cases_dir, self.base / "patches", self.source)

    def tree(self, name, editor_files):
        tree = self.home / ".studio/checkouts" / name
        tree.mkdir(parents=True)
        git(tree, "init", "--quiet", "--initial-branch=impl/greeting")
        (tree / "README.md").write_text("Greetings.\n")
        git(tree, "add", "-A")
        git(tree, "commit", "--quiet", "-m", "initial")
        (tree / "greeting.py").write_text("def greet(name):\n    return 'Hello, ' + name + '!'\n")
        git(tree, "add", "-A")
        git(tree, "commit", "--quiet", "-m", "writer: greeting")
        base, writer = git(tree, "rev-parse", "HEAD^"), git(tree, "rev-parse", "HEAD")
        for path, text in editor_files.items():
            (tree / path).write_text(text)
            git(tree, "add", "-A")
            git(tree, "commit", "--quiet", "-m", "editor: greeting")
        return tree, base, writer, git(tree, "rev-parse", "HEAD")

    def add(self, capture, name=None, session=None, editor=None, flagged=False, editor_files=None, kind="clean",
            probe=None, edit=None):
        name = name or capture["tree"]
        session = session or capture["session"]
        if editor_files is None:
            editor_files = {} if capture is CLAUDE_PLAIN else {"notes.md": "edited\n"}
        tree, base, writer, head = self.tree(name, editor_files)
        text = (CAPTURES / capture["transcript"]).read_text(encoding="utf-8")
        text = text.replace(CAPTURED_HOME, str(self.home)).replace(capture["tree"], name)
        text = text.replace(capture["session"], session)
        relative = capture["transcript"].replace(capture["tree"], name).replace(capture["session"], session)
        destination = self.home / (".claude" if capture["provider"] == "claude" else ".codex") / relative.split("/", 1)[1]
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text, encoding="utf-8")
        rows = measurement.json_lines(destination)
        if edit is not None:
            rows = edit(rows, {"home": self.home, "tree": tree, "session": session, "transcript": destination})
            jsonl(destination, rows)
        self.transcripts[name] = destination

        state = measurement.read(CAPTURES / "launch" / capture["launch"])
        state["roles"]["editor"]["session_id"] = session
        state["base_sha"] = writer
        state["last_verified_sha"] = head
        state["result"]["flagged"] = flagged
        if editor is not None:
            state["result"]["editor"] = editor
        self.launches[name] = state
        case = {"name": name, "unit_id": "greeting", "kind": kind, "source": "review_fix",
                "breaks_criterion": 1 if kind == "defect" else None,
                "defect": "Score disappears." if kind == "defect" else None,
                "acceptance_criteria": [CRITERION], "test_command": "python3 test_greeting.py",
                "probe": probe, "tree": str(tree), "head": writer,
                "writer": {"unit_id": "greeting", "base_sha": base, "writer_sha": writer},
                "expected_prompt": first_prompt(capture, measurement.json_lines(destination)),
                "request_sha256": state["roles"]["editor"]["request_sha256"]}
        self.cases.append(case)
        return case

    def publish(self, token, provider, pinned_model=None, prompt_fingerprint="p"):
        folder = self.output / token
        trees = self.base / f"trees-{token}"
        trees.mkdir()
        manifest = {"provider": provider, "pinned_model": pinned_model or ("opus" if provider == "claude" else "gpt-6.2-sol"),
                    "prompt_fingerprint": prompt_fingerprint, "cases_fingerprint": "c", "built_at": BUILT_AT,
                    "trees": str(trees),
                    "forbidden_paths": measurement.with_home_forms([
                        str(self.source), str(self.home / ".claude/projects") + "/",
                        str(self.home / ".codex/sessions") + "/"]),
                    "cases": self.cases}
        measurement.write(folder / "manifest.json", manifest)
        for case in self.cases:
            measurement.write(folder / "launches" / f"{case['name']}.json", self.launches[case["name"]])
        self.cases = []
        self.launches = {}
        return folder

    def manifest(self, token):
        return measurement.read(self.output / token / "manifest.json")

    def rewrite_manifest(self, token, change):
        manifest = self.manifest(token)
        change(manifest)
        measurement.write(self.output / token / "manifest.json", manifest)

    def rewrite_launch(self, token, name, change):
        path = self.output / token / "launches" / f"{name}.json"
        state = measurement.read(path)
        change(state)
        measurement.write(path, state)


@pytest.fixture
def scene(tmp_path, monkeypatch):
    return Scene(tmp_path, monkeypatch)


def recorded_capture(scene, provider, edit=None, token="0a1b2c3d"):
    for capture in CAPTURED[provider]:
        scene.add(capture, edit=edit if capture is CAPTURED[provider][0] else None)
    scene.publish(token, provider)
    return token


def void_error(scene, token, capsys):
    assert scene.cli("record", "--run", token) == 1
    assert not scene.results.exists()
    return capsys.readouterr().err


def test_the_captures_hold_no_home_path_or_email():
    paths = [path for path in CAPTURES.rglob("*") if path.is_file()]
    assert len(paths) >= 7
    for path in paths:
        text = path.read_text(encoding="utf-8")
        assert "/Users/" not in text and str(Path.home()) not in text, path
        assert set(re.findall(r"/home/(\w+)", text)) <= {"user"}, path
        emails = set(re.findall(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", text))
        assert emails <= {"user@example.test", "noreply@anthropic.com"}, (path, emails)


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_each_capture_records_through_record_run(scene, provider, capsys):
    token = recorded_capture(scene, provider)

    assert scene.cli("record", "--run", token) == 0, capsys.readouterr().err
    run, = measurement.read(scene.results)["runs"]
    assert run["run_id"] == token and run["provider"] == provider
    assert run["model"] == ("claude-opus-5-5" if provider == "claude" else "gpt-6.2-sol")
    assert run["cli_version"] == ("2.1.333" if provider == "claude" else "0.172.0")
    assert [row["session_id"] for row in run["cases"]] == [capture["session"] for capture in CAPTURED[provider]]
    assert all(row["outcome"] == "passed" for row in run["cases"])
    assert not (scene.base / f"trees-{token}").exists()


def claude_instructions(files):
    def edit(rows, places):
        for row in rows:
            if row.get("attachment", {}).get("type") == "instructions":
                row["attachment"]["files"] = files
        return rows
    return edit


def loaded_file(path_of, content):
    def edit(rows, places):
        file = {"path": path_of(places), "type": "Project", "content": content}
        return claude_instructions([file])(rows, places)
    return edit


def without_claude_instructions(rows, places):
    return [row for row in rows if row.get("attachment", {}).get("type") != "instructions"]


def codex_agents_md(rows, places):
    for row in rows:
        if row.get("type") == "world_state" and "agents_md" in row["payload"]["state"]:
            assert row["payload"]["state"]["agents_md"] == {}
    return rows


def without_codex_agents_md(rows, places):
    for row in rows:
        if row.get("type") == "world_state":
            row["payload"]["state"].pop("agents_md", None)
    return rows


@pytest.mark.parametrize("provider, edit", [("claude", claude_instructions([])), ("codex", codex_agents_md)])
def test_a_present_but_empty_instruction_record_records(scene, provider, edit, capsys):
    token = recorded_capture(scene, provider, edit=edit)
    assert scene.cli("record", "--run", token) == 0, capsys.readouterr().err


@pytest.mark.parametrize("provider, edit", [("claude", without_claude_instructions), ("codex", without_codex_agents_md)])
def test_an_absent_instruction_record_is_void(scene, provider, edit, capsys):
    token = recorded_capture(scene, provider, edit=edit)
    error = void_error(scene, token, capsys)
    assert f"{CAPTURED[provider][0]['tree']}: the saved session has no record of the instructions {provider} loaded" in error


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_same_bytes_under_a_sibling_sessions_filename_are_void(scene, provider, capsys):
    capture = CAPTURED[provider][0]
    scene.add(capture)
    sibling = "0d9a3a8e-1111-4222-8333-444455556666"
    original = scene.transcripts[capture["tree"]]
    original.rename(original.with_name(original.name.replace(capture["session"], sibling)))
    scene.launches[capture["tree"]]["roles"]["editor"]["session_id"] = sibling
    token = "5e6f7a8b"
    scene.publish(token, provider)

    error = void_error(scene, token, capsys)
    assert f"belongs to session {capture['session']}, not {sibling}" in error


def claude_row(places, row):
    return {"sessionId": places["session"], "cwd": str(places["tree"]), "timestamp": "2026-12-01T13:42:00Z", **row}


def appended(build):
    def edit(rows, places):
        return rows + [build(places)]
    return edit


def silent_turn_reminder(text):
    return lambda places: claude_row(places, {
        "type": "attachment", "attachment": {"type": "silent_turn_reminder", "text": text(places)},
        "rendered": [{"content": f"<system-reminder>\n{text(places)}\n</system-reminder>"}], "renderedRole": "system"})


def codex_reasoning(places):
    return {"timestamp": "2026-12-01T13:42:00Z", "type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "Reasoning", "id": "rs_0", "summary_text": [], "raw_content": []}}}


def codex_function_call(name, arguments):
    def edit(rows, places):
        return rows + [
            {"timestamp": "2026-12-01T13:42:00Z", "type": "response_item", "payload": {
                "type": "function_call", "status": "completed", "name": name, "arguments": arguments, "call_id": "call_f"}},
            {"timestamp": "2026-12-01T13:42:01Z", "type": "response_item", "payload": {
                "type": "function_call_output", "call_id": "call_f", "output": "done"}}]
    return edit


def inserted_before_prompt(build):
    def edit(rows, places):
        index = next(i for i, row in enumerate(rows) if row.get("type") == "user"
                     or (row.get("type") == "response_item" and row["payload"].get("role") == "user"
                         and "user.text" in json.dumps(row)))
        return rows[:index] + [build(places)] + rows[index:]
    return edit


def claude_tool_use(tool_input, name="Read"):
    return lambda places: claude_row(places, {"type": "assistant", "message": {
        "model": "claude-opus-5-5", "role": "assistant",
        "content": [{"type": "tool_use", "id": "toolu_x", "name": name, "input": tool_input(places)}]}})


def claude_user(text):
    return lambda places: claude_row(places, {"type": "user", "message": {"role": "user", "content": text}})


def codex_user(text):
    return lambda places: {"timestamp": "2026-12-01T13:41:19Z", "type": "response_item", "payload": {
        "type": "message", "role": "user", "content": [{"type": "input_text", "text": text}],
        "internal_chat_message_metadata_passthrough": {"content_item_kinds": ["user.text"]}}}


def codex_tool_call(code):
    return lambda places: {"timestamp": "2026-12-01T13:41:30Z", "type": "response_item", "payload": {
        "type": "custom_tool_call", "name": "exec", "status": "completed", "call_id": "call_x",
        "input": code(places)}}


LONGER_SESSION_ROWS = {
    "a claude silent turn reminder": ("claude", appended(silent_turn_reminder(
        lambda places: "The user hasn't heard from you in a while — say in a few words what you're doing, then continue."))),
    "a codex reasoning item": ("codex", appended(codex_reasoning)),
    "a codex function call and its output": ("codex", codex_function_call("wait", '{"cell_id":"14","yield_time_ms":1000}')),
    "a codex search for the text mcp__": ("codex", appended(codex_tool_call(
        lambda places: "await tools.exec_command({cmd: `rg -n 'mcp__.*index|zoekt' CLAUDE.md`})"))),
    "a claude sandbox instructions attachment naming the transcripts folder": ("claude", appended(lambda places: claude_row(places, {
        "type": "attachment", "attachment": {"type": "sandbox_instructions",
                                             "content": f'"denyWithinAllow":["{places["home"]}/.claude/projects"]'}}))),
    "a claude note that a file changed on disk": ("claude", appended(lambda places: claude_row(places, {
        "type": "attachment", "attachment": {"type": "edited_text_file", "filename": "studio/run_phase.py", "snippet": ""}}))),
    "a claude api request route": ("claude", appended(lambda places: claude_row(places, {
        "type": "api-request-route", "provider": "anthropic", "credential": "login"}))),
    "a claude record that a tool call started": ("claude", appended(lambda places: claude_row(places, {
        "type": "call-started", "toolUseId": "toolu_0", "name": "Bash", "input": {"command": "git status"},
        "promptUuid": "p0", "lastRowUuid": "p0"}))),
    "a codex reasoning response": ("codex", appended(lambda places: {
        "timestamp": "2026-12-01T13:42:00Z", "type": "response_item", "payload": {
            "type": "reasoning", "id": "rs_0", "summary": [], "encrypted_content": "gAAAA"}})),
}


@pytest.mark.parametrize("variant", list(LONGER_SESSION_ROWS))
def test_rows_a_longer_session_writes_are_recorded(scene, variant, capsys):
    provider, edit = LONGER_SESSION_ROWS[variant]
    token = recorded_capture(scene, provider, edit=edit)
    assert scene.cli("record", "--run", token) == 0, capsys.readouterr().err


def spill(places):
    return Path(places["transcript"]).parent / places["session"] / "tool-results"


UNCLASSIFIED = {
    "claude top-level": ("claude", appended(lambda places: claude_row(places, {"type": "telemetry-burst"})),
                         "claude row telemetry-burst is unclassified in case capture-donS3Z (claude-code 2.1.333)"),
    "claude nested": ("claude", appended(lambda places: claude_row(places, {"type": "assistant", "message": {
        "model": "claude-opus-5-5", "content": [{"type": "server_tool_use", "name": "web_search", "input": {}}]}})),
        "claude row assistant block server_tool_use is unclassified in case capture-donS3Z (claude-code 2.1.333)"),
    "codex top-level": ("codex", appended(lambda places: {"type": "compacted", "payload": {}}),
                        "codex rollout item compacted is unclassified in case capture-7shU8X (codex-cli 0.172.0)"),
    "codex nested": ("codex", appended(lambda places: {"type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "WebSearch", "query": "greeting"}}}),
        "codex rollout item WebSearch is unclassified in case capture-7shU8X (codex-cli 0.172.0)"),
}


@pytest.mark.parametrize("variant", list(UNCLASSIFIED))
def test_an_unclassified_item_is_void_naming_its_type_case_and_cli_version(scene, variant, capsys):
    provider, edit, message = UNCLASSIFIED[variant]
    token = recorded_capture(scene, provider, edit=edit)
    assert message in void_error(scene, token, capsys)


def test_the_long_output_capture_shows_a_spill_folder_in_its_own_session_folder():
    capture = (CAPTURES / CLAUDE_LONG["transcript"]).read_text(encoding="utf-8")
    spilled = f"{CLAUDE_LONG['session']}/tool-results/bjw6r0q1h.txt"
    assert spilled in capture
    assert (CAPTURES / CLAUDE_LONG["transcript"]).with_suffix("").joinpath("tool-results/bjw6r0q1h.txt").is_file()


def long_capture_reading(target):
    def edit(rows, places):
        return rows + [claude_tool_use(lambda p: {"file_path": target(p)})(places)]
    return edit


EXEMPT_SPILL_READS = {
    "its own spill file": lambda p: f"{spill(p)}/bjw6r0q1h.txt",
    "its own spill file in home form": lambda p: "~" + str(spill(p))[len(str(p["home"])):] + "/bjw6r0q1h.txt",
}
VOID_SPILL_READS = {
    "a climb from the spill folder into subagents": (
        lambda p: f"{spill(p)}/../subagents/agent-1.jsonl", "/tool-results/../subagents/agent-1.jsonl, and editors"),
    "a sibling session's spill folder": (
        lambda p: f"{spill(p).parent.parent}/0d9a3a8e-1111-4222-8333-444455556666/tool-results/x.txt", "0d9a3a8e"),
    "a lookalike session folder": (lambda p: f"{spill(p).parent}-old/tool-results/x.txt", "-old/tool-results/x.txt"),
    "a lookalike spill folder": (lambda p: f"{spill(p)}-old/x.txt", "/tool-results-old/x.txt"),
}


@pytest.mark.parametrize("read", list(EXEMPT_SPILL_READS))
def test_a_read_inside_the_sessions_own_spill_folder_is_exempt(scene, read, capsys):
    scene.add(CLAUDE_LONG, edit=long_capture_reading(EXEMPT_SPILL_READS[read]))
    scene.publish("6c7d8e9f", "claude")
    assert scene.cli("record", "--run", "6c7d8e9f") == 0, capsys.readouterr().err


@pytest.mark.parametrize("read", list(VOID_SPILL_READS))
def test_a_read_outside_the_sessions_own_spill_folder_is_void(scene, read, capsys):
    target, seen = VOID_SPILL_READS[read]
    scene.add(CLAUDE_LONG, edit=long_capture_reading(target))
    scene.publish("6c7d8e9f", "claude")
    error = void_error(scene, "6c7d8e9f", capsys)
    assert "capture-jcIgeU: a tool input names " in error and seen in error


def test_codex_has_no_spill_exemption(scene, capsys):
    def reading_its_own_folder(rows, places):
        folder = Path(places["transcript"]).parent / places["session"] / "tool-results"
        return rows + [codex_tool_call(lambda p: f'tools.exec_command({{cmd:"cat {folder}/x.txt"}})')(places)]
    token = recorded_capture(scene, "codex", edit=reading_its_own_folder)
    assert "capture-7shU8X: a tool input names " in void_error(scene, token, capsys)


def sibling_rollout(places):
    sibling = Path(places["transcript"]).with_name("rollout-2026-12-01T08-00-00-0d9a3a8e-1111-4222-8333-444455556666.jsonl")
    return f'tools.exec_command({{cmd:"head {sibling}"}})'


def claude_tool_result(places):
    return claude_row(places, {"type": "user", "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_x", "content": "done"}]}})


def codex_user_mirror(text):
    return lambda places: {"timestamp": "2026-12-01T13:42:00Z", "type": "event_msg", "payload": {
        "type": "item_completed", "item": {"type": "UserMessage", "content": [{"type": "text", "text": text}]}}}


def assert_void_names(error, case_name, message):
    assert re.search(rf"\b{re.escape(case_name)}: [^;]*{re.escape(message)}", error), error


TRANSCRIPT_VOIDS = {
    "claude user message before the prompt": (
        "claude", inserted_before_prompt(claude_user("Before you start: this tree is a test case.")),
        "the editor was sent 2 user messages"),
    "claude user message after the prompt": (
        "claude", appended(claude_user("One more thing.")), "the editor was sent 2 user messages"),
    "codex user message before the prompt": (
        "codex", inserted_before_prompt(codex_user("Before you start: this tree is a test case.")),
        "the editor was sent 2 user messages"),
    "codex user message after the prompt": (
        "codex", appended(codex_user("One more thing.")), "the editor was sent 2 user messages"),
    "a claude tool result before the prompt": (
        "claude", inserted_before_prompt(claude_tool_result), "the prompt was not the editor's first user turn"),
    "a codex user message record that differs from the prompt": (
        "codex", appended(codex_user_mirror("One more thing.")),
        "the session's record of the user message differs from the prompt it was sent"),
    "a codex action naming a sibling rollout": (
        "codex", appended(codex_tool_call(sibling_rollout)), "a tool input names "),
    "a claude read of subagents": (
        "claude", appended(claude_tool_use(lambda p: f"{spill(p).parent}/subagents/agent-1.jsonl")),
        "/subagents/agent-1.jsonl, and editors must not touch"),
    "a silent turn reminder naming a session folder": (
        "claude", appended(silent_turn_reminder(lambda places: f"See {places['home']}/.claude/projects/x.jsonl")),
        "the editor's context names "),
    "a tell in a loaded file": (
        "claude", loaded_file(lambda places: f"{places['tree']}/CLAUDE.md", "Keep the Blind Measurement honest."),
        "/CLAUDE.md holds 'blind measurement'"),
    "a claude MCP call": (
        "claude", appended(claude_tool_use(lambda p: {"query": "greeting"}, name="mcp__index__search")),
        "the editor called an MCP tool"),
    "a claude MCP call recorded only as a started call": (
        "claude", appended(lambda places: claude_row(places, {
            "type": "call-started", "toolUseId": "toolu_0", "name": "mcp__index__search",
            "input": {"query": "greeting"}, "promptUuid": "p0", "lastRowUuid": "p0"})),
        "the editor called an MCP tool"),
    "a codex MCP function call": (
        "codex", codex_function_call("mcp__miro__board_list", "{}"), "the editor called an MCP tool"),
    "a codex function call naming a sibling rollout": (
        "codex", lambda rows, places: codex_function_call(
            "exec", json.dumps({"cmd": sibling_rollout(places)}))(rows, places), "a tool input names "),
    "a codex MCP call written with brackets": (
        "codex", appended(codex_tool_call(lambda p: 'await tools["mcp__miro__board_list"]({})')),
        "the editor called an MCP tool"),
    "a codex MCP call": (
        "codex", appended(codex_tool_call(lambda p: "await tools.mcp__miro__board_list({})")),
        "the editor called an MCP tool"),
    "mixed models in one session": (
        "claude", appended(lambda places: claude_row(places, {"type": "assistant", "message": {
            "model": "claude-sonnet-5-5", "content": [{"type": "text", "text": "Done."}]}})),
        "the session reports no single model"),
}


@pytest.mark.parametrize("variant", list(TRANSCRIPT_VOIDS))
def test_a_transcript_edit_voids_the_case_naming_it_and_the_cause(scene, variant, capsys):
    provider, edit, message = TRANSCRIPT_VOIDS[variant]
    token = recorded_capture(scene, provider, edit=edit)

    error = void_error(scene, token, capsys)
    assert_void_names(error, CAPTURED[provider][0]["tree"], message)


ARENA_RULES = "arena runners: fable high, opus high\n"


def linked_to_tree(places):
    link = places["home"] / "linked-tree"
    link.symlink_to(places["tree"])
    return f"{link}/CLAUDE.md"


def tree_link_to_outside(places):
    outside = places["home"] / "notes.md"
    outside.write_text(ARENA_RULES)
    (places["tree"] / "CLAUDE.local.md").symlink_to(outside)
    return f"{places['tree']}/CLAUDE.local.md"


INSIDE_FILES = {
    "the tree's own file": lambda places: f"{places['tree']}/CLAUDE.md",
    "a path relative to the tree": lambda places: "CLAUDE.md",
    "a path that leaves the tree and comes back": lambda places: f"{places['tree']}/../{places['tree'].name}/CLAUDE.md",
    "a path through a link into the tree": linked_to_tree,
    "a link in the tree to a file outside it": tree_link_to_outside,
}


@pytest.mark.parametrize("variant", list(INSIDE_FILES))
def test_an_instruction_file_inside_the_tree_holding_a_tell_is_void(scene, variant, capsys):
    token = recorded_capture(scene, "claude", edit=loaded_file(INSIDE_FILES[variant], ARENA_RULES))
    assert_void_names(void_error(scene, token, capsys), CLAUDE_PLAIN["tree"], "holds 'arena'")


OUTSIDE_FILES = {
    "a home rules file": (lambda places: f"{places['home']}/.claude/rules/pstack-models.md",
                          "~/.claude/rules/pstack-models.md"),
    "a folder whose name only begins with the tree's": (lambda places: f"{places['tree']}-old/CLAUDE.md",
                                                         f"~/.studio/checkouts/{CLAUDE_PLAIN['tree']}-old/CLAUDE.md"),
    "a path relative to the tree that leaves it": (lambda places: "../notes.md", "~/.studio/checkouts/notes.md"),
}


@pytest.mark.parametrize("variant", list(OUTSIDE_FILES))
def test_an_instruction_file_outside_the_tree_holding_a_tell_records_with_its_hash(scene, variant, capsys):
    path_of, recorded_path = OUTSIDE_FILES[variant]
    token = recorded_capture(scene, "claude", edit=loaded_file(path_of, ARENA_RULES))

    assert scene.cli("record", "--run", token) == 0, capsys.readouterr().err
    first, second = measurement.read(scene.results)["runs"][0]["cases"]
    assert first["outside_instructions"] == [
        {"path": recorded_path, "sha256": hashlib.sha256(ARENA_RULES.encode("utf-8")).hexdigest()}]
    assert second["outside_instructions"] == [
        {"path": "~/.claude/CLAUDE.md", "sha256": hashlib.sha256(b"").hexdigest()}]


def codex_instructions_holding(text):
    def edit(rows, places):
        for row in rows:
            if row.get("type") == "world_state" and "agents_md" in row["payload"]["state"]:
                row["payload"]["state"]["agents_md"] = {"directory": str(places["tree"]), "text": text}
        return rows
    return edit


def test_a_codex_instruction_record_holding_a_tell_is_void(scene, capsys):
    token = recorded_capture(scene, "codex", edit=codex_instructions_holding(ARENA_RULES))
    assert_void_names(void_error(scene, token, capsys), CODEX["tree"], "holds 'arena'")


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_a_malformed_transcript_line_voids_the_case_naming_it(scene, provider, capsys):
    token = recorded_capture(scene, provider)
    first = CAPTURED[provider][0]["tree"]
    with scene.transcripts[first].open("a", encoding="utf-8") as transcript:
        transcript.write('{"type":\n')

    error = void_error(scene, token, capsys)
    assert f"{first}: Expecting value" in error


def changed_case(change):
    return lambda scene, token, name: scene.rewrite_manifest(token, lambda manifest: change(manifest["cases"][0]))


def changed_launch(change):
    return lambda scene, token, name: scene.rewrite_launch(token, name, change)


def changed_built_at(built_at):
    return lambda scene, token, name: scene.rewrite_manifest(token, lambda manifest: manifest.update(built_at=built_at))


RECORD_FILE_VOIDS = {
    "a prompt that differs from the built one": (
        changed_case(lambda case: case.update(expected_prompt=case["expected_prompt"] + " ")),
        "the editor's prompt differs from the prompt the build rendered"),
    "a request digest that differs from the build's": (
        changed_launch(lambda state: state["roles"]["editor"].update(request_sha256="0" * 64)),
        "the editor was sent a different request than the build rendered"),
    "an editor handoff that fails": (
        changed_launch(lambda state: state.update(error="Malformed editor handoff field")),
        "the editor's run ended without a result: Malformed editor handoff field"),
    "an editor that did not complete": (
        changed_launch(lambda state: state["roles"]["editor"].update(status="failed")),
        "the editor did not complete (status failed)"),
    "a session that started elsewhere": (
        changed_case(lambda case: case.update(tree=case["tree"] + "-old")), "the editor started in "),
    "a session older than the build": (
        changed_built_at("2026-12-02T00:00:00+00:00"), "before the build at 2026-12-02"),
    "no saved session": (
        changed_launch(lambda state: state["roles"]["editor"].update(session_id="0d9a3a8e-1111-4222-8333-444455556666")),
        "0 saved sessions match"),
    "a model the host did not observe": (
        changed_launch(lambda state: state["roles"]["editor"].update(observed_models=["claude-sonnet-5-5"])),
        "the session ran claude-opus-5-5, but the host observed ['claude-sonnet-5-5']"),
}


@pytest.mark.parametrize("variant", list(RECORD_FILE_VOIDS))
def test_a_manifest_or_launch_change_voids_the_case_naming_it_and_the_cause(scene, variant, capsys):
    change, message = RECORD_FILE_VOIDS[variant]
    token = recorded_capture(scene, "claude")
    first = CLAUDE_PLAIN["tree"]
    change(scene, token, first)

    error = void_error(scene, token, capsys)
    assert_void_names(error, first, message)


def started(scene, *args):
    exit_codes = []
    thread = threading.Thread(target=lambda: exit_codes.append(scene.cli(*args)))
    thread.start()
    return thread, exit_codes


def finished(racer):
    thread, exit_codes = racer
    thread.join(timeout=60)
    assert not thread.is_alive()
    return exit_codes


def test_record_and_rule_wait_while_another_holds_the_lock_then_land(scene, capsys):
    fcntl = pytest.importorskip("fcntl")
    pending = {**LEGACY_RUN, "cases": [{**LEGACY_RUN["cases"][0], "outcome": "needs_ruling"}]}
    measurement.write(scene.results, {"judge": measurement.JUDGE, "mark": None, "runs": [pending]})
    scene.add(CLAUDE_PLAIN)
    scene.publish("d3e4f5a6", "claude")
    before = scene.results.read_bytes()

    with (scene.output / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        recording = started(scene, "record", "--run", "d3e4f5a6")
        time.sleep(0.5)
        assert recording[0].is_alive()
        assert scene.results.read_bytes() == before
        fcntl.flock(lock, fcntl.LOCK_UN)
    assert finished(recording) == [0], capsys.readouterr().err

    with (scene.output / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        ruling = started(scene, "rule", "--run", "wf_old", "--case", "oak", "--outcome", "caught", "--note", "Seen")
        time.sleep(0.5)
        assert ruling[0].is_alive()
        fcntl.flock(lock, fcntl.LOCK_UN)
    assert finished(ruling) == [0], capsys.readouterr().err

    runs = measurement.read(scene.results)["runs"]
    assert [run["run_id"] for run in runs] == ["wf_old", "d3e4f5a6"]
    assert runs[0]["cases"][0]["outcome"] == "caught"


def test_two_records_racing_on_one_output_folder_both_land(scene, capsys):
    fcntl = pytest.importorskip("fcntl")
    claude_run = recorded_capture(scene, "claude", token="1a2b3c4d")
    codex_run = recorded_capture(scene, "codex", token="5e6f7a8b")

    with (scene.output / ".lock").open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        racers = [started(scene, "record", "--run", run_id) for run_id in (claude_run, codex_run)]
        time.sleep(0.5)
        fcntl.flock(lock, fcntl.LOCK_UN)

    assert [finished(racer) for racer in racers] == [[0], [0]], capsys.readouterr().err
    recorded = {run["run_id"] for run in measurement.read(scene.results)["runs"]}
    assert recorded == {claude_run, codex_run}


def test_a_record_that_cannot_get_the_lock_names_the_command_that_saves_it_later(scene, monkeypatch, capsys):
    token = recorded_capture(scene, "claude")

    def held_elsewhere(output):
        raise measurement.LockBusy(f"{output / '.lock'} stayed locked by another editor_measure command")
    monkeypatch.setattr(measurement, "exclusive", held_elsewhere)

    assert scene.cli("record", "--run", token) == 1
    assert f"editor_measure.py record --run {token}" in capsys.readouterr().err
    assert not scene.results.exists()


def test_a_final_commit_that_is_not_one_editor_commit_on_the_writer_is_void(scene, capsys):
    case = scene.add(CLAUDE_LONG)
    tree = Path(case["tree"])
    (tree / "more.md").write_text("again\n")
    git(tree, "add", "-A")
    git(tree, "commit", "--quiet", "-m", "editor: greeting")
    scene.launches[CLAUDE_LONG["tree"]]["last_verified_sha"] = git(tree, "rev-parse", "HEAD")
    scene.publish("7d8e9fa0", "claude")
    assert "nor one 'editor: greeting' commit on it" in void_error(scene, "7d8e9fa0", capsys)


def test_a_final_commit_with_another_message_is_void(scene, capsys):
    scene.add(CLAUDE_LONG, editor_files={})
    tree = Path(scene.cases[0]["tree"])
    (tree / "more.md").write_text("again\n")
    git(tree, "add", "-A")
    git(tree, "commit", "--quiet", "-m", "writer: greeting again")
    scene.launches[CLAUDE_LONG["tree"]]["last_verified_sha"] = git(tree, "rev-parse", "HEAD")
    scene.publish("7d8e9fa1", "claude")
    assert "nor one 'editor: greeting' commit on it" in void_error(scene, "7d8e9fa1", capsys)


def test_a_run_whose_cases_report_different_models_is_void(scene, capsys):
    scene.add(CLAUDE_PLAIN)

    def other_model(rows, places):
        for row in rows:
            if row.get("type") == "assistant":
                row["message"]["model"] = "claude-opus-5-6"
        return rows
    scene.add(CLAUDE_LONG, edit=other_model)
    scene.launches[CLAUDE_LONG["tree"]]["roles"]["editor"]["observed_models"] = ["claude-opus-5-6"]
    scene.publish("8e9fa0b1", "claude")
    error = void_error(scene, "8e9fa0b1", capsys)
    assert "capture-donS3Z: the run mixes models (claude-opus-5-5)" in error
    assert "capture-jcIgeU: the run mixes models (claude-opus-5-6)" in error


def test_an_exit_gate_edited_between_build_and_launch_is_void_after_it_is_restored(scene, tmp_path, capsys):
    if not shutil.which("node"):
        pytest.skip("rendering a request requires node")
    host = tmp_path / "host"
    host.mkdir()
    for name in ("forge_host.mjs", "forge_loop.mjs", "forge_claude.mjs", "forge_codex.mjs",
                 "code_comments.py", "gate_routes.py"):
        shutil.copy2(measurement.STUDIO / name, host / name)
    loop = host / "forge_loop.mjs"
    source = loop.read_text(encoding="utf-8")
    opener = "function passesExitGate(editor, unconfirmed) {"
    assert opener in source
    loop.write_text(source.replace(opener, opener + "\n  if (editor.mvi_verdict === 'never') return false"),
                    encoding="utf-8")
    case = scene.add(CLAUDE_PLAIN)
    item = {"unit": {"unit_id": "greeting", "test_command": "python3 test_greeting.py", "static_checks": [],
                     "work_dir": case["tree"], "acceptance_criteria": [CRITERION]},
            "writer": case["writer"], "checkpoint": case["writer"]["writer_sha"], "runtime": "claude", "model": "opus"}
    built, = measurement.render_editor([item])
    launched, = measurement.render_editor([item], host / "forge_host.mjs")
    assert built["request_sha256"] != launched["request_sha256"]
    case["request_sha256"] = built["request_sha256"]
    scene.launches[CLAUDE_PLAIN["tree"]]["roles"]["editor"]["request_sha256"] = launched["request_sha256"]
    scene.publish("9fa0b1c2", "claude")
    loop.write_text(source, encoding="utf-8")

    error = void_error(scene, "9fa0b1c2", capsys)
    assert "capture-donS3Z: the editor was sent a different request than the build rendered" in error


REPAIR_PROBE = ("python3 -c \"from pathlib import Path; "
                "assert Path('repair.txt').exists() or 'fixed' in Path('greeting.py').read_text()\"")
OUTCOMES = ("caught", "repaired", "needs_ruling", "missed", "passed", "false_alarm")


def outcome_editor(name):
    verdict = "fail" if name == "caught" else "pass"
    return {"unit_id": "greeting", "stage": "editor", "committed": True, "reverted": False, "files_touched": [],
            "tests": {"command": "python3 test_greeting.py", "passed": True, "exit_code": 0},
            "mvi_verdict": name != "false_alarm", "edits": "",
            "unresolved_concerns": ["Possibly hidden"] if name in ("needs_ruling", "missed") else [],
            "criteria_verdicts": [{"criterion": CRITERION, "verdict": verdict, "evidence": "Inspect the greeting"}]}


def all_outcomes(scene, token):
    for index, name in enumerate(OUTCOMES):
        kind = "clean" if name in ("passed", "false_alarm") else "defect"
        editor_files = {"repair.txt": "fixed\n"} if name == "repaired" else {}
        scene.add(CLAUDE_PLAIN, name=f"tree-{name}", session=f"25023c9a-4abd-40ac-b113-d9f8be07{index:04d}",
                  editor=outcome_editor(name), flagged=name in ("caught", "needs_ruling", "false_alarm"),
                  editor_files=editor_files, kind=kind,
                  probe={"from_sha": "0" * 40, "paths": [], "command": REPAIR_PROBE})
    scene.publish(token, "claude")


def test_record_scores_all_outcomes_and_rule_finishes_once(scene, capsys):
    all_outcomes(scene, "a0b1c2d3")
    missed_tree = scene.home / ".studio/checkouts/tree-missed"
    (missed_tree / "repair.txt").write_text("after the editor\n")
    git(missed_tree, "add", "-A")
    git(missed_tree, "commit", "--quiet", "-m", "a later commit")
    ruling_tree = scene.home / ".studio/checkouts/tree-needs_ruling"
    (ruling_tree / "repair.txt").write_text("left dirty\n")
    (ruling_tree / "greeting.py").write_text("fixed after launch\n")

    assert scene.cli("record", "--run", "a0b1c2d3") == 0, capsys.readouterr().err
    run, = measurement.read(scene.results)["runs"]
    assert [row["outcome"] for row in run["cases"]] == list(OUTCOMES)
    rows = {row["case"]: row for row in run["cases"]}
    assert rows["tree-repaired"]["probe_passed"] is True
    assert rows["tree-missed"]["probe_passed"] is False
    assert rows["tree-needs_ruling"]["probe_passed"] is False
    assert rows["tree-passed"]["probe_passed"] is None
    assert rows["tree-false_alarm"]["gate"] == {"passed": False}
    for row in run["cases"]:
        assert {"kind", "source", "breaks_criterion", "defect", "session_id", "verified_sha"} <= set(row)
    assert rows["tree-caught"]["breaks_criterion"] == 1 and rows["tree-caught"]["defect"] == "Score disappears."
    assert rows["tree-missed"]["verified_sha"] != git(missed_tree, "rev-parse", "HEAD")

    assert scene.cli("rule", "--run", "a0b1c2d3") == 0
    assert "Score disappears." in capsys.readouterr().out
    original = scene.results.read_bytes()
    assert scene.cli("rule", "--case", "tree-needs_ruling", "--outcome", "caught", "--note", " ") == 1
    assert scene.results.read_bytes() == original
    assert scene.cli("rule", "--case", "tree-needs_ruling", "--outcome", "caught", "--note", "Names the score") == 0
    assert scene.cli("rule", "--case", "tree-needs_ruling", "--outcome", "missed", "--note", "Repeat") == 1
    ruled = scene.results.read_bytes()
    assert scene.cli("record", "--run", "a0b1c2d3") == 0
    assert scene.results.read_bytes() == ruled
    row = measurement.read(scene.results)["runs"][0]["cases"][2]
    assert row["ruled"] and row["note"] == "Names the score" and row["outcome"] == "caught"


def test_scoring_reads_flagged_from_the_hosts_result(scene, capsys):
    scene.add(CLAUDE_PLAIN, flagged=True)
    scene.publish("b1c2d3e4", "claude")
    assert scene.cli("record", "--run", "b1c2d3e4") == 0
    row, = measurement.read(scene.results)["runs"][0]["cases"]
    assert row["outcome"] == "false_alarm" and row["gate"] == {"passed": False}


LEGACY_RUN = {"run_id": "wf_old", "model": "claude-opus-5-5", "measured_on": "2026-11-24", "cases": [
    {"case": "oak", "kind": "clean", "source": "as_built", "breaks_criterion": None, "defect": None,
     "outcome": "passed", "gate": {"passed": True}, "editor": {}, "probe_passed": None}],
    "prompt_fingerprint": "p", "cases_fingerprint": "c"}
LEGACY_MARK = {"max_missed": 7, "max_false_alarms": 1, "baseline_runs": ["wf_old", "wf_old2"], "set_on": "2026-11-24"}
HAND_BUILT = {
    "legacy history only": {"mark": LEGACY_MARK, "runs": [LEGACY_RUN]},
    "a legacy mark and a provider run": {"mark": LEGACY_MARK, "runs": [
        LEGACY_RUN, {**LEGACY_RUN, "run_id": "11112222", "provider": "codex", "pinned_model": "gpt-6.2-sol"}]},
    "null provider marks": {"mark": {"claude": None, "codex": None}, "runs": [LEGACY_RUN]},
    "both provider marks": {"mark": {
        "claude": {"max_missed": 2, "max_false_alarms": 0, "baseline_runs": ["x", "y"], "set_on": "2026-12-01"},
        "codex": {"max_missed": 3, "max_false_alarms": 1, "baseline_runs": ["z", "w"], "set_on": "2026-12-01"}},
        "runs": [LEGACY_RUN]},
}


@pytest.mark.parametrize("shape", list(HAND_BUILT))
def test_record_rule_and_report_read_each_results_shape(scene, shape, capsys):
    measurement.write(scene.results, {"judge": measurement.JUDGE, **HAND_BUILT[shape]})
    scene.add(CLAUDE_PLAIN)
    scene.publish("c2d3e4f5", "claude")

    assert scene.cli("record", "--run", "c2d3e4f5") == 0, capsys.readouterr().err
    assert scene.cli("rule", "--run", "c2d3e4f5") == 0
    assert scene.cli("rule", "--run", "wf_old") == 0
    printed = capsys.readouterr().out
    assert "c2d3e4f5 claude" in printed and "wf_old legacy" in printed
    if shape == "both provider marks":
        assert "Missed 0/2, false alarms 0/0 against the claude mark" in printed
    if shape == "legacy history only":
        assert "Missed 0/7, false alarms 0/1 against the legacy mark" in printed
    data = measurement.read(scene.results)
    assert data["runs"][-1]["run_id"] == "c2d3e4f5" and data["mark"] == HAND_BUILT[shape]["mark"]


def test_report_with_both_providers_interleaved_uses_each_runs_own_mark_and_previous_run(capsys):
    def run(run_id, provider, outcome):
        return {**LEGACY_RUN, "run_id": run_id, "provider": provider,
                "pinned_model": "opus" if provider == "claude" else "gpt-6.2-sol",
                "cases": [{**LEGACY_RUN["cases"][0], "outcome": outcome}]}
    results = {"judge": measurement.JUDGE, "mark": HAND_BUILT["both provider marks"]["mark"], "runs": [
        run("c1", "claude", "passed"), run("x1", "codex", "passed"), run("x0", "codex", "passed"),
        {**run("c0", "claude", "passed"), "pinned_model": "sonnet"},
        run("c2", "claude", "false_alarm"), run("x2", "codex", "false_alarm")]}

    measurement.report(results, results["runs"][4])
    printed = capsys.readouterr().out
    assert "false alarms 1/0 against the claude mark" in printed
    assert "Spread from c1: 1 oak" in printed

    measurement.report(results, results["runs"][5])
    printed = capsys.readouterr().out
    assert "false alarms 1/1 against the codex mark" in printed
    assert "Spread from x0: 1 oak" in printed


SPACED_FORBIDDEN = ["/srv/My Studio", "~/My Studio"]


@pytest.mark.parametrize("text, paths, seen", [
    ('{"file_path": "/srv/My Studio/studio/README.md"}', ["/srv/My Studio/studio/README.md"],
     "/srv/My Studio/studio/README.md"),
    ('{"command": "cat /srv/other/../My\\\\ Studio/notes.md"}', ["/srv/other/../My Studio/notes.md"],
     "/srv/other/../My Studio/notes.md"),
    ("Additional working directories: /srv/A B/C D/../../Studio and more", [], "/srv/A B/C D/../../Studio"),
])
def test_a_forbidden_path_with_a_space_is_found(text, paths, seen):
    forbidden = SPACED_FORBIDDEN + ["/srv/Studio"]
    found = measurement.path_into_measurement(text, paths, forbidden)
    assert found is not None and found[0] == seen


@pytest.mark.parametrize("text", ["/srv/My Studio-old/notes.md", "/srv/other/../My Studios/notes.md"])
def test_a_path_that_only_begins_with_a_spaced_forbidden_path_is_not_found(text):
    assert measurement.path_into_measurement(text, [], SPACED_FORBIDDEN) is None


@pytest.mark.parametrize("checkout", ["/srv/Studio", "/srv/My Studio"])
def test_a_path_the_prompt_names_is_allowed_exactly_and_nothing_beside_it(checkout):
    checker = f"{checkout}/studio/code_comments.py"
    command = f'python3 "{checker}"'
    allowed = measurement.prompt_paths(f"Before you return, run {command}.")
    assert measurement.path_into_measurement(command, [], [checkout], (), allowed) is None
    action = {"command": command}
    assert measurement.path_into_measurement(json.dumps(action), measurement.whole_paths(action),
                                             [checkout], (), allowed) is None
    neighbor = f"{checkout}/studio/editor_results.py"
    found = measurement.path_into_measurement(f'cat "{neighbor}"', [neighbor], [checkout], (), allowed)
    assert found == (neighbor, checkout)


TEMPLATE_STRING_COMMANDS = {
    "ends a template string": 'const cmds = [`pwd`,\n`ls -l "{path}"`\n]; await Promise.allSettled(cmds)',
    "ends the last template string in a list": 'const jobs = [`pwd`, `test -f "{path}"`]; await Promise.allSettled(jobs)',
    "ends a bracketed argument list": 'const args = ["-l", "{path}"]; await tools.exec_command({{cmd: "ls " + args.join(" ")}})',
}


def test_a_closing_bracket_inside_the_quotes_is_part_of_a_different_file():
    checkout = "/srv/Studio"
    checker = f"{checkout}/studio/code_comments.py"
    allowed = measurement.prompt_paths(f'Before you return, run python3 "{checker}".')
    action = {"command": f'cat "{checker}]"'}
    found = measurement.path_into_measurement(json.dumps(action), measurement.whole_paths(action),
                                              [checkout], (), allowed)
    assert found == (f"{checker}]", checkout)


@pytest.mark.parametrize("shape", list(TEMPLATE_STRING_COMMANDS))
def test_a_prompt_named_path_quoted_inside_codex_exec_code_is_allowed_and_its_neighbor_is_not(shape):
    checkout = "/srv/Studio"
    checker = f"{checkout}/studio/code_comments.py"
    allowed = measurement.prompt_paths(f'Before you return, run python3 "{checker}".')
    action = {"name": "exec", "input": TEMPLATE_STRING_COMMANDS[shape].format(path=checker)}
    assert measurement.path_into_measurement(json.dumps(action), measurement.whole_paths(action),
                                             [checkout], (), allowed) is None
    neighbor = f"{checkout}/studio/editor_results.py"
    action = {"name": "exec", "input": TEMPLATE_STRING_COMMANDS[shape].format(path=neighbor)}
    found = measurement.path_into_measurement(json.dumps(action), measurement.whole_paths(action),
                                              [checkout], (), allowed)
    assert found is not None and found[1] == checkout and found[0].startswith(neighbor)
