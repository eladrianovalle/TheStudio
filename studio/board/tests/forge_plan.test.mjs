import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFileSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { branch, buildRepo, path, play, small } from './build_support.mjs'

const source = fileURLToPath(new URL('../../', import.meta.url))
const specCommand = readFileSync(new URL('../../../.claude/commands/spec.md', import.meta.url), 'utf8')
const template = specCommand.split('````markdown')[1].split('\n---\n\n#')[0].trimStart() + '\n---\n'
const criterion = 'The lens works if and only if both hold:\n  - it shines blue\n  - its rim is visible.'
const verification = '## Verification\n- **Pass criterion.** ' + criterion + '\n- **Baseline.** An unpolished lens.\n'
const draft = template.replace('<human title>', 'Lens').replace('<slug>', 'board-m-ready') +
  small.slice(small.indexOf('## Build Plan')).replace('## Play line', '### 2. `lens_rim` — Show its rim\n- [ ] Rim appears.\n## Play line')
const forge = '/forge --spec board-m-ready --unit '
const evidencePath = path.replace('.md', '-eval-results.md')

async function feature(t, spec) {
  const repo = buildRepo(t, { initialSpec: small.replace('status: draft', 'status: approved') })
  await repo.claim('feature')
  await repo.ok('publish')
  repo.git('switch', '-q', 'main')
  repo.write(path, spec)
  repo.git('commit', '-qam', 'Merge spec PR')
  const oid = repo.git('rev-parse', 'HEAD')
  repo.git('push', '-q', 'origin', 'main')
  repo.git('switch', '-q', branch)
  repo.hub.spec = { state: 'MERGED', mergeCommit: { oid }, files: [{ path }] }
  repo.hub.prs[0].body += '\nUser notes stay here.\nspec-pr: 42\n'
  await repo.ok('begin')
  await repo.ok('status')
  await repo.ok('select', ['5'])
  return repo
}

test('feature approval checks the named merge, copies the criterion into the skeleton and commits both files', async t => {
  const spec = draft + verification + '\n## Gate\nnode check.mjs\n'
  const repo = await feature(t, spec)
  const originalBody = repo.hub.prs[0].body
  const refuse = async args => {
    const result = await repo.call('forge-plan', args)
    assert.equal(result.code, 2)
    assert.deepEqual(repo.hub.edits, [])
    return result.stderr
  }
  assert.ok((await refuse([])).includes(repo.hub.spec.mergeCommit.oid))
  repo.git('merge', '-q', '--no-edit', 'origin/main')
  repo.hub.prs[0].body = originalBody.replace('spec-pr: 42', '')
  await refuse([])
  repo.hub.prs[0].body = originalBody
  repo.hub.spec.state = 'OPEN'
  await refuse([])
  await refuse(['--approve'])
  assert.equal(repo.read(path), spec)
  repo.hub.spec.state = 'MERGED'
  await refuse([])
  const today = new Date()
  const due = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate() + 30))
  await repo.ok('forge-plan', ['--approve'], { now: () => today.getTime() * 1000 })
  assert.equal(repo.read(path), spec.replace('status: draft\n', 'status: approved\n')
    .replace('\nverification_due:\n', '\nverification_due: ' + due.toISOString().slice(0, 10) + '\n'))
  const evidence = repo.read(evidencePath)
  const skeleton = specCommand.match(/  ```markdown\n(  # <Feature> — Verification Results[\s\S]*?)\n  ```/)[1]
    .replace(/^  /gm, '').replace('<Feature>', 'Lens').replaceAll('<slug>', 'board-m-ready')
  assert.equal(evidence.trimEnd(), skeleton.replace(/> _Copy the iff[^\n]+/, '> ' + criterion).trimEnd())
  assert.deepEqual(repo.git('diff', '--name-only', 'HEAD^', 'HEAD').split('\n').sort(), [path, evidencePath].sort())
  assert.equal(repo.git('status', '--porcelain'), '')
  execFileSync('python3', ['-c', [
    'import sys', 'from pathlib import Path', 'sys.path.insert(0, sys.argv[1])',
    'from spec_rules import violations',
    's, e = map(Path, sys.argv[2:])',
    'problems = violations(str(s), s.read_text(), str(e), e.read_text(), None)',
    'assert not problems, problems'
  ].join('\n'), source, path, evidencePath], { cwd: repo.cwd })
  const lines = await repo.ok('forge-plan')
  assert.deepEqual(lines.trimEnd().split('\n'), ['lens_unit', 'lens_rim'].map(id => forge + id + " --test 'node check.mjs'"))
  assert.deepEqual(repo.hub.edits, [repo.hub.prs[0].body])
  assert.ok(repo.hub.edits[0].startsWith(originalBody))
  assert.deepEqual(repo.hub.edits[0].split('\n').filter(line => line.startsWith('Play:')), [play])
  await repo.ok('forge-plan')
  assert.equal(repo.hub.edits.length, 1)
  rmSync(join(repo.cwd, evidencePath))
  assert.equal((await repo.call('forge-plan')).code, 2)
})

test('feature without Verification accepts only the status change from the named merge', async t => {
  const repo = await feature(t, draft)
  repo.git('merge', '-q', '--no-edit', 'origin/main')
  await repo.ok('forge-plan', ['--approve'])
  assert.equal(repo.read(path), draft.replace('status: draft\n', 'status: approved\n'))
  assert.equal((await repo.ok('forge-plan')).trim(), forge + 'lens_unit\n' + forge + 'lens_rim')
  const approved = repo.read(path)
  repo.write(path, approved.replace('\nstatus: approved\n', '\nstatus:   approved\n'))
  repo.git('commit', '-qam', 'Format approval line')
  await repo.ok('forge-plan')
  for (const changed of [approved.replace('\nverification_due:\n', '\nverification_due: 2030-01-01\n'),
    approved.replace('Rim appears.', 'Rim disappears.')]) {
    repo.write(path, changed)
    repo.git('commit', '-qam', 'Subsequent replacement')
    const result = await repo.call('forge-plan')
    assert.equal(result.code, 2)
    assert.ok(result.stderr.includes(repo.hub.spec.mergeCommit.oid))
  }
})

test('small plan requires the selected branch and an approved, committed branch-local spec with runnable units', async t => {
  const repo = buildRepo(t)
  await repo.claim()
  await repo.ok('publish')
  assert.equal(await repo.ok('forge-plan'), forge + 'lens_unit\n')
  repo.git('switch', '-qc', 'unrelated')
  assert.equal((await repo.call('forge-plan')).code, 2)
  repo.git('switch', '-q', branch)
  rmSync(join(repo.cwd, path))
  assert.equal((await repo.call('forge-plan')).code, 2)
  for (const text of [small, small.replace('status: draft', 'status: approved').replace('The lens is clear.', 'A different criterion.')]) {
    repo.write(path, text)
    repo.git('commit', '-qam', 'Replace spec')
    assert.equal((await repo.call('forge-plan')).code, 2)
  }
  repo.write(path, small.replace('status: draft', 'status: approved'))
  repo.git('commit', '-qam', 'Restore approved spec')
  repo.git('push', '-q', 'origin', 'HEAD:main')
  assert.equal((await repo.call('forge-plan')).code, 2)
})

test('Forge refuses a plan whose second unit has no acceptance criteria', async t => {
  const repo = await feature(t, draft.replace('- [ ] Rim appears.', 'Missing criterion.'))
  repo.git('merge', '-q', '--no-edit', 'origin/main')
  await repo.ok('forge-plan', ['--approve'])
  const result = await repo.call('forge-plan')
  assert.equal(result.code, 2)
  assert.match(result.stderr, /no-criteria.*lens_rim/)
  assert.equal(result.stdout, '')
  assert.deepEqual(repo.hub.edits, [])
})

test('a merged PR for another path cannot authorize an older spec at the board path', async t => {
  const repo = await feature(t, draft)
  repo.hub.spec.files = [{ path: 'other.md' }]
  repo.git('merge', '-q', '--no-edit', 'origin/main')
  assert.equal((await repo.call('forge-plan', ['--approve'])).code, 2)
  assert.equal(repo.read(path), draft)
})
