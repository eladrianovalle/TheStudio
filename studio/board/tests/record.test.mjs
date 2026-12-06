import assert from 'node:assert/strict'
import test from 'node:test'
import { branch, buildRepo, marker, oldUnits, path, small } from './build_support.mjs'
import { board, record } from './support.mjs'

test('record requires post-approval reads, preserves the old branch and updates only the approved entry', async t => {
  const repo = buildRepo(t)
  repo.git('switch', '-qc', branch)
  repo.git('commit', '--allow-empty', '-qm', 'Old work')
  const old = repo.git('rev-parse', 'HEAD')
  await repo.approve()
  assert.equal((await repo.call('record', [], { reads: [record(1)] })).code, 1)
  await repo.ok('record')
  assert.equal(repo.git('branch', '--show-current'), branch)
  assert.equal(repo.git('rev-parse', 'HEAD'), repo.git('rev-parse', 'origin/main'))
  assert.equal(repo.git('branch', '--format=%(objectname)', '--list', branch + '-before-*'), old)
  const units = JSON.parse(repo.read('.studio/board-units.json'))
  assert.deepEqual(Object.keys(units), ['2', '10', 'amber', marker, 'zebra'])
  assert.deepEqual(Object.keys(units[marker]), ['i-lamp', 'i-lens', 'i-shade', 'l-e', marker])
  delete units[marker]
  assert.deepEqual(units, oldUnits)
  assert.equal(repo.read(path), small.replace('status: draft', 'status: approved'))
})

for (const reason of ['region', 'decisions', 'status', 'hash', 'tree']) {
  test('record refuses changed ' + reason + ' before preparing the branch', async t => {
    const repo = buildRepo(t)
    await repo.approve()
    const changed = structuredClone(board)
    if (reason === 'region' || reason === 'decisions') {
      changed.items.find(i => i.id === (reason === 'region' ? 'i-lens' : 'i-bell')).text = 'Different'
    }
    if (reason === 'hash') repo.write('state/s/build-spec.md', small + 'Another criterion')
    if (reason === 'tree') repo.write('new-design', 'uncommitted')
    if (reason === 'status') repo.hub.prs.push({ number: 9, headRefName: branch, state: 'OPEN', body: '' })
    const result = await repo.call('record', [], { reads: [record(Date.now() * 1000 + 100000, changed)] })
    assert.equal(result.code, 2, result.stdout)
    assert.equal(repo.git('branch', '--show-current'), 'main')
    assert.deepEqual(JSON.parse(repo.read('.studio/board-units.json')), oldUnits)
  })
}

test('a proposal with multiple Forge units records a feature and leaves its spec to the spec PR', async t => {
  const repo = buildRepo(t)
  const plan = small.replace('## Play line', '### 2. `lens_frame` — Show the frame\n- [ ] A frame appears.\n## Play line')
  await repo.approve(plan)
  await repo.ok('record')
  assert.equal(repo.git('status', '--porcelain'), 'M .studio/board-units.json')
})

test('an unavailable spec destination leaves the units record intact', async t => {
  const repo = buildRepo(t)
  repo.write('.studio/specs', 'This path is a tracked file')
  repo.git('add', '.studio/specs')
  repo.git('commit', '-qm', 'Occupied spec destination')
  repo.git('push', '-q', 'origin', 'main')
  await repo.approve()
  assert.equal((await repo.call('record')).code, 2)
  assert.deepEqual(JSON.parse(repo.read('.studio/board-units.json')), oldUnits)
  assert.equal(repo.git('status', '--porcelain'), '')
})
