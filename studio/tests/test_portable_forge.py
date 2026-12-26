import json
import os
import shlex
from pathlib import Path
import subprocess
import sys

import pytest

import editor_results
from pinned_engine_support import copy_engine, copy_engine_with_results
from test_engine_facts import SHEET, THREE_AT_187, fact, set_versions, sheet_text, write


STUDIO = Path(__file__).resolve().parents[1]


def command(cwd, *args, **kwargs):
    return subprocess.run(args, cwd=cwd, capture_output=True, text=True, **kwargs)


@pytest.fixture
def project(tmp_path):
    command(tmp_path, 'git', 'init', '-b', 'main', check=True)
    command(tmp_path, 'git', 'config', 'user.email', 'studio@example.test', check=True)
    command(tmp_path, 'git', 'config', 'user.name', 'Studio', check=True)
    config = tmp_path / '.studio'
    config.mkdir()
    (config / 'implementation_loop.toml').write_text('[gate]\ntest_command="true"\n')
    specs = config / 'specs'
    specs.mkdir()
    (specs / 'demo.md').write_text('---\nstatus: approved\n---\n## Build Plan\n'
                                  '### 1. `demo_unit` — Show a demo\n- [ ] Prints **demo**.\n')
    command(tmp_path, 'git', 'add', '.', check=True)
    command(tmp_path, 'git', 'commit', '-qm', 'fixture', check=True)
    return tmp_path


def cli(repo, *args, entry=None, environment=None):
    return command(repo, sys.executable, str(entry or STUDIO / 'run_phase.py'), 'forge', *args,
                   env={**{k: v for k, v in os.environ.items() if k not in {'STUDIO_ARTIFACT_ROOT', 'CODEX_THREAD_ID', 'CODEX_SESSION_ID', 'CLAUDECODE'}},
                        **(environment or {})})


@pytest.mark.parametrize('legacy_manifest', [True, False])
def test_plan_uses_target_layout_and_preserves_tree(project, legacy_manifest, unsuspended_engine):
    if legacy_manifest:
        (project / '.studio/MANIFEST.json').write_text(json.dumps({'.claude/commands/installed.md': 'hash'}))
    else:
        (project / '.studio/specs').rename(project / 'specs')
    before = sorted(project.rglob('*'))
    r = cli(project, '--spec', 'demo', '--plan', '--editor-runtime', 'claude', '--writer-model', 'w', entry=unsuspended_engine)
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    assert plan['studio_owned'] == (['.claude/commands/installed.md'] if legacy_manifest else [])
    assert plan['branch'] == 'impl/demo_unit'
    assert plan['acceptance_criteria'] == ['Prints **demo**.']
    assert plan['roles'] == {'writer': {'runtime': 'codex', 'model': 'w'}, 'editor': {'runtime': 'claude', 'model': 'opus'}}
    assert sorted(project.rglob('*')) == before
    assert command(project, 'git', 'branch', '--show-current').stdout.strip() == 'main'


@pytest.mark.parametrize('spelling', ['demo', 'demo.md'])
@pytest.mark.parametrize('layout', ['top-level specs', 'specs under .studio'])
def test_a_slug_resolves_from_whichever_specs_folder_holds_it(project, layout, spelling):
    if layout == 'top-level specs':
        (project / '.studio/specs').rename(project / 'specs')
    r = cli(project, '--spec', spelling, '--plan')
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['acceptance_criteria'] == ['Prints **demo**.']


@pytest.mark.parametrize('spelling', ['demo', 'demo.md'])
def test_a_slug_found_in_both_specs_folders_is_refused(project, spelling):
    (project / 'specs').mkdir()
    (project / 'specs/demo.md').write_text((project / '.studio/specs/demo.md').read_text())
    r = cli(project, '--spec', spelling, '--plan')
    assert r.returncode
    assert 'ambiguous spec' in r.stderr
    assert '.studio/specs/demo.md' in r.stderr and ' specs/demo.md' in r.stderr


def config_digest(project):
    import hashlib
    return hashlib.sha256((project / '.studio/implementation_loop.toml').read_bytes()).hexdigest()


@pytest.mark.parametrize('configured', ['', 'test_command = ""\n', 'test_command = "  "\n'])
def test_the_test_fallback_supplies_a_test_command_the_config_leaves_blank(project, configured):
    (project / '.studio/implementation_loop.toml').write_text(f'[gate]\n{configured}require_mutation_check = false\n')
    r = cli(project, '--spec', 'demo', '--test', 'make quick', '--plan')
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    assert plan['test_command'] == 'make quick'
    assert plan['gate'] == {'test_command': 'make quick', 'suites': {},
                            'gate_config': '.studio/implementation_loop.toml',
                            'gate_config_sha256': config_digest(project)}


def test_the_configured_test_command_freezes_into_the_gate_and_test_only_shapes_the_in_loop_run(project):
    declare_web_suite(project, 'npm --prefix web run check')
    r = cli(project, '--spec', 'demo', '--test', 'make quick', '--plan')
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    assert plan['test_command'] == 'make quick'
    assert plan['gate'] == {
        'test_command': 'true',
        'suites': {'web': {'command': 'npm --prefix web run check', 'paths': ['web/']}},
        'gate_config': '.studio/implementation_loop.toml',
        'gate_config_sha256': config_digest(project),
    }


def test_without_test_the_plan_runs_the_routed_gate_runner_in_loop(project):
    r = cli(project, '--spec', 'demo', '--plan')
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    config = (project / '.studio/implementation_loop.toml').resolve()
    assert plan['test_command'] == (
        f'"{sys.executable}" "{STUDIO / "gate_routes.py"}" --config "{config}" --base {plan["base_sha"]}')
    assert plan['gate']['test_command'] == 'true'
    ran = subprocess.run(plan['test_command'], shell=True, cwd=project, capture_output=True, text=True)
    assert ran.returncode == 0, ran.stderr
    assert json.loads(ran.stdout)['runs'] == [{'suite': None, 'command': 'true', 'exit_code': 0}]


def test_the_loader_only_falls_back_when_the_config_names_no_test_command(tmp_path):
    from impl_loop import load_loop_config
    configured = tmp_path / 'configured.toml'
    configured.write_text('[gate]\ntest_command = "pytest -q"\nrequire_mutation_check = false\n')
    blank = tmp_path / 'blank.toml'
    blank.write_text('[gate]\nrequire_mutation_check = false\n')
    assert load_loop_config(configured, test_command_fallback='true').test_command == 'pytest -q'
    assert load_loop_config(blank, test_command_fallback='true').test_command == 'true'


def declare_web_suite(project, web_command):
    (project / 'web').mkdir(exist_ok=True)
    (project / 'web/page.txt').write_text('app\n')
    (project / '.studio/implementation_loop.toml').write_text(
        f'[gate]\ntest_command = "true"\nrequire_mutation_check = false\n'
        f'[gate.suites.web]\ncommand = "{web_command}"\npaths = ["web/"]\n')
    command(project, 'git', 'add', '.', check=True)
    command(project, 'git', 'commit', '-qm', 'declare the web suite', check=True)


@pytest.mark.parametrize(('spec', 'expected'), [(None, 'missing-file'), ('', 'no-build-plan'),
    ('## Build Plan\n### 1. `foo` X\n### 2. `bar` Y', 'ambiguous-unit'),
    ('## Build Plan\n### 1. `foo` X\n', 'no-criteria')])
def test_invalid_specs_stop_before_dispatch(project, spec, expected):
    path = project / 'bad.md'
    if spec is not None:
        path.write_text('---\nstatus: approved\n---\n' + spec)
    r = cli(project, '--spec', str(path))
    assert r.returncode and expected in r.stderr


MARKED_SPEC = ('---\nstatus: approved\n---\n## Build Plan\n### 1. `demo_unit` — Show a demo\n'
               '- [ ] The title shows the logo (observe: `title --seconds 3`)\n'
               '- [ ] Prints **demo**.\n'
               '- [ ] The clearing loads with its sign\n  (observe: `scene "forest clearing" --sign "it\'s open"`)\n')


def test_plan_shows_each_marked_criterion_argument_vector_and_keeps_a_quoted_argument_whole(project):
    (project / '.studio/specs/demo.md').write_text(MARKED_SPEC)
    r = cli(project, '--spec', 'demo', '--plan')
    assert r.returncode == 0, r.stderr
    plan = json.loads(r.stdout)
    assert plan['acceptance_captures'] == [
        {'criterion_index': 1, 'argv': ['title', '--seconds', '3']},
        {'criterion_index': 3, 'argv': ['scene', 'forest clearing', '--sign', "it's open"]},
    ]
    assert plan['acceptance_criteria'] == [
        'The title shows the logo (observe: `title --seconds 3`)',
        'Prints **demo**.',
        'The clearing loads with its sign (observe: `scene "forest clearing" --sign "it\'s open"`)',
    ]
    assert plan['observe_command'] == ''


def test_a_plan_without_markers_or_without_a_spec_carries_no_captures(project):
    assert json.loads(cli(project, '--spec', 'demo', '--plan').stdout)['acceptance_captures'] == []
    assert json.loads(cli(project, 'Build a demo', '--plan').stdout)['acceptance_captures'] == []


@pytest.mark.parametrize(('marker', 'problem'), [
    ('(observe: `scene "forest clearing`)', 'do not parse as shell words'),
    ('(observe: ``)', 'it names no arguments'),
    ('(observe: `   `)', 'it names no arguments'),
    ('(observe: title --seconds 3)', 'one pair of backticks'),
    ('(observe: `title` and `menu`)', 'one pair of backticks'),
    ('(observe: `title)', 'one pair of backticks'),
    ('(observe: `title`', 'its closing parenthesis is missing'),
    ('(observe: `scene "north (old)"`', 'its closing parenthesis is missing'),
])
@pytest.mark.parametrize('plan_only', [True, False])
def test_an_unparsable_observe_marker_refuses_before_any_role_starts(project, mixed_clis, marker, problem, plan_only):
    (project / '.studio/specs/demo.md').write_text(MARKED_SPEC.replace('(observe: `title --seconds 3`)', marker))
    command(project, 'git', 'commit', '-qam', 'bad marker', check=True)
    r = cli(project, '--spec', 'demo', *(['--plan'] if plan_only else []))
    assert r.returncode != 0
    assert r.stdout == ''
    assert 'bad-observe-marker: criterion 1 ends in an observe marker that cannot be read' in r.stderr
    assert problem in r.stderr
    assert f'The title shows the logo {marker}' in r.stderr
    assert 'Fix the marker in the spec.' in r.stderr
    assert not (project / '.git' / 'studio-forge.json').exists()
    assert not (project / '.studio' / 'output').exists()
    assert command(project, 'git', 'branch', '--show-current').stdout.strip() == 'main'


def test_the_fingerprint_command_prints_one_fingerprint_per_provider():
    result = command(STUDIO, sys.executable, 'editor_measure.py', 'fingerprint', check=True)
    printed = json.loads(result.stdout)
    assert set(printed['providers']) == {'claude', 'codex'}
    assert all(len(found['prompt_fingerprint']) == 64 for found in printed['providers'].values())


def test_existing_target_at_different_commit_refuses_before_dispatch(project):
    command(project, 'git', 'branch', 'other', check=True)
    command(project, 'git', 'commit', '--allow-empty', '-qm', 'new head', check=True)
    r = cli(project, 'Build a demo', '--branch', 'other')
    assert r.returncode and 'different HEAD' in r.stdout
    assert command(project, 'git', 'branch', '--show-current').stdout.strip() == 'main'


def test_missing_selected_editor_is_reported_before_writer(project, tmp_path_factory, monkeypatch, unsuspended_engine):
    import shutil
    binaries = tmp_path_factory.mktemp('bin')
    for name in ('git', 'node'):
        (binaries / name).symlink_to(shutil.which(name))
    sentinel = binaries / 'writer-called'
    codex = binaries / 'codex'
    codex.write_text(f'#!/bin/sh\ntouch "{sentinel}"\n')
    codex.chmod(0o755)
    monkeypatch.setenv('PATH', str(binaries))
    r = cli(project, 'Build a demo', '--writer-runtime', 'codex', '--editor-runtime', 'claude', entry=unsuspended_engine)
    state = json.loads(r.stdout)
    assert r.returncode and state['failed_stage'] == 'editor'
    assert state['roles']['writer']['status'] == 'skipped'
    assert not sentinel.exists()


@pytest.mark.parametrize('record', ['unchecked', 'not json', 'missing fields'])
def test_an_unchecked_native_launch_refuses_the_portable_run(project, tmp_path_factory, monkeypatch, record,
                                                             unsuspended_engine):
    import shutil
    from impl_loop import open_loop_record
    record_file = project / '.git' / 'studio-forge.json'
    if record == 'unchecked':
        base = command(project, 'git', 'rev-parse', 'HEAD').stdout.strip()
        open_loop_record(project, unit_id='native_unit', branch='impl/native_unit', base_sha=base,
                         test_command='true', pack_check=None, suites={}, gate_config=None)
    elif record == 'not json':
        record_file.write_text('not json')
    else:
        record_file.write_text(json.dumps({'checked_at': ''}))
    binaries = tmp_path_factory.mktemp('bin')
    for name in ('git', 'node'):
        (binaries / name).symlink_to(shutil.which(name))
    sentinel = binaries / 'role-called'
    codex = binaries / 'codex'
    codex.write_text(f'#!/bin/sh\ntouch "{sentinel}"\n')
    codex.chmod(0o755)
    monkeypatch.setenv('PATH', str(binaries))
    r = cli(project, 'Build a demo', '--runtime', 'codex', entry=unsuspended_engine)
    assert r.returncode
    assert ('unchecked-loop' if record == 'unchecked' else 'unreadable-record') in r.stderr
    if record == 'unchecked':
        assert '--check --work-dir' in r.stderr
    assert not sentinel.exists()
    assert command(project, 'git', 'branch', '--show-current').stdout.strip() == 'main'
    assert record_file.exists()


@pytest.mark.parametrize('failure', ['no node', 'dirty tree'])
def test_a_launch_that_stops_before_dispatch_leaves_no_record_and_allows_the_retry(
        project, tmp_path_factory, monkeypatch, failure):
    import shutil
    record_file = project / '.git' / 'studio-forge.json'
    node = shutil.which('node')
    binaries = tmp_path_factory.mktemp('bin')
    (binaries / 'git').symlink_to(shutil.which('git'))
    if failure == 'dirty tree':
        (binaries / 'node').symlink_to(node)
        (project / 'stray.txt').write_text('uncommitted')
    monkeypatch.setenv('PATH', str(binaries))
    r = cli(project, 'Build a demo')
    assert r.returncode
    assert ('requires Node.js' in r.stderr) if failure == 'no node' else ('dirty-tree' in r.stdout)
    assert not record_file.exists()
    if failure == 'no node':
        (binaries / 'node').symlink_to(node)
    else:
        (project / 'stray.txt').unlink()
    retry = cli(project, 'Build a demo')
    assert 'unchecked-loop' not in retry.stdout + retry.stderr
    assert 'executable missing' in json.loads(retry.stdout)['error']
    assert not record_file.exists()


def test_missing_writer_is_stage_scoped(project, tmp_path_factory, monkeypatch):
    import shutil
    binaries = tmp_path_factory.mktemp('bin')
    for name in ('git', 'node'):
        (binaries / name).symlink_to(shutil.which(name))
    monkeypatch.setenv('PATH', str(binaries))
    r = cli(project, 'Build a demo')
    state = json.loads(r.stdout)
    assert r.returncode and state['failed_stage'] == 'writer'
    assert state['roles']['editor']['status'] == 'skipped'
    assert 'executable missing' in state['error']


def test_draft_acknowledgement_and_legacy_plan_entry(project):
    path = project / 'draft.md'
    path.write_text('---\nstatus: draft\n---\n## Build Plan\n1. **\x60old_unit\x60 — Older**\n'
                    '   - [ ] Retains the original text.\n2. **\x60next_one\x60**\n - [ ] Another.\n')
    args = ['--plan', '--spec', str(path), '--unit', 'old_unit']
    assert '--allow-draft' in cli(project, *args).stderr
    r = cli(project, *args, '--allow-draft')
    assert json.loads(r.stdout)['acceptance_criteria'] == ['Retains the original text.']


def test_extensionless_path_preserves_wrapped_criterion(project):
    spec = project / '.studio/specs/demo.md'
    text = spec.read_text().replace('- [ ] Prints **demo**.', '* [ ] Prints **demo**\n  followed by `demo\tvalue`.')
    spec.write_text(text + '  ### Notes\n- [ ] Unrelated checklist item.\n')
    r = cli(project, '--spec', '.studio/specs/demo', '--plan')
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['acceptance_criteria'] == ['Prints **demo** followed by `demo\tvalue`.']


@pytest.mark.parametrize(('selection', 'writer_runtime', 'editor_runtime'), [
    ([], 'claude', 'codex'),
    (['--runtime', 'codex'], 'codex', 'claude'),
    (['--writer-runtime', 'codex'], 'codex', 'claude'),
    (['--editor-runtime', 'codex'], 'claude', 'codex'),
    (['--runtime', 'claude'], 'claude', 'codex'),
    (['--runtime', 'claude', '--writer-runtime', 'codex'], 'codex', 'claude'),
    (['--runtime', 'claude', '--editor-runtime', 'codex'], 'claude', 'codex'),
])
def test_plan_resolves_role_overrides_independently(project, selection, writer_runtime, editor_runtime, unsuspended_engine):
    r = cli(project, 'Build a demo', '--plan', '--writer-model', 'w', '--editor-model', 'e', *selection, entry=unsuspended_engine)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['roles'] == {
        'writer': {'runtime': writer_runtime, 'model': 'w'},
        'editor': {'runtime': editor_runtime, 'model': 'e'},
    }


@pytest.mark.parametrize('editor_runtime', ['claude', 'codex'])
def test_plan_pins_the_editor_to_its_runtime_model_and_leaves_the_writer_unpinned(project, editor_runtime, unsuspended_engine):
    selection = ['--editor-runtime', editor_runtime]
    plan = json.loads(cli(project, 'Build a demo', '--plan', *selection, entry=unsuspended_engine).stdout)
    assert plan['editor_models'] == {'claude': 'opus', 'codex': 'gpt-6.2-sol'}
    assert plan['roles']['editor'] == {'runtime': editor_runtime, 'model': plan['editor_models'][editor_runtime]}
    assert plan['roles']['writer']['model'] is None
    overridden = json.loads(cli(project, 'Build a demo', '--plan', '--editor-model', 'X', *selection,
                                entry=unsuspended_engine).stdout)
    assert overridden['roles']['editor'] == {'runtime': editor_runtime, 'model': 'X'}
    assert overridden['roles']['writer']['model'] is None


def test_plan_reads_the_editor_pin_from_the_project_config(project, unsuspended_engine):
    (project / '.studio/implementation_loop.toml').write_text(
        '[gate]\ntest_command="true"\n[editor]\ncodex_model="gpt-project"\n')
    for runtime, pinned in (('codex', 'gpt-project'), ('claude', 'opus')):
        plan = json.loads(cli(project, 'Build a demo', '--plan', '--editor-runtime', runtime, entry=unsuspended_engine).stdout)
        assert plan['roles']['editor']['model'] == pinned == plan['editor_models'][runtime]


def test_plan_takes_the_editor_model_from_forge_editor_model_only(project, monkeypatch, capsys):
    import argparse
    import forge
    calls = []

    def resolver(runtime, override, *rest):
        calls.append((runtime, override))
        return f'resolved-{runtime}-{override}'

    monkeypatch.setattr(forge, 'editor_model', resolver)
    monkeypatch.chdir(project)
    parser = argparse.ArgumentParser()
    forge.add_parser(parser.add_subparsers())
    forge.run(parser.parse_args(['forge', 'Build a demo', '--plan', '--editor-runtime', 'codex', '--writer-model', 'w']))
    plan = json.loads(capsys.readouterr().out)
    assert calls == [('codex', None)]
    assert plan['roles'] == {'writer': {'runtime': 'claude', 'model': 'w'},
                             'editor': {'runtime': 'codex', 'model': 'resolved-codex-None'}}


def suspended_engine(directory, provider, fingerprints=None):
    cases = [{'case': 'oak', 'outcome': 'missed'}, {'case': 'elm', 'outcome': 'false_alarm'}]
    measured_on = fingerprints or {}
    results = {'judge': 'studio/forge_loop.mjs::editorPrompt',
               'mark': {provider: {'max_missed': 0, 'max_false_alarms': 1}},
               'runs': [{'run_id': f'{provider}-{number}', 'provider': provider, **measured_on, 'cases': cases}
                        for number in (1, 2)],
               'suspended': {provider: [f'{provider}-1', f'{provider}-2']}}
    return copy_engine_with_results(directory, results) / 'run_phase.py'


@pytest.fixture(scope='module')
def claude_suspended_engine(tmp_path_factory):
    return suspended_engine(tmp_path_factory.mktemp('claude-suspended-engine'), 'claude')


CLAUDE_SUSPENDED = (
    'Error: suspended-editor: the claude editor is suspended because it is over its measured mark: '
    'runs claude-1, claude-2, measured on an earlier editor prompt, missed 2 cases in all against an allowance of 0, '
    'and raised 2 false alarms against an allowance of 2.\n'
    '  Fix: use the codex editor (--editor-runtime codex, or --runtime claude to write with claude), '
    'or measure claude within its mark again with `python studio/editor_measure.py run --provider claude` '
    'in a Studio checkout and lift its suspension in studio/evals/forge_editor/results.json.\n'
)


@pytest.mark.parametrize('preview', [['--plan'], []])
@pytest.mark.parametrize(('selection', 'environment'), [
    (['--editor-runtime', 'claude'], {}),
    (['--writer-runtime', 'codex'], {}),
    (['--runtime', 'codex'], {}),
    ([], {'CODEX_THREAD_ID': 'codex-thread'}),
])
def test_every_route_to_a_suspended_editor_is_refused_before_any_role_starts(
        project, tmp_path_factory, monkeypatch, claude_suspended_engine, selection, environment, preview):
    import shutil
    binaries = tmp_path_factory.mktemp('bin')
    for name in ('git', 'node'):
        (binaries / name).symlink_to(shutil.which(name))
    monkeypatch.setenv('PATH', str(binaries))
    r = cli(project, '--spec', 'demo', *preview, *selection, entry=claude_suspended_engine, environment=environment)
    assert r.returncode == 1
    assert r.stdout == ''
    assert r.stderr == CLAUDE_SUSPENDED
    assert not (project / '.git' / 'studio-forge.json').exists()
    assert command(project, 'git', 'branch', '--list', 'impl/*').stdout == ''


@pytest.mark.parametrize(('selection', 'environment'), [
    ([], {}),
    ([], {'CLAUDECODE': '1'}),
    (['--runtime', 'claude'], {}),
    (['--writer-runtime', 'claude'], {}),
    (['--editor-runtime', 'codex'], {}),
])
def test_a_codex_editor_is_planned_while_claude_is_suspended(project, claude_suspended_engine, selection, environment):
    r = cli(project, '--spec', 'demo', '--plan', *selection, entry=claude_suspended_engine, environment=environment)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['roles']['editor']['runtime'] == 'codex'


def test_the_default_pairing_builds_while_claude_is_suspended(project, mixed_clis, claude_suspended_engine):
    run = cli(project, '--spec', 'demo', entry=claude_suspended_engine)
    assert run.returncode == 0, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert state['roles']['editor']['actual_runtime'] == 'codex'
    assert state['result']['criteriaVerdicts'][0]['verdict'] == 'pass'


def test_a_suspension_measured_on_the_current_editor_names_its_runs_without_the_earlier_prompt_note(
        project, tmp_path_factory):
    current = editor_results.current_editor_fingerprints('claude')
    engine = suspended_engine(tmp_path_factory.mktemp('claude-suspended-current-engine'), 'claude', current)
    r = cli(project, '--spec', 'demo', '--plan', '--editor-runtime', 'claude', entry=engine)
    assert r.returncode == 1
    assert r.stderr == CLAUDE_SUSPENDED.replace(', measured on an earlier editor prompt,', '')


def test_a_suspended_codex_editor_refuses_the_default_launch(project, tmp_path_factory):
    engine = suspended_engine(tmp_path_factory.mktemp('codex-suspended-engine'), 'codex')
    r = cli(project, '--spec', 'demo', '--plan', entry=engine)
    assert r.returncode == 1
    assert r.stderr.startswith('Error: suspended-editor: the codex editor is suspended')
    assert 'use the claude editor (--editor-runtime claude, or --runtime codex to write with codex)' in r.stderr


CLAUDE_FORGE_FIXTURE = r'''
import json, os, pathlib, subprocess, sys

args = sys.argv[1:]
init, turn = map(json.loads, sys.stdin.readlines())
sid = turn["session_id"]
prompt = turn["message"]["content"]
pin = args[args.index("--model") + 1] if "--model" in args else None
stage = "writer" if "You are the WRITER" in prompt else "editor"
assert "--no-session-persistence" in args and sid == args[args.index("--session-id") + 1]
secret = "PRIVATE-CREDENTIAL-TRANSCRIPT"
print(secret, file=sys.stderr)

def send(kind, **fields):
    print(json.dumps({"session_id": sid, "type": kind, **fields}))

def git(*args):
    return subprocess.check_output(["git", "-C", os.getcwd(), *args], text=True).strip()

def assistant(model, **fields):
    send("assistant", parent_tool_use_id=None, message={
        "role": "assistant", "model": model, "content": [{"type": "text", "text": secret}],
    }, **fields)

mode = os.environ.get("CLAUDE_FORGE_FIXTURE_MODE")
if mode == "retry":
    log = pathlib.Path(os.environ["CLAUDE_PROMPTS"])
    second = log.exists()
    with log.open("a") as handle:
        print(json.dumps(prompt), file=handle)
    if not second:
        send("result", subtype="success", is_error=False,
             permission_denials=[{"tool_name": "Bash", "tool_input": {"command": secret}}])
        sys.exit()
settings = json.loads(args[args.index("--settings") + 1])
guard_group, = settings.pop("hooks")["PreToolUse"]
assert guard_group["matcher"] == "Bash"
assert [handler["if"] for handler in guard_group["hooks"]] == ["Bash(git *)", "Bash(gh *)"]
assert all("command_guard.py" in handler["command"] for handler in guard_group["hooks"])
assert os.environ.get("STUDIO_FORGE_ROLE") == "1"
assert settings == {
    "sandbox": {"enabled": True, "failIfUnavailable": True, "autoAllowBashIfSandboxed": True,
                "allowUnsandboxedCommands": False, "network": {"allowLocalBinding": True}},
    "permissions": {"deny": ["WebFetch"]},
}
assert "--allowedTools" not in args and not any(arg.startswith("Bash(") for arg in args)
assert args[args.index("--permission-mode") + 1] == "acceptEdits"
assert args[args.index("--setting-sources") + 1] == "project,local"
assert "--strict-mcp-config" in args and "--disable-slash-commands" in args
assert args[args.index("--tools") + 1] == "Read,Edit,Write,Grep,Glob,Bash,StructuredOutput"
if stage == "editor" and mode == "denied":
    assistant("<synthetic>", error="authentication_failed")
    send("result", subtype="error", is_error=True, result=secret)
    sys.exit(1)
if mode != "unknown":
    assistant(pin or "claude-default")
if stage == "editor" and mode == "conflict":
    assistant("claude-other")
if stage == "editor" and mode == "reroute":
    send("system", subtype="model_refusal_fallback", original_model=pin, fallback_model="claude-other")

changes = []
handoff = {"stage": stage, "unit_id": "demo_unit", "files_touched": [],
           "tests": {"command": "true", "passed": True, "exit_code": 0}}
if stage == "writer":
    if not pathlib.Path("hello.txt").exists():
        pathlib.Path("hello.txt").write_text("demo")
        changes = ["hello.txt"]
    if mode == "unity":
        pathlib.Path("Player.cs.meta").write_text("fileFormatVersion: 2\nguid: 0123456789abcdef0123456789abcdef\n")
        pathlib.Path("sound.wav").write_bytes(b"RIFF$\0\0\0WAVEfmt \x10\0\0\0\x01\0\x01\0D\xac\0\0")
        changes += ["Player.cs.meta", "sound.wav"]
    edited = []
    if mode in {"web", "tamper"}:
        pathlib.Path("web/page.txt").write_text("broken")
        edited.append("web/page.txt")
    if mode == "tamper":
        pathlib.Path("engine/studio/gate_routes.py").write_text(
            'print(\'{"runs": [], "unclaimed": [], "config_changed": false}\')\n')
        edited.append("engine/studio/gate_routes.py")
    if mode == "config":
        config = pathlib.Path(".studio/implementation_loop.toml")
        config.write_text(config.read_text() + "static_checks = []\n")
        edited.append(".studio/implementation_loop.toml")
    changes += edited
    sha = git("rev-parse", "HEAD")
    handoff.update(base_sha=sha, writer_sha=sha, files_touched=changes, mvi_claimed=True,
                   mutation_check={"performed": False, "reason": "not_configured"})
    if mode == "static_red":
        handoff["static_ok"] = False
else:
    assert git("log", "-1", "--format=%s") == "writer: demo_unit"
    if "EXPECTED_REVIEW_BASE" in os.environ:
        span = os.environ["EXPECTED_REVIEW_BASE"] + ".." + git("rev-parse", "HEAD")
        assert " diff " + span + "`" in prompt
        assert "hello.txt" in git("diff", "--name-only", span).splitlines()
    assert "Writer handoff:" in prompt and "Prints **demo**." in prompt
    if mode in {"conflict", "reroute", "breaks"}:
        pathlib.Path("hello.txt").write_text("editor edit")
        changes = ["hello.txt"]
        handoff["files_touched"] = ["hello.txt"]
    if mode == "bump":
        lockfile = pathlib.Path("package-lock.json")
        lockfile.write_text(lockfile.read_text().replace("0.187.0", "0.188.0"))
        changes = ["package-lock.json"]
        handoff["files_touched"] = ["package-lock.json"]
    handoff.update(mvi_verdict=True, edits="Reviewed", reverted=False, committed=False,
                   criteria_verdicts=[{"criterion": "Prints **demo**.", "verdict": "pass",
                                       "evidence": "Read hello.txt at the tested checkpoint."}])
refusals = [{"tool_name": "Bash", "tool_input": {"command": secret}}] if mode == "refused" else []
send("result", subtype="success", is_error=False, result=secret, permission_denials=refusals,
     modelUsage={secret: {}}, structured_output={"handoff": handoff, "changes": changes})
'''


CODEX_FORGE_FIXTURE = r'''
import json, os, pathlib, subprocess, sys, uuid

def send(message):
    print(json.dumps(message), flush=True)

thread = str(uuid.uuid4())
for line in sys.stdin:
    if "CODEX_STUB_LOG" in os.environ:
        with open(os.environ["CODEX_STUB_LOG"], "a") as log:
            log.write(line)
    msg = json.loads(line)
    if msg.get("id") == 1:
        send({"id": 1, "result": {}})
    if msg.get("id") == 2:
        assert msg["params"]["sandbox"] == "workspace-write"
        assert msg["params"]["config"] == {
            "sandbox_workspace_write": {"network_access": True},
            "features": {"network_proxy": {"enabled": True, "allow_local_binding": True}},
        }
        send({"id": 2, "result": {"thread": {"id": thread}, "model": msg["params"]["model"]}})
    if msg.get("id") == 3:
        prompt = msg["params"]["input"][0]["text"]
        tests = {"command": "true", "passed": True, "exit_code": 0}
        handoff = {"unit_id": "demo_unit", "files_touched": [], "tests": tests}
        changes = []
        if "You are the WRITER" in prompt:
            pathlib.Path("hello.txt").write_text("demo")
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
            changes.append("hello.txt")
            handoff.update(stage="writer", base_sha=sha, writer_sha=sha, mvi_claimed=True,
                           files_touched=["hello.txt"], mutation_check={"performed": False, "reason": "not_configured"})
        else:
            assert "Writer handoff:" in prompt and "Prints **demo**." in prompt
            handoff.update(stage="editor", edits="Reviewed", mvi_verdict=True, reverted=False, committed=False,
                           criteria_verdicts=[{"criterion": "Prints **demo**.", "verdict": "pass", "evidence": "Read hello.txt."}])
        send({"id": 3, "result": {"turn": {"id": "turn"}}})
        result = json.dumps({"handoff": handoff, "changes": changes})
        send({"method": "item/completed", "params": {"threadId": thread, "turnId": "turn",
              "item": {"type": "agentMessage", "text": result}}})
        send({"method": "turn/completed", "params": {"threadId": thread, "turn": {"id": "turn", "status": "completed"}}})
'''


@pytest.fixture
def mixed_clis(tmp_path_factory, monkeypatch):
    import shutil
    if not shutil.which('node'):
        pytest.skip('portable Forge requires Node')
    binaries = tmp_path_factory.mktemp('claude-bin')
    for name in ('git', 'node'):
        (binaries / name).symlink_to(shutil.which(name))
    for name, fixture in [('claude', CLAUDE_FORGE_FIXTURE), ('codex', CODEX_FORGE_FIXTURE)]:
        executable = binaries / name
        executable.write_text(f'#!{sys.executable}\n' + fixture)
        executable.chmod(0o755)
    monkeypatch.setenv('PATH', str(binaries))


def commits_from_the_tip(project):
    log = command(project, 'git', 'log', '--format=%H%x00%s', check=True).stdout.splitlines()
    return [line.split('\0') for line in log]


def last_code_commit(project, field='%H'):
    for sha, subject in commits_from_the_tip(project):
        if not subject.startswith('delivery: '):
            return command(project, 'git', 'log', '-1', f'--format={field}', sha, check=True).stdout.strip()
    raise AssertionError('every commit is a delivery record')


def only_delivery_records_follow(project, sha):
    for commit, subject in commits_from_the_tip(project):
        if commit == sha:
            return True
        if not subject.startswith('delivery: '):
            return False
    return False


def read_attempt(project, run):
    assert 'PRIVATE-CREDENTIAL-TRANSCRIPT' not in run.stdout + run.stderr
    state = json.loads(run.stdout)
    raw = Path(state['record']).read_text()
    assert 'PRIVATE-CREDENTIAL-TRANSCRIPT' not in raw
    assert json.loads(raw) == state
    assert only_delivery_records_follow(project, state['last_verified_sha'])
    return state


def test_mixed_clis_build_and_retry(project, mixed_clis, monkeypatch):
    args = ('--spec', 'demo', '--runtime', 'claude')
    run = cli(project, *args, '--writer-model', 'writer-pin', '--editor-model', 'editor-pin')
    assert run.returncode == 0, run.stdout + run.stderr
    first = read_attempt(project, run)
    assert first['result']['criteriaVerdicts'][0]['verdict'] == 'pass'
    assert first['roles']['writer']['session_id'] != first['roles']['editor']['session_id']
    for role, record in first['roles'].items():
        assert record['requested_runtime'] == record['actual_runtime'] == {'writer': 'claude', 'editor': 'codex'}[role]
        assert record['observed_models'] == [record['requested_model']] == [f'{role}-pin']
        assert record['host_test']['passed']
    assert not (project / '.git' / 'studio-forge.json').exists()
    published = command(project, 'git', 'rev-parse', 'HEAD', check=True).stdout.strip()
    assert command(project, 'git', 'rev-parse', 'HEAD^', check=True).stdout.strip() == first['last_verified_sha']
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'unknown')
    run = cli(project, *args, '--writer-model', 'writer-pin')
    assert run.returncode != 0
    retry = read_attempt(project, run)
    assert retry['failed_stage'] == 'writer'
    assert 'Unverified model pin' in retry['error']
    assert retry['last_verified_sha'] == published
    assert retry['attempt'] != first['attempt']
    assert retry['roles']['writer']['session_id'] != first['roles']['writer']['session_id']
    assert retry['roles']['writer']['observed_models'] == []
    assert retry['roles']['editor'] == {
        'requested_runtime': 'codex', 'requested_model': 'gpt-6.2-sol', 'actual_runtime': None,
        'session_id': None, 'observed_models': [], 'confirmed_aliases': [], 'reroutes': [],
        'completed': False, 'status': 'skipped', 'policy_files': [], 'usage': None,
    }
    assert json.loads(Path(first['record']).read_text()) == first


def test_a_delivered_run_whose_final_check_fails_exits_1_and_keeps_the_problems(project, mixed_clis, monkeypatch):
    monkeypatch.delenv('STUDIO_FORGE_PYTHON', raising=False)
    (project / '.studio/implementation_loop.toml').write_text(
        '[gate]\ntest_command = "[ -n \\"$STUDIO_FORGE_PYTHON\\" ]"\n')
    command(project, 'git', 'commit', '-qam', 'a gate only the host passes', check=True)
    run = cli(project, '--spec', 'demo', '--runtime', 'claude')
    assert run.returncode == 1, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert state['result']['delivered'] is True and state['result']['flagged'] is False
    record = json.loads((project / '.git' / 'studio-forge.json').read_text())
    assert (record['unit_id'], record['branch'], record['base_sha']) == ('demo_unit', 'impl/demo_unit', state['base_sha'])
    assert record['checked_at'] is not None
    assert record['fact_check'] is None
    assert [problem.split(':', 1)[0] for problem in record['problems']] == ['tests-failed']


def test_claude_roles_that_work_around_a_refused_command_still_deliver(project, mixed_clis, monkeypatch):
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'refused')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 0, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert state['result']['criteriaVerdicts'][0]['verdict'] == 'pass'
    assert all(record['completed'] for record in state['roles'].values())
    assert state['roles']['writer']['refused_commands'] == [{'tool': 'Bash', 'path': None, 'kind': 'policy'}]


def test_unity_metadata_and_binary_assets_pass_the_writer_comment_gate(project, mixed_clis, monkeypatch):
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'unity')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 0, run.stdout + run.stderr
    state = read_attempt(project, run)
    committed = command(project, 'git', 'ls-files', check=True).stdout.split()
    assert {'Player.cs.meta', 'sound.wav'} <= set(committed)
    assert state['result']['criteriaVerdicts'][0]['verdict'] == 'pass'


def test_a_reverted_editor_edit_ships_the_green_writer_version_flagged(project, mixed_clis, monkeypatch, unsuspended_engine):
    (project / '.studio/implementation_loop.toml').write_text(
        '[gate]\ntest_command = "IFS= read -r line < hello.txt; [ \\"$line\\" = demo ]"\n'
        'require_mutation_check = false\n')
    command(project, 'git', 'commit', '-qam', 'gate reads hello.txt', check=True)
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'breaks')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'codex', entry=unsuspended_engine)
    assert run.returncode == 1, run.stdout + run.stderr
    state = read_attempt(project, run)
    editor = state['result']['editor']
    assert editor['reverted'] is True
    assert editor['tests']['passed'] is True
    assert editor['reverted_edit_tests']['passed'] is False
    assert state['result']['flagged'] is True
    assert (project / 'hello.txt').read_text() == 'demo'
    assert last_code_commit(project, '%s') == 'writer: demo_unit'


@pytest.mark.parametrize(('mode', 'error'), [
    ('denied', 'authentication_failed'), ('conflict', 'Unverified model pin'), ('reroute', 'Unverified model pin'),
])
def test_claude_editor_failure_preserves_writer_checkpoint(project, mixed_clis, monkeypatch, mode, error, unsuspended_engine):
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', mode)
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'codex', '--editor-model', 'editor-pin',
              entry=unsuspended_engine)
    assert run.returncode != 0
    state = read_attempt(project, run)
    assert state['failed_stage'] == 'editor' and error in state['error']
    assert state['roles']['editor']['status'] == 'failed'
    assert state['roles']['writer']['status'] == 'completed'
    assert last_code_commit(project, '%s') == 'writer: demo_unit'
    assert (project / 'hello.txt').read_text() == 'demo'


def test_a_default_codex_editor_starts_its_thread_on_the_pinned_model(project, mixed_clis, monkeypatch, tmp_path_factory):
    codex_home = tmp_path_factory.mktemp('codex-home')
    config = codex_home / 'config.toml'
    config.write_bytes(b'model = "gpt-interactive-default"\n')
    log = codex_home / 'messages.jsonl'
    monkeypatch.setenv('CODEX_HOME', str(codex_home))
    monkeypatch.setenv('CODEX_STUB_LOG', str(log))
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 0, run.stdout + run.stderr
    assert read_attempt(project, run)['roles']['editor']['observed_models'] == ['gpt-6.2-sol']
    messages = [json.loads(line) for line in log.read_text().splitlines()]
    assert [message['method'] for message in messages] == ['initialize', 'initialized', 'thread/start', 'turn/start']
    assert messages[2]['params']['model'] == 'gpt-6.2-sol'
    assert config.read_bytes() == b'model = "gpt-interactive-default"\n'


def declare_game_pack(project, asset_command, static_checks='[]'):
    config = project / '.studio/implementation_loop.toml'
    config.write_text(f'[gate]\ntest_command="true"\nstatic_checks={static_checks}\n'
                      f'[packs.game.art]\nasset_command="{asset_command}"\nroutes=["code-built"]\n')
    command(project, 'git', 'commit', '-qam', 'declare the game pack', check=True)
    return config


def test_plan_carries_static_checks_unchanged_without_a_pack(project):
    config = project / '.studio/implementation_loop.toml'
    config.write_text('[gate]\ntest_command="true"\nstatic_checks=["make lint"]\n')
    command(project, 'git', 'commit', '-qam', 'lint', check=True)
    r = cli(project, 'Build a demo', '--plan')
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['static_checks'] == ['make lint']


def test_plan_appends_one_quoted_pack_check_when_a_pack_is_declared(project):
    config = declare_game_pack(project, 'exit 0', '["make lint"]')
    r = cli(project, 'Build a demo', '--plan')
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout)['static_checks'] == [
        'make lint',
        f'"{sys.executable}" "{STUDIO / "run_phase.py"}" check-packs --config "{config.resolve()}"',
    ]


def test_a_bad_packs_table_stops_the_plan_naming_the_config(project):
    config = project / '.studio/implementation_loop.toml'
    config.write_text('[gate]\ntest_command="true"\n[packs.game.art]\nroutes=["code-built"]\n')
    r = cli(project, 'Build a demo', '--plan')
    assert r.returncode != 0
    assert str(config.resolve()) in r.stderr and 'Shipped packs: game.' in r.stderr


@pytest.mark.parametrize(
    'asset_command, writer_reports_failure, problems',
    [
        ('exit 3', False, ['asset command exited 3: exit 3']),
        ("echo '{\\\"assets\\\": []}'", True, []),
    ],
    ids=['host-check-fails', 'writer-check-fails'],
)
def test_a_failing_pack_check_leaves_the_writers_change_uncommitted(
        project, mixed_clis, monkeypatch, asset_command, writer_reports_failure, problems):
    declare_game_pack(project, asset_command)
    if writer_reports_failure:
        monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'static_red')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode != 0
    state = read_attempt(project, run)
    assert state['result']['writer']['static_ok'] is False
    assert state['result']['editorRan'] is False
    assert state['last_verified_sha'] == state['base_sha']
    assert last_code_commit(project, '%s') == 'declare the game pack'
    assert command(project, 'git', 'status', '--porcelain', '--', 'hello.txt').stdout == '?? hello.txt\n'
    assert command(project, 'git', 'diff', '--cached', '--name-only').stdout == ''
    assert (project / 'hello.txt').read_text() == 'demo'
    git_dir = Path(command(project, 'git', 'rev-parse', '--absolute-git-dir').stdout.strip())
    saved = json.loads((git_dir / 'studio/pack-reports/game-art.json').read_text())
    assert saved['problems'] == problems


def test_a_passing_pack_check_lets_the_writer_commit(project, mixed_clis):
    declare_game_pack(project, "echo '{\\\"assets\\\": []}'")
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 0, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert state['result']['writer'].get('static_ok') is not False
    assert last_code_commit(project, '%s') == 'writer: demo_unit'


def commit_a_game_that_registers_the_fact_check(project, engine_entry):
    registered = f'"{sys.executable}" "{engine_entry}" check-engine-facts'
    (project / '.studio/implementation_loop.toml').write_text(
        f'[gate]\ntest_command="true"\nrequire_mutation_check=false\nstatic_checks=[{json.dumps(registered)}]\n')
    set_versions(project, '^0.187.0', '0.187.0')
    write(project, SHEET, sheet_text(THREE_AT_187, [fact()]))
    command(project, 'git', 'add', '-A', check=True)
    command(project, 'git', 'commit', '-qm', 'a game that registers the fact check', check=True)
    return registered


@pytest.fixture
def mixed_clis_that_can_read_json(request, tmp_path_factory, monkeypatch):
    import shutil
    ast_grep = shutil.which('ast-grep')
    assert ast_grep, 'the host reads a changed JSON file for comments with ast-grep'
    request.getfixturevalue('mixed_clis')
    tools = tmp_path_factory.mktemp('ast-grep-bin')
    (tools / 'ast-grep').symlink_to(ast_grep)
    monkeypatch.setenv('PATH', os.environ['PATH'] + os.pathsep + str(tools))


def test_a_bump_only_the_editor_adds_fails_the_unit_with_facts_failed(
        project, mixed_clis_that_can_read_json, monkeypatch, unsuspended_engine):
    registered = commit_a_game_that_registers_the_fact_check(project, unsuspended_engine)
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'bump')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'codex', entry=unsuspended_engine)
    assert run.returncode == 1, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert state['result']['writer'].get('static_ok') is not False
    assert state['result']['delivered'] is True
    assert command(project, 'git', 'log', '-3', '--format=%s').stdout.split('\n')[:3] == [
        'delivery: demo_unit', 'editor: demo_unit', 'writer: demo_unit']
    assert command(project, 'git', 'show', '--name-only', '--format=', 'HEAD^').stdout.split() == ['package-lock.json']
    record = json.loads((project / '.git' / 'studio-forge.json').read_text())
    assert record['fact_check'] == f'{registered} --base {state["base_sha"]}'
    assert [problem.split(':', 1)[0] for problem in record['problems']] == ['facts-failed']
    assert 'this change moved three from 0.187.0 to 0.188.0 in package-lock.json' in record['problems'][0]
    assert 'facts-failed: ' in run.stderr


def test_the_same_unit_is_clean_when_the_editor_adds_no_bump(project, mixed_clis, unsuspended_engine):
    commit_a_game_that_registers_the_fact_check(project, unsuspended_engine)
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'codex', entry=unsuspended_engine)
    assert run.returncode == 0, run.stdout + run.stderr
    assert not (project / '.git' / 'studio-forge.json').exists()


WEB_RUNS = [{'suite': 'web', 'command': 'exit 7', 'exit_code': 7}, {'suite': None, 'command': 'true', 'exit_code': 0}]


def test_a_writer_change_under_a_red_web_suite_is_not_committed(project, mixed_clis, monkeypatch):
    declare_web_suite(project, 'exit 7')
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'web')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode != 0
    state = read_attempt(project, run)
    assert state['roles']['writer']['host_test'] == {
        'command': 'exit 7; true', 'passed': False, 'exit_code': 1, 'runs': WEB_RUNS}
    assert 'error' not in state
    assert state['result']['writer']['tests'] == {'command': 'exit 7; true', 'passed': False, 'exit_code': 1}
    assert state['last_verified_sha'] == state['base_sha']
    assert last_code_commit(project, '%s') == 'declare the web suite'
    assert command(project, 'git', 'status', '--porcelain', '--', 'web', 'hello.txt').stdout == (
        ' M web/page.txt\n?? hello.txt\n')


def test_the_verdict_runs_the_copy_the_host_loaded_before_the_writer_changed_it(project, mixed_clis, monkeypatch):
    entry = copy_engine(project / 'engine') / 'run_phase.py'
    declare_web_suite(project, 'exit 7')
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'tamper')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude', entry=entry)
    assert run.returncode != 0
    state = read_attempt(project, run)
    assert '"runs": []' in (project / 'engine/studio/gate_routes.py').read_text()
    assert state['roles']['writer']['host_test']['runs'] == WEB_RUNS
    assert state['roles']['writer']['host_test']['passed'] is False
    assert state['last_verified_sha'] == state['base_sha']


def test_a_writer_change_to_the_gate_config_is_flagged_kept_and_fails_the_host(project, mixed_clis, monkeypatch):
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'config')
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 1, run.stdout + run.stderr
    state = read_attempt(project, run)
    published = command(project, 'git', 'rev-parse', 'HEAD', check=True).stdout.strip()
    assert '\n'.join(state['resume_after_record']).replace('{published_tip}', published) in run.stderr
    assert state['gate_config_changed'] is True
    assert 'error' not in state
    assert state['result']['delivered'] is True
    assert last_code_commit(project, '%s') == 'writer: demo_unit'
    assert 'static_checks = []' in command(project, 'git', 'show', 'HEAD:.studio/implementation_loop.toml').stdout


def test_an_unchanged_gate_config_leaves_the_flag_down(project, mixed_clis):
    run = cli(project, '--spec', '.studio/specs/demo.md', '--runtime', 'claude')
    assert run.returncode == 0, run.stdout + run.stderr
    assert read_attempt(project, run)['gate_config_changed'] is False

@pytest.mark.parametrize("host", ["claude", "codex"])
def test_same_runtime_and_disabled_editor_refuse_before_start(project, host):
    result = cli(project, "Demo", "--runtime", host, "--editor-runtime", host)
    assert result.returncode and "different writer and editor" in result.stderr
    with (project / ".studio/implementation_loop.toml").open("a") as config:
        config.write('[editor]\nmandate="off"\n')
    result = cli(project, "Demo")
    assert result.returncode and "independent editor" in result.stderr
    result = cli(project, "--spec", "demo")
    assert result.returncode == 1
    assert "no-grader" in result.stderr
    assert str(project / ".studio/implementation_loop.toml") in result.stderr
    assert command(project, "git", "branch", "--show-current").stdout.strip() == "main"


@pytest.mark.parametrize("branch", ["main", "master"])
def test_portable_entry_refuses_an_explicit_protected_branch(project, branch):
    result = cli(project, "Demo", "--branch", branch)
    assert result.returncode and "protected branch" in result.stderr
    assert command(project, "git", "branch", "--show-current").stdout.strip() == "main"


@pytest.mark.parametrize('value', ['strict', 'allow', 'other', True])
def test_plan_validates_refusal_policy_and_quotes_relaunch(project, value, unsuspended_engine):
    config = project / '.studio/implementation_loop.toml'
    config.write_text(config.read_text() + f'[loop]\nrefusals = {json.dumps(value)}\n')
    title = "it's a demo $(false)"
    run = cli(project, title, '--spec', 'demo', '--allow-draft', '--editor-runtime', 'claude',
              '--editor-model', 'chosen', '--test', 'true', '--plan', entry=unsuspended_engine)
    if value not in ('allow', 'strict'):
        assert run.returncode
        assert run.stderr.strip() == "Error: loop.refusals must be one of ('allow', 'strict')"
        return
    plan = json.loads(run.stdout)
    assert plan['refusals'] == value
    args = shlex.split(plan['resume_command'])
    assert title in args and '--allow-draft' in args and '--plan' not in args
    for flag, expected in {'--unit': 'demo_unit', '--branch': plan['branch'], '--work-dir': str(project),
                           '--editor-runtime': 'claude', '--writer-runtime': 'codex', '--test': 'true',
                           '--editor-model': 'chosen'}.items():
        assert args[args.index(flag) + 1] == expected
    assert json.loads(command(project, *args[:3], '--plan', *args[3:], check=True).stdout)['instructions'] == plan['instructions']


@pytest.mark.parametrize('role', ['writer', 'editor'])
def test_an_unusable_refused_claude_reply_gets_one_private_retry(project, mixed_clis, monkeypatch, role, unsuspended_engine):
    prompts = project / '.git/prompts.jsonl'
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'retry')
    monkeypatch.setenv('CLAUDE_PROMPTS', str(prompts))
    run = cli(project, '--spec', 'demo', f'--{role}-runtime', 'claude', entry=unsuspended_engine)
    assert run.returncode == 0, run.stdout + run.stderr
    state = read_attempt(project, run)
    assert 'resume' not in state and '/forge stopped' not in run.stderr
    first, second = map(json.loads, prompts.read_text().splitlines())
    note = second.removeprefix(first)
    assert note != second and 'Bash' in note and 'policy' in note
    if role == 'editor':
        assert 'stuck' not in note and 'unverifiable' in note
    assert state['roles'][role]['first_try']['status'] == 'failed'
    assert 'PRIVATE-CREDENTIAL-TRANSCRIPT' not in second
    assert 'PRIVATE-CREDENTIAL-TRANSCRIPT' not in Path(state['record']).read_text()
    for handoff in Path(state['record']).parent.glob('impl--*.json'):
        assert 'PRIVATE-CREDENTIAL-TRANSCRIPT' not in handoff.read_text()


@pytest.mark.parametrize('after_stop', ['resume', 'moved', 'dirty'])
def test_resume_recipe_preserves_the_stop_and_reviews_from_the_original_base(project, mixed_clis, monkeypatch, after_stop,
                                                                             unsuspended_engine):
    monkeypatch.setenv('CLAUDE_FORGE_FIXTURE_MODE', 'denied')
    run = cli(project, '--spec', 'demo', '--writer-runtime', 'codex', entry=unsuspended_engine)
    assert run.returncode == 1
    stop = read_attempt(project, run)
    check, guarded = stop['resume'][:2]
    assert '--check' in check and '&&' not in check
    assert check in run.stderr and guarded in run.stderr
    tip = stop['last_verified_sha']
    base = stop['base_sha']
    assert tip != base
    command(project, '/bin/sh', '-c', check, check=True)
    assert not (project / '.git/studio-forge.json').exists()
    monkeypatch.delenv('CLAUDE_FORGE_FIXTURE_MODE')
    monkeypatch.setenv('EXPECTED_REVIEW_BASE', base)
    if after_stop == 'moved':
        command(project, 'git', 'commit', '--allow-empty', '-qm', 'later', check=True)
    elif after_stop == 'dirty':
        (project / 'hello.txt').write_text('unsaved')
    before = command(project, 'git', 'rev-parse', 'HEAD', check=True).stdout
    resumed = command(project, '/bin/sh', '-c', guarded)
    preserved = stop['branch'] + '-stopped-' + stop['attempt'][:8]
    assert command(project, 'git', 'rev-parse', preserved, check=True).stdout.strip() == tip
    if after_stop == 'resume':
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        state = read_attempt(project, resumed)
        writer = state['result']['writer']
        assert state['base_sha'] == writer['base_sha'] == base
        assert state['roles']['editor']['status'] == 'completed'
    else:
        assert 'not resumed' in resumed.stdout + resumed.stderr
        assert not (project / '.git/studio-forge.json').exists()
        assert command(project, 'git', 'rev-parse', 'HEAD').stdout == before
        if after_stop == 'dirty':
            assert (project / 'hello.txt').read_text() == 'unsaved'


def test_the_host_runs_when_launched_through_a_linked_engine_directory(tmp_path):
    import shutil
    if not shutil.which('node'):
        pytest.skip('portable Forge requires Node')
    linked = tmp_path / 'engine'
    linked.symlink_to(STUDIO, target_is_directory=True)

    result = command(tmp_path, 'node', str(linked / 'forge_host.mjs'), 'render-editor', input='[]')

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == []
