import assert from 'node:assert/strict'
import { readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { board, config, evidence, invoke, repository } from './support.mjs'

for (const concurrent of [false, true]) {
  test('next --apply ' + (concurrent ? 'refuses a concurrent file change' : 'preserves unrelated data and captures its write'), async t => {
    const cwd = repository(t)
    const path = join(cwd, config.board)
    const data = { ...structuredClone(board), extra: { owner: 'designer' }, comments: { 'm-loose': [{ text: 'Keep', createdAt: '2025-01-01' }] } }
    writeFileSync(path, JSON.stringify(data))
    const proposed = await invoke(cwd, ['proposals', '--session', 's'])
    assert.equal(proposed.code, 3, proposed.stderr)
    const entry = JSON.parse(proposed.stdout).find(e => e.destination.itemId === 'm-built')
    assert.equal((await invoke(cwd, ['approve', '--session', 's', '--writes', entry.key])).code, 0)
    const run = (cmd, args) => {
      if (concurrent && args[0] === 'fetch') {
        data.extra.owner = 'new owner'
        writeFileSync(path, JSON.stringify(data))
      }
      return evidence(cmd, args)
    }
    const result = await invoke(cwd, ['next', '--session', 's', '--apply'], { run })
    const actual = JSON.parse(readFileSync(path))
    const dir = join(cwd, 'reads/s')
    const records = readdirSync(dir).map(name => JSON.parse(readFileSync(join(dir, name))))
    const writes = records.filter(r => r.tool_input?.content === entry.content)
    assert.equal(writes.length, 1)
    if (concurrent) {
      assert.equal(result.code, 2)
      assert.match(result.stderr, /changed|refused/i)
      assert.ok(writes[0].error)
      assert.deepEqual(actual, data)
    } else {
      assert.equal(result.code, 0, result.stderr)
      assert.equal(writes[0].error, undefined)
      assert.equal(actual.comments['m-built'].length, 1)
      assert.equal(actual.comments['m-built'][0].text, entry.content)
      delete actual.comments['m-built']
      assert.deepEqual(actual, data)
      assert.equal((await invoke(cwd, ['next', '--session', 's', '--apply'])).code, 0)
      assert.equal(JSON.parse(readFileSync(path)).comments['m-built'].length, 1)
    }
  })
}

test('--apply settles at its capture and returns a fresh read request for the remaining note', async t => {
  const cwd = repository(t)
  const path = join(cwd, config.board)
  const proposed = await invoke(cwd, ['proposals', '--session', 's'])
  const entries = JSON.parse(proposed.stdout).slice(0, 2)
  const yes = await invoke(cwd, ['approve', '--session', 's', '--writes', entries.map(e => e.key).join(',')])
  assert.equal(yes.code, 0, yes.stderr)
  const step = () => invoke(cwd, ['next', '--session', 's', '--apply'])
  const first = await step()
  assert.equal(first.code, 1, first.stderr)
  assert.match(first.stdout, /file_read/)
  assert.deepEqual(Object.keys(JSON.parse(readFileSync(path)).comments), [entries[0].destination.itemId])
  assert.equal((await step()).code, 0)
  const posted = JSON.parse(readFileSync(path)).comments
  for (const e of entries) assert.deepEqual(posted[e.destination.itemId].map(c => c.text), [e.content])
})
