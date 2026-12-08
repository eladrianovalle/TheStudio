import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { invoke, repository } from './support.mjs'

test('the printed row numbers match the saved markers and edits describe each changed member', async t => {
  const cwd = repository(t)
  const { code, stdout, stderr } = await invoke(cwd)
  assert.equal(code, 0, stderr)
  const rows = stdout.split('\n').filter(line => /^\d+\s/.test(line))
  const expected = [
    ['m-built', 'Built'], ['m-edited', 'Edited'], ['m-loose', 'Covers nothing'],
    ['m-pr', 'In PR #17'], ['m-ready', 'Ready']
  ]
  assert.equal(rows.length, expected.length)
  for (const [i, [id, status]] of expected.entries()) {
    assert.match(rows[i], new RegExp('^' + (i + 1) + '\\s.*' + id + '.*' + status + '$'))
    assert.equal(stdout.split(status).length, 2)
  }
  assert.match(stdout, /added[^\n]*i-chime/i)
  assert.match(stdout, /removed[^\n]*i-gong/i)
  assert.match(stdout, /changed[^\n]*i-bell[^\n]*Ring once[^\n]*Ring twice/i)
  assert.match(stdout, /changes to drawings are not detected/i)
  assert.deepEqual(JSON.parse(readFileSync(join(cwd, 'state/s/table.json'))), expected.map(([id]) => id))
})

test('begin through the executable empties only the named session in both stores', t => {
  const cwd = repository(t)
  for (const root of ['.studio/board-reads', '.studio/board-state']) {
    for (const session of ['one', 'two']) {
      mkdirSync(join(cwd, root, session), { recursive: true })
      writeFileSync(join(cwd, root, session, 'saved.json'), '{}')
    }
  }
  execFileSync(process.execPath, [fileURLToPath(new URL('../cli.mjs', import.meta.url)), 'begin', '--session', 'one'], { cwd })
  for (const root of ['.studio/board-reads', '.studio/board-state']) {
    assert.deepEqual(readdirSync(join(cwd, root, 'one')), [])
    assert.deepEqual(readdirSync(join(cwd, root, 'two')), ['saved.json'])
  }
})
