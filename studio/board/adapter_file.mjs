export const name = 'file'

export function ownsTool(toolName) {
  return toolName === 'file_read'
}

export function boardOf(record) {
  return ownsTool(record.tool_name) ? record.tool_input?.board ?? null : null
}

export function compareIds(a, b) {
  if (a === b) return 0
  const decimal = /^(0|[1-9]\d*)$/
  const numericA = decimal.test(a)
  const numericB = decimal.test(b)
  if (numericA !== numericB) return numericA ? -1 : 1
  if (numericA && a.length !== b.length) return a.length < b.length ? -1 : 1
  return a < b ? -1 : 1
}

function id(value) {
  if (typeof value !== 'string' || !/^[A-Za-z0-9_-]{1,64}$/.test(value)) {
    throw new Error('invalid file-board id ' + JSON.stringify(value))
  }
  return value
}

function itemFrom(data) {
  const kind = data.kind
  if (!['note', 'text', 'shape', 'drawn', 'link'].includes(kind)) throw new Error('unknown item kind ' + kind)
  const tags = data.tags ?? []
  if (!Array.isArray(tags) || !tags.every(tag => typeof tag === 'string')) throw new Error('invalid tags on ' + data.id)
  if (data.text != null && typeof data.text !== 'string') throw new Error('invalid text on ' + data.id)
  return {
    id: id(data.id), regionId: data.regionId == null ? null : id(data.regionId),
    kind, tags, text: kind === 'drawn' ? null : data.text ?? null, position: data.position ?? null,
    start: data.start == null ? null : id(data.start), end: data.end == null ? null : id(data.end)
  }
}

function snapshot(data, board) {
  if (!Array.isArray(data?.regions) || !Array.isArray(data.items)) throw new Error('expected regions and items arrays')
  const regions = new Map()
  const items = new Map()
  for (const region of data.regions) {
    const key = id(region.id)
    if (regions.has(key)) throw new Error('duplicate region ' + key)
    if (typeof region.title !== 'string') throw new Error('expected title on ' + key)
    regions.set(key, { id: key, title: region.title })
  }
  for (const entry of data.items) {
    const item = itemFrom(entry)
    if (items.has(item.id) || regions.has(item.id)) throw new Error('duplicate id ' + item.id)
    if (item.regionId !== null && !regions.has(item.regionId)) throw new Error('unknown region ' + item.regionId)
    items.set(item.id, item)
  }
  const comments = new Map(Object.entries(data.comments ?? {}).map(([key, value]) => [id(key), value]))
  return { board, regions, items, comments }
}

export function readCall(board) {
  return { tool: 'file_read', input: { board } }
}

export function interpret(reads, want, config) {
  const call = readCall(config.board)
  const record = reads.filter(entry => boardOf(entry) === config.board &&
    (want.after == null || entry.capturedAt > want.after)).at(-1)
  if (!record) {
    return { state: 'incomplete', requests: [{ call, region: null, why: 'Read the file board to locate markers.' }] }
  }
  try {
    if (record.error) throw new Error(String(record.error))
    return { state: 'complete', snapshot: snapshot(record.result, config.board) }
  } catch (error) {
    return { state: 'failed', failures: [{ call, reason: error.message }] }
  }
}

export function addressesIn(text) {
  const namedLinks = text.matchAll(/\[(?:design )?board\]\(([^)]+)\)/gi)
  const addresses = Array.from(namedLinks, match => match[1])
  for (const line of text.split('\n')) {
    const declaration = line.match(/\b(?:design[ -])?board(?:\s+(?:file|path|address|url))?\s*(?::|=|\bis\b|\bat\b)\s*(?:at\s+)?(.+)/i)
    if (!declaration) continue
    const value = declaration[1].replace(/^\*\*\s*/, '')
    const address = value.match(/^\[[^\]]*\]\(([^)]+)\)|^`([^`]+)`|^["<]([^">]+)[">]|^(\S+)/)
    if (address) {
      const path = address.slice(1).find(Boolean).replace(/[.,;]$/, '')
      if (/\.json$/i.test(path) || /^https?:\/\//i.test(path)) addresses.push(path)
    }
  }
  return addresses
}
