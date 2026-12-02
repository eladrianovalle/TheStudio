import shutil

import pytest

import editor_results as measurement

pytestmark = pytest.mark.skipif(not shutil.which("node"), reason="the renderer runs in node")


def test_renders_the_pinned_prompt():
    fixture = measurement.read(measurement.WORKFLOWS / "tests/fixtures/prompts-no-work-dir.json")
    rendered = measurement.node("render", [fixture])
    assert rendered["prompts"] == [fixture["editor_prompt"]]
    assert rendered["schema"]["type"] == "object" and rendered["model"] == "opus"


HOST_FILES = ("forge_host.mjs", "forge_loop.mjs", "forge_claude.mjs", "forge_codex.mjs", "code_comments.py", "gate_routes.py")
SHARED_CHANGES = [
    ("forge_loop.mjs", "if (!graded.length) return true", "if (graded.length === 0) return true"),
    ("forge_loop.mjs", "editor.mvi_verdict && !unconfirmed.length", "editor.mvi_verdict && unconfirmed.length === 0"),
]
PROVIDER_CHANGES = {
    "claude": [
        ("forge_claude.mjs", "'Read,Edit,Write,Grep,Glob,Bash,StructuredOutput'", "'Read,Edit,Write,Grep,Bash,StructuredOutput'"),
        ("forge_claude.mjs", "['git hash-object -- *', ...commands]", "['git log *', ...commands]"),
        ("forge_claude.mjs", "'acceptEdits'", "'default'"),
        ("forge_claude.mjs", "'--setting-sources', 'project,local'", "'--setting-sources', 'user,project,local'"),
    ],
    "codex": [
        ("forge_codex.mjs", "approvalPolicy: 'never'", "approvalPolicy: 'on-request'"),
        ("forge_codex.mjs", "'workspace-write'", "'danger-full-access'"),
    ],
}


def host_copy(folder):
    folder.mkdir()
    for name in HOST_FILES:
        shutil.copyfile(measurement.STUDIO / name, folder / name)
    return folder / "forge_host.mjs"


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_provider_fingerprint_moves_with_what_its_editor_receives(provider, tmp_path):
    knobs = measurement.settings()
    host = host_copy(tmp_path / "host")
    expected = measurement.provider_fingerprint(provider, knobs)
    assert measurement.provider_fingerprint(provider, knobs, host) == expected

    for file_name, old, new in [*SHARED_CHANGES, *PROVIDER_CHANGES[provider]]:
        path = host.parent / file_name
        original = path.read_text()
        assert old in original
        path.write_text(original.replace(old, new))
        assert measurement.provider_fingerprint(provider, knobs, host) != expected, (file_name, new)
        path.write_text(original)

    moved_pin = {**knobs, "editor_models": {**knobs["editor_models"], provider: "another-model"}}
    assert measurement.provider_fingerprint(provider, moved_pin) != expected
    other = "codex" if provider == "claude" else "claude"
    moved_other_pin = {**knobs, "editor_models": {**knobs["editor_models"], other: "another-model"}}
    assert measurement.provider_fingerprint(provider, moved_other_pin) == expected


def test_fingerprints_cover_each_provider_and_the_cases(tmp_path):
    knobs = measurement.settings()
    found = measurement.fingerprints(tmp_path, tmp_path, knobs)
    assert found["cases_fingerprint"] == measurement.cases_fingerprint(tmp_path, tmp_path)
    assert found["providers"] == {
        provider: {"pinned_model": pin, "prompt_fingerprint": measurement.provider_fingerprint(provider, knobs)}
        for provider, pin in knobs["editor_models"].items()
    }
