import assert from 'node:assert/strict'
import { readdirSync, rmSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { config, invoke, record, repository } from './support.mjs'

test('status can replay a complete board using only ordered captures and repository evidence', async t => {
  const cwd = repository(t)
  rmSync(join(cwd, config.board))
  const savedEnv = process.env
  process.env = {}
  try {
    const otherBoard = { ...record(4, {}), tool_input: { board: 'elsewhere.json' } }
    const reads = [record(1, { regions: [], items: [] }), record(3), otherBoard]
    const { code, stdout, stderr } = await invoke(cwd, ['status'], { reads })
    assert.equal(code, 0, stderr)
    assert.match(stdout, /m-ready.*Ready/)
    assert.match(stdout, /m-edited.*Edited/)
    assert.deepEqual(readdirSync(cwd), ['.studio'])
    assert.deepEqual(readdirSync(join(cwd, '.studio')), ['board.json'])
  } finally {
    process.env = savedEnv
  }
})

for (const times of [[2, 2], [3, 2], [1.5]]) {
  test('invalid capture times ' + times.join(', '), async t => {
    const cwd = repository(t)
    const { code, stdout, stderr } = await invoke(cwd, ['status'], { reads: times.map(time => record(time)) })
    assert.equal(code, 2)
    assert.equal(stdout, '')
    assert.match(stderr, /capturedAt/)
  })
}

test('an absent capture requests the board, and a later bad read supersedes a good read', async t => {
  const cwd = repository(t)
  const missing = await invoke(cwd, ['status'], { reads: [] })
  assert.equal(missing.code, 1)
  assert.match(missing.stdout, /file_read.*lantern\.json/)
  for (const last of [record(2, {}), { ...record(2), error: 'unreadable' }]) {
    const { code, stdout, stderr } = await invoke(cwd, ['status'], { reads: [record(1), last] })
    assert.equal(code, 2)
    assert.match(stderr, /file_read/)
    assert.equal(stdout, '')
  }
})
