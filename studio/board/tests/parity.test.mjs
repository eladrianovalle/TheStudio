import assert from 'node:assert/strict'
import test from 'node:test'
import * as file from '../adapter_file.mjs'
import * as miro from '../adapter_miro.mjs'
import { statuses, unitsRecord } from '../core.mjs'
import { board, config } from './support.mjs'
import { config as miroConfig, record, response } from './fixtures/lantern-miro.mjs'

function replay(adapter, config, respond) {
  const reads = []
  while (reads.length < 16) {
    const state = adapter.interpret(reads, { markerSearch: true }, config)
    if (state.state === 'complete') return state.snapshot
    assert.equal(state.state, 'incomplete', JSON.stringify(state))
    assert.ok(state.requests.length)
    for (const { call } of state.requests) reads.push(record(call, reads.length + 1, respond(call)))
  }
  assert.fail('read requests did not converge')
}

test('joined, unjoined and loose markers produce the same members, texts and status rows', () => {
  const expected = replay(file, config, call => {
    assert.deepEqual(call, file.readCall(config.board))
    return board
  })
  const actual = replay(miro, miroConfig, response)
  const units = unitsRecord(expected, config.marker_tag, file.compareIds)
  assert.deepEqual(Object.keys(units['m-built']), ['i-lamp', 'i-shade', 'm-built'])
  assert.deepEqual(Object.keys(units['m-ready']), ['i-lamp', 'i-lens', 'i-shade', 'l-e', 'm-ready'])
  assert.deepEqual(unitsRecord(actual, config.marker_tag, miro.compareIds), units)
  delete units['m-ready']
  units['m-edited']['i-bell'] = 'Ring once'
  const prs = [{ headRefName: 'board/m-pr', number: 17 }]
  const rows = statuses(expected, config, units, prs, file.compareIds)
  assert.equal(new Set(rows.map(row => row.status)).size, 5)
  assert.deepEqual(statuses(actual, miroConfig, units, prs, miro.compareIds), rows)
})
