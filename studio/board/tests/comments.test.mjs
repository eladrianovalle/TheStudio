import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { board, config, evidence, invoke, record, repository } from './support.mjs'

test('proposals show the exact saved entries and use the newest decoded status on each note', async t => {
  const cwd = repository(t)
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ ...config, comment_prefix: 'A&B:' }))
  const initial = await invoke(cwd, ['proposals', '--session', 's'])
  assert.equal(initial.code, 3, initial.stderr)
  const entries = JSON.parse(initial.stdout)
  assert.deepEqual(entries, JSON.parse(readFileSync(join(cwd, 'state/s/proposals.json'))))
  assert.equal(entries.length, 5)
  assert.equal(new Set(entries.map(e => e.key)).size, 5)
  const built = entries.find(e => e.destination.itemId === 'm-built')
  assert.equal(built.destination.regionId, 'r-workshop')
  assert.match(built.content, /^A&B: Built/)
  assert.deepEqual(built.view.items.map(i => i.id), board.items.filter(i => i.regionId === 'r-workshop').map(i => i.id).sort())
  assert.deepEqual(built.view.comments, [])
  const data = structuredClone(board)
  data.comments = Object.fromEntries(entries.map(e => [e.destination.itemId, [
    { createdAt: '2025-01-03', text: 'Human reply' },
    { createdAt: '2025-01-02', text: e.content.replaceAll('&', '&#x26;') },
    { createdAt: '2025-01-01', text: 'A&amp;B: old' }
  ]]))
  const replay = () => invoke(cwd, ['proposals'], { reads: [record(1, data)] })
  assert.equal((await replay()).code, 0)
  data.comments['m-built'].push({ createdAt: '2025-01-04', text: 'A&amp;B: Ready' })
  assert.deepEqual(JSON.parse((await replay()).stdout).map(e => e.key), [built.key])
  assert.equal(existsSync(join(cwd, 'state/s/approval.json')), false)
})

test('only play-enabled PR, built and edited comments copy the matching PR query, however long the PR history', async t => {
  const cwd = repository(t)
  const play = { line_prefix: 'Launch:', main: 'https://example.invalid/live', preview: 'https://{branch}.example.invalid/try' }
  const ids = ['m-pr', 'm-built', 'm-edited']
  const prs = ids.map((id, i) => ({ headRefName: 'board/' + id, number: 17 + i, state: i ? 'MERGED' : 'OPEN',
    body: 'Details\nLaunch: ?zone=' + id + '&at=3.000,-2%20x\nDone' }))
  const run = (cmd, args) => {
    if (cmd !== 'gh') return evidence(cmd, args)
    const state = args[args.indexOf('--state') + 1]
    const head = args.includes('--head') ? args[args.indexOf('--head') + 1] : null
    const fields = args[args.indexOf('--json') + 1].split(',')
    const history = [...prs, ...Array.from({ length: 1000 }, (_, i) =>
      ({ headRefName: 'feature/' + i, number: 100 + i, state: 'MERGED', body: '' }))]
    return { status: 0, stdout: JSON.stringify(history.filter(pr => pr.state.toLowerCase() === state && (!head || pr.headRefName === head))
      .map(pr => Object.fromEntries(fields.map(field => [field, pr[field]])))) }
  }
  for (const enabled of [false, true]) {
    writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ ...config, ...(enabled && { play }) }))
    const result = await invoke(cwd, ['proposals'], { run, reads: [record(1)] })
    assert.equal(result.code, 3, result.stderr)
    for (const { destination, content } of JSON.parse(result.stdout)) {
      const id = destination.itemId
      if (enabled && ids.includes(id)) {
        const address = id === 'm-pr' ? 'https://board-m-pr.example.invalid/try' : 'https://example.invalid/live'
        assert.ok(content.includes('\n' + address + '?zone='))
        assert.ok(content.endsWith('?zone=' + id + '&at=3.000%2C-2%20x'))
      } else assert.doesNotMatch(content, /example\.invalid/)
    }
  }
})

test('a board comment whose date cannot be read stops proposals instead of guessing its order', async t => {
  const cwd = repository(t)
  const data = structuredClone(board)
  data.comments = { 'm-built': [{ createdAt: 'yesterday', text: 'Build: Ready' }, { createdAt: 'today', text: 'Build: Built' }] }
  const result = await invoke(cwd, ['proposals'], { reads: [record(1, data)] })
  assert.equal(result.code, 2)
  assert.match(result.stderr, /invalid comments on m-built/)
  assert.equal(result.stdout, '')
})
