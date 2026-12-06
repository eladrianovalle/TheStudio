import assert from 'node:assert/strict'
import test from 'node:test'
import { interpret, compareIds } from '../adapter_file.mjs'
import { coverage, unitsRecord } from '../core.mjs'
import { config, record } from './support.mjs'

test('joined endpoints narrow coverage, other joins fall back to the region', () => {
  const { state, snapshot } = interpret([record(1)], { markerSearch: true }, config)
  assert.equal(state, 'complete')
  const fallback = { 'i-lamp': 'Glows amber', 'i-lens': 'Clear glass', 'i-shade': null, 'l-e': null }
  const expected = {
    'm-built': { 'i-lamp': 'Glows amber', 'i-shade': null, 'm-built': 'Light a lamp' },
    'm-edited': { 'i-bell': 'Ring twice', 'i-chime': null, 'm-edited': 'Tune the bell' },
    'm-loose': {},
    'm-pr': { ...fallback, 'm-pr': 'Fit the shade' },
    'm-ready': { ...fallback, 'm-ready': 'Polish the lens' }
  }
  for (const [id, members] of Object.entries(expected)) {
    assert.deepEqual(coverage(snapshot, snapshot.items.get(id), config.marker_tag, compareIds).map(item => item.id), Object.keys(members))
  }
  assert.equal(JSON.stringify(unitsRecord(snapshot, config.marker_tag, compareIds)), JSON.stringify(expected))
})

test('the saved record and rows use the same order for numeric and named file ids', () => {
  const ids = ['01', '22', '_bell', '2', 'bell']
  const result = {
    regions: [{ id: 'workshop', title: 'Workshop' }],
    items: ids.map(id => ({ id, regionId: 'workshop', kind: 'note', tags: ['build-ready'] }))
  }
  const { snapshot } = interpret([record(1, result)], {}, config)
  assert.deepEqual(Object.keys(unitsRecord(snapshot, config.marker_tag, compareIds)), ids.sort(compareIds))
})
