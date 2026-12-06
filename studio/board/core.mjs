function isMarker(item, tag) {
  return item?.kind === 'note' && item.tags.some(value => value.trim().toLowerCase() === tag.trim().toLowerCase())
}

function markers(snapshot, tag, compareIds) {
  return [...snapshot.items.values()].filter(item => isMarker(item, tag)).sort((a, b) => compareIds(a.id, b.id))
}

export function coverage(snapshot, marker, tag, compareIds) {
  if (marker.regionId === null) return []
  const region = [...snapshot.items.values()].filter(item => item.regionId === marker.regionId)
  const joined = new Set()
  for (const link of region) {
    if (link.kind !== 'link') continue
    let other
    if (link.start === marker.id) other = snapshot.items.get(link.end)
    if (link.end === marker.id) other = snapshot.items.get(link.start)
    if (other?.regionId === marker.regionId && other.kind !== 'link' && !isMarker(other, tag)) {
      joined.add(other.id)
    }
  }
  return region.filter(item => {
    if (item.id === marker.id) return true
    if (joined.size) return joined.has(item.id)
    if (isMarker(item, tag)) return false
    return item.kind !== 'link' || !(isMarker(snapshot.items.get(item.start), tag) || isMarker(snapshot.items.get(item.end), tag))
  }).sort((a, b) => compareIds(a.id, b.id))
}

function memberRecord(snapshot, marker, tag, compareIds) {
  return Object.fromEntries(coverage(snapshot, marker, tag, compareIds).map(item => [item.id, item.text]))
}

export function unitsRecord(snapshot, tag, compareIds) {
  return Object.fromEntries(markers(snapshot, tag, compareIds).map(marker =>
    [marker.id, memberRecord(snapshot, marker, tag, compareIds)]))
}

function differences(previous, current, compareIds) {
  const changes = []
  const ids = new Set([...Object.keys(previous), ...Object.keys(current)])
  for (const id of [...ids].sort(compareIds)) {
    if (!Object.hasOwn(previous, id)) changes.push('added ' + id + ': ' + JSON.stringify(current[id]))
    else if (!Object.hasOwn(current, id)) changes.push('removed ' + id + ': ' + JSON.stringify(previous[id]))
    else if (previous[id] !== current[id]) {
      changes.push('changed ' + id + ': ' + JSON.stringify(previous[id]) + ' -> ' + JSON.stringify(current[id]))
    }
  }
  return changes
}

export function statuses(snapshot, config, units, prs, compareIds) {
  const open = new Map(prs.map(pr => [pr.headRefName, pr.number]))
  return markers(snapshot, config.marker_tag, compareIds).map(marker => {
    const pr = open.get('board/' + marker.id)
    let changes = []
    let status
    if (marker.regionId === null) status = 'Covers nothing'
    else if (pr !== undefined) status = 'In PR #' + pr
    else if (!Object.hasOwn(units, marker.id)) status = 'Ready'
    else {
      changes = differences(units[marker.id], memberRecord(snapshot, marker, config.marker_tag, compareIds), compareIds)
      status = changes.length ? 'Edited' : 'Built'
    }
    return { markerId: marker.id, text: marker.text, status, changes }
  })
}

export function table(rows) {
  const lines = ['Row\tMarker\tNote\tStatus']
  for (const [i, row] of rows.entries()) {
    lines.push([i + 1, row.markerId, (row.text ?? '').replace(/\s+/g, ' '), row.status].join('\t'))
    for (const change of row.changes) lines.push('  ' + change)
  }
  lines.push('Changes to drawings are not detected.')
  return lines.join('\n') + '\n'
}
