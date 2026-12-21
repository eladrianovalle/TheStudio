import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync, spawn, spawnSync} from 'node:child_process'
import {createHash, randomUUID} from 'node:crypto'
import {existsSync, mkdtempSync, mkdirSync, readFileSync, realpathSync, writeFileSync} from 'node:fs'
import {createServer} from 'node:net'
import {tmpdir} from 'node:os'
import {dirname, join} from 'node:path'
import {fileURLToPath} from 'node:url'
import {forge} from '../../../studio/forge_host.mjs'
import {unconfirmedCriteria, passesExitGate} from '../../../studio/forge_loop.mjs'

const host = fileURLToPath(new URL('../../forge_host.mjs', import.meta.url))
const visible = 'The title shows the logo (observe: `title`)'
const plain = 'Works.'
const gateCommand = 'test "$(cat hello.txt)" = pass'
const tests = {command: gateCommand, passed: true, exit_code: 0}
const plainPass = {criterion: plain, verdict: 'pass', evidence: 'the gate command exited 0'}

test.beforeEach(t => {
  t.mock.method(console, 'error', message => {
    assert.match(message, /^\/motora:forge stopped\. Fix the cause above,/)
  })
})

const fakeObserve = String.raw`
const fs = require('node:fs')
const path = require('node:path')
const {spawn} = require('node:child_process')
const folder = process.env.STUDIO_CAPTURE_DIR
const side = process.env.FAKE_OBSERVE_SIDE
const [scenario, ...rest] = process.argv.slice(2)
const note = entry => fs.appendFileSync(path.join(side, 'runs.jsonl'), JSON.stringify(entry) + '\n')
note({folder, pid: process.pid, argv: process.argv.slice(2), cwd: process.cwd()})
const scene = fs.existsSync('scene.txt') ? fs.readFileSync('scene.txt', 'utf8') : 'empty'
function frames(times) {
  return times.map((elapsed, index) => {
    const image = 'frame-00' + index + '.png'
    fs.writeFileSync(path.join(folder, image), scene + ' at ' + elapsed)
    return {elapsed_ms: elapsed, image}
  })
}
function record(overrides = {}) {
  fs.writeFileSync(path.join(folder, 'console.log'), 'booted ' + scene + '\n')
  const manifest = {version: 1, frames: frames([0, 1500]), console_log: 'console.log', end_state: {scene}, ...overrides}
  fs.writeFileSync(path.join(folder, 'capture.json'), JSON.stringify(manifest))
}
if (scenario === 'title') {
  record()
} else if (scenario === 'crash') {
  process.stderr.write('engine exploded')
  process.exitCode = 3
} else if (scenario === 'partial') {
  record()
  process.stderr.write('crashed after recording')
  process.exitCode = 3
} else if (scenario === 'hang') {
  const child = spawn('sleep', ['60'], {stdio: 'ignore'})
  note({pid: child.pid})
  setInterval(() => {}, 1000)
} else if (scenario === 'silent') {
  process.exitCode = 0
} else if (scenario === 'oneframe') {
  record({frames: frames([0])})
} else if (scenario === 'flat') {
  record({frames: frames([700, 700])})
} else if (scenario === 'nolog') {
  record()
  fs.rmSync(path.join(folder, 'console.log'))
} else if (scenario === 'escape') {
  fs.writeFileSync(path.join(folder, '..', 'escaped.png'), 'outside')
  record({frames: [...frames([0]), {elapsed_ms: 1500, image: '../escaped.png'}]})
} else if (scenario === 'symlink') {
  fs.writeFileSync(path.join(side, 'outside.png'), 'outside')
  record()
  fs.rmSync(path.join(folder, 'frame-001.png'))
  fs.symlinkSync(path.join(side, 'outside.png'), path.join(folder, 'frame-001.png'))
} else if (scenario === 'manifestlink') {
  record()
  fs.renameSync(path.join(folder, 'capture.json'), path.join(side, 'capture.json'))
  fs.symlinkSync(path.join(side, 'capture.json'), path.join(folder, 'capture.json'))
} else if (scenario === 'killed') {
  process.kill(process.pid, 'SIGKILL')
} else if (scenario === 'litter') {
  record()
  fs.writeFileSync(rest[0] || 'stray.png', 'left behind')
} else if (scenario === 'litterwhenfixed') {
  record()
  if (scene === 'logo') fs.writeFileSync('stray.png', 'left behind')
} else if (scenario === 'server') {
  const ready = path.join(folder, 'ready')
  const serve = "const net = require('node:net'); const fs = require('node:fs');" +
    "const server = net.createServer(); server.on('error', () => process.exit(9));" +
    "server.listen(Number(process.argv[1]), '127.0.0.1', () => fs.writeFileSync(process.argv[2], 'up'))"
  const child = spawn(process.execPath, ['-e', serve, rest[0], ready], {stdio: 'ignore'})
  note({pid: child.pid})
  child.on('exit', () => process.exit(4))
  const poll = setInterval(() => {
    if (!fs.existsSync(ready)) return
    clearInterval(poll)
    record()
    child.removeAllListeners('exit')
    child.unref()
  }, 20)
} else {
  process.exitCode = 64
}
`

function fixture(branch = 'feature', repo = null) {
  const base = realpathSync(mkdtempSync(join(tmpdir(), 'forge-capture-')))
  const git = (dir, ...args) => execFileSync('git', args, {cwd: dir, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']}).trim()
  if (!repo) {
    repo = join(base, 'main')
    mkdirSync(repo)
    git(repo, 'init', '-b', 'main')
    git(repo, 'config', 'user.name', 'Test')
    git(repo, 'config', 'user.email', 'test@example.test')
    writeFileSync(join(repo, '.gitignore'), '.studio/output/\n')
    git(repo, 'add', '.gitignore')
    git(repo, 'commit', '-qm', 'initial')
  }
  const cwd = join(base, 'linked')
  git(repo, 'worktree', 'add', '-qb', branch, cwd)
  const side = join(base, 'side')
  mkdirSync(side)
  writeFileSync(join(side, 'observe.cjs'), fakeObserve)
  const runGit = (...args) => git(cwd, ...args)
  const unit = {unit_id: 'demo', work_dir: cwd, check_command: 'check-demo', resume_command: 'run-demo',
    starting_branch: branch, branch, base_sha: runGit('rev-parse', 'HEAD'), launched_at: '2026-12-14T00:00:00+00:00',
    title: 'Works', instructions: 'Build', acceptance_criteria: [visible, plain],
    acceptance_captures: [{criterion_index: 1, argv: ['title']}],
    observe_command: `FAKE_OBSERVE_SIDE='${side}' '${process.execPath}' '${join(side, 'observe.cjs')}'`,
    test_command: gateCommand, static_checks: [], require_mutation_check: false,
    gate: {test_command: gateCommand, suites: {}, gate_config: null},
    roles: {writer: {runtime: 'codex', model: null}, editor: {runtime: 'claude', model: 'editor-pin'}}}
  return {repo, cwd, side, git: runGit, unit}
}

function observeRuns({side}) {
  const path = join(side, 'runs.jsonl')
  if (!existsSync(path)) return []
  return readFileSync(path, 'utf8').trim().split('\n').map(line => JSON.parse(line))
}

function listedFrames(prompt) {
  return [...prompt.matchAll(/frame at (\d+) ms: (.+)$/gm)].map(match => match[2])
}

function change({cwd}, path, content) {
  writeFileSync(join(cwd, path), content)
  return path
}

function writerReply(checkout, scene = 'logo') {
  const changes = [change(checkout, 'hello.txt', 'pass'), change(checkout, 'scene.txt', scene)]
  return {changes, handoff: {unit_id: 'demo', tests, mvi_claimed: true, stage: 'writer',
    files_touched: changes, mutation_check: {performed: false, reason: 'not_configured'},
    base_sha: checkout.unit.base_sha, writer_sha: checkout.unit.base_sha}}
}

function editorReply(verdicts, changes = [], overrides = {}) {
  return {changes, handoff: {unit_id: 'demo', tests, mvi_verdict: true, stage: 'editor', edits: 'Reviewed',
    criteria_verdicts: verdicts, reverted: false, committed: false, files_touched: changes,
    ...overrides}}
}

function visibleGrade(verdict, evidence) {
  return {criterion: visible, verdict, evidence}
}

function play(script) {
  const calls = []
  const adapter = runtime => async call => {
    calls.push({runtime, ...call})
    Object.assign(call.execution, {actual_runtime: runtime, completed: true, session_id: randomUUID(),
      observed_models: call.model ? [call.model] : []})
    return script[calls.length - 1](call)
  }
  return {calls, runtimes: {codex: adapter('codex'), claude: adapter('claude')}}
}

function alive(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch {
    return false
  }
}

function endLeftovers(t, checkout) {
  t.after(() => {
    for (const {pid} of observeRuns(checkout)) {
      try { process.kill(pid, 'SIGKILL') } catch {}
    }
  })
}

function freePort() {
  return new Promise(resolve => {
    const probe = createServer()
    probe.listen(0, '127.0.0.1', () => {
      const {port} = probe.address()
      probe.close(() => resolve(port))
    })
  })
}

test('an unchanged passing game ships unflagged with its pass citing a frame recorded at writer_sha', async () => {
  const checkout = fixture()
  const {git, unit, repo} = checkout
  unit.acceptance_captures = [{criterion_index: 1, argv: ['title', 'forest clearing', "it's"]}]
  const {calls, runtimes} = play([
    () => writerReply(checkout),
    ({prompt}) => editorReply([visibleGrade('pass', 'The logo is in ' + listedFrames(prompt)[1] + '.'), plainPass]),
  ])
  const state = await forge(unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 2)
  assert.equal(state.result.flagged, false)
  assert.equal(state.roles.editor.assessment, undefined)
  const writerSha = git('rev-parse', 'HEAD')
  assert.equal(state.captures.length, 1)
  const [capture] = state.captures
  const folder = join(repo, '.git', 'studio-captures', state.attempt, 'writer-1')
  const frames = [{elapsed_ms: 0, path: join(folder, 'frame-000.png')}, {elapsed_ms: 1500, path: join(folder, 'frame-001.png')}]
  assert.deepEqual({...capture, duration_ms: 0}, {criterion_index: 1, commit: writerSha, outcome: 'complete', reason: null,
    exit_code: 0, duration_ms: 0, frame_count: 2, span_ms: 1500, evidence_dir: folder, frames,
    console_log: join(folder, 'console.log'), end_state: {scene: 'logo'}, verdict: 'pass', citation: frames[1].path})
  assert.deepEqual(state.criteria, [visible, plain])
  const [run] = observeRuns(checkout)
  assert.deepEqual(run.argv, ['title', 'forest clearing', "it's"])
  assert.equal(run.folder, folder)
  assert.equal(run.cwd, checkout.cwd)
  const prompt = calls[1].prompt
  assert.ok(prompt.includes('- Criterion 1, recorded at commit ' + writerSha + ': complete\n' +
    '  - frame at 0 ms: ' + frames[0].path + '\n  - frame at 1500 ms: ' + frames[1].path + '\n' +
    '  - console log: ' + join(folder, 'console.log') + '\n  - end state: {"scene":"logo"}\n'), prompt)
  assert.match(prompt, /Do not run the observe command for these criteria/)
  assert.match(prompt, /A pass on one of these criteria must name, in its evidence, the full path of a frame listed/)
  assert.match(prompt, /If you keep any edit, leave these criteria out of criteria_verdicts/)
  assert.doesNotMatch(calls[0].prompt, /Host evidence/)
  const saved = JSON.parse(readFileSync(join(folder, '..', 'record.json'), 'utf8'))
  assert.deepEqual(saved.captures, JSON.parse(JSON.stringify(state.captures)))
  assert.deepEqual(saved.grades, state.result.criteriaVerdicts)
  assert.deepEqual(saved.criteria, [visible, plain])
  assert.equal(saved.flagged, false)
  assert.deepEqual(JSON.parse(readFileSync(state.record, 'utf8')).captures, saved.captures)
})

test('only the editor of a unit with marked criteria is given its run\'s capture folder to read', async () => {
  const marked = fixture('marked')
  const markedRun = play([
    () => writerReply(marked),
    ({prompt}) => editorReply([visibleGrade('pass', 'The logo is in ' + listedFrames(prompt)[1] + '.'), plainPass]),
  ])
  const state = await forge(marked.unit, markedRun.runtimes)
  assert.equal(state.error, undefined)
  const [writerCall, editorCall] = markedRun.calls
  assert.equal(writerCall.evidenceDir, undefined)
  assert.equal(editorCall.evidenceDir, join(marked.repo, '.git', 'studio-captures', state.attempt))
  assert.ok(listedFrames(editorCall.prompt).every(path => path.startsWith(editorCall.evidenceDir + '/')))
  const unmarked = fixture('unmarked')
  unmarked.unit.acceptance_captures = []
  const unmarkedRun = play([() => writerReply(unmarked), () => editorReply([visibleGrade('pass', 'Read the scene.'), plainPass])])
  const plainState = await forge(unmarked.unit, unmarkedRun.runtimes)
  assert.equal(plainState.error, undefined)
  assert.deepEqual(unmarkedRun.calls.map(call => call.evidenceDir), [undefined, undefined])
})

test('a broken game the editor leaves broken ships flagged', async () => {
  const checkout = fixture()
  const {calls, runtimes} = play([
    () => writerReply(checkout, 'blank screen'),
    ({prompt}) => editorReply([visibleGrade('fail', 'No logo in ' + listedFrames(prompt)[1]), plainPass], [], {mvi_verdict: false}),
  ])
  const state = await forge(checkout.unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 2)
  assert.ok(calls[1].prompt.includes('end state: {"scene":"blank screen"}'))
  assert.equal(state.result.flagged, true)
  assert.equal(state.captures[0].verdict, 'fail')
  assert.equal(state.captures[0].citation, state.captures[0].frames[1].path)
})

function repairScript(checkout, assessment, editorOverrides = {}) {
  return [
    () => writerReply(checkout, 'blank screen'),
    () => editorReply([visibleGrade('pass', 'stale grade the host drops'), plainPass],
      [change(checkout, 'scene.txt', 'logo')], editorOverrides),
    assessment,
  ]
}

test('a game the editor fixes is recorded again at the delivered commit and one read-only assessment decides the gate', async () => {
  const checkout = fixture()
  const {git, unit, cwd} = checkout
  const {calls, runtimes} = play(repairScript(checkout, ({prompt}) => (
    {criteria_verdicts: [visibleGrade('pass', 'Logo visible in ' + listedFrames(prompt)[0]), {...plainPass, verdict: 'fail'}],
      mvi_verdict: true})))
  const state = await forge(unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 3)
  const delivered = git('rev-parse', 'HEAD')
  const writerSha = git('rev-parse', 'HEAD^')
  assert.equal(git('log', '--format=%s', unit.base_sha + '..HEAD'), 'editor: demo\nwriter: demo')
  assert.deepEqual(state.captures.map(capture => [capture.commit, capture.end_state.scene, capture.evidence_dir.split('/').at(-1)]),
    [[writerSha, 'blank screen', 'writer-1'], [delivered, 'logo', 'delivered-1']])
  const assessment = calls[2]
  assert.equal(assessment.readOnly, true)
  assert.equal(assessment.runtime, 'claude')
  assert.equal(assessment.model, 'editor-pin')
  assert.equal(assessment.cwd, cwd)
  assert.deepEqual(assessment.schema.required, ['criteria_verdicts', 'mvi_verdict'])
  assert.ok(assessment.prompt.includes('at the delivered commit ' + delivered))
  assert.deepEqual(listedFrames(assessment.prompt), state.captures[1].frames.map(frame => frame.path))
  assert.ok(assessment.prompt.includes("The editor's grades for the other criteria stand as they are: " + JSON.stringify([plainPass])))
  assert.ok(assessment.prompt.includes('mvi_verdict=true'))
  assert.equal(state.result.flagged, false)
  const merged = [plainPass, visibleGrade('pass', 'Logo visible in ' + state.captures[1].frames[0].path)]
  assert.deepEqual(state.result.criteriaVerdicts, merged)
  const handoff = JSON.parse(readFileSync(join(cwd, '.studio/output/impl_loop/demo/impl--demo--editor.json'), 'utf8'))
  assert.deepEqual(handoff.criteria_verdicts, merged)
  assert.equal(handoff.mvi_verdict, true)
  assert.equal(state.roles.editor.assessment.status, 'completed')
  assert.equal(state.captures[0].verdict, null)
  assert.equal(state.captures[1].verdict, 'pass')
  assert.equal(state.captures[1].citation, state.captures[1].frames[0].path)
  assert.equal(state.last_verified_sha, delivered)
})

test('the assessment\'s final verdict decides the exit gate for a repaired game', async () => {
  const checkout = fixture()
  const {calls, runtimes} = play(repairScript(checkout, ({prompt}) => (
    {criteria_verdicts: [visibleGrade('pass', 'Logo visible in ' + listedFrames(prompt)[0])], mvi_verdict: false})))
  const state = await forge(checkout.unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 3)
  assert.equal(state.result.editor.mvi_verdict, false)
  assert.equal(state.result.flagged, true)
})

test('a usability objection from the editor still flags a game the assessment passes', async () => {
  const checkout = fixture()
  const {calls, runtimes} = play(repairScript(checkout, ({prompt}) => (
    {criteria_verdicts: [visibleGrade('pass', 'Logo visible in ' + listedFrames(prompt)[0])], mvi_verdict: true}),
  {mvi_verdict: false, edits: 'Fixed the scene, but the Start button cannot be reached.'}))
  const state = await forge(checkout.unit, runtimes)
  assert.equal(state.error, undefined)
  assert.ok(calls[2].prompt.includes('mvi_verdict=false'))
  assert.ok(calls[2].prompt.includes('the Start button cannot be reached'))
  assert.equal(state.captures[1].verdict, 'pass')
  assert.equal(state.roles.editor.assessment.editor_mvi_verdict, false)
  assert.equal(state.roles.editor.assessment.mvi_verdict, true)
  assert.equal(state.result.editor.mvi_verdict, false)
  assert.equal(state.result.flagged, true)
})

const brokenAssessments = {
  'throws': () => { throw Error('assessor crashed') },
  'returns a malformed reply': () => ({criteria_verdicts: 'none'}),
}

for (const [label, assessment] of Object.entries(brokenAssessments)) {
  test('an assessment that ' + label + ' keeps the host-tested commit and flags the marked criterion', async () => {
    const checkout = fixture()
    const {git, unit} = checkout
    const {runtimes} = play(repairScript(checkout, assessment))
    const state = await forge(unit, runtimes)
    assert.equal(state.error, undefined)
    assert.equal(state.failed_stage, undefined)
    assert.equal(state.roles.editor.status, 'completed')
    assert.equal(state.roles.editor.assessment.status, 'failed')
    assert.match(state.roles.editor.assessment.error, /assessor crashed|Malformed/)
    assert.equal(git('log', '-1', '--format=%s'), 'editor: demo')
    assert.equal(state.last_verified_sha, git('rev-parse', 'HEAD'))
    assert.deepEqual(state.result.criteriaVerdicts, [plainPass])
    assert.equal(state.result.flagged, true)
    assert.equal(state.captures[1].citation, 'no verdict on the delivered commit')
  })
}

const uncountedPasses = {
  'an uncited pass': {grades: () => [visibleGrade('pass', 'The logo is on screen.')],
    citation: 'the evidence names no frame of this capture'},
  'a pass naming a longer file than the frame': {grades: frames => [visibleGrade('pass', frames[0] + '.bak shows it')],
    citation: 'the evidence names no frame of this capture'},
  'a duplicate verdict': {grades: frames => [visibleGrade('pass', frames[0]), visibleGrade('pass', frames[1])],
    citation: 'duplicate verdicts'},
}

for (const [label, {grades, citation}] of Object.entries(uncountedPasses)) {
  test(label + ' on a marked criterion leaves the unit flagged', async () => {
    const checkout = fixture()
    const {runtimes} = play([
      () => writerReply(checkout),
      ({prompt}) => editorReply([...grades(listedFrames(prompt)), plainPass]),
    ])
    const state = await forge(checkout.unit, runtimes)
    assert.equal(state.error, undefined)
    assert.equal(state.captures[0].outcome, 'complete')
    assert.equal(state.captures[0].citation, citation)
    assert.equal(state.result.flagged, true)
  })
}

test('a pass citing a writer frame after kept edits leaves the unit flagged', async () => {
  const checkout = fixture()
  let writerFrame
  const script = repairScript(checkout, () => ({criteria_verdicts: [visibleGrade('pass', 'Seen in ' + writerFrame)], mvi_verdict: true}))
  const editor = script[1]
  script[1] = call => {
    writerFrame = listedFrames(call.prompt)[0]
    return editor(call)
  }
  const state = await forge(checkout.unit, play(script).runtimes)
  assert.equal(state.error, undefined)
  assert.equal(writerFrame, state.captures[0].frames[0].path)
  assert.equal(state.captures[1].citation, 'the evidence names no frame of this capture')
  assert.equal(state.result.flagged, true)
})

const failedCaptures = {
  crash: {outcome: 'failed', reason: /^process failure: exit 3: engine exploded$/, exit_code: 3},
  partial: {outcome: 'partial', reason: /^process failure: exit 3: crashed after recording$/, exit_code: 3},
  hang: {outcome: 'failed', reason: /^timed out after \d+ ms$/, exit_code: null},
  silent: {outcome: 'failed', reason: /^no manifest: /, exit_code: 0},
  oneframe: {outcome: 'failed', reason: /^invalid manifest: frames needs at least two entries$/, exit_code: 0},
  flat: {outcome: 'failed', reason: /^invalid manifest: elapsed_ms must increase from one frame to the next$/, exit_code: 0},
  nolog: {outcome: 'failed', reason: /^invalid manifest: console_log console\.log does not exist$/, exit_code: 0},
  escape: {outcome: 'failed', reason: /^invalid manifest: frame image \.\.\/escaped\.png leaves the capture directory$/, exit_code: 0},
  symlink: {outcome: 'failed', reason: /^invalid manifest: frame image frame-001\.png leaves the capture directory$/, exit_code: 0},
  manifestlink: {outcome: 'failed', reason: /^invalid manifest: manifest capture\.json leaves the capture directory$/, exit_code: 0},
  killed: {outcome: 'failed', reason: /^process failure: killed by SIGKILL$/, exit_code: null},
}

for (const [scenario, expected] of Object.entries(failedCaptures)) {
  test('a ' + scenario + ' capture records why, leaves no process, and its criterion cannot pass', async t => {
    const checkout = fixture()
    endLeftovers(t, checkout)
    const {unit} = checkout
    unit.acceptance_captures = [{criterion_index: 1, argv: [scenario]}]
    if (scenario === 'killed') unit.observe_command = 'exec env ' + unit.observe_command
    const {calls, runtimes} = play([
      () => writerReply(checkout),
      () => editorReply([visibleGrade('pass', join(observeRuns(checkout)[0].folder, 'frame-000.png')), plainPass]),
    ])
    const state = await forge(unit, runtimes, null, scenario === 'hang' ? 2000 : undefined)
    assert.equal(state.error, undefined)
    assert.equal(calls.length, 2)
    const [capture] = state.captures
    assert.equal(capture.outcome, expected.outcome)
    assert.match(capture.reason, expected.reason)
    assert.equal(capture.exit_code, expected.exit_code)
    assert.equal(capture.evidence_dir, observeRuns(checkout)[0].folder)
    assert.ok(calls[1].prompt.includes(': ' + capture.outcome + ' (' + capture.reason + ')'), calls[1].prompt)
    if (expected.outcome === 'failed') assert.deepEqual(listedFrames(calls[1].prompt), [])
    else assert.equal(listedFrames(calls[1].prompt).length, 2)
    assert.equal(capture.verdict, 'pass')
    assert.equal(capture.citation, 'the capture is ' + expected.outcome + ', so no frame can support a pass')
    assert.equal(state.result.flagged, true)
    const pids = observeRuns(checkout).map(entry => entry.pid)
    if (scenario === 'hang') assert.equal(pids.length, 2)
    for (const pid of pids) assert.equal(alive(pid), false, 'process ' + pid + ' is still running')
    const saved = JSON.parse(readFileSync(join(capture.evidence_dir, '..', 'record.json'), 'utf8'))
    assert.equal(saved.captures[0].reason, capture.reason)
  })
}

test('a marker with no observe command is recorded as not configured and its criterion cannot pass', async () => {
  const checkout = fixture()
  const {unit, repo} = checkout
  delete unit.observe_command
  const {calls, runtimes} = play([
    () => writerReply(checkout),
    () => editorReply([visibleGrade('pass', 'It looked fine.'), plainPass]),
  ])
  const state = await forge(unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(state.captures[0].outcome, 'failed')
  assert.match(state.captures[0].reason, /^not configured: /)
  assert.equal(state.captures[0].evidence_dir, null)
  assert.match(calls[1].prompt, /Criterion 1, recorded at commit [0-9a-f]{40}: failed \(not configured: /)
  assert.equal(state.result.flagged, true)
  assert.ok(existsSync(join(repo, '.git', 'studio-captures', state.attempt, 'record.json')))
})

test('a complete capture that leaves a server behind leaves no process and the next capture binds the same port', async t => {
  const checkout = fixture()
  endLeftovers(t, checkout)
  const {unit} = checkout
  const port = String(await freePort())
  const second = 'The menu opens (observe: `server ' + port + '`)'
  unit.acceptance_criteria = [visible, second]
  unit.acceptance_captures = [{criterion_index: 1, argv: ['server', port]}, {criterion_index: 2, argv: ['server', port]}]
  const {runtimes} = play([
    () => writerReply(checkout),
    ({prompt}) => {
      const frames = listedFrames(prompt)
      return editorReply([visibleGrade('pass', frames[0]), {criterion: second, verdict: 'pass', evidence: frames[2]}])
    },
  ])
  const state = await forge(unit, runtimes)
  assert.equal(state.error, undefined)
  assert.deepEqual(state.captures.map(capture => [capture.criterion_index, capture.outcome, capture.exit_code]),
    [[1, 'complete', 0], [2, 'complete', 0]])
  const runs = observeRuns(checkout)
  assert.equal(runs.length, 4)
  for (const {pid} of runs) assert.equal(alive(pid), false, 'process ' + pid + ' is still running')
  assert.equal(state.result.flagged, false)
})

test('a capture that leaves a visible file in the checkout stops the run naming it', async () => {
  const checkout = fixture()
  const {unit, cwd} = checkout
  unit.acceptance_captures = [{criterion_index: 1, argv: ['litter']}]
  const {calls, runtimes} = play([() => writerReply(checkout)])
  const state = await forge(unit, runtimes)
  assert.equal(calls.length, 1)
  assert.equal(state.error, 'capture-left-files: the capture for criterion 1 left files in the checkout: stray.png')
  assert.equal(state.failed_stage, 'capture')
  assert.equal(state.roles.writer.status, 'completed')
  assert.equal(state.roles.editor.status, 'skipped')
  assert.equal(state.captures[0].outcome, 'complete')
  assert.ok(existsSync(join(cwd, 'stray.png')))
  assert.equal(state.resume[0], "Commit or stash the files the role left before resuming: 'stray.png'")
  assert.match(console.error.mock.calls[0].arguments[0], /stray\.png/)
})

test('a new visible file with a run-record name still stops the capture', async () => {
  const checkout = fixture()
  const {unit, cwd, git} = checkout
  writeFileSync(join(cwd, '.gitignore'), '')
  git('commit', '-qam', 'show run records in status')
  unit.base_sha = git('rev-parse', 'HEAD')
  const visibleFile = '.studio/output/impl_loop/demo/impl--demo--editor.json'
  unit.acceptance_captures = [{criterion_index: 1, argv: ['litter', visibleFile]}]
  const {calls, runtimes} = play([() => writerReply(checkout)])

  const state = await forge(unit, runtimes)

  assert.equal(calls.length, 1)
  assert.equal(state.failed_stage, 'capture')
  assert.equal(state.error, 'capture-left-files: the capture for criterion 1 left files in the checkout: ' + visibleFile)
})

test('a capture of the repaired game that leaves a file stops the run and keeps the editor\'s commit', async () => {
  const checkout = fixture()
  const {git, unit} = checkout
  unit.acceptance_captures = [{criterion_index: 1, argv: ['litterwhenfixed']}]
  const {calls, runtimes} = play(repairScript(checkout, () => assert.fail('no assessment may start')))
  const state = await forge(unit, runtimes)
  assert.equal(calls.length, 2)
  assert.match(state.error, /^capture-left-files: .*: stray\.png$/)
  assert.equal(state.failed_stage, 'capture')
  assert.equal(state.roles.editor.status, 'completed')
  assert.equal(git('log', '-1', '--format=%s'), 'editor: demo')
  const saved = JSON.parse(readFileSync(join(state.captures[0].evidence_dir, '..', 'record.json'), 'utf8'))
  assert.equal(saved.captures.length, 2)
  assert.deepEqual(saved.calls.map(call => call.role), ['writer', 'editor'])
})

const interruptedHost = `
import {writeFileSync} from 'node:fs'
import {forge} from ${JSON.stringify(new URL('../../forge_host.mjs', import.meta.url).href)}
const {unit, reply} = JSON.parse(process.env.INTERRUPTED_RUN)
const codex = async ({execution}) => {
  Object.assign(execution, {actual_runtime: 'codex', completed: true, session_id: 'writer'})
  writeFileSync('hello.txt', 'pass')
  return reply
}
await forge(unit, {codex})
`

async function until(condition, label) {
  for (let waited = 0; waited < 20000; waited += 50) {
    if (condition()) return
    await new Promise(resolve => setTimeout(resolve, 50))
  }
  assert.fail('gave up waiting until ' + label)
}

for (const signal of ['SIGINT', 'SIGTERM']) {
  test('a host stopped by ' + signal + ' during a capture takes the capture down with it', async t => {
    const checkout = fixture()
    endLeftovers(t, checkout)
    const {unit, cwd} = checkout
    unit.acceptance_captures = [{criterion_index: 1, argv: ['hang']}]
    const reply = {changes: ['hello.txt'], handoff: {unit_id: 'demo', tests, mvi_claimed: true, stage: 'writer',
      files_touched: ['hello.txt'], mutation_check: {performed: false, reason: 'not_configured'},
      base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    const running = spawn(process.execPath, ['--input-type=module', '-e', interruptedHost],
      {cwd, stdio: 'ignore', env: {...process.env, INTERRUPTED_RUN: JSON.stringify({unit, reply})}})
    const ended = new Promise(resolve => running.once('exit', (code, endedBy) => resolve(endedBy)))
    await until(() => observeRuns(checkout).length === 2, 'the capture and its child are running')
    running.kill(signal)
    assert.equal(await ended, signal)
    await until(() => observeRuns(checkout).every(({pid}) => !alive(pid)), 'the capture and its child are gone')
  })
}

test('two linked worktrees running the same unit keep separate evidence', async () => {
  const first = fixture('feature')
  const second = fixture('feature-two', first.repo)
  const states = []
  for (const checkout of [first, second]) {
    const {runtimes} = play([
      () => writerReply(checkout),
      ({prompt}) => editorReply([visibleGrade('pass', listedFrames(prompt)[0]), plainPass]),
    ])
    states.push(await forge(checkout.unit, runtimes))
  }
  const folders = states.map(state => state.captures[0].evidence_dir)
  const captures = join(first.repo, '.git', 'studio-captures')
  assert.deepEqual(folders, states.map(state => join(captures, state.attempt, 'writer-1')))
  assert.notEqual(folders[0], folders[1])
  for (const state of states) {
    assert.equal(state.result.flagged, false)
    const saved = JSON.parse(readFileSync(join(captures, state.attempt, 'record.json'), 'utf8'))
    assert.equal(saved.attempt, state.attempt)
    assert.equal(saved.unit_id, 'demo')
    assert.equal(readFileSync(saved.captures[0].frames[0].path, 'utf8'), 'logo at 0')
  }
})

test('record.json holds the usage of every writer, editor and assessment call, the retried one included', async () => {
  const checkout = fixture()
  const spent = [1, 2, 3, 4].map(count => ({input_tokens: count * 10, cached_input_tokens: count, output_tokens: count * 2}))
  const script = repairScript(checkout, ({prompt}) => (
    {criteria_verdicts: [visibleGrade('pass', listedFrames(prompt)[0])], mvi_verdict: true}))
  const spending = step => call => {
    assert.equal(call.execution.usage, null)
    call.execution.usage = spent[step]
    return script[Math.max(step - 1, 0)](call)
  }
  const refusedWriter = call => {
    call.execution.refused_commands = [{tool: 'Bash', path: null}]
    const reply = spending(0)(call)
    reply.handoff.unit_id = 'incorrect'
    return reply
  }
  const {calls, runtimes} = play([refusedWriter, spending(1), spending(2), spending(3)])
  const state = await forge(checkout.unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 4)
  assert.equal(state.result.flagged, false)
  const saved = JSON.parse(readFileSync(join(state.captures[0].evidence_dir, '..', 'record.json'), 'utf8'))
  assert.deepEqual(saved.calls, [
    {role: 'writer', call: 'first_try', usage: spent[0]},
    {role: 'writer', call: 'final', usage: spent[1]},
    {role: 'editor', call: 'final', usage: spent[2]},
    {role: 'assessment', call: 'final', usage: spent[3]},
  ])
  assert.equal(saved.mvi_verdict, true)
})

test('a unit with no marked criterion records nothing and makes no capture folder', async () => {
  const checkout = fixture()
  const {unit, repo} = checkout
  unit.acceptance_criteria = [plain]
  unit.acceptance_captures = []
  const {calls, runtimes} = play([
    () => writerReply(checkout),
    () => editorReply([plainPass], [change(checkout, 'notes.txt', 'kept')]),
  ])
  const state = await forge(unit, runtimes)
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 2)
  assert.equal(state.result.flagged, false)
  assert.deepEqual(state.captures, [])
  assert.doesNotMatch(calls[1].prompt, /Host evidence/)
  assert.deepEqual(observeRuns(checkout), [])
  assert.equal(existsSync(join(repo, '.git', 'studio-captures')), false)
})

test('a marked run that stops at the entry gate still records the writer call and its usage', async () => {
  const checkout = fixture()
  const usage = {input_tokens: 10, cached_input_tokens: 0, output_tokens: 2}
  const {calls, runtimes} = play([({execution}) => {
    execution.usage = usage
    const reply = writerReply(checkout)
    reply.handoff.mvi_claimed = false
    return reply
  }])

  const state = await forge(checkout.unit, runtimes)

  assert.equal(calls.length, 1)
  assert.equal(state.result.editorRan, false)
  assert.deepEqual(observeRuns(checkout), [])
  const saved = JSON.parse(readFileSync(join(checkout.repo, '.git', 'studio-captures', state.attempt, 'record.json'), 'utf8'))
  assert.deepEqual(saved.captures, [])
  assert.deepEqual(saved.calls, [{role: 'writer', call: 'final', usage}])
})

const baseGateSourceSha256 = '1393a753b9187f412ceb8d4326d280a1b5fb3f4e5ff729f6e09649093f64eeb3'

test('the exit gate that carries the citation rule has a different digest from the gate before it', () => {
  const gateSource = unconfirmedCriteria.toString() + '\n' + passesExitGate.toString()
  assert.match(gateSource, /citesFrame/)
  assert.notEqual(createHash('sha256').update(gateSource).digest('hex'), baseGateSourceSha256)
})

test('a replay records the run itself and render-editor reproduces its request from the recorded captures', async () => {
  const checkout = fixture()
  const {git, unit, cwd} = checkout
  for (const [path, content] of [['hello.txt', 'pass'], ['scene.txt', 'logo']]) {
    writeFileSync(join(cwd, path), content)
    git('add', path)
  }
  git('commit', '-qm', 'writer: demo')
  const writer = {unit_id: 'demo', base_sha: unit.base_sha, writer_sha: git('rev-parse', 'HEAD'),
    files_touched: ['hello.txt', 'scene.txt'], tests, mvi_claimed: true,
    mutation_check: {performed: false, reason: 'not_configured'}, load_bearing: [], stage: 'writer'}
  const {calls, runtimes} = play([
    ({prompt}) => editorReply([visibleGrade('pass', listedFrames(prompt)[0]), plainPass]),
  ])
  const state = await forge(unit, runtimes, {writer})
  assert.equal(state.error, undefined)
  assert.equal(calls.length, 1)
  assert.equal(state.result.flagged, false)
  assert.equal(state.captures[0].commit, writer.writer_sha)
  const render = captures => {
    const item = {unit, writer, checkpoint: writer.writer_sha, runtime: 'claude', model: 'editor-pin',
      gate_runs: state.roles.writer.host_test.runs, captures}
    const result = spawnSync(process.execPath, [host, 'render-editor'], {input: JSON.stringify([item]), encoding: 'utf8',
      env: {...process.env, STUDIO_FORGE_PYTHON: process.env.STUDIO_FORGE_PYTHON || 'python3'}})
    assert.equal(result.status, 0, result.stderr)
    return JSON.parse(result.stdout)[0]
  }
  const recorded = state.captures.map(capture => ({...capture, verdict: null, citation: null}))
  const rendered = render(recorded)
  assert.equal(rendered.request.prompt, calls[0].prompt)
  assert.equal(rendered.request_sha256, state.roles.editor.request_sha256)
  assert.notEqual(render([]).request_sha256, rendered.request_sha256)
  assert.doesNotMatch(render([]).request.prompt, /Host evidence/)
  assert.equal(dirname(recorded[0].evidence_dir), join(checkout.repo, '.git', 'studio-captures', state.attempt))
})
