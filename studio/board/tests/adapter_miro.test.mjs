import assert from 'node:assert/strict'
import test from 'node:test'
import { interpret, mirrorHolds, mirrorText } from '../adapter_miro.mjs'
import { board, captures, comments, config, frame, hit, overview, page, read, record, search, sticky, svg } from './fixtures/lantern-miro.mjs'

function replay(want = { markerSearch: true, after: 1 }) {
  const reads = []
  const state = () => interpret(reads, want, config)
  function requests() {
    const next = state()
    assert.equal(next.state, 'incomplete', JSON.stringify(next))
    for (const request of next.requests) assert.ok(request.why.trim())
    return next.requests
  }
  function add(call, result) {
    reads.push(record(call, reads.length + 2, result))
  }
  function answer(result) {
    const [{ call }] = requests()
    add(call, result)
    return call
  }
  return { reads, state, requests, add, answer }
}

test('structural listing after the mark precedes contiguous search pages and named whole-region reads', () => {
  const run = replay()
  const [{ call }] = run.requests()
  assert.equal(call.tool, search)
  assert.equal(call.input.result_mode, 'overview')
  run.reads.push(record(call, 1, overview))
  run.add({ ...call, input: { ...call.input, miro_url: board + '-other' } }, overview)
  assert.deepEqual(run.requests()[0].call, call)
  run.add(call, overview)
  const first = run.answer(page([hit('m-built', 'r-workshop')], 7, 2))
  assert.equal(first.input.result_mode, 'matches')
  assert.ok(first.input.patterns.join(' ').includes('build-ready') || first.input.patterns.join(' ').includes('data-tags'))
  const last = run.requests()[0].call
  assert.deepEqual(last.input, { ...first.input, cursor: 7 })
  run.add({ ...last, input: { ...first.input, cursor: 8 } }, page([]))
  assert.deepEqual(run.requests()[0].call, last)
  run.add(last, page([hit('m-edited', 'r-garden')], null, 2))
  assert.deepEqual(run.requests().map(r => r.region).sort(), ['Garden', 'Workshop'])
  for (const { call } of run.requests()) {
    assert.equal(call.tool, read)
    run.add(call, captures[call.input.widget_ids[0]])
  }
  const { state, snapshot } = run.state()
  assert.equal(state, 'complete')
  assert.equal(snapshot.items.get('m-built').text, 'Light a lamp')
  assert.deepEqual(snapshot.items.get('m-built').position, { x: 119, y: 33 })
})

test('empty frame, loose, moved and deleted search hits resolve from direct and whole-frame reads', () => {
  const run = replay()
  run.answer(overview)
  run.answer(page([hit('m-moved', 'r-workshop'), hit('m-gone', 'r-workshop'), hit('m-loose', null)]))
  const empty = svg(frame('r-workshop', 'Workshop', ''))
  for (const { call } of run.requests()) {
    run.add(call, call.input.widget_ids[0] === 'r-workshop' ? empty : captures['m-loose'])
  }
  const direct = run.requests()
  assert.ok(direct.some(r => r.call.input.widget_ids[0] === 'm-moved'))
  assert.ok(direct.some(r => r.call.input.widget_ids[0] === 'm-gone'))
  const moved = frame('r-garden', 'Garden', sticky('m-moved', 'Water &amp; light'))
  for (const { call } of direct) {
    const id = call.input.widget_ids[0]
    run.add(call, id === 'm-moved' ? svg(moved) : id === 'm-gone' ? svg('') : captures['m-loose'])
  }
  const [garden] = run.requests()
  assert.equal(garden.region, 'Garden')
  assert.deepEqual(garden.call.input.widget_ids, ['r-garden'])
  run.add(garden.call, svg(moved))
  const { state, snapshot } = run.state()
  assert.equal(state, 'complete')
  assert.equal(snapshot.items.get('m-loose').regionId, null)
  assert.equal(snapshot.items.get('m-moved').regionId, 'r-garden')
  assert.equal(snapshot.items.get('m-moved').text, 'Water & light')
  assert.equal(snapshot.items.has('m-gone'), false)
  assert.equal(snapshot.regions.get('r-workshop').title, 'Workshop')
})

test('unfiltered comment pages must cover every offset', () => {
  const run = replay({ comments: ['m-built'] })
  run.answer(overview)
  const first = run.requests()[0].call
  assert.equal(first.tool, comments)
  assert.equal(new URL(first.input.miro_url).searchParams.get('moveToWidget'), 'm-built')
  const data = [{ id: 'c-one', messages: [{ id: 'c-message', content: 'Light it', createdAt: '2025-01-01T00:00:00Z' }] }]
  run.add(first, { data, offset: 0, total: 2 })
  const last = run.requests()[0].call
  assert.equal(last.input.offset, 1)
  for (const extra of [{ resolved: true }, { offset: 2 }]) {
    run.add({ ...last, input: { ...last.input, ...extra } }, { data: [], offset: 2, total: 2 })
    assert.deepEqual(run.requests()[0].call, last)
  }
  run.add(last, { data, offset: 1, total: 2 })
  assert.deepEqual(run.state().snapshot.comments.get('m-built'), Array(2).fill({ text: 'Light it', createdAt: '2025-01-01T00:00:00Z' }))
})

test('a failed read takes precedence and only a recognised success for the same arguments clears it', () => {
  const run = replay({ regions: ['r-workshop', 'r-garden'] })
  run.answer(overview)
  const call = run.requests().find(r => r.region === 'Workshop').call
  for (const result of [{ isError: true, content: [{ type: 'text', text: 'access denied' }] },
    { success: false, message: 'offline' }, { surprise: [] }, { svg: '<svg><rect></svg>' }]) {
    run.add(call, result)
    const failed = run.state()
    assert.equal(failed.state, 'failed')
    assert.deepEqual(failed.failures[0].call, call)
    assert.ok(failed.failures[0].reason)
  }
  run.add({ ...call, input: { ...call.input, miro_url: board + '-other' } }, captures['r-workshop'])
  assert.equal(run.state().state, 'failed')
  run.add(call, { content: [{ type: 'text', text: JSON.stringify(captures['r-workshop']) }] })
  assert.equal(run.requests()[0].region, 'Garden')
})

test('a truncated search without a continuation cannot report a complete board', () => {
  const run = replay()
  run.answer(overview)
  run.answer(page([], null, 3))
  assert.equal(run.state().state, 'failed')
})

test('a changed query and a refresh of search results cannot clear a failed region read', () => {
  const run = replay()
  run.answer(overview)
  const query = run.answer(page([hit('m-built', 'r-workshop')]))
  const call = run.answer({ success: false, message: 'try later' })
  run.add({ ...call, input: { ...call.input, scope_width: 10 } }, captures['r-workshop'])
  run.add(query, page([]))
  assert.equal(run.state().state, 'failed')
  assert.deepEqual(run.state().failures[0].call, call)
  run.add(call, captures['r-workshop'])
  assert.equal(run.state().state, 'complete')
})

test('a second move after a direct read requires another direct read', () => {
  const run = replay()
  run.answer(overview)
  run.answer(page([hit('m-loose', null)]))
  const item = run.answer(svg(frame('r-garden', 'Garden', sticky('m-loose', 'Here'))))
  run.answer(svg(frame('r-garden', 'Garden', '')))
  assert.deepEqual(run.requests()[0].call, item)
  run.add(item, captures['m-loose'])
  assert.equal(run.state().snapshot.items.get('m-loose').regionId, null)
})

test('the marker search pattern selects the configured tag as one complete tag', () => {
  const run = replay()
  run.answer(overview)
  const [pattern] = run.requests()[0].call.input.patterns
  assert.ok(pattern.startsWith('re:'))
  const regex = new RegExp(pattern.slice(3))
  assert.ok(regex.test('<rect data-tags=" Ideas, BUILD-READY ,Archive"/>'))
  assert.equal(regex.test('<rect data-tags="build-ready-later,Archive"/>'), false)
})

test('incomplete SVG and unexpected item forms cannot stand in for an empty region', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const [{ call }] = run.requests()
  const empty = svg(frame('r-garden', 'Garden', ''))
  for (const result of [{ ...empty, skipped_count: 1 }, svg(frame('r-garden', 'Garden', '<rect data-type="unknown" data-miro-id="i-odd"/>'))]) {
    run.add(call, result)
    assert.equal(run.state().state, 'failed')
  }
  run.add(call, empty)
  assert.equal(run.state().state, 'complete')
})

test('a region read is complete when every item Miro left out is a connector that ends outside the read', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const [{ call }] = run.requests()
  const garden = svg(frame('r-garden', 'Garden', sticky('m-ready', 'Plant the hedge')))
  const leftOut = 'Read 1 managed + 0 foreign items, 2 connectors left out because an end is not in this read'
  run.add(call, { ...garden, skipped_count: 3, message: leftOut })
  assert.equal(run.state().state, 'failed')
  run.add(call, { ...garden, skipped_count: 2, message: 'Read 1 managed + 0 foreign items' })
  assert.equal(run.state().state, 'failed')
  run.add(call, { ...garden, skipped_count: 2, message: leftOut })
  const read = run.state()
  assert.equal(read.state, 'complete')
  assert.deepEqual([...read.snapshot.items.keys()], ['m-ready'])
})

test('an open comment thread in a region read is not a canvas item', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const [{ call }] = run.requests()
  const thread = '<comment data-miro-id="c-thread" data-target="m-ready" data-read-only="false" ' +
    'data-author="Someone" data-created="2026-01-01">Is the hedge still wanted?</comment>'
  run.add(call, svg(frame('r-garden', 'Garden', sticky('m-ready', 'Plant the hedge') + thread)))
  const read = run.state()
  assert.equal(read.state, 'complete')
  assert.deepEqual([...read.snapshot.items.keys()], ['m-ready'])
})

test('unexpected SVG text cannot confirm deletion', () => {
  const run = replay({ items: ['m-gone'] })
  run.answer(overview)
  const direct = run.answer(svg('Error reading board'))
  assert.equal(run.state().state, 'failed')
  run.add(direct, svg(''))
  assert.equal(run.state().state, 'complete')
})

test('a truncated comment response fails until an unfiltered repeat succeeds', () => {
  const run = replay({ comments: ['m-built'] })
  run.answer(overview)
  const first = run.answer({ data: [], offset: 0, total: 1 })
  assert.equal(run.state().state, 'failed')
  run.add({ ...first, input: { ...first.input, resolved: false } }, { data: [], offset: 0, total: 0 })
  assert.equal(run.state().state, 'failed')
  run.add(first, { data: [], offset: 0, total: 0 })
  assert.deepEqual(run.state().snapshot.comments.get('m-built'), [])
})

test('item text is the words people see, whatever markup Miro wraps them in', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const card = '<rect data-miro-id="i-card" data-type="custom-widget" data-widget-type="card" data-title="&lt;p&gt;Hedge&lt;/p&gt;" data-description="Trim &amp;amp; water"/>'
  const items = sticky('m-ready', '&lt;p&gt;Plant  the &lt;strong&gt;hedge&lt;/strong&gt;&lt;/p&gt;&lt;p&gt;Bees &amp;amp; moths&lt;/p&gt;') +
    '<textArea data-miro-id="i-rule"><b>The rule</b><br />Nothing lit.</textArea>' +
    '<textArea data-miro-id="i-nested"><p>Water <i>daily</i></p></textArea>' +
    '<textArea data-miro-id="i-blocks"><p>One</p><p>Two</p></textArea>' +
    '<rect data-miro-id="i-blank" data-content="&lt;p&gt;&lt;/p&gt;"/>' + card
  run.answer(svg(frame('r-garden', 'Garden', items)))
  const { state, snapshot } = run.state()
  assert.equal(state, 'complete')
  assert.deepEqual(Object.fromEntries([...snapshot.items].map(([id, item]) => [id, item.text])), {
    'm-ready': 'Plant the hedge Bees & moths',
    'i-rule': 'The rule Nothing lit.',
    'i-nested': 'Water daily',
    'i-blocks': 'One Two',
    'i-blank': null,
    'i-card': 'Hedge / Trim & water'
  })
})

function partialListing(...named) {
  return { overview: { container_count: named.length + 1 }, results: named }
}

test('a mirror region missing from a partial listing is searched for by its title', () => {
  const run = replay({ mirrorRegion: 'How (we) "work"' })
  run.answer(partialListing({ type: 'frame', id: 'r-garden', title: 'Garden' }))
  const call = run.answer(page([{ id: 'r-guide', type: 'frame' }]))
  assert.equal(call.tool, search)
  const pattern = new RegExp(call.input.patterns[0].slice(3))
  assert.ok(pattern.test('<g data-frame="How (we) &quot;work&quot;">'))
  assert.equal(pattern.test('<g data-frame="How (we) &quot;work&quot; later">'), false)
  const region = run.answer(svg(frame('r-guide', 'How (we) &quot;work&quot;', '<text data-miro-id="i-guide">Hello</text>')))
  assert.deepEqual(region.input.widget_ids, ['r-guide'])
  assert.equal(run.state().state, 'complete')
  assert.equal(run.state().snapshot.items.get('i-guide').text, 'Hello')
})

test('a partial listing that names the mirror region is still searched for a second one', () => {
  const run = replay({ mirrorRegion: 'Garden' })
  run.answer(partialListing({ type: 'frame', id: 'r-garden', title: 'Garden' }))
  run.answer(page([{ id: 'r-garden', type: 'frame' }, { id: 'r-other', type: 'frame' }]))
  const { state, snapshot } = run.state()
  assert.equal(state, 'complete')
  assert.deepEqual([...snapshot.regions.values()].filter(region => region.title === 'Garden').map(region => region.id), ['r-garden', 'r-other'])
})

test('a title search that finds nothing leaves the mirror region absent, and a truncated one fails', () => {
  const run = replay({ mirrorRegion: 'Guide' })
  run.answer(partialListing({ type: 'frame', id: 'r-garden', title: 'Garden' }))
  const call = run.answer(page([], null, 1))
  assert.equal(run.state().state, 'failed')
  run.add(call, page([]))
  assert.equal(run.state().state, 'complete')
  assert.equal(run.state().snapshot.regions.size, 1)
})

test('escaped angle brackets in a note are words, not markup', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const items = '<textArea data-miro-id="i-body">Use &lt;button&gt; for the action</textArea>' +
    sticky('i-rich', '&lt;p&gt;Use &amp;lt;button&amp;gt; for the action&lt;/p&gt;')
  run.answer(svg(frame('r-garden', 'Garden', items)))
  const { snapshot } = run.state()
  assert.equal(snapshot.items.get('i-body').text, 'Use <button> for the action')
  assert.equal(snapshot.items.get('i-rich').text, 'Use <button> for the action')
})

test('escaped tag names a note uses as words stay words', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  const items = '<textArea data-miro-id="i-bold">Use &lt;b&gt; here.</textArea>' +
    '<textArea data-miro-id="i-italic">Use <b>&lt;i&gt;</b> here.</textArea>' +
    sticky('i-rich', '&lt;p&gt;Use &amp;lt;span&amp;gt; here.&lt;/p&gt;')
  run.answer(svg(frame('r-garden', 'Garden', items)))
  const { snapshot } = run.state()
  assert.equal(snapshot.items.get('i-bold').text, 'Use <b> here.')
  assert.equal(snapshot.items.get('i-italic').text, 'Use <i> here.')
  assert.equal(snapshot.items.get('i-rich').text, 'Use <span> here.')
})

test('the rendered document keeps its literal tags and entity spellings', () => {
  assert.equal(mirrorText('Use `<b>` here.'), 'Use <b> here.')
  assert.equal(mirrorText('Use &lt;button&gt; here.'), 'Use &lt;button&gt; here.')
  assert.equal(mirrorHolds('Use <i> here.', 'Use `<b>` here.'), false)
  assert.equal(mirrorHolds('Use <button> here.', 'Use &lt;button&gt; here.'), false)
  assert.equal(mirrorHolds('Use &lt;button&gt; here.', 'Use &lt;button&gt; here.'), true)
})

test('a literal block tag stays words in a note and in the document', () => {
  const run = replay({ regions: ['r-garden'] })
  run.answer(overview)
  run.answer(svg(frame('r-garden', 'Garden', '<textArea data-miro-id="i-block">&lt;p&gt;Hello&lt;/p&gt;</textArea>')))
  assert.equal(run.state().snapshot.items.get('i-block').text, '<p>Hello</p>')
  for (const example of ['<p>Hello</p>', '<div>Hello</div>', '<p>Use &lt;button&gt;</p>']) {
    assert.equal(mirrorText('`' + example + '`'), example)
    assert.equal(mirrorHolds(example, '`' + example + '`'), true)
  }
  assert.equal(mirrorHolds('Hello', '`<p>Hello</p>`'), false)
})

test('the title search for a mirror region finds diagrams as well as frames', () => {
  const run = replay({ mirrorRegion: 'Guide' })
  run.answer(partialListing({ type: 'frame', id: 'r-garden', title: 'Garden' }))
  const call = run.answer(page([{ id: 'r-guide', type: 'frame' }, { id: 'd-guide', type: 'diagram' }]))
  const pattern = new RegExp(call.input.patterns[0].slice(3))
  assert.ok(pattern.test('<g data-diagram="Guide">'))
  assert.ok(pattern.test('<g data-frame="Guide">'))
  const { state, snapshot } = run.state()
  assert.equal(state, 'complete')
  assert.deepEqual([...snapshot.regions.values()].filter(region => region.title === 'Guide').map(region => region.id), ['r-guide', 'd-guide'])
})
