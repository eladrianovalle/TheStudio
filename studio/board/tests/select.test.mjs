import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import * as miro from './fixtures/lantern-miro.mjs'
import { board, config, invoke, record, repository } from './support.mjs'

test('selection pins the displayed row and requires a fresh table and both destination views', async t => {
  const cwd = repository(t)
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ ...config, decisions_region: 'Garden' }))
  const call = (command, args, reads) => invoke(cwd, [command, '--session', 's', ...args], { now: () => 10, reads })
  assert.equal((await call('status', [], [record(1)])).code, 0)
  assert.equal((await call('select', ['5'], [])).code, 0)
  const selection = JSON.parse(readFileSync(join(cwd, 'state/s/selection.json')))
  assert.equal(selection.markerId, 'm-ready')
  assert.equal((await call('unit', [], [record(10)])).code, 1)
  for (const removed of ['m-ready', 'm-edited']) {
    const changed = { ...board, items: board.items.filter(item => item.id !== removed) }
    assert.equal((await call('unit', [], [record(11, changed)])).code, 2)
  }
  const unit = await call('unit', [], [record(11)])
  assert.equal(unit.code, 0, unit.stderr)
  assert.match(unit.stdout, /Polish the lens/)
  assert.match(unit.stdout, /Ring twice/)
  const proposal = JSON.parse(readFileSync(join(cwd, 'state/s/build-proposal.json')))
  assert.equal(proposal.status, 'Ready')
  assert.equal(proposal.markerId, 'm-ready')
  assert.deepEqual(proposal.regionView.items.map(i => i.id).sort(),
    board.items.filter(i => i.regionId === 'r-workshop').map(i => i.id).sort())
  assert.deepEqual(proposal.decisionsView.items.map(i => i.id).sort(),
    board.items.filter(i => i.regionId === 'r-garden').map(i => i.id).sort())
  assert.equal((await call('select', ['m-edited'], [])).code, 0)
  assert.equal(JSON.parse(readFileSync(join(cwd, 'state/s/selection.json'))).markerId, 'm-edited')
})

test('a decisions region without a marker needs its own whole-region read after selection', async t => {
  const cwd = repository(t)
  const settings = { ...miro.config, decisions_region: 'Decisions' }
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(settings))
  const overview = { overview: { container_count: 3 }, results: [
    ...miro.overview.results, { type: 'frame', id: 'r-decisions', title: 'Decisions' }
  ] }
  const reads = []
  const call = (command, ...args) => invoke(cwd, [command, '--session', 's', ...args], { now: () => 10, reads })
  async function answerRequests(command, firstTime) {
    for (let time = firstTime; time < firstTime + 12; time++) {
      const result = await call(command)
      if (result.code !== 1) return result
      const request = JSON.parse(result.stdout.split('\n')[0].match(/\{"tool":.*$/)[0])
      if (request.input.widget_ids?.includes('r-decisions')) return request
      const response = request.input.result_mode === 'overview' ? overview : miro.response(request)
      reads.push(miro.record(request, time, response))
    }
    assert.fail('read requests did not converge')
  }
  assert.equal((await answerRequests('status', 1)).code, 0)
  assert.equal((await call('select', '5')).code, 0)
  const needed = await call('unit')
  assert.equal(needed.code, 1)
  assert.match(needed.stdout, /overview/)
  const decisions = await answerRequests('unit', 11)
  assert.deepEqual(decisions.input.widget_ids, ['r-decisions'])
  reads.push(miro.record(decisions, 30, miro.svg(miro.frame('r-decisions', 'Decisions', miro.sticky('i-rule', 'Keep the rim', 'rule')))))
  const result = await call('unit')
  assert.equal(result.code, 0, result.stderr)
  assert.match(result.stdout, /Keep the rim/)
})
