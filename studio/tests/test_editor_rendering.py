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
    ("forge_host.mjs", "'default suite'", "'the default suite'"),
    ("forge_host.mjs", "'suite ' + run.suite", "'the suite ' + run.suite"),
    ("forge_host.mjs", "run by the host outside your sandbox", "run by the host"),
    ("forge_loop.mjs", "Host evidence: for each criterion listed here", "Host evidence, for each criterion listed here"),
    ("forge_loop.mjs", "`  - frame at ${frame.elapsed_ms} ms: ${frame.path}`", "`  - frame ${frame.elapsed_ms} ms in: ${frame.path}`"),
    ("forge_loop.mjs", "`  - console log: ${capture.console_log}`", "`  - console: ${capture.console_log}`"),
    ("forge_loop.mjs", "`  - end state: ${JSON.stringify(capture.end_state).slice(0, 2000)}`",
     "`  - final state: ${JSON.stringify(capture.end_state).slice(0, 2000)}`"),
    ("forge_loop.mjs", "A pass that names no listed frame does not count.", "A pass that names no frame does not count."),
    ("forge_loop.mjs", "If you keep any edit, leave these criteria out of criteria_verdicts",
     "If you keep an edit, leave these criteria out of criteria_verdicts"),
    ("forge_loop.mjs", "if (graded.length !== 1 || capture.outcome !== 'complete') return true",
     "if (graded.length !== 1 || capture.outcome === 'failed') return true"),
    ("forge_loop.mjs", "if (!citesFrame) return true", "if (citesFrame === false) return true"),
]
PROVIDER_CHANGES = {
    "claude": [
        ("forge_claude.mjs", "'Read,Edit,Write,Grep,Glob,Bash,StructuredOutput'", "'Read,Edit,Write,Grep,Bash,StructuredOutput'"),
        ("forge_claude.mjs", "allowUnsandboxedCommands: false", "allowUnsandboxedCommands: true"),
        ("forge_claude.mjs", "'acceptEdits'", "'default'"),
        ("forge_claude.mjs", "'--setting-sources', 'project,local'", "'--setting-sources', 'user,project,local'"),
        ("forge_claude.mjs", "allow: ['Read(/' + evidenceDir + '/**)']",
         "allow: ['Read(/' + evidenceDir + '/**)', 'Write(/' + evidenceDir + '/**)']"),
    ],
    "codex": [
        ("forge_codex.mjs", "approvalPolicy: 'never'", "approvalPolicy: 'on-request'"),
        ("forge_codex.mjs", "'workspace-write'", "'danger-full-access'"),
        ("forge_codex.mjs", "network_access: true", "network_access: false"),
        ("forge_codex.mjs", "allow_local_binding: true", "allow_local_binding: false"),
    ],
}


def host_copy(folder):
    folder.mkdir()
    for name in HOST_FILES:
        shutil.copyfile(measurement.STUDIO / name, folder / name)
    return folder / "forge_host.mjs"


HOST_CHANGES = [
    pytest.param(provider, *change, id=f"{provider}: {change[2]}")
    for provider in ("claude", "codex")
    for change in [*SHARED_CHANGES, *PROVIDER_CHANGES[provider]]
]


@pytest.mark.parametrize("provider, file_name, old, new", HOST_CHANGES)
def test_the_provider_fingerprint_moves_with_each_change_to_what_its_editor_receives(
        provider, file_name, old, new, tmp_path):
    knobs = measurement.settings()
    host = host_copy(tmp_path / "host")
    before = measurement.provider_fingerprint(provider, knobs, host)
    path = host.parent / file_name
    original = path.read_text()
    assert old in original

    path.write_text(original.replace(old, new))

    assert measurement.provider_fingerprint(provider, knobs, host) != before


@pytest.mark.parametrize("provider", ["claude", "codex"])
def test_the_provider_fingerprint_matches_a_host_copy_and_moves_with_its_own_pin_only(provider, tmp_path):
    knobs = measurement.settings()
    host = host_copy(tmp_path / "host")
    expected = measurement.provider_fingerprint(provider, knobs)
    assert measurement.provider_fingerprint(provider, knobs, host) == expected

    moved_pin = {**knobs, "editor_models": {**knobs["editor_models"], provider: "another-model"}}
    assert measurement.provider_fingerprint(provider, moved_pin) != expected
    other = "codex" if provider == "claude" else "claude"
    moved_other_pin = {**knobs, "editor_models": {**knobs["editor_models"], other: "another-model"}}
    assert measurement.provider_fingerprint(provider, moved_other_pin) == expected


def test_fingerprints_cover_each_provider(tmp_path):
    knobs = measurement.settings()
    found = measurement.fingerprints(tmp_path, tmp_path, knobs)
    assert found["providers"] == {
        provider: {"pinned_model": pin, "prompt_fingerprint": measurement.provider_fingerprint(provider, knobs)}
        for provider, pin in knobs["editor_models"].items()
    }


@pytest.fixture
def case_folders(tmp_path):
    cases = tmp_path / "cases"
    patches = tmp_path / "patches"
    cases.mkdir()
    patches.mkdir()
    (cases / "oak.json").write_text('{"unit_id": "oak"}\n')
    (cases / "oak.patch").write_text("--- a/oak.py\n+++ b/oak.py\n")
    (cases / "README.md").write_text("Cases.\n")
    (patches / "oak.patch").write_text("--- a/oak.py\n+++ b/oak.py\n")
    (patches / "oak.json").write_text('{"unit_id": "oak"}\n')
    (patches / "README.md").write_text("Patches.\n")
    return cases, patches


def cases_fingerprint_after_changing(case_folders, folder, file_name):
    cases, patches = case_folders
    knobs = measurement.settings()
    before = measurement.fingerprints(cases, patches, knobs)["cases_fingerprint"]
    changed = cases.parent / folder / file_name
    changed.write_text(changed.read_text() + "changed\n")
    return before, measurement.fingerprints(cases, patches, knobs)["cases_fingerprint"]


@pytest.mark.parametrize("folder, file_name", [("cases", "oak.json"), ("patches", "oak.patch")])
def test_the_cases_fingerprint_moves_with_a_case_or_patch_file(case_folders, folder, file_name):
    before, after = cases_fingerprint_after_changing(case_folders, folder, file_name)
    assert after != before


@pytest.mark.parametrize("folder, file_name", [
    ("cases", "README.md"), ("cases", "oak.patch"), ("patches", "README.md"), ("patches", "oak.json"),
])
def test_the_cases_fingerprint_stays_when_another_file_changes(case_folders, folder, file_name):
    before, after = cases_fingerprint_after_changing(case_folders, folder, file_name)
    assert after == before
