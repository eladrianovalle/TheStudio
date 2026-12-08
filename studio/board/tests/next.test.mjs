import assert from 'node:assert/strict'
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { board, config, evidence, invoke, repository } from './support.mjs'
import * as miro from './fixtures/lantern-miro.mjs'

async function session(t, adapter, ids) {
  const cwd = repository(t)
  let time = 1
  const reads = []
  const data = structuredClone(board)
  const canvas = structuredClone(miro.captures)
  const messages = {}
  let prs
  if (adapter === 'miro') writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(miro.config))
  function capture(call, result) {
    reads.push(miro.record(call, ++time, structuredClone(result)))
  }
  function answer(call) {
    if (call.tool === 'file_read') return capture(call, { ...data, comments: messages })
    if (call.tool === miro.comments) {
      const id = new URL(call.input.miro_url).searchParams.get('moveToWidget')
      const data = (messages[id] ?? []).map(m => ({ messages: [{ createdAt: m.createdAt, content: m.text }] }))
      return capture(call, { offset: 0, total: data.length, data })
    }
    capture(call, canvas[call.input.widget_ids?.[0]] ?? miro.response(call))
  }
  async function command(name, ...args) {
    return invoke(cwd, [name, '--session', 's', ...args], { reads, now: () => ++time,
      run: (cmd, args) => cmd === 'gh' && prs ? { status: 0, stdout: JSON.stringify(prs) } : evidence(cmd, args) })
  }
  const requests = result => result.stdout.trim().split('\n').map(line => JSON.parse(line.slice(line.indexOf('{'))))
  async function completeReads(name) {
    for (let i = 0; i < 10; i++) {
      const result = await command(name)
      if (result.code !== 1) return result
      for (const call of requests(result)) answer(call)
    }
    assert.fail('read requests did not converge')
  }
  const proposed = await completeReads('proposals')
  assert.equal(proposed.code, 3, proposed.stderr)
  const entries = ids.map(id => JSON.parse(proposed.stdout).find(e => e.destination.itemId === id))
  const yes = await command('approve', '--writes', entries.map(e => e.key).join(','))
  assert.equal(yes.code, 0, yes.stderr)
  return { cwd, data, canvas, messages, entries, requests, answer, capture, command, completeReads, reads,
    changeEvidence: () => { prs = [{ headRefName: 'board/m-built', number: 73 }] } }
}

for (const adapter of ['file', 'miro']) {
  for (const [change, expected] of [['add', 'i-new'], ['remove', 'i-lens'], ['edit', 'Tinted'], ['move', 'r-garden'],
    ['comment', 'human'], ['content', 'In PR #73'], ['unchanged', null]]) {
    test(adapter + ' checks the full approved destination and content after ' + change, async t => {
      const s = await session(t, adapter, ['m-built'])
      const missing = await s.command('next')
      assert.equal(missing.code, 1)
      const [listing] = s.requests(missing)
      assert.equal(listing.tool, adapter === 'miro' ? miro.search : 'file_read')
      const marker = s.data.items.find(i => i.id === 'm-built')
      const xml = s.canvas['r-workshop']
      if (change === 'add') {
        s.data.items.push({ id: 'i-new', kind: 'text', regionId: marker.regionId })
        xml.svg = xml.svg.replace('</g>', '<text data-miro-id="i-new">Other</text></g>')
      } else if (change === 'remove') {
        s.data.items = s.data.items.filter(i => i.id !== 'i-lens')
        xml.svg = xml.svg.replace(/<rect data-miro-id="i-lens"[^>]*\/>/, '')
      } else if (change === 'edit') {
        s.data.items.find(i => i.id === 'i-lens').text = 'Tinted'
        xml.svg = xml.svg.replace('Clear glass', 'Tinted')
      } else if (change === 'move') {
        marker.regionId = 'r-garden'
        xml.svg = xml.svg.replace(miro.sticky('m-built', 'Light a lamp'), '')
        s.canvas['m-built'] = miro.svg(miro.frame('r-garden', 'Garden', miro.sticky('m-built', 'Light a lamp')))
        s.canvas['r-garden'] = s.canvas['m-built']
      } else if (change === 'comment') {
        s.messages['m-built'] = [{ text: 'human', createdAt: '2025-01-01' }]
      } else if (change === 'content') s.changeEvidence()
      s.answer(listing)
      if (adapter === 'miro') assert.equal((await s.command('next')).code, 1)
      const result = await s.completeReads('next')
      const pending = join(s.cwd, 'state/s/pending.json')
      if (expected) {
        assert.equal(result.code, 0, result.stderr)
        assert.ok(result.stdout.includes(expected), result.stdout)
        assert.equal(existsSync(pending), false)
        assert.equal((await s.command('next')).code, 0)
      } else {
        assert.equal(result.code, 3, result.stderr)
        const call = JSON.parse(result.stdout)
        assert.deepEqual(JSON.parse(readFileSync(pending)).call, call)
        assert.equal(call.input.content, s.entries[0].content)
        if (adapter === 'miro') {
          assert.equal(new URL(call.input.miro_url).searchParams.get('moveToWidget'), 'm-built')
          assert.deepEqual([call.input.x, call.input.y], [119, 33])
        } else assert.equal(call.input.board, config.board)
        s.capture(call, { id: 'c-written', success: true })
        assert.equal((await s.command('next')).code, 0)
      }
    })
  }

  for (const outcome of ['lost', 'error']) {
    test(adapter + ' reconciles ' + outcome + ' capture before advancing', async t => {
      const s = await session(t, adapter, ['m-built', 'm-edited'])
      const first = JSON.parse((await s.completeReads('next')).stdout)
      if (outcome === 'error') s.capture(first, { isError: true })
      else s.capture({ ...first, input: { ...first.input, content: 'other' } }, { success: true })
      const unknown = await s.command('next')
      assert.equal(unknown.code, 1)
      const [read] = s.requests(unknown)
      assert.equal(read.tool, adapter === 'miro' ? miro.comments : 'file_read')
      if (outcome === 'lost') s.messages['m-built'] = [{ createdAt: '2025-01-02', text: first.input.content }]
      s.answer(read)
      if (outcome === 'error') {
        const retry = await s.completeReads('next')
        assert.equal(retry.code, 3, retry.stderr)
        assert.deepEqual(JSON.parse(retry.stdout), first)
        s.capture(first, { success: true, id: 'c-ok' })
      }
      const stale = await s.command('next')
      assert.equal(stale.code, 1)
      const [listing] = s.requests(stale)
      assert.equal(listing.tool, adapter === 'miro' ? miro.search : 'file_read')
      if (adapter === 'miro') assert.equal(listing.input.result_mode, 'overview')
      const second = await s.completeReads('next')
      assert.equal(second.code, 3, second.stderr)
      assert.equal(JSON.parse(second.stdout).input.content, s.entries[1].content)
    })
  }
}

test('overlapping next commands emit one call with its pending record already on disk', async t => {
  const s = await session(t, 'file', ['m-built'])
  const missing = await s.command('next')
  s.answer(s.requests(missing)[0])
  const printed = []
  const step = () => invoke(s.cwd, ['next', '--session', 's'], { reads: s.reads, now: () => 80,
    stdout: text => {
      const line = JSON.parse(text.slice(text.indexOf('{')))
      if (line.tool === 'file_comment') {
        assert.deepEqual(JSON.parse(readFileSync(join(s.cwd, 'state/s/pending.json'))).call, line)
        printed.push(line)
      }
    } })
  await Promise.all([step(), step()])
  assert.equal(printed.length, 1)
})

test('dropping a changed note keeps the approval boundary for the following entry', async t => {
  const s = await session(t, 'file', ['m-built', 'm-edited'])
  s.data.items.find(item => item.id === 'i-lens').text = 'frosted'
  s.answer(s.requests(await s.command('next'))[0])
  const result = await s.command('next')
  assert.equal(result.code, 3, result.stderr)
  assert.match(result.stdout, /i-lens.*frosted/)
  const calls = result.stdout.trim().split('\n').filter(line => line.startsWith('{"tool":')).map(line => JSON.parse(line))
  assert.deepEqual(calls.map(call => call.input.itemId), ['m-edited'])
  assert.equal(calls[0].input.content, s.entries[1].content)
})
