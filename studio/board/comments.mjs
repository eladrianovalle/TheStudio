import { decode, destinationView } from './core.mjs'

function previewName(branch) {
  return branch.toLowerCase().replace(/[^a-z0-9]/g, '-')
}

function playLink(row, play, prs) {
  if (!play) return ''
  const preview = row.status.startsWith('In PR #')
  if (!preview && !['Built', 'Edited'].includes(row.status)) return ''
  const branch = 'board/' + row.markerId
  const candidates = prs.filter(pr => pr.headRefName === branch &&
    (preview ? row.status === 'In PR #' + pr.number : pr.state === 'MERGED'))
  candidates.sort((a, b) => (b.mergedAt ?? '').localeCompare(a.mergedAt ?? '') || b.number - a.number)
  const line = candidates[0]?.body?.split(/\r?\n/).find(line => line.startsWith(play.line_prefix))
  const query = line?.slice(play.line_prefix.length).trim()
  if (!query) return ''
  const base = preview ? play.preview.replaceAll('{branch}', previewName(branch)) : play.main
  return base + (query.startsWith('?') ? '' : '?') + query.replaceAll(',', '%2C')
}

export function proposal(snapshot, row, config, prs, adapter) {
  const destination = adapter.destinationFor(snapshot, row.markerId)
  const view = destinationView(snapshot, destination, adapter.compareIds)
  const content = [config.comment_prefix + ' ' + row.status, ...row.changes, playLink(row, config.play, prs)]
    .filter(Boolean).join('\n')
  return { key: 'comment-' + row.markerId, destination, content, view }
}

export function isCurrent(entry, prefix) {
  const latest = entry.view.comments.filter(comment => decode(comment.text).startsWith(prefix))
    .sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt))[0]
  return latest && decode(latest.text) === entry.content
}

export function writeLanded(snapshot, destination, content, previous = []) {
  const matches = comments => comments.filter(comment => decode(comment.text) === content)
  const old = matches(previous)
  return matches(snapshot.comments.get(destination.itemId) ?? []).some(comment => {
    const index = old.findIndex(other => other.createdAt === comment.createdAt)
    if (index < 0) return true
    old.splice(index, 1)
    return false
  })
}
