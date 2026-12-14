import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {chmodSync, lstatSync, mkdtempSync, mkdirSync, readFileSync, statSync, symlinkSync, writeFileSync, existsSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {delimiter, join} from 'node:path'
import {randomUUID} from 'node:crypto'
import {forge, editorCommands, commentCheckCommand} from '../../../studio/forge_host.mjs'
import {runLoop} from '../../../studio/forge_loop.mjs'

const grade = {criterion: 'Works.', verdict: 'pass', evidence: 'test -f hello.txt returned 0'}
const tests = {command: 'test -f hello.txt', passed: true, exit_code: 0}
const writer = {unit_id: 'demo', tests, mvi_claimed: true, stage: 'writer', files_touched: ['hello.txt'],
  mutation_check: {performed: false, reason: 'not_configured'}}
const editor = {unit_id: 'demo', tests, mvi_verdict: true, stage: 'editor', edits: 'Reviewed',
  criteria_verdicts: [grade], reverted: false, committed: true}

test('the portable loop checks recorded handoffs at both gates', async () => {
  for (const [w, e, enabled, flagged] of [
    [writer, editor, true, false], [writer, {...editor, criteria_verdicts: []}, true, true],
    [writer, {...editor, criteria_verdicts: [{...grade, verdict: 'fail'}]}, true, true],
    [{...writer, stuck: 'fixture', mvi_claimed: false}, null, true, true],
    [writer, null, false, true], [writer, {...editor, tests: {...tests, passed: false}}, true, true],
  ]) {
    const unit = {unit_id: 'demo', acceptance_criteria: ['Works.'], editor_enabled: enabled, model: 'sonnet',
      launched_at: '2026-11-26T00:00:00+00:00'}
    const events = []
    const host = {phase: () => {}, log: () => {}, agent: async (_, opt) => {
      events.push([opt.label, opt.model])
      return structuredClone(opt.phase === 'Writer' ? w : e)
    }}
    const portable = await runLoop(unit, host)
    assert.equal(portable.delivered, false)
    assert.equal(portable.pendingCommentCheck, true)
    assert.deepEqual(events[0], ['writer:demo', 'sonnet'])
    if (e) assert.deepEqual(events[1], ['editor:demo', 'opus'])
    assert.equal(portable.flagged, flagged)
  }
})

function fixture() {
  const base = mkdtempSync(join(tmpdir(), 'forge-check-'))
  const repo = join(base, 'main')
  const cwd = join(base, 'linked')
  mkdirSync(repo)
  const git = (dir, ...args) => execFileSync('git', args, {cwd: dir, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe']}).trim()
  git(repo, 'init', '-b', 'main')
  git(repo, 'config', 'user.name', 'Test')
  git(repo, 'config', 'user.email', 'test@example.test')
  writeFileSync(join(repo, '.gitignore'), '.studio/output/\n')
  git(repo, 'add', '.gitignore')
  git(repo, 'commit', '-qm', 'initial')
  git(repo, 'worktree', 'add', '-qb', 'feature', cwd)
  const runGit = (...args) => git(cwd, ...args)
  const sha = runGit('rev-parse', 'HEAD')
  const unit = {unit_id: 'demo', work_dir: cwd, check_command: 'check-demo', resume_command: 'run-demo', starting_branch: 'feature', branch: 'feature',
    base_sha: sha, launched_at: '2026-11-26T00:00:00+00:00', title: 'Works', instructions: 'Build', acceptance_criteria: ['Works.'],
    test_command: 'test "$(cat hello.txt)" = pass', static_checks: [], require_mutation_check: false,
    gate: {test_command: 'test "$(cat hello.txt)" = pass', suites: {}, gate_config: null},
    roles: {writer: {runtime: 'codex', model: null}, editor: {runtime: 'claude', model: null}}}
  return {cwd, git: runGit, unit}
}

for (const scenario of ['pass', 'separate pins', 'missing grade', 'red writer', 'red editor', 'bad pin', 'malformed',
  'wrong unit', 'wrong hash', 'extra file', 'unexpected commit', 'branch movement', 'concurrent']) {
  test('linked worktree: ' + scenario, async () => {
    const {cwd, git, unit} = fixture()
    let count = 0
    if (scenario === 'bad pin') unit.roles.writer.model = 'requested'
    if (scenario === 'separate pins') {
      unit.roles.writer.model = 'writer-pin'
      unit.roles.editor.model = 'editor-pin'
    }
    const adapter = async ({execution, model}) => {
      count++
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true, session_id: 'session-' + count})
      if (scenario === 'separate pins') {
        assert.equal(model, count === 1 ? 'writer-pin' : 'editor-pin')
        execution.observed_models.push(model)
      }
      if (count === 1) {
        if (scenario === 'concurrent') await assert.rejects(forge(unit, {codex: adapter}), /owns this worktree/)
        writeFileSync(join(cwd, 'hello.txt'), scenario === 'red writer' ? 'fail' : 'pass')
        return {changes: [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}],
          handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
      }
      if (scenario === 'malformed') return {}
      if (scenario === 'unexpected commit') git('commit', '--allow-empty', '-qm', 'external')
      if (scenario === 'branch movement') git('switch', '-qc', 'other')
      if (scenario === 'extra file') writeFileSync(join(cwd, 'unrelated'), 'keep')
      const changes = []
      if (scenario === 'red editor' || scenario === 'wrong hash') {
        writeFileSync(join(cwd, 'hello.txt'), 'failed edit')
        changes.push({path: 'hello.txt', blob: scenario === 'wrong hash' ? 'incorrect' : git('hash-object', 'hello.txt')})
      }
      return {changes, handoff: {...editor, files_touched: changes.map(c => c.path),
        unit_id: scenario === 'wrong unit' ? 'other' : 'demo',
        criteria_verdicts: scenario === 'missing grade' ? [] : [grade]}}
    }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    if (['red writer', 'bad pin'].includes(scenario)) {
      assert.equal(count, 1)
      assert.equal(state.roles.editor.status, 'skipped')
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      if (scenario === 'bad pin') assert.equal(state.failed_stage, 'writer')
      else assert.equal(state.result.flagged, true)
      return
    }
    assert.equal(count, 2)
    if (['pass', 'separate pins', 'concurrent', 'missing grade', 'red editor'].includes(scenario)) {
      assert.equal(state.error, undefined)
      for (const [role, record] of Object.entries(state.roles)) {
        const pin = scenario === 'separate pins' ? role + '-pin' : null
        assert.equal(record.requested_model, pin)
        assert.deepEqual(record.observed_models, pin ? [pin] : [])
      }
      assert.equal(state.result.flagged, ['missing grade', 'red editor'].includes(scenario))
      if (scenario === 'red editor') {
        assert.equal(state.result.editor.reverted, true)
        assert.equal(state.result.editor.tests.passed, true)
        assert.equal(state.result.editor.reverted_edit_tests.passed, false)
      }
      assert.equal(git('status', '--porcelain'), '')
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
      assert.equal(state.last_verified_sha, git('rev-parse', 'HEAD'))
    } else {
      assert.equal(state.failed_stage, 'editor')
      assert.equal(git('show', state.last_verified_sha + ':hello.txt'), 'pass')
      if (scenario === 'extra file') assert.ok(existsSync(join(cwd, 'unrelated')))
      if (scenario === 'wrong hash') assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'failed edit')
      if (scenario === 'unexpected commit') assert.equal(git('log', '-1', '--format=%s'), 'external')
      if (scenario === 'branch movement') assert.equal(git('branch', '--show-current'), 'other')
    }
  })
}

for (const scenario of ['verified writer', 'unverified writer']) {
  test('a rejected ' + scenario + ' reply is recorded and the next run can start', async () => {
    const {cwd, git, unit} = fixture()
    let calls = 0
    const rejected = async ({execution}) => {
      calls++
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true, session_id: 'rejected'})
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      const blob = scenario === 'verified writer' ? git('hash-object', 'hello.txt') : 'incorrect'
      return {changes: [{path: 'hello.txt', blob}],
        handoff: {...writer, unit_id: 'guessed', base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    }
    const state = await forge(unit, {codex: rejected, claude: rejected})
    assert.equal(calls, 1)
    assert.equal(state.failed_stage, 'writer')
    assert.match(state.error, /^Wrong handoff identity/)
    const journal = JSON.parse(readFileSync(state.record, 'utf8'))
    assert.equal(journal.roles.writer.rejected_reply.handoff.unit_id, 'guessed')
    assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
    if (scenario === 'unverified writer') {
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
      assert.equal(git('stash', 'list'), '')
      return
    }
    assert.equal(git('status', '--porcelain'), '')
    assert.match(git('stash', 'list'), new RegExp(state.attempt))
    assert.match(state.error, /git stash list/)
    const retry = await forge(unit, {codex: rejected, claude: rejected})
    assert.equal(calls, 2)
    assert.equal(retry.failed_stage, 'writer')
    git('stash', 'pop', '-q', 'stash@{1}')
    assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
  })
}

test('branch switch rejects an intervening commit before dispatch', async () => {
  const {cwd, git, unit} = fixture()
  const hooks = join(cwd, '.git-hooks')
  mkdirSync(hooks)
  writeFileSync(join(hooks, 'post-checkout'), '#!/bin/sh\ngit commit -q --allow-empty -m intervening\n', {mode: 0o755})
  git('add', '.git-hooks')
  git('commit', '-qm', 'prepare checkout hook')
  git('config', 'core.hooksPath', hooks)
  unit.base_sha = git('rev-parse', 'HEAD')
  unit.branch = 'target'
  const state = await forge(unit, {codex: () => assert.fail('unexpected dispatch')})
  assert.match(state.error, /Branch or HEAD moved/)
  assert.equal(state.failed_stage, 'preflight')
  assert.equal(state.roles.writer.status, 'skipped')
  assert.equal(git('log', '-1', '--format=%s'), 'intervening')
})

test('a concurrently staged file cannot enter the writer checkpoint', async () => {
  const {cwd, git, unit} = fixture()
  const bin = mkdtempSync(join(tmpdir(), 'forge-snapshot-'))
  writeFileSync(join(bin, 'git'), `#!/bin/sh
PATH=\${PATH#*:}
if [ "$2" = write-tree ]; then
  echo keep > unrelated
  git add -- unrelated || exit 1
fi
exec git "$@"
`, {mode: 0o755})
  const originalPath = process.env.PATH
  process.env.PATH = bin + delimiter + originalPath
  try {
    const adapter = async ({execution}) => {
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      return {changes: [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}],
        handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    assert.equal(state.failed_stage, 'writer')
    assert.equal(state.error, 'Unexpected staged paths')
    assert.equal(state.roles.editor.status, 'skipped')
    assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
    assert.equal(readFileSync(join(cwd, 'unrelated'), 'utf8'), 'keep\n')
  } finally {
    process.env.PATH = originalPath
  }
})

function wrapGit(script) {
  const bin = mkdtempSync(join(tmpdir(), 'forge-git-'))
  writeFileSync(join(bin, 'git'), '#!/bin/sh\nPATH=${PATH#*:}\n' + script + '\nexec git "$@"\n', {mode: 0o755})
  const originalPath = process.env.PATH
  process.env.PATH = bin + delimiter + originalPath
  return () => { process.env.PATH = originalPath }
}

function writerReply(unit, changes, filesTouched = changes.map(change => change.path)) {
  return {changes, handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha, files_touched: filesTouched}}
}

function writeHello({cwd, git}) {
  writeFileSync(join(cwd, 'hello.txt'), 'pass')
  return {path: 'hello.txt', blob: git('hash-object', 'hello.txt')}
}

function stashedHello({cwd, git, unit}, state) {
  assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
  assert.equal(git('status', '--porcelain'), '')
  assert.equal(existsSync(join(cwd, 'hello.txt')), false)
  assert.match(git('stash', 'list'), new RegExp(state.attempt))
  assert.equal(git('show', 'stash@{0}^3:hello.txt'), 'pass')
}

const ownCommand = '.claude/commands/foo.md'
const setupRemedy = 'run /motora:studio-setup and accept moving your commands and skills out of .claude/, then run /motora:forge again'

for (const scenario of ['clean reply', 'reply with files', 'unusable handoff']) {
  test('protected writer refusal: ' + scenario, async () => {
    const checkout = fixture()
    const {cwd, git, unit} = checkout
    unit.roles.writer.runtime = 'claude'
    unit.roles.editor.runtime = 'codex'
    const cause = 'Claude returned an unusable structured handoff'
    const state = await forge(unit, {claude: ({execution}) => {
      execution.refused_commands = [{tool: 'Edit', path: ownCommand}]
      const changes = scenario === 'clean reply' ? [] : [writeHello(checkout)]
      if (scenario === 'unusable handoff') throw Error(cause)
      Object.assign(execution, {actual_runtime: 'claude', completed: true})
      const reply = writerReply(unit, changes)
      reply.handoff.stuck = 'Cannot edit command'
      return reply
    }})
    const message = 'protected-path: the writer was refused an edit to ' + ownCommand + '. ' + setupRemedy
    assert.equal(state.failed_stage, 'writer')
    assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
    if (scenario === 'reply with files') {
      stashedHello(checkout, state)
      assert.ok(state.error.startsWith(message))
      assert.ok(state.error.includes(state.roles.writer.stashed_as))
    } else {
      assert.equal(git('stash', 'list'), '')
      assert.equal(state.roles.writer.stashed_as, undefined)
      if (scenario === 'clean reply') assert.equal(state.error, message)
      else {
        assert.ok(state.error.startsWith(message) && state.error.endsWith(cause), state.error)
        assert.doesNotMatch(state.error, /stash/)
        assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
      }
    }
  })
}

test('protected refusals name settings, hooks, installed files and other files by their lexical path', async () => {
  const {cwd, git, unit} = fixture()
  const outside = join(cwd, '..', 'private-target')
  writeFileSync(outside, 'outside')
  mkdirSync(join(cwd, '.claude/commands'), {recursive: true})
  symlinkSync(outside, join(cwd, '.claude/settings.local.json'))
  symlinkSync(outside, join(cwd, ownCommand))
  writeFileSync(join(cwd, 'inside-settings.json'), '{}')
  symlinkSync('../inside-settings.json', join(cwd, '.claude/settings.json'))
  git('add', '-f', '.claude', 'inside-settings.json')
  git('commit', '-qm', 'link settings')
  unit.base_sha = git('rev-parse', 'HEAD')
  unit.studio_owned = ['.claude/commands/forge.md']
  const settings = '/motora:forge roles may not change settings or hooks; make this change yourself'
  const remedies = [
    ['.claude/settings.local.json', settings], ['.claude/settings.json', settings],
    ['.claude/hooks/check', settings], [unit.studio_owned[0], 'this file was installed by Studio; fix it in Studio, and run motora migrate to retire the installed copy'],
    [ownCommand, setupRemedy],
    ['.claude/agents/demo.md', '/motora:forge roles cannot edit files under .claude/; make this change yourself'],
  ]
  const state = await forge(unit, {codex: ({execution}) => {
    execution.refused_commands = remedies.map(([path]) => ({tool: 'Write', path}))
    return writerReply(unit, [])
  }})
  assert.match(state.error, /^protected-path:/)
  for (const [path, remedy] of remedies) {
    assert.ok(state.error.includes('the writer was refused an edit to ' + path + '. ' + remedy), state.error)
  }
  const record = readFileSync(state.record, 'utf8')
  assert.doesNotMatch(record, /private-target/)
  assert.deepEqual(JSON.parse(record).roles.writer.refused_commands.map(entry => entry.path), remedies.map(([path]) => path))
})

test('protected linked skill refusals on existing and new files allow delivery', async () => {
  const checkout = fixture()
  const {cwd, unit, git} = checkout
  const path = '.claude/skills/demo/SKILL.md'
  const newFile = '.claude/skills/demo/nested/NEW.md'
  mkdirSync(join(cwd, 'claude-sources/skills/demo'), {recursive: true})
  writeFileSync(join(cwd, 'claude-sources/skills/demo/SKILL.md'), 'skill')
  mkdirSync(join(cwd, '.claude/skills'), {recursive: true})
  symlinkSync('../../claude-sources/skills/demo', join(cwd, '.claude/skills/demo'))
  git('add', '.claude', 'claude-sources')
  git('commit', '-qm', 'link skill directory')
  unit.base_sha = git('rev-parse', 'HEAD')
  const state = await forge(unit, {
    codex: ({execution}) => {
      Object.assign(execution, {actual_runtime: 'codex', completed: true})
      return writerReply(unit, [writeHello(checkout)])
    },
    claude: ({execution}) => {
      Object.assign(execution, {actual_runtime: 'claude', completed: true,
        refused_commands: [{tool: 'Edit', path}, {tool: 'Write', path: newFile}]})
      return {changes: [], handoff: editor}
    },
  })
  assert.equal(state.error, undefined)
  assert.equal(state.result.delivered, true)
  assert.deepEqual(state.roles.editor.refused_commands, [
    {tool: 'Edit', path, kind: 'linked'}, {tool: 'Write', path: newFile, kind: 'linked'},
  ])
})

test('a protected file in the editor manifest stops review and restores the writer checkpoint', async () => {
  const checkout = fixture()
  const {cwd, unit, git} = checkout
  const state = await forge(unit, {
    codex: ({execution}) => {
      Object.assign(execution, {actual_runtime: 'codex', completed: true})
      return writerReply(unit, [writeHello(checkout)])
    },
    claude: ({execution}) => {
      Object.assign(execution, {actual_runtime: 'claude', completed: true})
      mkdirSync(join(cwd, '.claude/commands'), {recursive: true})
      writeFileSync(join(cwd, ownCommand), 'demo')
      return {changes: [{path: ownCommand, blob: git('hash-object', '--', ownCommand)}],
        handoff: {...editor, files_touched: [ownCommand]}}
    },
  })
  assert.equal(state.error, 'protected-path: the editor changed ' + ownCommand + '. ' + setupRemedy)
  assert.equal(state.failed_stage, 'editor')
  assert.equal(git('rev-parse', 'HEAD'), state.last_verified_sha)
  assert.equal(git('log', '-1', '--format=%s'), 'writer: demo')
  assert.equal(existsSync(join(cwd, ownCommand)), false)
})

for (const runtime of ['claude', 'codex']) {
  test('protected change manifest from ' + runtime + ' names the listed link target', async () => {
    const checkout = fixture()
    const {cwd, unit, git} = checkout
    unit.roles.writer.runtime = runtime
    unit.roles.editor.runtime = runtime === 'claude' ? 'codex' : 'claude'
    unit.studio_owned = [ownCommand]
    mkdirSync(join(cwd, '.claude/commands'), {recursive: true})
    symlinkSync('../../hello.txt', join(cwd, ownCommand))
    git('add', ownCommand)
    git('commit', '-qm', 'link command')
    unit.base_sha = git('rev-parse', 'HEAD')
    const state = await forge(unit, {[runtime]: ({execution}) => {
      Object.assign(execution, {actual_runtime: runtime, completed: true})
      const {blob} = writeHello(checkout)
      return writerReply(unit, [{path: ownCommand, blob}])
    }})
    assert.ok(state.error.startsWith('protected-path: the writer changed ' + ownCommand +
      '. edit and list the file it points to: `hello.txt`'), state.error)
    assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
    assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
  })
}

const writerRefusals = [
  {refusal: 'a change missing from the handoff files_touched', stage: 'writer',
    error: /^Changes absent from handoff\.files_touched; the writer's files are stashed as/,
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout)], ['elsewhere.txt']),
    preserved: stashedHello},
  {refusal: 'a change the role reports but never made', stage: 'writer',
    error: /^Ambiguous edits; preserving checkout$/,
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout), {path: 'ghost.txt', blob: 'a'.repeat(40)}]),
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
      assert.equal(git('stash', 'list'), '')
    }},
  {refusal: 'a symlink', stage: 'writer',
    error: /^Unsupported file type; preserving checkout$/,
    reply: checkout => {
      const hello = writeHello(checkout)
      symlinkSync('hello.txt', join(checkout.cwd, 'link'))
      return writerReply(checkout.unit, [hello, {path: 'link', blob: checkout.git('hash-object', 'link')}])
    },
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.ok(lstatSync(join(cwd, 'link')).isSymbolicLink())
      assert.equal(git('stash', 'list'), '')
    }},
  {refusal: 'a change of file mode', stage: 'writer',
    error: /^Unverified file mode change; preserving checkout$/,
    reply: checkout => {
      chmodSync(join(checkout.cwd, '.gitignore'), 0o755)
      const gitignore = {path: '.gitignore', blob: checkout.git('hash-object', '.gitignore')}
      return writerReply(checkout.unit, [gitignore, writeHello(checkout)])
    },
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(statSync(join(cwd, '.gitignore')).mode & 0o777, 0o755)
      assert.equal(git('stash', 'list'), '')
    }},
  {refusal: 'an index that changes between the comment check and the commit', stage: 'writer',
    error: /^Content changed after comment verification$/,
    arrange: () => wrapGit('if [ "$2" = write-tree ] && [ -z "$GIT_INDEX_FILE" ]; then\n' +
      '  echo keep > unrelated\n  git add -- unrelated || exit 1\nfi'),
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout)]),
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
      assert.equal(readFileSync(join(cwd, 'unrelated'), 'utf8'), 'keep\n')
    }},
  {refusal: 'a branch switch right after the commit lands', stage: 'writer',
    error: /^Unexpected commit$/,
    arrange: () => wrapGit('if [ "$2" = update-ref ]; then\n  git "$@" || exit 1\n  exec git switch -q -c elsewhere\nfi'),
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout)]),
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('branch', '--show-current'), 'elsewhere')
      assert.equal(git('rev-parse', 'feature^'), unit.base_sha)
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
    }},
  {refusal: 'run records committed to the branch', stage: 'preflight',
    error: /^Run records are tracked; refusing to overwrite them$/,
    arrange: ({cwd, git, unit}) => {
      const records = join(cwd, '.studio', 'output', 'impl_loop', 'demo')
      mkdirSync(records, {recursive: true})
      writeFileSync(join(records, 'impl--demo--writer.json'), '{"kept": true}\n')
      git('add', '-f', '.studio')
      git('commit', '-qm', 'track run records')
      unit.base_sha = git('rev-parse', 'HEAD')
      return () => {}
    },
    reply: () => assert.fail('unexpected dispatch'),
    preserved: ({cwd, git, unit}) => {
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(git('status', '--porcelain'), '')
      const record = join(cwd, '.studio', 'output', 'impl_loop', 'demo', 'impl--demo--writer.json')
      assert.equal(readFileSync(record, 'utf8'), '{"kept": true}\n')
    }},
  {refusal: 'a role that never completed', stage: 'writer', execution: {completed: false},
    error: /^Role did not complete; the writer's files are stashed as/,
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout)]),
    preserved: stashedHello},
  {refusal: 'a role served by another runtime', stage: 'writer', execution: {actual_runtime: 'claude'},
    error: /^Role did not complete; the writer's files are stashed as/,
    reply: checkout => writerReply(checkout.unit, [writeHello(checkout)]),
    preserved: stashedHello},
]

for (const row of writerRefusals) {
  test('the host refuses ' + row.refusal + ' and preserves the checkout', async () => {
    const checkout = fixture()
    const restore = row.arrange ? row.arrange(checkout) : () => {}
    let state
    try {
      const adapter = async ({execution}) => {
        Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true}, row.execution)
        return row.reply(checkout)
      }
      state = await forge(checkout.unit, {codex: adapter, claude: adapter})
    } finally {
      restore()
    }
    assert.equal(state.failed_stage, row.stage)
    assert.match(state.error, row.error)
    assert.equal(state.roles.editor.status, 'skipped')
    row.preserved(checkout, state)
  })
}

for (const [label, replay] of [
  ['no writer handoff', {}],
  ['a writer handoff without writer_sha', {writer: {...writer}}],
  ['a writer handoff whose writer_sha is not text', {writer: {...writer, writer_sha: 7}}],
]) {
  test('a replay with ' + label + ' is refused before Forge takes the worktree', async () => {
    const {git, unit} = fixture()
    await assert.rejects(forge(unit, {claude: () => assert.fail('unexpected dispatch')}, replay),
      /^Error: Replayed writer handoff is missing its writer SHA$/)
    assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
    assert.equal(existsSync(join(git('rev-parse', '--absolute-git-dir'), 'studio-forge.lock')), false)
  })
}

for (const writerRuntime of ['codex', 'claude']) {
  for (const editorRuntime of ['codex', 'claude']) {
    test('dispatches ' + writerRuntime + ' writer and ' + editorRuntime + ' editor with their own pins', async () => {
      const {cwd, git, unit} = fixture()
      unit.roles = {writer: {runtime: writerRuntime, model: 'writer-pin'},
        editor: {runtime: editorRuntime, model: 'editor-pin'}}
      const calls = []
      const adapter = runtime => async ({model, execution, prompt, cwd: actualCwd}) => {
        const stage = calls.length === 0 ? 'writer' : 'editor'
        const session = randomUUID()
        calls.push([stage, runtime, model, session])
        assert.equal(actualCwd, cwd)
        assert.equal(execution.session_id, null)
        assert.deepEqual(execution.observed_models, [])
        assert.match(prompt, /Works\./)
        assert.equal(prompt.includes('Do not edit files under .claude/. When one is a link, edit the file it points to and list that path.'),
          stage === 'writer')
        assert.ok(prompt.includes('unit_id ' + JSON.stringify(unit.unit_id) + ' and stage ' + JSON.stringify(stage)))
        Object.assign(execution, {actual_runtime: runtime, completed: true, session_id: session,
          observed_models: [model]})
        if (stage === 'writer') {
          assert.match(prompt, /You are the WRITER/)
          writeFileSync(join(cwd, 'hello.txt'), 'pass')
          return {changes: [{path: 'hello.txt', blob: git('hash-object', '--', 'hello.txt')}],
            handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
        }
        const writerSha = git('rev-parse', 'HEAD')
        assert.notEqual(writerSha, unit.base_sha)
        assert.ok(prompt.includes(unit.base_sha + '..' + writerSha))
        assert.match(prompt, /Writer handoff:/)
        return {changes: [], handoff: editor}
      }
      const adapters = {claude: adapter('claude'), codex: adapter('codex')}
      if (writerRuntime === editorRuntime) {
        await assert.rejects(forge(unit, adapters), /opposite runtime/)
        assert.deepEqual(calls, [])
        return
      }
      const state = await forge(unit, adapters)
      assert.equal(state.error, undefined)
      assert.equal(state.result.flagged, false)
      assert.deepEqual(state.result.criteriaVerdicts, [grade])
      assert.deepEqual(calls.map(call => call.slice(0, 3)), [
        ['writer', writerRuntime, 'writer-pin'], ['editor', editorRuntime, 'editor-pin'],
      ])
      assert.notEqual(calls[0][3], calls[1][3])
      const journal = JSON.parse(readFileSync(state.record, 'utf8'))
      for (const [role, runtime, pin, session] of calls) {
        const record = journal.roles[role]
        assert.equal(record.requested_runtime, runtime)
        assert.equal(record.actual_runtime, runtime)
        assert.equal(record.requested_model, pin)
        assert.deepEqual(record.observed_models, [pin])
        assert.equal(record.session_id, session)
        assert.equal(record.completed, true)
        assert.equal(record.host_test.passed, true)
      }
    })
  }
}

for (const offender of ['writer', 'editor']) {
  test('added ' + offender + ' comment blocks a green Forge run', async () => {
    const {cwd, git, unit} = fixture()
    unit.test_command = 'true'
    unit.gate.test_command = 'true'
    const adapter = async ({execution}) => {
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
      const role = existsSync(join(cwd, 'app.py')) ? 'editor' : 'writer'
      writeFileSync(join(cwd, 'app.py'), role === offender ? 'x = 2 # note\n' : 'x = 1\n')
      return {changes: [{path: 'app.py', blob: git('hash-object', 'app.py')}],
        handoff: {...(role === 'writer' ? {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha} : editor),
          files_touched: ['app.py']}}
    }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    assert.equal(state.failed_stage, offender)
    assert.match(state.error, /app\.py:1: agent-added code comment/)
    assert.equal(state.result?.delivered, undefined)
    assert.equal(git('rev-parse', 'HEAD'), state.last_verified_sha)
    assert.equal(git('diff', '--cached', '--name-only'), '')
    if (offender === 'writer') assert.equal(state.roles.editor.status, 'skipped')
  })
}

for (const offender of ['writer', 'editor']) {
  test('the ' + offender + ' can find and delete its own comment with the check its prompt names', async () => {
    const {cwd, git, unit} = fixture()
    unit.test_command = 'true'
    unit.gate.test_command = 'true'
    const originalPython = process.env.STUDIO_FORGE_PYTHON
    const bin = join(mkdtempSync(join(tmpdir(), 'forge-python-')), 'python env')
    mkdirSync(bin)
    writeFileSync(join(bin, 'python3'), '#!/bin/sh\nexec python3 "$@"\n', {mode: 0o755})
    process.env.STUDIO_FORGE_PYTHON = join(bin, 'python3')
    const checks = []
    const adapter = async ({prompt, execution}) => {
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
      const role = existsSync(join(cwd, 'app.py')) ? 'editor' : 'writer'
      const command = prompt.match(/Before you return, run (.+) and fix what it names until it prints nothing\./)[1]
      const check = () => {
        try { execFileSync('sh', ['-c', command], {cwd, stdio: 'pipe'}); return '' }
        catch (failure) { return String(failure.stderr) }
      }
      writeFileSync(join(cwd, 'app.py'), role === offender ? 'x = 2 # note\n' : 'x = 1\n')
      const before = check()
      writeFileSync(join(cwd, 'app.py'), role === 'writer' ? 'x = 1\n' : 'x = 2\n')
      checks.push({role, before, after: check()})
      return {changes: [{path: 'app.py', blob: git('hash-object', 'app.py')}],
        handoff: {...(role === 'writer' ? {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha} : editor),
          files_touched: ['app.py']}}
    }
    try {
      const state = await forge(unit, {codex: adapter, claude: adapter})
      assert.equal(state.error, undefined)
      assert.equal(state.result.delivered, true)
      const caught = checks.find(entry => entry.role === offender)
      assert.match(caught.before, /app\.py:1: agent-added code comment/)
      assert.equal(caught.after, '')
      assert.ok(editorCommands(unit, {base_sha: 'a', writer_sha: 'b'}).includes(commentCheckCommand(unit)))
    } finally {
      if (originalPython === undefined) delete process.env.STUDIO_FORGE_PYTHON
      else process.env.STUDIO_FORGE_PYTHON = originalPython
    }
  })
}

const reviewed = {base_sha: 'a', writer_sha: 'b'}

test('a Claude editor may run the observe command with the arguments its prompt asks for', () => {
  const unit = {work_dir: '/repo', test_command: 'pytest -q', observe_command: 'node tools/capture.mjs',
    static_checks: [], require_mutation_check: false}
  const commands = editorCommands(unit, reviewed)
  assert.ok(commands.includes('node tools/capture.mjs'))
  assert.ok(commands.includes('node tools/capture.mjs *'))
  assert.ok(commands.includes('pytest -q'))
  assert.ok(!commands.includes('pytest -q *'))
  assert.ok(commands.includes('git -C "/repo" diff a..b'))
  const plain = editorCommands({...unit, observe_command: ''}, reviewed)
  assert.deepEqual(plain.filter(command => command.endsWith(' *') && !command.startsWith('git ')), [])
})

test('a Claude editor may pass flags and paths around the range of the writer\'s diff, and no other range', () => {
  const unit = {work_dir: '/repo', test_command: 'pytest -q', static_checks: [], require_mutation_check: false}
  const rules = editorCommands(unit, {base_sha: 'a', writer_sha: 'b'})
  const pattern = rule => new RegExp('^' + rule.split('*').map(part => part.replace(/[.+?^${}()|[\]\\]/g, '\\$&')).join('.*') + '$')
  const allowed = command => rules.some(rule => pattern(rule).test(command))
  for (const args of ['a..b', '--stat a..b', 'a..b --stat', 'a..b -- studio/x.py', '--stat a..b -- studio/x.py']) {
    assert.ok(allowed('git -C "/repo" diff ' + args), args)
    assert.ok(allowed('git -C /repo diff ' + args), args)
  }
  assert.ok(!allowed('git -C "/repo" diff --stat main..HEAD'))
  assert.ok(!allowed('git -C "/repo" diff main..HEAD'))
})

test('a Claude editor may run each part of a compound approved command', () => {
  const unit = {work_dir: '/repo', test_command: 'npm run check && node --test "src/a b.test.mjs" | tee log',
    static_checks: [], require_mutation_check: false}
  const commands = editorCommands(unit, reviewed)
  for (const part of ['npm run check', 'node --test "src/a b.test.mjs"', 'tee log']) {
    assert.ok(commands.includes(part), part)
  }
  assert.ok(commands.includes(unit.test_command))
  const quoted = editorCommands({...unit, test_command: `sh -c 'a && b' ; echo "x || y"`}, reviewed)
  assert.ok(quoted.includes(`sh -c 'a && b'`))
  assert.ok(quoted.includes('echo "x || y"'))
  assert.ok(!quoted.includes('b'))
  assert.ok(!quoted.includes('y"'))
  for (const test_command of ['true # note; printf should-not-run; true',
    "cat <<'END'\nsample; printf should-not-run; sample\nEND", '(true && printf grouped)',
    'echo $(true; printf nested)', 'echo `true; printf nested`',
    'case x in x) printf matched;; esac', "cat <\\\n<'END'\nsample; printf should-not-run; sample\nEND",
    `printf '%s\\n' "$(printf '%s' "x; printf should-not-run; x")"`, 'echo "`echo "a; printf nested; b"`"',
    'echo "${x:-"a; printf nested; b"}"', 'echo ${x:-a; printf nested; }', "echo $'a\\'; printf nested; \\\\' \\'"]) {
    const unsplit = editorCommands({...unit, test_command}, reviewed)
    assert.ok(unsplit.includes(test_command), test_command)
    assert.ok(!unsplit.some(command => command !== test_command && command.startsWith('printf')), test_command)
  }
  const single = editorCommands({...unit, test_command: 'pytest -q'}, reviewed)
  assert.equal(single.filter(command => command === 'pytest -q').length, 1)
})

test('a Claude editor may run an approved command without quotes around plain paths', () => {
  const gate = '"/usr/bin/python3" "/work/tree/gate_routes.py" --base abc'
  const unit = {work_dir: '/work/tree', test_command: gate, static_checks: [], require_mutation_check: false}
  const plain = editorCommands(unit, reviewed)
  assert.ok(plain.includes('git -C "/work/tree" hash-object -- *'))
  assert.ok(plain.includes('git -C /work/tree hash-object -- *'))
  assert.ok(plain.includes('git -C /work/tree diff a..b'))
  assert.ok(plain.includes(gate))
  assert.ok(plain.includes('/usr/bin/python3 /work/tree/gate_routes.py --base abc'))
  const check = editorCommands({...unit, test_command: 'test "$(cat x)" = pass'}, reviewed)
  assert.ok(check.includes('test "$(cat x)" = pass'))
  assert.ok(!check.includes('test $(cat x) = pass'))
  const spaced = editorCommands({...unit, work_dir: '/work/my tree'}, reviewed)
  assert.ok(spaced.includes('git -C "/work/my tree" status *'))
  assert.ok(!spaced.some(command => command.startsWith('git -C /work/my tree')))
})

test('a Claude editor keeps quotes that are part of the approved program text', () => {
  const unit = {work_dir: '/work/tree', static_checks: [], require_mutation_check: false}
  const singleQuoted = `python3 -c 'assert not "False"'`
  const commands = editorCommands({...unit, test_command: singleQuoted}, reviewed)
  assert.ok(commands.includes(singleQuoted))
  assert.ok(!commands.includes(`python3 -c 'assert not False'`))
  const pathInsideSingleQuotes = `sh -c 'cat "/work/tree/out.txt"'`
  const quotedPath = editorCommands({...unit, test_command: pathInsideSingleQuotes}, reviewed)
  assert.ok(!quotedPath.includes(`sh -c 'cat /work/tree/out.txt'`))
  const escaped = 'grep -F \\"/work/tree/a\\" "/work/tree/log"'
  const withEscapes = editorCommands({...unit, test_command: escaped}, reviewed)
  assert.ok(withEscapes.includes('grep -F \\"/work/tree/a\\" /work/tree/log'))
  assert.ok(!withEscapes.includes('grep -F \\/work/tree/a\\ /work/tree/log'))
  const assignment = '"X=/work/tree" ./gate'
  assert.ok(!editorCommands({...unit, test_command: assignment}, reviewed).includes('X=/work/tree ./gate'))
  const heredoc = 'node <<\'JSEND\'\nrequire(\'node:assert\').notEqual("/path/", "/path/")\nJSEND'
  assert.deepEqual(editorCommands({...unit, test_command: heredoc}, reviewed).filter(c => c.startsWith('node')), [heredoc])
  const localized = 'test $"a/b" = /b'
  assert.deepEqual(editorCommands({...unit, test_command: localized}, reviewed).filter(c => c.startsWith('test')), [localized])
})

test('the writer verdict, the editor verdict and the recovery all run the routed gate', async () => {
  const {cwd, git, unit} = fixture()
  const check = 'test "$(cat hello.txt)" = pass'
  unit.test_command = 'false'
  unit.gate = {test_command: 'true', suites: {hello: {command: check, paths: ['hello.txt']}}, gate_config: null}
  let count = 0
  const adapter = async ({execution}) => {
    count++
    Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
    writeFileSync(join(cwd, 'hello.txt'), count === 1 ? 'pass' : 'broken')
    const changes = [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}]
    if (count === 1) return {changes, handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    return {changes, handoff: {...editor, files_touched: ['hello.txt']}}
  }
  const state = await forge(unit, {codex: adapter, claude: adapter})
  assert.equal(state.error, undefined)
  assert.deepEqual(state.roles.writer.host_test,
    {command: check, passed: true, exit_code: 0, runs: [{suite: 'hello', command: check, exit_code: 0}]})
  assert.deepEqual(state.roles.editor.host_test.runs, [{suite: 'hello', command: check, exit_code: 1}])
  assert.deepEqual(state.result.writer.tests, {command: check, passed: true, exit_code: 0})
  assert.deepEqual(state.result.editor.reverted_edit_tests, {command: check, passed: false, exit_code: 1})
  assert.deepEqual(state.result.editor.tests, {command: check, passed: true, exit_code: 0})
  assert.equal(state.result.editor.reverted, true)
  assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
  assert.equal(state.gate_config_changed, false)
})

const sandboxFailure = {command: 'npx playwright test', passed: false, exit_code: 134}

for (const [writerRuntime, editorRuntime] of [['codex', 'claude'], ['claude', 'codex']]) {
  test('a ' + writerRuntime + ' writer and a ' + editorRuntime + ' editor whose own test runs fail keep a host pass', async () => {
    const {cwd, git, unit} = fixture()
    unit.roles = {writer: {runtime: writerRuntime, model: null}, editor: {runtime: editorRuntime, model: null}}
    const check = unit.gate.test_command
    const prompts = []
    let count = 0
    const adapter = async ({execution, prompt}) => {
      count++
      prompts.push(prompt)
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
      if (count === 1) {
        writeFileSync(join(cwd, 'hello.txt'), 'pass')
        return {changes: [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}],
          handoff: {...writer, tests: sandboxFailure, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
      }
      writeFileSync(join(cwd, 'notes.txt'), 'kept')
      return {changes: [{path: 'notes.txt', blob: git('hash-object', 'notes.txt')}],
        handoff: {...editor, tests: sandboxFailure, committed: false, files_touched: ['notes.txt']}}
    }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    assert.equal(state.error, undefined)
    assert.equal(count, 2)
    assert.equal(state.result.flagged, false)
    assert.equal(state.result.delivered, true)
    assert.equal(git('log', '--format=%s', unit.base_sha + '..HEAD'), 'editor: demo\nwriter: demo')
    assert.equal(git('show', 'HEAD:notes.txt'), 'kept')
    assert.equal(state.last_verified_sha, git('rev-parse', 'HEAD'))
    const passed = {command: check, passed: true, exit_code: 0}
    const journal = JSON.parse(readFileSync(state.record, 'utf8'))
    for (const role of ['writer', 'editor']) {
      assert.deepEqual(state.result[role].tests, passed)
      const saved = JSON.parse(readFileSync(join(cwd, '.studio/output/impl_loop/demo/impl--demo--' + role + '.json'), 'utf8'))
      assert.deepEqual(saved.tests, passed)
      assert.deepEqual(journal.roles[role].role_test, sandboxFailure)
      assert.deepEqual(journal.roles[role].host_test, {...passed, runs: [{suite: null, command: check, exit_code: 0}]})
      assert.equal(journal.roles[role].usage, null)
    }
    assert.equal(state.result.editor.reverted, false)
    assert.equal(state.result.editor.committed, true)
    assert.equal(state.result.editor.reverted_edit_tests, undefined)
    const writerSha = git('rev-parse', 'HEAD^')
    assert.doesNotMatch(prompts[0], /Host gate runs/)
    assert.ok(prompts[1].includes('Host gate runs at writer_sha ' + writerSha + ', run by the host outside your sandbox:\n' +
      '- default suite: `' + check + '` exited 0\n'), prompts[1])
    assert.match(prompts[1], /A test runner that fails or cannot start in your sandbox is not a reason to request recovery: report its real command, exit code and result in tests/)
    assert.doesNotMatch(prompts[1], /If an edit breaks tests/)
  })
}

test('an editor that reports failing tests and requests recovery is recovered although the host gate passes', async t => {
  t.mock.method(console, 'error', () => {})
  const {cwd, git, unit} = fixture()
  let count = 0
  const adapter = async ({execution}) => {
    count++
    Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
    const path = count === 1 ? 'hello.txt' : 'notes.txt'
    writeFileSync(join(cwd, path), 'pass')
    const changes = [{path, blob: git('hash-object', path)}]
    if (count === 1) return {changes, handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    return {changes, handoff: {...editor, tests: sandboxFailure, reverted: true, files_touched: [path]}}
  }
  const state = await forge(unit, {codex: adapter, claude: adapter})
  assert.equal(state.error, undefined)
  assert.equal(state.result.editor.reverted, true)
  assert.equal(state.result.editor.committed, false)
  assert.equal(state.result.editor.reverted_edit_tests.passed, true)
  assert.equal(existsSync(join(cwd, 'notes.txt')), false)
  assert.equal(git('log', '--format=%s', unit.base_sha + '..HEAD'), 'writer: demo')
  assert.deepEqual(state.roles.editor.role_test, sandboxFailure)
})

for (const [label, stopped] of [['claims no MVI', {mvi_claimed: false}], ['is stuck', {stuck: 'missing schema', mvi_claimed: false}]]) {
  test('a writer that ' + label + ' is not made eligible by the host pass', async t => {
    t.mock.method(console, 'error', () => {})
    const {cwd, git, unit} = fixture()
    let count = 0
    const adapter = async ({execution}) => {
      count++
      Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
      writeFileSync(join(cwd, 'hello.txt'), 'pass')
      return {changes: [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}],
        handoff: {...writer, ...stopped, tests: sandboxFailure, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
    }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    assert.equal(state.roles.editor.status, 'skipped')
    assert.equal(state.result.flagged, true)
    assert.equal(state.result.editorRan, false)
    assert.equal(state.result.writer.tests.passed, true)
    assert.notEqual(git('log', '-1', '--format=%s'), 'writer: demo')
    assert.equal(count, label === 'is stuck' ? 2 : 1)
    assert.deepEqual(state.roles.writer.role_test, sandboxFailure)
    if (label === 'is stuck') {
      assert.deepEqual(state.roles.writer.first_try.role_test, sandboxFailure)
      assert.equal(state.roles.writer.first_try.host_test, undefined)
    }
  })
}

for (const reported of [tests, sandboxFailure]) {
  test('a red host gate decides for both roles when the role reports passed=' + reported.passed, async t => {
    t.mock.method(console, 'error', () => {})
    for (const offender of ['writer', 'editor']) {
      const {cwd, git, unit} = fixture()
      let count = 0
      const adapter = async ({execution}) => {
        count++
        Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
        const role = count === 1 ? 'writer' : 'editor'
        writeFileSync(join(cwd, 'hello.txt'), role === offender ? 'broken' : 'pass')
        const changes = [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}]
        if (role === 'writer') {
          return {changes, handoff: {...writer, tests: reported, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
        }
        return {changes, handoff: {...editor, tests: reported, files_touched: ['hello.txt']}}
      }
      const state = await forge(unit, {codex: adapter, claude: adapter})
      assert.equal(state.error, undefined)
      assert.equal(state.result.flagged, true)
      assert.deepEqual(state.roles[offender].role_test, reported)
      assert.equal(state.roles[offender].host_test.passed, false)
      if (offender === 'writer') {
        assert.equal(count, 1)
        assert.equal(state.result.editorRan, false)
        assert.equal(state.result.writer.tests.passed, false)
        assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      } else {
        assert.equal(state.result.editor.reverted, true)
        assert.equal(state.result.editor.committed, false)
        assert.equal(state.result.editor.reverted_edit_tests.passed, false)
        assert.equal(state.result.editor.tests.passed, true)
        assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
        assert.equal(git('log', '--format=%s', unit.base_sha + '..HEAD'), 'writer: demo')
      }
    }
  })
}

test('every role call keeps the token usage its adapter recorded, the retried call included', async () => {
  const checkout = fixture()
  const {unit} = checkout
  const spent = [
    {input_tokens: 10, cached_input_tokens: 4, output_tokens: 2},
    {input_tokens: 30, cached_input_tokens: 0, output_tokens: 7},
    {input_tokens: 50, cached_input_tokens: 9, output_tokens: 5},
  ]
  let calls = 0
  const state = await forge(unit, {codex: ({execution}) => {
    assert.equal(execution.usage, null)
    execution.usage = spent[calls++]
    Object.assign(execution, {actual_runtime: 'codex', completed: true})
    const reply = writerReply(unit, [writeHello(checkout)])
    if (calls === 1) {
      execution.refused_commands = [{tool: 'Bash', path: null}]
      reply.handoff.unit_id = 'incorrect'
    }
    return reply
  }, claude: ({execution}) => {
    assert.equal(execution.usage, null)
    execution.usage = spent[calls++]
    Object.assign(execution, {actual_runtime: 'claude', completed: true})
    return {changes: [], handoff: editor}
  }})
  assert.equal(state.error, undefined)
  const journal = JSON.parse(readFileSync(state.record, 'utf8'))
  assert.deepEqual(journal.roles.writer.first_try.usage, spent[0])
  assert.deepEqual(journal.roles.writer.usage, spent[1])
  assert.deepEqual(journal.roles.editor.usage, spent[2])
})

const runnerStubs = {
  'runner prints no JSON': 'echo routed',
  'runner exits 2 after printing a report': 'echo \'{"runs": [], "unclaimed": [], "config_changed": false}\'; exit 2',
}

for (const failure of Object.keys(runnerStubs)) {
  test(failure + ' throws and preserves the checkout', async () => {
    const {cwd, git, unit} = fixture()
    const originalPython = process.env.STUDIO_FORGE_PYTHON
    const bin = mkdtempSync(join(tmpdir(), 'forge-python-'))
    writeFileSync(join(bin, 'python'), '#!/bin/sh\n' + runnerStubs[failure] + '\n', {mode: 0o755})
    process.env.STUDIO_FORGE_PYTHON = join(bin, 'python')
    try {
      const adapter = async ({execution}) => {
        Object.assign(execution, {actual_runtime: execution.requested_runtime, completed: true})
        writeFileSync(join(cwd, 'hello.txt'), 'pass')
        return {changes: [{path: 'hello.txt', blob: git('hash-object', 'hello.txt')}],
          handoff: {...writer, base_sha: unit.base_sha, writer_sha: unit.base_sha}}
      }
      const state = await forge(unit, {codex: adapter, claude: adapter})
      assert.equal(state.failed_stage, 'writer')
      assert.equal(state.error, 'Gate routing failed; preserving checkout')
      assert.equal(state.roles.editor.status, 'skipped')
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(git('status', '--porcelain', '--', 'hello.txt'), '?? hello.txt')
      assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
    } finally {
      if (originalPython === undefined) delete process.env.STUDIO_FORGE_PYTHON
      else process.env.STUDIO_FORGE_PYTHON = originalPython
    }
  })
}

for (const [label, startedAt, unitId, starts] of [
  ['the record this launch wrote', '2026-11-26T00:00:00+00:00', 'demo', true],
  ['an unchecked record from an earlier launch', '2026-11-25T00:00:00+00:00', 'demo', false],
  ['an unchecked record for another unit', '2026-11-26T00:00:00+00:00', 'other', false],
]) {
  test('the host ' + (starts ? 'starts over ' : 'refuses ') + label, async () => {
    const {cwd, git, unit} = fixture()
    const gitDir = git('rev-parse', '--absolute-git-dir')
    writeFileSync(join(gitDir, 'studio-forge.json'), JSON.stringify({unit_id: unitId, branch: 'feature', tree: cwd,
      base_sha: unit.base_sha, test_command: 'true', pack_check: null, started_at: startedAt, checked_at: null,
      problems: []}))
    let called = false
    const adapter = async () => { called = true; throw Error('stop after dispatch') }
    const state = await forge(unit, {codex: adapter, claude: adapter})
    assert.equal(called, starts)
    assert.ok(existsSync(join(gitDir, 'studio-forge.json')))
    if (!starts) {
      assert.equal(state.failed_stage, 'preflight')
      assert.match(state.error, /^unchecked-loop/)
    }
  })
}

test('a launch that stops before dispatch removes its own record and no other', async () => {
  for (const [startedAt, kept] of [['2026-11-26T00:00:00+00:00', false], ['2026-11-25T00:00:00+00:00', true]]) {
    const {cwd, git, unit} = fixture()
    const record = join(git('rev-parse', '--absolute-git-dir'), 'studio-forge.json')
    writeFileSync(record, JSON.stringify({unit_id: 'demo', branch: 'feature', tree: cwd, base_sha: unit.base_sha,
      test_command: 'true', pack_check: null, started_at: startedAt, checked_at: null, problems: []}))
    writeFileSync(join(cwd, 'stray.txt'), 'uncommitted')
    const state = await forge(unit, {codex: () => assert.fail('unexpected dispatch')})
    assert.equal(state.failed_stage, 'preflight')
    assert.match(state.error, kept ? /^unchecked-loop/ : /^dirty-tree/)
    assert.equal(existsSync(record), kept)
  }
})

for (const mode of ['allow', 'strict']) {
  test('classifies refusals using the pre-dispatch settings under ' + mode, async () => {
    const checkout = fixture()
    const {unit, cwd, git} = checkout
    const settings = '.claude/settings.local.json'
    mkdirSync(join(cwd, '.claude'))
    writeFileSync(join(cwd, settings), JSON.stringify({permissions: {ask: ['Read(unrelated)']}}))
    symlinkSync('..', join(cwd, 'outside'))
    git('add', '-f', settings, 'outside')
    git('commit', '-qm', 'project rules')
    unit.base_sha = git('rev-parse', 'HEAD')
    unit.refusals = mode
    let writers = 0
    const state = await forge(unit, {codex: ({execution}) => {
      writers++
      assert.deepEqual(execution.policy_files, [settings])
      Object.assign(execution, {completed: true, actual_runtime: 'codex', refused_commands: [
        {tool: 'Bash', path: null}, {tool: 'Write', path: 'outside/file'}, {tool: 'Edit', path: null},
        {tool: 'WebFetch', path: null}, {tool: null, path: null},
      ]})
      return writerReply(unit, [writeHello(checkout)])
    }, claude: ({execution}) => {
      Object.assign(execution, {completed: true, actual_runtime: 'claude'})
      return {changes: [], handoff: editor}
    }})
    assert.equal(writers, 1)
    assert.deepEqual(state.roles.writer.refused_commands.map(r => r.kind),
      ['policy', 'boundary', 'boundary', 'boundary', 'boundary'])
    if (mode === 'strict') {
      assert.match(state.error, /^policy-refusal:.*writer.*settings.local.json.*implementation_loop.toml/)
      assert.equal(state.roles.editor.status, 'skipped')
    } else {
      assert.equal(state.error, undefined)
      assert.equal(state.result.flagged, false)
      assert.deepEqual(state.roles.editor.policy_files, [settings])
    }
  })
}

for (const outcome of ['rejected', 'stuck twice', 'unverifiable', 'protected']) {
  test('writer retry at the checkpoint: ' + outcome, async t => {
    const stderr = t.mock.method(console, 'error', () => {})
    const checkout = fixture()
    const {unit, cwd, git} = checkout
    unit.resume_command = 'echo resumed'
    let calls = 0
    const state = await forge(unit, {codex: ({execution, prompt}) => {
      calls++
      assert.equal(git('rev-parse', 'HEAD'), unit.base_sha)
      assert.equal(existsSync(join(cwd, 'hello.txt')), false)
      const reply = writerReply(unit, [writeHello(checkout)])
      Object.assign(execution, {completed: true, actual_runtime: 'codex'})
      if (outcome === 'stuck twice') {
        if (calls === 2) assert.match(prompt, /It reported stuck: missing schema/)
        reply.handoff.stuck = 'missing schema'
      } else if (calls === 1) {
        execution.refused_commands = outcome === 'protected' ? [{tool: 'Write', path: ownCommand}] : [{tool: 'Bash', path: null}]
        if (outcome === 'unverifiable') throw Error('invalid handoff')
        reply.handoff.unit_id = 'incorrect'
      }
      return reply
    }, claude: ({execution}) => {
      Object.assign(execution, {actual_runtime: 'claude', completed: true})
      return {changes: [], handoff: editor}
    }})
    if (outcome === 'protected' || outcome === 'unverifiable') {
      assert.equal(calls, 1)
      if (outcome === 'protected') assert.match(state.error, /^protected-path:/)
      else {
        assert.match(state.error, /files the host cannot verify/)
        assert.match(state.resume[0], /Commit or stash.*hello.txt/)
        assert.equal(readFileSync(join(cwd, 'hello.txt'), 'utf8'), 'pass')
        const relaunch = () => execFileSync('/bin/sh', ['-c', state.resume.at(-1)], {encoding: 'utf8'}).trim()
        git('add', 'hello.txt')
        git('commit', '-qm', 'saved leftover')
        assert.match(relaunch(), /^not resumed: feature is no longer checked out at /)
        git('reset', '-q', '--hard', unit.base_sha)
        assert.equal(relaunch(), 'resumed')
      }
    } else {
      assert.equal(calls, 2)
      assert.ok(state.roles.writer.first_try.stashed_as)
      assert.equal(git('stash', 'list').split('\n').length, 1)
      assert.equal(state.error, undefined)
      assert.equal(state.result.flagged, outcome === 'stuck twice')
      if (outcome === 'stuck twice') {
        assert.equal(git('log', '--format=%s', unit.base_sha + '..HEAD'), 'writer(stuck): demo')
        assert.equal(state.stuck_sha, git('rev-parse', 'HEAD'))
        assert.ok(stderr.mock.calls[0].arguments[0].includes(state.resume.join('\n')))
        assert.ok(JSON.parse(readFileSync(state.record)).resume.join('\n').includes(state.stuck_sha))
      } else assert.equal(state.resume, undefined)
    }
  })
}

test('a valid negative editor review stands and a refused replay gets one sample', async () => {
  const checkout = fixture()
  const {unit} = checkout
  let calls = 0
  const adapters = {codex: ({execution}) => {
    Object.assign(execution, {actual_runtime: 'codex', completed: true})
    return writerReply(unit, [writeHello(checkout)])
  }, claude: ({execution}) => {
    calls++
    Object.assign(execution, {actual_runtime: 'claude', completed: true, refused_commands: [{tool: 'Bash', path: null}]})
    if (calls > 1) throw Error('invalid reply')
    return {changes: [], handoff: {...editor, mvi_verdict: false}}
  }}
  const state = await forge(unit, adapters)
  assert.equal(calls, 1)
  assert.equal(state.result.flagged, true)
  assert.ok(state.resume)
  const replay = await forge(unit, adapters, {writer: state.result.writer})
  assert.equal(replay.error, 'invalid reply')
  assert.equal(calls, 2)
  assert.equal(replay.resume, undefined)
})
