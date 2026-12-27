import { destinationView } from './core.mjs'

export class MirrorUnavailable extends Error {}

function lineDifference(before, after) {
  if (before === after) return []
  const replacement = after.split('\n')
  const last = new Map(replacement.map((line, index) => [line, index]))
  const diff = []
  let next = 0
  for (const line of before.split('\n')) {
    if ((last.get(line) ?? -1) < next) {
      diff.push('-' + line)
      continue
    }
    while (replacement[next] !== line) diff.push('+' + replacement[next++])
    diff.push(' ' + replacement[next++])
  }
  while (next < replacement.length) diff.push('+' + replacement[next++])
  return diff
}

export function mirroredText(snapshot, item) {
  return snapshot.mirrorDetails.get(item.id)?.text ?? item.text ?? ''
}

export function mirrorProposal(snapshot, mirror, content, adapter) {
  const regions = [...snapshot.regions.values()].filter(region => region.title === mirror.region)
  if (!regions.length) throw new MirrorUnavailable('No region named ' + mirror.region)
  if (regions.length > 1) throw new MirrorUnavailable('Several regions named ' + mirror.region)
  const texts = [...snapshot.items.values()].filter(item => item.regionId === regions[0].id && item.kind === 'text')
  if (!texts.length) throw new MirrorUnavailable('No text item in ' + mirror.region)
  if (texts.length > 1) throw new MirrorUnavailable('More than one text item in ' + mirror.region)
  const [item] = texts
  const destination = adapter.destinationFor(snapshot, item.id)
  const { items } = destinationView(snapshot, destination, adapter.compareIds)
  const boardText = mirroredText(snapshot, item)
  const diff = adapter.mirrorHolds(boardText, content) ? [] : lineDifference(boardText, adapter.mirrorText(content))
  const view = { items: items.map(item => ({ ...item, details: snapshot.mirrorDetails.get(item.id) })) }
  const call = diff.length ? adapter.mirrorWrite(destination, content) : null
  return { key: 'mirror', source: mirror.document, region: mirror.region, destination, content, diff, view, call }
}
