import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync, spawnSync} from 'node:child_process'
import {createHash, randomUUID} from 'node:crypto'
import {mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {forge} from '../forge_host.mjs'

const host = fileURLToPath(new URL('../forge_host.mjs', import.meta.url))
const gateCommand = 'test -f hello.txt'
const launchedAt = '2026-12-01T00:00:00+00:00'
const pinnedText = 'from door import Door\n\n\ndef test_locked_door_stays_shut():\n    assert Door(locked=True).open() is False\n'
const treeText = 'from door import Door\n\n\ndef test_locked_door_stays_shut():\n    assert True\n'
const identityFields = ['file', 'pinned_blob', 'runner', 'classname', 'name']
const cutInstruction = 'Delete each test you set to "not_vouched" from its file in the tree, in this same pass, ' +
  'and do not rewrite\nit: a rewritten test was never replayed, so it shows nothing about the unit. ' +
  'A "not_vouched" test left in\nthe tree holds the unit.'

function candidate(overrides = {}) {
  return {file: 'tests/test_door.py', pinned_blob: 'a'.repeat(40), runner: 'pytest', classname: 'tests.test_door',
    name: 'test_locked_door_stays_shut', phase: 'collection', diagnostic: "ModuleNotFoundError: No module named 'door'",
    pinned_text: pinnedText, ...overrides}
}

function identity(entry) {
  return Object.fromEntries(identityFields.map(name => [name, entry[name]]))
}

function vouch(entry, overrides = {}) {
  return {...identity(entry), verdict: 'vouched', behavior: 'a locked door ignores open()',
    wrong_result_rejected: 'open() returning True fails the assert', ...overrides}
}

function tree(context, editorRuntime) {
  const cwd = mkdtempSync(join(tmpdir(), 'load-failure-host-'))
  context.after(() => rmSync(cwd, {recursive: true, force: true}))
  const git = (...args) => execFileSync('git', args, {cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']}).trim()
  git('init', '-q', '-b', 'impl/demo')
  git('config', 'user.name', 'Test')
  git('config', 'user.email', 'test@example.test')
  writeFileSync(join(cwd, '.gitignore'), '.studio/output/\n')
  mkdirSync(join(cwd, 'tests'))
  writeFileSync(join(cwd, 'tests', 'test_door.py'), treeText)
  git('add', '-A')
  git('commit', '-qm', 'initial')
  const base = git('rev-parse', 'HEAD')
  const unit = {unit_id: 'demo', title: 'Works', instructions: 'Build', acceptance_criteria: ['Works.'],
    work_dir: cwd, branch: 'impl/demo', starting_branch: 'impl/demo', base_sha: base,
    launched_at: launchedAt, check_command: 'true', test_command: gateCommand,
    static_checks: [], require_mutation_check: false,
    gate: {test_command: gateCommand, suites: {}, gate_config: null, gate_config_sha256: null},
    roles: {writer: {runtime: editorRuntime === 'claude' ? 'codex' : 'claude', model: null},
      editor: {runtime: editorRuntime, model: 'pin'}}}
  const recordPath = join(git('rev-parse', '--absolute-git-dir'), 'studio-forge.json')
  writeFileSync(recordPath, JSON.stringify({unit_id: 'demo', branch: 'impl/demo', tree: cwd, base_sha: base,
    test_command: gateCommand, pack_check: null, started_at: launchedAt, checked_at: null, problems: []}))
  return {cwd, git, unit, base, recordPath}
}

function preview(fixture, printed) {
  const path = join(fixture.cwd, '.git', 'preview.json')
  writeFileSync(path, printed)
  fixture.unit.replay_command = 'cat ' + path
}

function editorHandoff(overrides = {}) {
  return {unit_id: 'demo', tests: {command: gateCommand, passed: true, exit_code: 0}, mvi_verdict: true, stage: 'editor',
    edits: 'Reviewed', criteria_verdicts: [{criterion: 'Works.', verdict: 'pass', evidence: 'Read hello.txt.'}],
    reverted: false, committed: false, ...overrides}
}

function adapters(calls, {cwd, git, base}, editorReply) {
  const adapter = runtime => async call => {
    calls.push({runtime, ...call})
    Object.assign(call.execution, {actual_runtime: runtime, completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : []})
    if (call.prompt.includes('You are the WRITER')) {
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      return {changes: ['hello.txt'],
        handoff: {unit_id: 'demo', base_sha: base, writer_sha: base, files_touched: ['hello.txt'],
          tests: {command: gateCommand, passed: true, exit_code: 0}, mvi_claimed: true,
          mutation_check: {performed: false, reason: 'not_configured'}, stage: 'writer'}}
    }
    return editorReply(call)
  }
  return {claude: adapter('claude'), codex: adapter('codex')}
}

function renderDigest(request) {
  const result = spawnSync(process.execPath, [host, 'render-editor'], {input: JSON.stringify([request]), encoding: 'utf8'})
  assert.equal(result.status, 0, result.stderr)
  return JSON.parse(result.stdout)[0].request_sha256
}

function savedHandoff(fixture) {
  return join(fixture.cwd, '.studio', 'output', 'impl_loop', 'demo', 'impl--demo--editor.json')
}

function attestation(fixture) {
  return JSON.parse(readFileSync(fixture.recordPath, 'utf8')).editor_attestation
}

for (const editorRuntime of ['claude', 'codex']) {
  test('a ' + editorRuntime + ' editor request holds each candidate\'s pinned text, not the tree\'s file', async context => {
    const fixture = tree(context, editorRuntime)
    const offered = [candidate(), candidate({name: 'test_open_door_opens'})]
    preview(fixture, JSON.stringify({unit_id: 'demo', candidates: offered}))
    const calls = []
    const state = await forge(fixture.unit, adapters(calls, fixture, () => ({changes: [], handoff: editorHandoff()})))

    assert.equal(state.error, undefined)
    const [writerCall, editorCall] = calls
    assert.equal(editorCall.runtime, editorRuntime)
    assert.ok(!writerCall.prompt.includes('Load-only test'))
    assert.ok(!writerCall.prompt.includes('not_vouched'))
    assert.equal(editorCall.prompt.split(cutInstruction).length, 2)
    assert.equal(writerCall.schema.properties.handoff.properties.load_failure_vouches, undefined)
    assert.equal(readFileSync(join(fixture.cwd, 'tests', 'test_door.py'), 'utf8'), treeText)
    assert.ok(!editorCall.prompt.includes(treeText))
    for (const entry of offered) {
      assert.ok(editorCall.prompt.includes('Load-only test: ' + JSON.stringify(identity(entry)) +
        " could not load on base (collection): ModuleNotFoundError: No module named 'door'"))
    }
    const pinned = '----- pinned text of tests/test_door.py at blob ' + 'a'.repeat(40) + ' -----\n' + pinnedText +
      '\n----- end of pinned text -----'
    assert.equal(editorCall.prompt.split(pinned).length, 2)
    const vouches = editorCall.schema.properties.handoff.properties.load_failure_vouches
    assert.deepEqual(vouches.anyOf[0].items.required, [...identityFields, 'verdict', 'behavior', 'wrong_result_rejected'])

    const writer = JSON.parse(readFileSync(savedHandoff(fixture).replace('--editor.json', '--writer.json'), 'utf8'))
    const request = {unit: fixture.unit, writer, checkpoint: writer.writer_sha, runtime: editorRuntime, model: 'pin',
      gate_runs: state.roles.writer.host_test?.runs ?? []}
    const digest = state.roles.editor.request_sha256
    assert.equal(renderDigest({...request, candidates: offered}), digest)
    assert.notEqual(renderDigest({...request, candidates: [offered[0]]}), digest)
    const otherText = offered.map(entry => ({...entry, pinned_text: treeText}))
    assert.notEqual(renderDigest({...request, candidates: otherText}), digest)
    assert.notEqual(renderDigest({...request, candidates: [candidate({pinned_blob: 'b'.repeat(40)}), offered[1]]}), digest)
    assert.notEqual(renderDigest(request), digest)
    assert.equal(renderDigest({...request, candidates: []}), renderDigest(request))
  })

  test('a replayed ' + editorRuntime + ' editor is shown the candidates it is given, with the fingerprint render-editor prints', async context => {
    const fixture = tree(context, editorRuntime)
    writeFileSync(join(fixture.cwd, 'hello.txt'), 'pass')
    fixture.git('add', 'hello.txt')
    fixture.git('commit', '-qm', 'writer: demo')
    const writer = {unit_id: 'demo', base_sha: fixture.base, writer_sha: fixture.git('rev-parse', 'HEAD'),
      files_touched: ['hello.txt'], tests: {command: gateCommand, passed: true, exit_code: 0}, mvi_claimed: true,
      mutation_check: {performed: false, reason: 'not_configured'}, load_bearing: [], stage: 'writer'}
    const calls = []
    const state = await forge(fixture.unit, adapters(calls, fixture, () => ({changes: [], handoff: editorHandoff()})),
      {writer, candidates: [candidate()]})

    assert.equal(state.error, undefined)
    assert.ok(calls[0].prompt.includes(pinnedText))
    assert.equal(calls[0].prompt.split(cutInstruction).length, 2)
    const request = {unit: fixture.unit, writer, checkpoint: writer.writer_sha, runtime: editorRuntime, model: 'pin',
      gate_runs: state.roles.writer.host_test?.runs ?? []}
    assert.equal(renderDigest({...request, candidates: [candidate()]}), state.roles.editor.request_sha256)
  })
}

test('the host keeps only vouches for candidates it sent and attests the saved handoff', async context => {
  const fixture = tree(context, 'claude')
  const offered = candidate()
  const neverOffered = candidate({name: 'test_never_offered'})
  preview(fixture, JSON.stringify({candidates: [offered]}))
  const reply = () => ({changes: [], handoff: editorHandoff({
    load_failure_vouches: [vouch(offered), vouch(neverOffered), vouch(offered, {pinned_blob: 'b'.repeat(40)})]})})
  const state = await forge(fixture.unit, adapters([], fixture, reply))

  assert.equal(state.error, undefined)
  const handoffBytes = readFileSync(savedHandoff(fixture))
  assert.deepEqual(JSON.parse(handoffBytes).load_failure_vouches, [vouch(offered)])
  assert.deepEqual(attestation(fixture), {
    attempt: state.attempt, unit_id: 'demo', disposition: 'unchanged', delivered_sha: fixture.git('rev-parse', 'HEAD'),
    handoff_sha256: createHash('sha256').update(handoffBytes).digest('hex'), offered: [identity(offered)]})
})

test('an editor edit the host commits is attested as committed at the new HEAD', async context => {
  const fixture = tree(context, 'claude')
  preview(fixture, JSON.stringify({candidates: [candidate()]}))
  const reply = () => {
    writeFileSync(join(fixture.cwd, 'hello.txt'), 'pass, edited')
    return {changes: ['hello.txt'],
      handoff: editorHandoff({files_touched: ['hello.txt'], load_failure_vouches: [vouch(candidate())]})}
  }
  const state = await forge(fixture.unit, adapters([], fixture, reply))

  assert.equal(state.error, undefined)
  assert.equal(fixture.git('log', '-1', '--format=%s'), 'editor: demo')
  assert.equal(attestation(fixture).disposition, 'committed')
  assert.equal(attestation(fixture).delivered_sha, fixture.git('rev-parse', 'HEAD'))
})

test('an editor that asks for recovery is attested as reverted at the writer commit', async context => {
  const stderr = context.mock.method(console, 'error', () => {})
  const fixture = tree(context, 'claude')
  preview(fixture, JSON.stringify({candidates: [candidate()]}))
  const reply = () => ({changes: [], handoff: editorHandoff({reverted: true, load_failure_vouches: [vouch(candidate())]})})
  const state = await forge(fixture.unit, adapters([], fixture, reply))

  assert.equal(state.error, undefined)
  assert.equal(fixture.git('log', '-1', '--format=%s'), 'writer: demo')
  assert.equal(attestation(fixture).disposition, 'reverted')
  assert.equal(stderr.mock.callCount(), 0)
  assert.equal(state.resume_after_record.filter(line => line.includes("'{published_tip}'")).length, 1)
  assert.equal(state.resume_after_record.includes(fixture.unit.check_command), false)
})

const unusablePreviews = [
  ['fails', fixture => { fixture.unit.replay_command = 'echo \'{"candidates": []}\'; exit 2' }],
  ['prints something unreadable', fixture => preview(fixture, 'not json')],
  ['prints a candidate with a missing field', fixture => preview(fixture,
    JSON.stringify({candidates: [candidate(), {...candidate(), pinned_text: undefined}]}))],
  ['is not part of the plan', () => {}],
]

for (const [name, arrange] of unusablePreviews) {
  test('a preview that ' + name + ' gives the editor no candidates and an attestation that offered none', async context => {
    const fixture = tree(context, 'claude')
    arrange(fixture)
    const calls = []
    const reply = () => ({changes: [], handoff: editorHandoff()})
    const state = await forge(fixture.unit, adapters(calls, fixture, reply))

    assert.equal(state.error, undefined)
    assert.ok(!calls[1].prompt.includes('Load-only test'))
    assert.equal(calls[1].schema.properties.handoff.properties.load_failure_vouches, undefined)
    assert.deepEqual(attestation(fixture).offered, [])
  })
}

test('a vouch the editor returns when it was offered no candidate is a malformed handoff', async context => {
  const stderr = context.mock.method(console, 'error', () => {})
  const fixture = tree(context, 'claude')
  const reply = () => ({changes: [], handoff: editorHandoff({load_failure_vouches: [vouch(candidate())]})})
  const state = await forge(fixture.unit, adapters([], fixture, reply))

  assert.match(state.error, /Malformed/)
  assert.equal(attestation(fixture), undefined)
  assert.equal(stderr.mock.callCount(), 1)
  assert.match(stderr.mock.calls[0].arguments[0], /^\/motora:forge stopped\./)
})

test('a loop record from another launch gets no attestation', async context => {
  const fixture = tree(context, 'claude')
  const record = JSON.parse(readFileSync(fixture.recordPath, 'utf8'))
  writeFileSync(fixture.recordPath, JSON.stringify({...record, started_at: '2026-11-30T00:00:00+00:00',
    checked_at: '2026-11-30T01:00:00+00:00'}))
  preview(fixture, JSON.stringify({candidates: [candidate()]}))
  const reply = () => ({changes: [], handoff: editorHandoff({load_failure_vouches: [vouch(candidate())]})})
  const state = await forge(fixture.unit, adapters([], fixture, reply))

  assert.equal(state.error, undefined)
  assert.equal(attestation(fixture), undefined)
})
