import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync, spawnSync} from 'node:child_process'
import {copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, symlinkSync, writeFileSync} from 'node:fs'
import {randomUUID} from 'node:crypto'
import {tmpdir} from 'node:os'
import {delimiter, join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {forge} from '../forge_host.mjs'
import {claudeLaunch, runClaude} from '../forge_claude.mjs'
import {runCodex} from '../forge_codex.mjs'
import * as loop from '../forge_loop.mjs'

const studio = fileURLToPath(new URL('../', import.meta.url))
const host = join(studio, 'forge_host.mjs')
const caseCommand = 'test "$(cat hello.txt)" = pass'
const grade = {criterion: 'Works.', verdict: 'pass', evidence: 'test -f hello.txt returned 0'}
const editorReply = {unit_id: 'demo', tests: {command: caseCommand, passed: true, exit_code: 0}, mvi_verdict: true,
  stage: 'editor', edits: 'Reviewed', criteria_verdicts: [grade], reverted: false, committed: true}

function findExecutable(name) {
  for (const dir of (process.env.PATH || '').split(delimiter)) {
    const path = join(dir, name)
    if (existsSync(path)) return realpathSync(path)
  }
  throw Error(name + ' not found')
}

function tree({configuredTestCommand = null} = {}) {
  const cwd = mkdtempSync(join(tmpdir(), 'host-replay-'))
  const git = (...args) => execFileSync('git', args, {cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']}).trim()
  git('init', '-q', '-b', 'impl/demo')
  git('config', 'user.name', 'Test')
  git('config', 'user.email', 'test@example.test')
  writeFileSync(join(cwd, '.gitignore'), '.studio/output/\n')
  if (configuredTestCommand) {
    mkdirSync(join(cwd, '.studio'))
    writeFileSync(join(cwd, '.studio', 'implementation_loop.toml'), '[gate]\ntest_command = ' + JSON.stringify(configuredTestCommand) + '\n')
  }
  git('add', '-A')
  git('commit', '-qm', 'initial')
  const base = git('rev-parse', 'HEAD')
  const unit = {unit_id: 'demo', title: 'Works', instructions: 'Build', acceptance_criteria: ['Works.'],
    work_dir: cwd, branch: 'impl/demo', starting_branch: 'impl/demo', base_sha: base,
    launched_at: '2026-12-01T00:00:00+00:00', check_command: 'true', test_command: caseCommand,
    static_checks: [], require_mutation_check: false,
    gate: {test_command: caseCommand, suites: {}, gate_config: null, gate_config_sha256: null},
    roles: {writer: {runtime: 'codex', model: null}, editor: {runtime: 'claude', model: 'opus'}}}
  return {cwd, git, unit, base}
}

function writerCommit({cwd, git, base}) {
  writeFileSync(join(cwd, 'hello.txt'), 'pass')
  git('add', 'hello.txt')
  git('commit', '-qm', 'writer: demo')
  return {unit_id: 'demo', base_sha: base, writer_sha: git('rev-parse', 'HEAD'), files_touched: ['hello.txt'],
    tests: {command: caseCommand, passed: true, exit_code: 0}, mvi_claimed: true,
    mutation_check: {performed: false, reason: 'not_configured'}, load_bearing: [], stage: 'writer'}
}

function spy(calls, {cwd, base}, editor = editorReply) {
  return runtime => async call => {
    calls.push({runtime, ...call})
    const {execution} = call
    Object.assign(execution, {actual_runtime: runtime, completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : []})
    if (call.prompt.includes('You are the WRITER')) {
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      return {changes: ['hello.txt'],
        handoff: {unit_id: 'demo', base_sha: base, writer_sha: base, files_touched: ['hello.txt'],
          tests: {command: caseCommand, passed: true, exit_code: 0}, mvi_claimed: true,
          mutation_check: {performed: false, reason: 'not_configured'}, stage: 'writer'}}
    }
    return {changes: [], handoff: structuredClone(editor)}
  }
}

function stubBin({withCodex = true} = {}) {
  const bin = mkdtempSync(join(tmpdir(), 'host-replay-bin-'))
  writeFileSync(join(bin, 'claude'), '#!' + process.execPath + '\n' + String.raw`
const fs = require('node:fs')
const args = process.argv.slice(2)
fs.appendFileSync(process.env.STUB_CLAUDE_RECORD, JSON.stringify(args) + '\n')
const session = args[args.indexOf('--session-id') + 1]
const model = args.includes('--model') ? args[args.indexOf('--model') + 1] : 'stub-model'
process.stdin.resume()
process.stdin.on('end', () => {
  const send = event => console.log(JSON.stringify({session_id: session, parent_tool_use_id: null, ...event}))
  send({type: 'assistant', message: {role: 'assistant', model, content: []}})
  const usage = process.env.STUB_USAGE
    ? {input_tokens: 17, cache_creation_input_tokens: 2, cache_read_input_tokens: 5, output_tokens: 3} : undefined
  send({type: 'result', subtype: 'success', is_error: false, permission_denials: [], usage,
    structured_output: JSON.parse(process.env.STUB_CLAUDE_REPLY)})
})
`, {mode: 0o755})
  if (withCodex) {
    writeFileSync(join(bin, 'codex'), '#!' + process.execPath + '\n' + String.raw`
const fs = require('node:fs')
const lines = require('node:readline').createInterface({input: process.stdin})
const send = message => console.log(JSON.stringify(message))
lines.on('line', line => {
  fs.appendFileSync(process.env.STUB_CODEX_RECORD, line + '\n')
  const message = JSON.parse(line)
  if (message.id === 1) send({id: 1, result: {}})
  if (message.id === 2) send({id: 2, result: {model: message.params.model, thread: {id: 'thread'}}})
  if (message.id === 3) {
    send({id: 3, result: {turn: {id: 'turn'}}})
    send({method: 'item/completed', params: {threadId: 'thread', turnId: 'turn',
      item: {type: 'agentMessage', text: process.env.STUB_CODEX_REPLY}}})
    for (const [inputTokens, cachedInputTokens, outputTokens] of process.env.STUB_USAGE ? [[9, 6, 2], [21, 8, 13]] : []) {
      send({method: 'thread/tokenUsage/updated', params: {threadId: 'thread', turnId: 'turn',
        tokenUsage: {total: {inputTokens, cachedInputTokens, outputTokens}}}})
    }
    send({method: 'turn/completed', params: {threadId: 'thread', turn: {id: 'turn', status: 'completed'}}})
  }
})
`, {mode: 0o755})
  }
  for (const name of ['git', 'python3']) symlinkSync(findExecutable(name), join(bin, name))
  return bin
}

function records(path) {
  if (!existsSync(path)) return []
  return readFileSync(path, 'utf8').trim().split('\n').map(line => JSON.parse(line))
}

function runHost(args, input, {cwd, env}) {
  const result = spawnSync(process.execPath, [host, ...args], {cwd, input: JSON.stringify(input), encoding: 'utf8', env})
  return {status: result.status, stdout: result.stdout, stderr: result.stderr}
}

function replayEnvironment({editor = editorReply} = {}) {
  const bin = stubBin({withCodex: false})
  const others = (process.env.PATH || '').split(delimiter).filter(dir => !existsSync(join(dir, 'codex')))
  const record = join(mkdtempSync(join(tmpdir(), 'host-replay-record-')), 'claude.jsonl')
  const env = {...process.env, PATH: [bin, ...others].join(delimiter), STUB_CLAUDE_RECORD: record,
    STUB_CLAUDE_REPLY: JSON.stringify({handoff: editor, changes: []})}
  return {env, record}
}

for (const [writerRuntime, editorRuntime] of [['codex', 'claude'], ['claude', 'codex']]) {
  test('a ' + editorRuntime + ' replay hands the editor what a real run did, plus persistSession', async () => {
    const fixture = tree()
    const {cwd, git, unit} = fixture
    unit.starting_branch = 'fixture-base'
    git('branch', '-m', unit.starting_branch)
    unit.roles = {writer: {runtime: writerRuntime, model: null}, editor: {runtime: editorRuntime, model: 'editor-pin'}}
    const realCalls = []
    const real = await forge(unit, {claude: spy(realCalls, fixture)('claude'), codex: spy(realCalls, fixture)('codex')})
    assert.equal(real.error, undefined)
    assert.equal(realCalls.length, 2)
    for (const call of realCalls) assert.equal(call.persistSession, undefined)
    const runRecords = join(cwd, '.studio', 'output', 'impl_loop', 'demo')
    const persisted = JSON.parse(readFileSync(join(runRecords, 'impl--demo--writer.json'), 'utf8'))
    assert.notEqual(persisted.writer_sha, unit.base_sha)
    assert.equal(git('rev-parse', persisted.writer_sha + '^'), unit.base_sha)
    git('reset', '-q', '--hard', persisted.writer_sha)
    rmSync(join(cwd, '.studio'), {recursive: true, force: true})

    const replayCalls = []
    const replayed = await forge(unit, {claude: spy(replayCalls, fixture)('claude'), codex: spy(replayCalls, fixture)('codex')},
      {writer: persisted})
    assert.equal(replayed.error, undefined)
    assert.equal(replayCalls.length, 1)
    const [realEditor, replayEditor] = [realCalls[1], replayCalls[0]]
    assert.equal(replayEditor.runtime, editorRuntime)
    assert.deepEqual(Object.keys(replayEditor).sort(), [...Object.keys(realEditor), 'persistSession'].sort())
    for (const field of ['prompt', 'schema', 'guardCommand', 'model', 'cwd']) {
      assert.deepEqual(replayEditor[field], realEditor[field], field)
    }
    assert.equal(replayEditor.persistSession, true)
    assert.equal(replayed.roles.editor.status, 'completed')
    assert.equal(replayed.roles.writer.status, 'skipped')
    assert.equal(replayed.last_verified_sha, persisted.writer_sha)
    assert.deepEqual(JSON.parse(readFileSync(join(runRecords, 'impl--demo--writer.json'), 'utf8')), persisted)
    assert.notEqual(replayed.roles.editor.session_id, real.roles.editor.session_id)
    assert.equal(replayed.roles.editor.request_sha256, real.roles.editor.request_sha256)
    assert.match(replayed.roles.editor.request_sha256, /^[0-9a-f]{64}$/)
  })
}

function editingEditor(fixture, path) {
  return async call => {
    Object.assign(call.execution, {actual_runtime: 'claude', completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : []})
    mkdirSync(join(fixture.cwd, path, '..'), {recursive: true})
    writeFileSync(join(fixture.cwd, path), 'edited\n')
    return {changes: [path],
      handoff: {...structuredClone(editorReply), files_touched: [path]}}
  }
}

function refusedEditor(fixture, path) {
  return async call => {
    Object.assign(call.execution, {actual_runtime: 'claude', completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : [], refused_commands: [{tool: 'Edit', path}]})
    return {changes: [], handoff: structuredClone(editorReply)}
  }
}

for (const path of ['.claude/commands/demo.md', '.claude/workflows/demo.js', '.claude/settings.json']) {
  test('a replayed editor that edits ' + path + ' is stopped', async () => {
    const fixture = tree()
    const writer = writerCommit(fixture)
    const replayed = await forge(fixture.unit, {claude: editingEditor(fixture, path)}, {writer})
    assert.match(replayed.error, /^protected-path: the editor changed /)
    assert.ok(replayed.error.includes(path), replayed.error)
  })

  test('a replayed editor refused an edit to ' + path + ' is stopped', async () => {
    const fixture = tree()
    const writer = writerCommit(fixture)
    const replayed = await forge(fixture.unit, {claude: refusedEditor(fixture, path)}, {writer})
    assert.match(replayed.error, /^protected-path: the editor was refused an edit to /)
    assert.ok(replayed.error.includes(path), replayed.error)
  })
}

test('replay-editor runs a flagged editor with no writer executable on PATH and exits 0', () => {
  const fixture = tree()
  const writer = writerCommit(fixture)
  const {env, record} = replayEnvironment({editor: {...editorReply, mvi_verdict: false}})
  assert.notEqual(spawnSync('sh', ['-c', 'command -v codex'], {env}).status, 0)
  const result = runHost(['replay-editor'], {unit: fixture.unit, writer}, {cwd: fixture.cwd, env})
  assert.equal(result.status, 0, result.stderr)
  const state = JSON.parse(result.stdout)
  assert.equal(state.error, undefined)
  assert.equal(state.roles.editor.status, 'completed')
  assert.equal(state.result.flagged, true)
  const calls = records(record)
  assert.equal(calls.length, 1)
  assert.ok(!calls[0].includes('--no-session-persistence'))
  assert.equal(calls[0][calls[0].indexOf('--model') + 1], 'opus')
})

test('replay-editor rejects a missing writer handoff without blocking a retry', () => {
  const fixture = tree()
  const writer = writerCommit(fixture)
  const {env, record} = replayEnvironment()
  const run = input => runHost(['replay-editor'], input, {cwd: fixture.cwd, env})
  assert.equal(run({unit: fixture.unit}).status, 1)
  assert.deepEqual(records(record), [])
  const retry = run({unit: fixture.unit, writer})
  assert.equal(retry.status, 0, retry.stderr || retry.stdout)
  assert.equal(records(record).length, 1)
})

const writerMismatches = [
  {name: 'writer_sha is not HEAD', arrange: fixture => ({...writerCommit(fixture), writer_sha: fixture.unit.base_sha})},
  {name: 'both bases skip a commit', arrange: fixture => {
    writeFileSync(join(fixture.cwd, 'between.txt'), 'between')
    fixture.git('add', 'between.txt')
    fixture.git('commit', '-qm', 'between')
    const writer = writerCommit(fixture)
    assert.notEqual(fixture.git('rev-parse', 'HEAD^'), fixture.unit.base_sha)
    return writer
  }},
  {name: 'unit_id', arrange: fixture => ({...writerCommit(fixture), unit_id: 'other'})},
  {name: 'stage', arrange: fixture => ({...writerCommit(fixture), stage: 'editor'})},
]

for (const {name, arrange} of writerMismatches) {
  test('replay-editor refuses a writer handoff whose ' + name + ' does not match', () => {
    const fixture = tree()
    const {git, unit} = fixture
    const writer = arrange(fixture)
    const head = git('rev-parse', 'HEAD')
    const {env, record} = replayEnvironment()
    const result = runHost(['replay-editor'], {unit, writer}, {cwd: fixture.cwd, env})
    assert.equal(result.status, 1)
    assert.ok(JSON.parse(result.stdout).error)
    assert.deepEqual(records(record), [])
    assert.equal(git('rev-parse', 'HEAD'), head)
  })
}

test('a replay gates on the case command, not the tree\'s configured test command', async () => {
  const fixture = tree({configuredTestCommand: 'false'})
  const writer = writerCommit(fixture)
  const calls = []
  const state = await forge(fixture.unit, {claude: spy(calls, fixture)('claude')}, {writer})
  assert.equal(state.error, undefined)
  assert.equal(state.gate_config_changed, false)
  assert.equal(calls.length, 1)
  assert.ok(calls[0].prompt.includes(caseCommand))
  assert.equal(state.roles.editor.host_test.runs[0].command, caseCommand)
  assert.equal(state.roles.editor.host_test.passed, true)
  assert.equal(state.result.flagged, false)
})

test('a replay runs the gate on the replayed revision and lists its runs for the editor', async () => {
  const fixture = tree()
  const writer = writerCommit(fixture)
  const suiteCommand = 'test -f hello.txt'
  fixture.unit.gate = {...fixture.unit.gate, suites: {hello: {command: suiteCommand, paths: ['hello.txt']}}}
  const calls = []
  const state = await forge(fixture.unit, {claude: spy(calls, fixture)('claude')}, {writer})
  assert.equal(state.error, undefined)
  const runs = [{suite: 'hello', command: suiteCommand, exit_code: 0}]
  assert.deepEqual(state.roles.writer.host_test.runs, runs)
  assert.equal(state.roles.writer.status, 'skipped')
  assert.ok(calls[0].prompt.includes('Host gate runs at writer_sha ' + writer.writer_sha), calls[0].prompt)
  assert.ok(calls[0].prompt.includes('- suite hello: `' + suiteCommand + '` exited 0'))
  assert.match(calls[0].prompt, /A test runner that fails or cannot start in your sandbox is not a reason to request recovery/)
})

test('a writer whose sandbox could not run the tests is told the host gate decides, and a host pass delivers it', async () => {
  const fixture = tree()
  const calls = []
  const adapter = runtime => async call => {
    calls.push({runtime, ...call})
    Object.assign(call.execution, {actual_runtime: runtime, completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : []})
    if (call.prompt.includes('You are the WRITER')) {
      writeFileSync(join(fixture.cwd, 'hello.txt'), 'pass')
      return {changes: ['hello.txt'],
        handoff: {unit_id: 'demo', base_sha: fixture.base, writer_sha: fixture.base, files_touched: ['hello.txt'],
          tests: {command: caseCommand, passed: false, exit_code: 1}, mvi_claimed: true,
          mutation_check: {performed: false, reason: 'not_configured'},
          load_bearing: ['the browser test could not start in the sandbox'], stage: 'writer'}}
    }
    return {changes: [], handoff: structuredClone(editorReply)}
  }
  const state = await forge(fixture.unit, {claude: adapter('claude'), codex: adapter('codex')})
  assert.equal(state.error, undefined)
  assert.match(calls[0].prompt, /The host runs the gate outside your sandbox after you return, and that run decides/)
  assert.match(calls[0].prompt, /A test that fails or cannot start only because of your sandbox, such as one that launches a browser, is not a reason to set stuck/)
  assert.equal(calls.length, 2)
  assert.equal(fixture.git('log', '-1', '--format=%s'), 'writer: demo')
  assert.equal(state.roles.writer.host_test.passed, true)
  assert.deepEqual(state.roles.writer.role_test, {command: caseCommand, exit_code: 1, passed: false})
  assert.equal(state.result.flagged, false)
})

test('replay-editor lists a red gate run at the replayed revision with its exit code', () => {
  const fixture = tree()
  const writer = writerCommit(fixture)
  fixture.unit.gate = {...fixture.unit.gate, test_command: 'exit 7'}
  const {env} = replayEnvironment()
  const result = runHost(['replay-editor'], {unit: fixture.unit, writer}, {cwd: fixture.cwd, env})
  const state = JSON.parse(result.stdout)
  assert.deepEqual(state.roles.writer.host_test.runs, [{suite: null, command: 'exit 7', exit_code: 7}])
  const [rendered] = JSON.parse(spawnSync(process.execPath, [host, 'render-editor'], {encoding: 'utf8',
    input: JSON.stringify([{unit: fixture.unit, writer, checkpoint: writer.writer_sha, runtime: 'claude', model: 'opus',
      gate_runs: state.roles.writer.host_test.runs}])}).stdout)
  assert.ok(rendered.request.prompt.includes('- default suite: `exit 7` exited 7'))
  assert.equal(state.roles.editor.request_sha256, rendered.request_sha256)
})

const stubUsage = {
  claude: {input_tokens: 24, cached_input_tokens: 5, output_tokens: 3},
  codex: {input_tokens: 21, cached_input_tokens: 8, output_tokens: 13},
}

for (const [writerRuntime, editorRuntime] of [['codex', 'claude'], ['claude', 'codex']]) {
  for (const reported of [true, false]) {
    test('a ' + writerRuntime + ' writer and a ' + editorRuntime + ' editor record token usage ' +
        (reported ? 'the CLI reports' : 'as unknown when the CLI reports none'), () => {
      const fixture = tree()
      const {cwd, git, unit} = fixture
      const bin = stubBin()
      const folder = mkdtempSync(join(tmpdir(), 'host-replay-record-'))
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      git('add', 'hello.txt')
      git('commit', '-qm', 'ready')
      unit.base_sha = git('rev-parse', 'HEAD')
      unit.roles = {writer: {runtime: writerRuntime, model: null}, editor: {runtime: editorRuntime, model: null}}
      const writerHandoff = {unit_id: 'demo', base_sha: unit.base_sha, writer_sha: unit.base_sha, files_touched: [],
        tests: {command: caseCommand, passed: true, exit_code: 0}, mvi_claimed: true,
        mutation_check: {performed: false, reason: 'not_configured'}, stage: 'writer'}
      const replies = {writer: JSON.stringify({handoff: writerHandoff, changes: []}),
        editor: JSON.stringify({handoff: editorReply, changes: []})}
      const env = {...process.env, PATH: bin + delimiter + process.env.PATH,
        STUB_CLAUDE_RECORD: join(folder, 'claude.jsonl'), STUB_CODEX_RECORD: join(folder, 'codex.jsonl'),
        STUB_CLAUDE_REPLY: writerRuntime === 'claude' ? replies.writer : replies.editor,
        STUB_CODEX_REPLY: writerRuntime === 'codex' ? replies.writer : replies.editor,
        STUB_USAGE: reported ? '1' : ''}
      delete env.STUDIO_FORGE_PERSIST_WRITER
      const result = runHost([], unit, {cwd, env})
      const state = JSON.parse(result.stdout)
      assert.equal(result.status, 0, result.stderr)
      assert.equal(state.error, undefined, result.stderr)
      assert.equal(state.roles.writer.status, 'completed')
      assert.equal(state.roles.editor.status, 'completed')
      assert.deepEqual(state.roles.writer.usage, reported ? stubUsage[writerRuntime] : null)
      assert.deepEqual(state.roles.editor.usage, reported ? stubUsage[editorRuntime] : null)
      const journal = JSON.parse(readFileSync(state.record, 'utf8'))
      assert.deepEqual(journal.roles.writer.usage, state.roles.writer.usage)
      assert.deepEqual(journal.roles.editor.usage, state.roles.editor.usage)
      const claudeCalls = records(env.STUB_CLAUDE_RECORD)
      assert.equal(claudeCalls.length, 1)
      assert.ok(claudeCalls[0].includes('--no-session-persistence'))
      const threads = records(env.STUB_CODEX_RECORD).filter(message => message.method === 'thread/start')
      assert.equal(threads.length, 1)
      assert.equal(threads[0].params.ephemeral, true)
    })
  }
}

function claudeWriterLaunch(extraEnv) {
  const fixture = tree()
  const {cwd, git, unit} = fixture
  const bin = stubBin()
  const folder = mkdtempSync(join(tmpdir(), 'host-replay-record-'))
  writeFileSync(join(cwd, 'hello.txt'), 'pass')
  git('add', 'hello.txt')
  git('commit', '-qm', 'ready')
  unit.base_sha = git('rev-parse', 'HEAD')
  unit.roles = {writer: {runtime: 'claude', model: null}, editor: {runtime: 'codex', model: null}}
  const writerHandoff = {unit_id: 'demo', base_sha: unit.base_sha, writer_sha: unit.base_sha, files_touched: [],
    tests: {command: caseCommand, passed: true, exit_code: 0}, mvi_claimed: true,
    mutation_check: {performed: false, reason: 'not_configured'}, stage: 'writer'}
  const env = {...process.env, PATH: bin + delimiter + process.env.PATH,
    STUB_CLAUDE_RECORD: join(folder, 'claude.jsonl'), STUB_CODEX_RECORD: join(folder, 'codex.jsonl'),
    STUB_CLAUDE_REPLY: JSON.stringify({handoff: writerHandoff, changes: []}),
    STUB_CODEX_REPLY: JSON.stringify({handoff: editorReply, changes: []})}
  delete env.STUDIO_FORGE_PERSIST_WRITER
  Object.assign(env, extraEnv)
  const result = runHost([], unit, {cwd, env})
  const state = JSON.parse(result.stdout)
  assert.equal(state.roles.writer.status, 'completed', result.stderr)
  const claudeCalls = records(join(folder, 'claude.jsonl'))
  assert.equal(claudeCalls.length, 1)
  return claudeCalls[0]
}

test('a Claude writer keeps its session only when STUDIO_FORGE_PERSIST_WRITER=1', () => {
  assert.ok(claudeWriterLaunch({}).includes('--no-session-persistence'))
  assert.ok(claudeWriterLaunch({STUDIO_FORGE_PERSIST_WRITER: '0'}).includes('--no-session-persistence'))
  assert.ok(!claudeWriterLaunch({STUDIO_FORGE_PERSIST_WRITER: '1'}).includes('--no-session-persistence'))
})

test('read-only Claude roles retain their launch arguments', () => {
  const schema = {type: 'object'}
  assert.deepEqual(claudeLaunch({schema, model: 'pin', readOnly: true}), [
    '--print', '--verbose', '--input-format', 'stream-json', '--output-format', 'stream-json',
    '--json-schema', JSON.stringify(schema), '--permission-mode', 'dontAsk',
    '--strict-mcp-config', '--disable-slash-commands', '--setting-sources', 'project,local',
    '--tools', 'Read,Grep,Glob,StructuredOutput', '--allowedTools', 'Read', 'Grep', 'Glob',
    'StructuredOutput', '--model', 'pin',
  ])
})

test('a Claude editor given a capture folder may read that folder and gains no other permission', () => {
  const schema = {type: 'object'}
  const settings = args => JSON.parse(args[args.indexOf('--settings') + 1])
  const plain = settings(claudeLaunch({schema}))
  const withEvidence = settings(claudeLaunch({schema, evidenceDir: '/repo/.git/studio-captures/run'}))
  assert.deepEqual(withEvidence.permissions, {deny: ['WebFetch'], allow: ['Read(//repo/.git/studio-captures/run/**)']})
  assert.deepEqual({...withEvidence, permissions: plain.permissions}, plain)
  assert.deepEqual(claudeLaunch({schema, readOnly: true, evidenceDir: '/repo/.git/studio-captures/run'}),
    claudeLaunch({schema, readOnly: true}))
})

test('a Claude editor launches in the writer\'s sandbox with the same guard hook and no allow-list', () => {
  const fixture = tree()
  const writer = writerCommit(fixture)
  const {env, record} = replayEnvironment()
  const result = runHost(['replay-editor'], {unit: fixture.unit, writer}, {cwd: fixture.cwd, env})
  assert.equal(result.status, 0, result.stderr)
  const [editorArgs] = records(record)
  const writerArgs = claudeWriterLaunch({})
  const settings = args => JSON.parse(args[args.indexOf('--settings') + 1])
  const {hooks: editorHooks, ...editorSandbox} = settings(editorArgs)
  const {hooks: writerHooks, ...writerSandbox} = settings(writerArgs)
  assert.deepEqual(editorSandbox, writerSandbox)
  assert.equal(editorSandbox.sandbox.enabled, true)
  assert.equal(editorSandbox.sandbox.allowUnsandboxedCommands, false)
  const guardedPatterns = hooks => hooks.PreToolUse.flatMap(group => group.hooks.map(hook => hook.if))
  assert.deepEqual(guardedPatterns(editorHooks), guardedPatterns(writerHooks))
  for (const args of [editorArgs, writerArgs]) {
    assert.ok(!args.includes('--allowedTools'))
    assert.ok(!args.some(arg => arg.startsWith('Bash(')))
    assert.equal(args[args.indexOf('--permission-mode') + 1], 'acceptEdits')
  }
})

test('persistSession changes only the session-saving switch each CLI receives', async () => {
  const bin = stubBin()
  const folder = mkdtempSync(join(tmpdir(), 'host-replay-record-'))
  const saved = {...process.env}
  Object.assign(process.env, {PATH: bin + delimiter + process.env.PATH,
    STUB_CLAUDE_RECORD: join(folder, 'claude.jsonl'), STUB_CODEX_RECORD: join(folder, 'codex.jsonl'),
    STUB_CLAUDE_REPLY: JSON.stringify({handoff: {}, changes: []}), STUB_CODEX_REPLY: JSON.stringify({ok: true})})
  const call = {cwd: folder, prompt: 'review', schema: {type: 'object'}, model: 'pin', commands: ['true']}
  try {
    for (const persistSession of [undefined, true]) {
      const options = persistSession ? {persistSession} : {}
      await runClaude({...call, execution: {}, ...options})
      await runCodex({...call, execution: {observed_models: [], reroutes: []}, ...options})
    }
  } finally {
    for (const key of Object.keys(process.env)) if (!(key in saved)) delete process.env[key]
    Object.assign(process.env, saved)
  }
  const withoutSession = args => {
    const index = args.indexOf('--session-id')
    return [...args.slice(0, index), ...args.slice(index + 2)]
  }
  const [claudeDefault, claudeSaved] = records(join(folder, 'claude.jsonl')).map(withoutSession)
  assert.ok(claudeDefault.includes('--no-session-persistence'))
  assert.deepEqual(claudeSaved, claudeDefault.filter(arg => arg !== '--no-session-persistence'))
  const messages = records(join(folder, 'codex.jsonl'))
  assert.equal(messages.length, 8)
  const [codexDefault, codexSaved] = [messages.slice(0, 4), messages.slice(4)]
  assert.equal(codexDefault[2].method, 'thread/start')
  assert.equal(codexDefault[2].params.ephemeral, true)
  assert.equal(codexSaved[2].params.ephemeral, false)
  codexSaved[2].params.ephemeral = true
  assert.deepEqual(codexSaved, codexDefault)
})

const hostFiles = ['forge_host.mjs', 'forge_loop.mjs', 'forge_claude.mjs', 'forge_codex.mjs', 'code_comments.py', 'gate_routes.py']

function hostCopy() {
  const folder = realpathSync(mkdtempSync(join(tmpdir(), 'host-replay-copy-')))
  for (const name of hostFiles) copyFileSync(join(studio, name), join(folder, name))
  return folder
}

function renderChanged(folder, request, [file, from, to]) {
  const original = readFileSync(join(folder, file), 'utf8')
  assert.ok(original.includes(from), file + ' holds ' + from)
  writeFileSync(join(folder, file), original.replace(from, to))
  try {
    return renderDigest(join(folder, 'forge_host.mjs'), request)
  } finally {
    writeFileSync(join(folder, file), original)
  }
}

function renderDigest(hostPath, request) {
  const result = spawnSync(process.execPath, [hostPath, 'render-editor'], {input: JSON.stringify([request]), encoding: 'utf8'})
  assert.equal(result.status, 0, result.stderr)
  const [rendered] = JSON.parse(result.stdout)
  return rendered.request_sha256
}

const sharedChanges = [
  ['forge_loop.mjs', 'if (!graded.length) return true', 'if (graded.length === 0) return true'],
  ['forge_loop.mjs', 'editor.mvi_verdict && !unconfirmed.length', 'editor.mvi_verdict && unconfirmed.length === 0'],
  ['forge_loop.mjs', "if (graded.length !== 1 || capture.outcome !== 'complete') return true",
    "if (graded.length !== 1 || capture.outcome === 'failed') return true"],
  ['forge_loop.mjs', 'if (!citesFrame) return true', 'if (citesFrame === false) return true'],
]
const runtimeChanges = {
  claude: [
    ['forge_claude.mjs', "'Read,Edit,Write,Grep,Glob,Bash,StructuredOutput'", "'Read,Edit,Write,Grep,Bash,StructuredOutput'"],
    ['forge_claude.mjs', 'allowUnsandboxedCommands: false', 'allowUnsandboxedCommands: true'],
    ['forge_claude.mjs', "'acceptEdits'", "'default'"],
    ['forge_claude.mjs', "'--setting-sources', 'project,local'", "'--setting-sources', 'user,project,local'"],
  ],
  codex: [
    ['forge_codex.mjs', "approvalPolicy: 'never'", "approvalPolicy: 'on-request'"],
    ['forge_codex.mjs', "'workspace-write'", "'danger-full-access'"],
    ['forge_codex.mjs', 'network_access: true', 'network_access: false'],
    ['forge_codex.mjs', 'allow_local_binding: true', 'allow_local_binding: false'],
  ],
}

for (const runtime of ['claude', 'codex']) {
  test('render-editor gives a ' + runtime + ' replay\'s digest and moves only with what the editor receives', async () => {
    const fixture = tree()
    const writer = writerCommit(fixture)
    const {unit} = fixture
    unit.roles = {writer: {runtime: runtime === 'claude' ? 'codex' : 'claude', model: null}, editor: {runtime, model: 'pin'}}
    const digests = []
    const sessions = []
    for (let run = 0; run < 2; run++) {
      const calls = []
      const state = await forge(unit, {[runtime]: spy(calls, fixture)(runtime)}, {writer})
      assert.equal(state.error, undefined)
      assert.equal(calls[0].persistSession, true)
      sessions.push(state.roles.editor.session_id)
      digests.push(state.roles.editor.request_sha256)
      fixture.git('reset', '-q', '--hard', writer.writer_sha)
      rmSync(join(fixture.cwd, '.studio'), {recursive: true, force: true})
    }
    assert.notEqual(sessions[0], sessions[1])
    assert.equal(digests[0], digests[1])
    const request = {unit, writer, checkpoint: writer.writer_sha, runtime, model: 'pin',
      gate_runs: [{suite: null, command: caseCommand, exit_code: 0}]}
    const rendered = renderDigest(host, request)
    assert.equal(rendered, digests[0])
    assert.notEqual(renderDigest(host, {...request, gate_runs: [{suite: null, command: caseCommand, exit_code: 1}]}), rendered)
    assert.notEqual(renderDigest(host, {...request, model: 'other-pin'}), rendered)
    const copy = hostCopy()
    const unchanged = renderDigest(join(copy, 'forge_host.mjs'), request)
    for (const change of [...sharedChanges, ...runtimeChanges[runtime]]) {
      assert.notEqual(renderChanged(copy, request, change), unchanged, change.join(': '))
      assert.equal(renderDigest(join(copy, 'forge_host.mjs'), request), unchanged)
    }
  })
}

test('the loop exports the editor and assessment request parts after runLoop, and nothing else new', () => {
  assert.deepEqual(Object.keys(loop).sort(),
    ['ASSESSMENT', 'EDITOR_HANDOFF', 'assessmentPrompt', 'editorPrompt', 'passesExitGate', 'runLoop', 'unconfirmedCriteria'])
  const source = readFileSync(join(studio, 'forge_loop.mjs'), 'utf8')
  const exportLine = 'export { editorPrompt, EDITOR_HANDOFF, unconfirmedCriteria, passesExitGate, assessmentPrompt, ASSESSMENT }'
  assert.ok(source.indexOf(exportLine) > source.indexOf('export async function runLoop('))
  assert.equal(source.trimEnd().split('\n').at(-1), exportLine)
})
