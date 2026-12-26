import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { board, config, evidence, invoke, repository } from './support.mjs'
import * as miro from './fixtures/lantern-miro.mjs'

const mirror = { document: 'Guide.md', region: 'Instructions' }
const oldText = 'Start\nOld\nKeep\nEnd'
const documentText = 'Start\nNew <&>\nKeep\nFinish\n'
const region = { id: 'guide', title: mirror.region }
const textItem = { id: 'guide-text', regionId: region.id, kind: 'text', text: oldText }
const note = { id: 'aside', regionId: region.id, kind: 'note', text: 'Keep me' }

function session(t, adapter = 'file', enabled = true) {
  const cwd = repository(t)
  const settings = adapter === 'miro' ? miro.config : config
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ ...settings, ...(enabled && { mirror }) }))
  writeFileSync(join(cwd, mirror.document), 'Working tree copy')
  const path = join(cwd, config.board)
  const data = structuredClone(board)
  data.regions.push({ ...region })
  data.items.push({ ...textItem }, { ...note })
  const saveBoard = () => writeFileSync(path, JSON.stringify(data))
  saveBoard()
  let time = 1
  const reads = []
  const source = { text: documentText, shows: 0 }
  let fetchedDocument
  function run(cmd, args) {
    if (cmd === 'git' && args.join(' ') === 'fetch origin main') fetchedDocument = source.text
    if (cmd === 'git' && args[0] === 'show' && args[1] === 'origin/main:' + mirror.document) {
      source.shows++
      if (fetchedDocument === null) return { status: 128, stderr: "fatal: path 'Guide.md' does not exist in 'origin/main'" }
      return { status: 0, stdout: fetchedDocument }
    }
    return evidence(cmd, args)
  }
  function command(name, ...args) {
    return invoke(cwd, [name, '--session', 's', ...args], { run, now: () => ++time,
      ...(adapter === 'miro' && { reads }) })
  }
  let guideBody = '<text data-miro-id="guide-text">Start<br/>Old<br/>Keep<br/>End</text>'
  function respond(call) {
    if (call.input.result_mode === 'overview') return { overview: { container_count: data.regions.length },
      results: data.regions.map(r => ({ ...r, type: 'frame' })) }
    if (call.input.widget_ids?.[0] === region.id) {
      const aside = data.items.find(i => i.id === note.id)
      const sticky = miro.sticky(aside.id, aside.text, '').replace('<rect ', '<rect fill="' + (aside.color ?? 'blue') + '" ')
      return miro.svg(miro.frame(region.id, region.title, guideBody + sticky))
    }
    if (call.tool === miro.comments) return { data: [], total: 0, offset: 0 }
    return miro.response(call)
  }
  async function complete(name) {
    for (let round = 0; round < 12; round++) {
      const result = await command(name)
      if (result.code !== 1) return result
      for (const line of result.stdout.trim().split('\n')) {
        const call = JSON.parse(line.slice(line.indexOf('{')))
        reads.push(miro.record(call, ++time, respond(call)))
      }
    }
    assert.fail('fresh reads did not converge')
  }
  async function approve() {
    const proposed = await complete('proposals')
    assert.equal(proposed.code, 3, proposed.stderr)
    const entry = JSON.parse(proposed.stdout).at(-1)
    assert.equal(entry.key, 'mirror')
    const yes = await command('approve', '--writes', entry.key)
    assert.equal(yes.code, 0, yes.stderr)
  }
  return { data, path, source, command, complete, approve, saveBoard, setGuideBody: body => { guideBody = body } }
}

for (const adapter of ['file', 'miro']) {
  test(adapter + ' proposes the origin/main document last with its line diff and destination', async t => {
    const s = session(t, adapter)
    const result = await s.complete('proposals')
    assert.equal(result.code, 3, result.stderr)
    const entries = JSON.parse(result.stdout)
    assert.equal(entries.length, 6)
    assert.ok(entries.slice(0, -1).every(entry => entry.key.startsWith('comment-')))
    const last = entries.at(-1)
    assert.equal(last.key, 'mirror')
    assert.equal(last.content, documentText)
    assert.equal(last.destination.regionId, region.id)
    assert.equal(last.destination.itemId, textItem.id)
    assert.deepEqual(last.view.items.map(i => i.id), [note.id, textItem.id])
    assert.deepEqual(last.diff.filter(line => /^[+-]/.test(line)), ['-Old', '+New <&>', '-End', '+Finish', '+'])
  })

  test(adapter + ' drops an approved mirror when a neighboring note is edited', async t => {
    const s = session(t, adapter)
    await s.approve()
    s.data.items.find(i => i.id === note.id).text = 'Edited by hand'
    s.saveBoard()
    const result = await s.complete('next')
    assert.equal(result.code, 0, result.stderr)
    assert.match(result.stdout, /Edited by hand/)
    assert.match(result.stdout, /new proposal|run proposals/i)
    assert.equal((await s.command('next')).stdout, '')
  })

  test(adapter + ' drops a mirror after a style-only edit in the destination', async t => {
    const s = session(t, adapter)
    await s.approve()
    s.data.items.find(i => i.id === note.id).color = 'orange'
    s.saveBoard()
    const result = await s.complete('next')
    assert.equal(result.code, 0, result.stderr)
    assert.match(result.stdout, /orange/)
    assert.match(result.stdout, /new proposal|run proposals/i)
  })
}

test('an unconfigured mirror reads no document and prints only comments', async t => {
  const s = session(t, 'file', false)
  const result = await s.complete('proposals')
  assert.equal(result.code, 3)
  assert.ok(JSON.parse(result.stdout).every(entry => entry.key.startsWith('comment-')))
  assert.equal(s.source.shows, 0)
})

for (const [name, change, reason] of [
  ['missing region', d => { d.regions.at(-1).title = 'Elsewhere' }, /missing|no region/i],
  ['duplicate region', d => d.regions.push({ ...region, id: 'other' }), /several|multiple|more than one/i],
  ['multiple text items', d => d.items.push({ ...textItem, id: 'second' }), /multiple|more than one|several/i],
  ['no text item', d => { d.items = d.items.filter(i => i.id !== textItem.id) }, /no text item/i]
]) {
  test(name + ' prevents every proposal', async t => {
    const s = session(t)
    assert.equal((await s.complete('proposals')).code, 3)
    change(s.data)
    s.saveBoard()
    const result = await s.complete('proposals')
    assert.equal(result.code, 2)
    assert.match(result.stderr, reason)
    assert.match(result.stderr, /Instructions/)
    assert.equal(result.stdout, '')
    assert.equal((await s.command('approve', '--writes', 'mirror')).code, 2)
  })
}

for (const [name, change, reason] of [
  ['document changed', s => { s.source.text += 'Later' }, /Later/],
  ['document removed', s => { s.source.text = null }, /Guide.md/],
  ['item added', s => s.data.items.push({ ...note, id: 'new-note' }), /new-note/],
  ['item removed', s => { s.data.items = s.data.items.filter(i => i.id !== note.id) }, /aside/],
  ['extra text', s => s.data.items.push({ ...textItem, id: 'second' }), /text item/i]
]) {
  test(name + ' after approval drops the mirror without writing', async t => {
    const s = session(t)
    await s.approve()
    change(s)
    s.saveBoard()
    const result = await s.command('next', '--apply')
    assert.equal(result.code, 0, result.stderr)
    assert.match(result.stdout, reason)
    assert.match(result.stdout, /new proposal|run proposals/i)
    assert.deepEqual(JSON.parse(readFileSync(s.path)), s.data)
    assert.equal((await s.command('next', '--apply')).stdout, '')
  })
}

test('file apply replaces just the approved text and a second proposal omits the current mirror', async t => {
  const s = session(t)
  await s.approve()
  assert.equal((await s.command('next', '--apply')).code, 0)
  s.data.items.find(i => i.id === textItem.id).text = documentText
  assert.deepEqual(JSON.parse(readFileSync(s.path)), s.data)
  assert.ok(JSON.parse((await s.complete('proposals')).stdout).every(e => e.key !== 'mirror'))
})

test('Miro emits one escaped text patch after fresh reads and reconciles a lost capture by reading it back', async t => {
  const s = session(t, 'miro')
  await s.approve()
  assert.equal((await s.command('next')).code, 1)
  const result = await s.complete('next')
  assert.equal(result.code, 3, result.stderr)
  const call = JSON.parse(result.stdout)
  assert.equal(call.tool, 'mcp__miro__canvas_update_from_svg')
  assert.equal(call.input.miro_url, miro.board + '?moveToWidget=' + region.id)
  assert.deepEqual([...call.input.svg.matchAll(/data-miro-id="([^"]+)"/g)].map(m => m[1]), [textItem.id])
  assert.match(call.input.svg, /Start<br\s*\/>New &lt;&amp;&gt;<br\s*\/>Keep<br\s*\/>Finish<br\s*\/>/)
  assert.equal((await s.command('next')).code, 1)
  s.setGuideBody(call.input.svg.replace(/^<svg[^>]*>|<\/svg>$/g, ''))
  const settled = await s.complete('next')
  assert.equal(settled.code, 0, settled.stderr)
  assert.equal(settled.stdout, '')
  assert.ok(JSON.parse((await s.complete('proposals')).stdout).every(e => e.key !== 'mirror'))
})

test('a yes for a comment and the mirror requires another whole-board read between writes', async t => {
  const s = session(t)
  const proposed = await s.complete('proposals')
  const [comment] = JSON.parse(proposed.stdout)
  const yes = await s.command('approve', '--writes', 'mirror,' + comment.key)
  assert.equal(yes.code, 0, yes.stderr)
  const first = await s.command('next', '--apply')
  assert.equal(first.code, 1, first.stderr)
  const actual = JSON.parse(readFileSync(s.path))
  assert.equal(actual.comments[comment.destination.itemId][0].text, comment.content)
  assert.equal(actual.items.find(i => i.id === textItem.id).text, oldText)
  actual.items.find(i => i.id === note.id).text = 'Late edit'
  writeFileSync(s.path, JSON.stringify(actual))
  const second = await s.command('next', '--apply')
  assert.match(second.stdout, /Late edit/)
  assert.deepEqual(JSON.parse(readFileSync(s.path)), actual)
})

test('Miro explains when an empty source cannot replace a text widget', async t => {
  const s = session(t, 'miro')
  s.source.text = ''
  const result = await s.complete('proposals')
  assert.equal(result.code, 2, result.stderr)
  assert.equal(result.stdout, '')
  assert.match(result.stderr, /empty document/i)
})

const formattedDocument = '# Guide\n\nRead **every\nnote** in `Garden`.\n\n- See [the wiki](https://example.invalid/wiki)\n* Or https://example.invalid/home\n1. Water\n'
const formattedBody = '<b>Guide</b><br/>Read <b>every note</b> in Garden.<br/><br/>• See the wiki (<a href="https://example.invalid/wiki">https://example.invalid/wiki</a>)<br/>• Or <a href="https://example.invalid/home">https://example.invalid/home</a><br/>1. Water'

test('Miro proposes no mirror when the region already shows the document formatted', async t => {
  const s = session(t, 'miro')
  s.source.text = formattedDocument
  s.setGuideBody('<textArea data-miro-id="guide-text">' + formattedBody + '</textArea>')
  const result = await s.complete('proposals')
  assert.equal(result.code, 3, result.stderr)
  assert.ok(JSON.parse(result.stdout).every(entry => entry.key !== 'mirror'))
})

test('Miro proposes only the changed line, and writes the document formatted', async t => {
  const s = session(t, 'miro')
  s.source.text = '# Guide\nRead **every** note.\n- Water <daily>'
  s.setGuideBody('<textArea data-miro-id="guide-text"><b>Guide</b><br/>Read <b>every</b> note.<br/>• Water weekly</textArea>')
  const entry = JSON.parse((await s.complete('proposals')).stdout).at(-1)
  assert.equal(entry.key, 'mirror')
  assert.deepEqual(entry.diff, [' Guide', ' Read every note.', '-• Water weekly', '+• Water <daily>'])
  assert.match(entry.call.input.svg, />(<b>Guide<\/b><br\/>Read <b>every<\/b> note\.<br\/>• Water &lt;daily&gt;)<\/textArea>/)
})

test('Miro reads the mirror text the way it reads item text, wherever the words are held', async t => {
  for (const guide of ['<textArea data-miro-id="guide-text" data-content="Hello"/>',
    '<textArea data-miro-id="guide-text">&lt;p&gt;Hello&lt;/p&gt;</textArea>']) {
    const s = session(t, 'miro')
    s.source.text = 'Hello'
    s.setGuideBody(guide)
    const result = await s.complete('proposals')
    assert.equal(result.code, 3, result.stderr)
    assert.ok(JSON.parse(result.stdout).every(entry => entry.key !== 'mirror'), guide)
  }
})

test('Miro keeps code marks literal, even around asterisks', async t => {
  const s = session(t, 'miro')
  s.source.text = 'Use `**literal**` in the note.'
  const entry = JSON.parse((await s.complete('proposals')).stdout).at(-1)
  assert.equal(entry.key, 'mirror')
  assert.match(entry.call.input.svg, />Use \*\*literal\*\* in the note\.<\/textArea>/)
})
