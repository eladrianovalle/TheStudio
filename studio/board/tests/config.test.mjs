import assert from 'node:assert/strict'
import { rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { board, config, invoke, repository } from './support.mjs'

async function fails(cwd, reason) {
  const { code, stdout, stderr } = await invoke(cwd)
  assert.equal(code, 2)
  assert.equal(stdout, '')
  assert.match(stderr, reason)
}

test('missing config and unknown keys name the cause', async t => {
  const cwd = repository(t)
  const path = join(cwd, '.studio/board.json')
  rmSync(path)
  await fails(cwd, /no `\.studio\/board\.json`/)
  writeFileSync(path, JSON.stringify({ ...config, unexpected: true }))
  await fails(cwd, /unknown.*unexpected/i)
})

test('a drawn board is refused with one line naming motora frames', async t => {
  const cwd = repository(t)
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ adapter: 'scene', board: 'design/board.excalidraw' }))
  for (const argv of [['status', '--session', 's'], ['proposals', '--session', 's'], ['begin', '--session', 's']]) {
    const { code, stdout, stderr } = await invoke(cwd, argv)
    assert.equal(code, 2)
    assert.equal(stdout, '')
    assert.match(stderr, /^[^\n]*`motora frames`[^\n]*\n$/)
  }
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({
    adapter: 'scene', board: 'design/board.excalidraw', seats: { design: ['Ana'] }, watch: 'tick', notify: 'off'
  }))
  await fails(cwd, /`motora frames`/)
})

for (const key of Object.keys(config)) {
  test('missing required key ' + key, async t => {
    const cwd = repository(t)
    const partial = { ...config }
    delete partial[key]
    writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(partial))
    await fails(cwd, new RegExp('missing.*' + key, 'i'))
  })
}

test('invalid file ids fail even on ordinary items, regions and link endpoints', async t => {
  const cwd = repository(t)
  for (const [collection, field, value] of [
    ['items', 'id', 'a/b'], ['regions', 'id', 'x'.repeat(65)], ['items', 'regionId', '..'],
    ['items', 'start', 12]
  ]) {
    const invalid = structuredClone(board)
    const target = field === 'start' ? invalid.items.find(item => item.kind === 'link') : invalid[collection][0]
    target[field] = value
    writeFileSync(join(cwd, config.board), JSON.stringify(invalid))
    await fails(cwd, /invalid.*id/i)
  }
})

test('CLAUDE.md may name the configured board, a different declaration fails', async t => {
  const cwd = repository(t)
  const path = join(cwd, 'CLAUDE.md')
  writeFileSync(path, 'Design board: `lantern.json`\nSettings: `settings.json`')
  assert.equal((await invoke(cwd)).code, 0)
  for (const declaration of ['Design board: [other](boards/rival.json)', 'Use the [design board](boards/rival.json).']) {
    writeFileSync(path, declaration)
    await fails(cwd, /CLAUDE\.md.*boards\/rival\.json.*lantern\.json/)
  }
})
