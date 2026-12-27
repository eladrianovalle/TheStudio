import { readdirSync, readFileSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { randomUUID } from 'node:crypto'
import { basename, dirname, join } from 'node:path'
export { compareIds, sameCall } from './core.mjs'
export { writeLanded } from './comments.mjs'

export const name = 'file'

export function ownsTool(toolName) {
  return toolName === 'file_read' || toolName === 'file_comment' || toolName === 'file_mirror'
}

export function boardOf(record) {
  return ownsTool(record.tool_name) ? record.tool_input?.board ?? null : null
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

function snapshot(data, board, mirrorRegion) {
  if (!Array.isArray(data?.regions) || !Array.isArray(data.items)) throw new Error('expected regions and items arrays')
  const regions = new Map()
  const items = new Map()
  const mirrorDetails = new Map()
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
    if (mirrorRegion && regions.get(item.regionId)?.title === mirrorRegion) {
      mirrorDetails.set(item.id, Object.fromEntries(Object.entries(entry).filter(([key]) => !Object.hasOwn(item, key))))
    }
  }
  const comments = new Map()
  if (data.comments != null && (typeof data.comments !== 'object' || Array.isArray(data.comments))) {
    throw new Error('expected a map of note comments')
  }
  for (const [key, list] of Object.entries(data.comments ?? {})) {
    if (!Array.isArray(list) || !list.every(message =>
      typeof message?.createdAt === 'string' && !Number.isNaN(Date.parse(message.createdAt)) &&
      typeof message.text === 'string')) throw new Error('invalid comments on ' + key)
    comments.set(id(key), list.map(({ createdAt, text }) => ({ createdAt, text })))
  }
  return { board, regions, items, comments, mirrorDetails }
}

export function readCall(board) {
  return { tool: 'file_read', input: { board } }
}

export function interpret(reads, want, config) {
  const call = readCall(config.board)
  const record = reads.filter(entry => entry.tool_name === call.tool && boardOf(entry) === config.board &&
    (want.after == null || entry.capturedAt > want.after)).at(-1)
  if (!record) {
    return { state: 'incomplete', requests: [{ call, region: null, why: 'Read the file board to locate markers.' }] }
  }
  try {
    if (record.error) throw new Error(String(record.error))
    return { state: 'complete', snapshot: snapshot(record.result, config.board, want.mirrorRegion), capturedAt: record.capturedAt }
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

export function destinationFor(snapshot, itemId) {
  const item = snapshot.items.get(itemId)
  return item ? { regionId: item.regionId, itemId, address: { board: snapshot.board, itemId } } : null
}

export function commentWrite(destination, content) {
  return { tool: 'file_comment', input: { ...destination.address, content } }
}

export function mirrorText(documentText) {
  return documentText
}

export function mirrorHolds(boardText, documentText) {
  return boardText === documentText
}

export function mirrorWrite(destination, content) {
  return { tool: 'file_mirror', input: { ...destination.address, content } }
}

export function writeSucceeded(record) {
  return !record.error && !record.result?.isError && record.result?.success === true
}

export function claimFile(path) {
  const dir = dirname(path)
  const prefix = '.' + basename(path) + '.lock-'
  const token = prefix + process.pid + '-' + randomUUID()
  const release = () => rmSync(join(dir, token), { force: true })
  writeFileSync(join(dir, token), '', { flag: 'wx' })
  try {
    for (const name of readdirSync(dir)) {
      if (name === token || !name.startsWith(prefix)) continue
      const owner = /^(\d+)-[a-f0-9-]{36}$/.exec(name.slice(prefix.length))
      if (!owner) continue
      try {
        process.kill(Number(owner[1]), 0)
      } catch (error) {
        if (error.code !== 'ESRCH') throw error
        rmSync(join(dir, name), { force: true })
        continue
      }
      release()
      return null
    }
    return release
  } catch (error) {
    release()
    throw error
  }
}

export function applyWrite(boardPath, call, expectedFile) {
  const temporary = boardPath + '.' + randomUUID() + '.tmp'
  const release = claimFile(boardPath)
  if (!release) return 'refused'
  try {
    const data = JSON.parse(expectedFile)
    const { itemId, content } = call.input
    if (call.tool === 'file_mirror') {
      const item = data.items.find(item => item.id === itemId && item.kind === 'text')
      if (!item) return 'refused'
      item.text = content
    } else if (call.tool === 'file_comment') {
      data.comments ??= {}
      if (!Object.hasOwn(data.comments, itemId)) {
        Object.defineProperty(data.comments, itemId, { value: [], enumerable: true })
      }
      data.comments[itemId].push({ text: content, createdAt: new Date().toISOString() })
    } else return 'refused'
    writeFileSync(temporary, JSON.stringify(data, null, 2) + '\n', { mode: statSync(boardPath).mode })
    if (readFileSync(boardPath, 'utf8') !== expectedFile) return 'refused'
    renameSync(temporary, boardPath)
    return 'written'
  } finally {
    rmSync(temporary, { force: true })
    release()
  }
}
