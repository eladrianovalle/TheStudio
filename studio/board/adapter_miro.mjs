import { decode } from './core.mjs'
import { MirrorUnavailable } from './mirror.mjs'
export { compareIds, sameCall } from './core.mjs'
export { writeLanded } from './comments.mjs'
export { addressesIn } from './adapter_file.mjs'

export const name = 'miro'
const search = 'mcp__miro__canvas_search'
const read = 'mcp__miro__canvas_read_as_svg'
const comments = 'mcp__miro__comment_list_comments'
const owned = new Set([search, read, comments, 'mcp__miro__comment_create', 'mcp__miro__canvas_update_from_svg'])

export function ownsTool(toolName) {
  return owned.has(toolName)
}

function boardAddress(value) {
  const url = new URL(value)
  url.search = ''
  url.hash = ''
  return url.href.replace(/\/$/, '')
}

export function boardOf(record) {
  try {
    return ownsTool(record.tool_name) ? boardAddress(record.tool_input.miro_url) : null
  } catch {
    return null
  }
}

function requireShape(condition, message) {
  if (!condition) throw new Error(message)
}

function payload(record) {
  let value = record.result
  if (record.error || value?.isError) throw new Error(String(record.error || value.content?.[0]?.text || 'tool error'))
  if (value?.structuredContent != null) value = value.structuredContent
  else if (Array.isArray(value?.content) || Array.isArray(value)) {
    const parts = value.content ?? value
    value = parts.find(part => part.type === 'text')?.text
  }
  if (typeof value === 'string') value = JSON.parse(value)
  requireShape(value && typeof value === 'object', 'unrecognised tool result')
  if (value.success === false || value.error) throw new Error(String(value.message || value.error || 'call failed'))
  const address = value.miro_url ?? value.board_url
  if (address) requireShape(boardAddress(address) === boardOf(record), 'result names another board')
  return value
}

const lineBreakingTags = new Set(['br', 'p', 'div', 'li', 'ul', 'ol', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6'])

const markupTag = /<\/?(?:a|b|blockquote|br|code|del|div|em|font|h[1-6]|i|li|ol|p|pre|s|span|strike|strong|sub|sup|u|ul)\b[^>]*>/gi

function withoutMarkup(text) {
  const separated = text.replace(/<\/?(?:br|p|div|li|ul|ol|h[1-6])\b[^>]*>/gi, '\n')
  return decode(separated.replace(markupTag, ''))
}

const escapedBlocks = /^\s*<(?:p|div|ul|ol|h[1-6])\b[^>]*>[^]*<\/(?:p|div|ul|ol|h[1-6])>\s*$/i

function bodyText(text) {
  return escapedBlocks.test(text) ? withoutMarkup(text) : text
}

function collapseWhitespace(text) {
  return text.replace(/\s+/g, ' ').trim().normalize('NFC')
}

function visibleText(attrs, body) {
  if (attrs['data-content'] != null) return withoutMarkup(attrs['data-content'])
  if (attrs['data-widget-type'] === 'card') {
    return withoutMarkup([attrs['data-title'], attrs['data-description']].filter(part => part != null).join(' / '))
  }
  return body == null ? null : bodyText(body)
}

function svgTree(svg) {
  requireShape(typeof svg === 'string', 'expected a canvas SVG')
  const document = { children: [], text: '' }
  const stack = [document]
  const tokens = /<!--[\s\S]*?-->|<\?xml\s[^?]*\?>|<!\[CDATA\[([\s\S]*?)\]\]>|<\/(\w[\w:.-]*)\s*>|<(\w[\w:.-]*)((?:\s+[\w:.-]+\s*=\s*(?:"[^"]*"|'[^']*'))*)\s*(\/?)>|([^<]+)/gy
  let index = 0
  while (index < svg.length) {
    const token = tokens.exec(svg)
    requireShape(token, 'malformed canvas SVG')
    index = tokens.lastIndex
    const [, cdata, end, tag, attributes, empty, text] = token
    const parent = stack.at(-1)
    if (end) {
      requireShape(parent.tag === end, 'mismatched canvas SVG element ' + end)
      stack.pop()
      if (lineBreakingTags.has(end) && end !== 'br') parent.text += '\n'
      if (!['svg', 'g'].includes(stack.at(-1).tag) && parent.tag !== 'svg') stack.at(-1).text += parent.text
    } else if (tag) {
      const attrs = {}
      for (const match of attributes.matchAll(/([\w:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')/g)) {
        attrs[match[1]] = decode(match[2] ?? match[3])
      }
      const node = { tag, attrs, children: [], text: '' }
      if (lineBreakingTags.has(tag)) parent.text += '\n'
      parent.children.push(node)
      if (!empty) stack.push(node)
    } else if (text || cdata) {
      parent.text += cdata ?? decode(text)
    }
  }
  requireShape(stack.length === 1 && !document.text.trim() && document.children.length === 1 &&
    document.children[0].tag === 'svg', 'expected a complete canvas SVG document')
  return document.children[0]
}

function centre(attrs, origin) {
  let bounds = attrs['data-rendered-bounds']?.trim().split(/\s+/).map(Number)
  if (bounds?.length !== 4 || !bounds.every(Number.isFinite)) {
    if (attrs.x == null || attrs.y == null) return null
    bounds = [Number(attrs.x) + origin.x, Number(attrs.y) + origin.y, Number(attrs.width ?? 0), Number(attrs.height ?? 0)]
  }
  return { x: Math.round(bounds[0] + bounds[2] / 2), y: Math.round(bounds[1] + bounds[3] / 2) }
}

function connectorsEndingOutsideRead(message) {
  const leftOut = /(\d+) connectors? left out because an end is not in this read/.exec(message ?? '')
  return leftOut ? Number(leftOut[1]) : 0
}

function canvas(value, mirrorRegion) {
  const regions = new Map()
  const items = new Map()
  const localIds = new Map()
  const mirrorDetails = new Map()
  function visit(node, regionId, origin) {
    const { attrs, tag } = node
    const id = attrs['data-miro-id']
    const title = attrs['data-frame'] ?? attrs['data-diagram']
    if (tag === 'g') {
      requireShape(!node.text.trim(), 'unexpected text in canvas group')
      if (title !== undefined) {
        requireShape(id, 'missing region id on ' + title)
        regionId = id
        regions.set(id, { id, title })
      } else {
        requireShape(!id, 'unrecognised canvas group ' + id)
      }
      if (attrs.transform) {
        const translation = /^translate\(\s*([-+.\deE]+)[,\s]+([-+.\deE]+)\s*\)$/.exec(attrs.transform)
        requireShape(translation, 'unrecognised region transform')
        origin = { x: origin.x + Number(translation[1]), y: origin.y + Number(translation[2]) }
      }
      for (const child of node.children) visit(child, regionId, origin)
      return
    }
    if (attrs['data-type'] === 'frame' && tag === 'rect') return
    if (tag === 'comment') return
    requireShape(id, 'missing item id on ' + tag)
    requireShape(!items.has(id), 'duplicate canvas item ' + id)
    const type = attrs['data-type']
    const card = attrs['data-widget-type'] === 'card'
    let kind
    if (type === 'sticky' || card) kind = 'note'
    else if (attrs['data-start'] || attrs['data-end']) kind = 'link'
    else if (['text', 'textArea'].includes(tag)) kind = 'text'
    else if ((!type || type === 'shape') && ['rect', 'circle', 'ellipse', 'polygon'].includes(tag)) kind = 'shape'
    else if (['path', 'image', 'line'].includes(tag)) kind = 'drawn'
    else throw new Error('unrecognised canvas item ' + (type ?? tag))
    const visible = visibleText(attrs, kind === 'text' ? node.text : null)
    const text = visible === null ? null : collapseWhitespace(visible) || null
    const tags = (attrs['data-tags'] ?? '').split(',').map(tag => tag.trim()).filter(Boolean)
    items.set(id, { id, kind, regionId, tags, text: kind === 'drawn' ? null : text, position: centre(attrs, origin),
      start: attrs['data-start'] ?? null, end: attrs['data-end'] ?? null })
    if (mirrorRegion && regions.get(regionId)?.title === mirrorRegion) {
      const { id: localId, 'data-start': start, 'data-end': end, ...attributes } = attrs
      mirrorDetails.set(id, { tag, attributes, children: node.children, text: visible })
    }
    if (attrs.id) localIds.set(attrs.id, id)
  }
  const root = svgTree(value.svg)
  requireShape(!root.text.trim(), 'unexpected text in canvas SVG')
  const skippedContent = (value.skipped_count ?? 0) - connectorsEndingOutsideRead(value.message)
  requireShape(!value.truncated && !(skippedContent > 0 && root.children.length), 'incomplete canvas read')
  for (const node of root.children) visit(node, null, { x: 0, y: 0 })
  for (const item of items.values()) {
    item.start = localIds.get(item.start) ?? item.start
    item.end = localIds.get(item.end) ?? item.end
  }
  return { regions, items, mirrorDetails }
}

function listing(value) {
  requireShape(Array.isArray(value.results) && Number.isInteger(value.overview?.container_count), 'expected structural listing')
  const regions = new Map()
  for (const region of value.results) {
    requireShape(region && typeof region.type === 'string', 'unrecognised overview region')
    if (region.id != null) {
      requireShape(typeof region.id === 'string' && (region.title == null || typeof region.title === 'string'), 'unrecognised region')
      regions.set(region.id, { id: region.id, title: region.title ?? '' })
    }
  }
  return { regions, namesEveryRegion: regions.size >= value.overview.container_count }
}

function matches(value, cursor) {
  requireShape(Array.isArray(value.results) && Number.isSafeInteger(value.total_results) && value.total_results >= 0,
    'expected marker search page')
  for (const hit of value.results) {
    requireShape(typeof hit?.id === 'string' && (hit.parent == null || typeof hit.parent === 'string'), 'invalid search hit')
  }
  if (cursor == null && value.next_cursor == null) {
    requireShape(value.results.length >= value.total_results, 'truncated marker search without a continuation')
  }
  if (value.next_cursor != null) {
    requireShape(Number.isSafeInteger(value.next_cursor) && value.next_cursor > (cursor ?? 0), 'invalid search continuation')
  } else {
    requireShape(!value.truncated, 'truncated marker search')
  }
  return value
}

function commentPage(value, offset) {
  requireShape(Array.isArray(value.data) && value.offset === offset && Number.isSafeInteger(value.total) &&
    offset + value.data.length <= value.total && (offset === value.total || value.data.length > 0), 'invalid comment page')
  const messages = []
  for (const thread of value.data) {
    requireShape(Array.isArray(thread?.messages), 'invalid comment thread')
    for (const message of thread.messages) {
      const createdAt = message.createdAt ?? thread.createdAt
      requireShape(typeof message.content === 'string' && typeof createdAt === 'string' &&
        !Number.isNaN(Date.parse(createdAt)), 'invalid comment message')
      messages.push({ text: message.content, createdAt: message.createdAt ?? thread.createdAt })
    }
  }
  return { messages, next: offset + value.data.length, total: value.total }
}

function callKey(tool, input) {
  return JSON.stringify([tool, Object.keys(input).sort().map(key => [key, input[key]])])
}

function capturedReads(reads, want, config) {
  const latest = new Map()
  const board = boardAddress(config.board)
  for (const record of reads) {
    if (boardOf(record) !== board || (want.after != null && record.capturedAt <= want.after)) continue
    latest.set(callKey(record.tool_name, record.tool_input), record)
  }
  const failures = []
  const results = new Map()
  for (const [key, record] of latest) {
    const { tool_name: tool, tool_input: input } = record
    try {
      let data
      if (tool === search && input.result_mode === 'overview') data = listing(payload(record))
      else if (tool === search && input.result_mode === 'matches') data = matches(payload(record), input.cursor)
      else if (tool === read) data = canvas(payload(record), want.mirrorRegion)
      else if (tool === comments && input.resolved == null && !input.from_date && !input.to_date) {
        data = commentPage(payload(record), input.offset ?? 0)
      } else continue
      results.set(key, { data, time: record.capturedAt })
    } catch (error) {
      failures.push({ call: { tool, input }, reason: error.message })
    }
  }
  return { results, failures }
}

function literalPattern(text) {
  return xml(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

function regionPattern(title) {
  return 're:data-(?:frame|diagram)="' + literalPattern(title) + '"'
}

function tagPattern(tag) {
  const pattern = literalPattern(tag.trim())
    .replace(/[a-z]/gi, letter => '[' + letter.toLowerCase() + letter.toUpperCase() + ']')
  return 're:data-tags="(?:[^",]*,)*\\s*' + pattern + '\\s*(?:,|")'
}

export function interpret(reads, want, config) {
  const { results, failures } = capturedReads(reads, want, config)
  if (failures.length) return { state: 'failed', failures }
  const requests = new Map()
  const snapshot = { board: config.board, regions: new Map(), items: new Map(), comments: new Map(), mirrorDetails: new Map() }
  function lookup(tool, input, region, why, after = -1) {
    const call = { tool, input: { miro_url: config.board, is_repository: true, ...input } }
    const key = callKey(tool, call.input)
    const response = results.get(key)
    if (response && response.time > after) return { ...response, call }
    requests.set(key, { call, region, why })
    return null
  }
  function result() {
    if (failures.length) return { state: 'failed', failures }
    if (requests.size) return { state: 'incomplete', requests: [...requests.values()] }
    return { state: 'complete', snapshot }
  }
  let commentTime
  function loadComments(boundary) {
    for (const id of want.comments ?? []) {
      const url = itemUrl(config.board, id)
      const messages = []
      let offset = 0
      let after = boundary
      while (true) {
        const page = lookup(comments, { miro_url: url, offset, limit: 50 },
          snapshot.regions.get(snapshot.items.get(id)?.regionId)?.title ?? null,
          'Read comments on ' + id + '.', after)
        if (!page) break
        messages.push(...page.data.messages)
        offset = page.data.next
        if (offset === page.data.total) {
          snapshot.comments.set(id, messages)
          commentTime = page.time
          break
        }
        after = page.time
      }
    }
  }
  if (want.commentsOnly) {
    loadComments(want.after)
    return { ...result(), capturedAt: commentTime }
  }
  const overview = lookup(search, { result_mode: 'overview' }, null, 'Locate the board regions.')
  if (!overview) return result()
  snapshot.regions = overview.data.regions
  let boundary = overview.time
  const hits = new Map()
  function searchEveryPage(pattern, why, after) {
    const found = []
    let time = after
    let cursor
    do {
      const input = { result_mode: 'matches', patterns: [pattern] }
      if (cursor != null) input.cursor = cursor
      const page = lookup(search, input, null, why, time)
      if (!page) return null
      found.push(...page.data.results)
      cursor = page.data.next_cursor
      if (cursor == null && found.length < page.data.total_results) {
        failures.push({ call: page.call, reason: 'truncated search without a continuation' })
        return null
      }
      time = page.time
    } while (cursor != null)
    return { found, time }
  }
  if (want.markerSearch) {
    const markerPages = searchEveryPage(tagPattern(config.marker_tag), 'Find notes tagged ' + config.marker_tag + '.', boundary)
    if (!markerPages) return result()
    for (const hit of markerPages.found) hits.set(hit.id, hit.parent ?? null)
    boundary = markerPages.time
  }
  const regionReads = new Map()
  let capturedAt = boundary
  const regionIds = new Set(want.regions ?? [])
  if (want.target) {
    const { itemId, regionId } = want.target
    hits.set(itemId, snapshot.regions.has(regionId) ? regionId : null)
  }
  for (const [id, parent] of hits) {
    if (parent && !snapshot.regions.has(parent)) {
      const named = [...snapshot.regions.values()].filter(region => region.title === parent)
      hits.set(id, named.length === 1 ? named[0].id : null)
    }
    if (hits.get(id)) regionIds.add(hits.get(id))
  }
  function regionRead(id, after = boundary) {
    const cached = regionReads.get(id)
    if (cached && cached.time > after) return cached
    const title = snapshot.regions.get(id)?.title || id
    const response = lookup(read, { widget_ids: [id] }, title, 'Read the whole region to determine coverage.', after)
    if (response && !response.data.regions.has(id)) {
      failures.push({ call: response.call, reason: 'region missing from read: ' + id })
      return null
    }
    if (response) {
      regionReads.set(id, response)
      capturedAt = Math.max(capturedAt, response.time)
      for (const [key, details] of response.data.mirrorDetails) snapshot.mirrorDetails.set(key, details)
      for (const [key, region] of response.data.regions) snapshot.regions.set(key, region)
      for (const [key, item] of response.data.items) snapshot.items.set(key, item)
    }
    return response
  }
  for (const id of regionIds) regionRead(id)
  if (want.mirrorRegion) {
    let regionsLocatedAt = boundary
    if (!overview.data.namesEveryRegion) {
      const titlePages = searchEveryPage(regionPattern(want.mirrorRegion), 'Find the region named ' + want.mirrorRegion + '.', overview.time)
      if (!titlePages) return result()
      for (const { id } of titlePages.found) snapshot.regions.set(id, { id, title: want.mirrorRegion })
      regionsLocatedAt = Math.max(boundary, titlePages.time)
    }
    const named = [...snapshot.regions.values()].filter(region => region.title === want.mirrorRegion)
    if (named.length === 1) regionRead(named[0].id, regionsLocatedAt)
  }
  for (const id of want.items ?? []) if (!hits.has(id)) hits.set(id, null)
  for (const [id, parent] of hits) {
    const original = regionReads.get(parent)
    if (parent && (!original || original.data.items.has(id))) continue
    const readItem = after => lookup(read, { widget_ids: [id] }, snapshot.regions.get(parent)?.title ?? null,
      'Read item ' + id + ' to find its current region.', after)
    const direct = readItem(original?.time ?? boundary)
    if (!direct) continue
    const item = direct.data.items.get(id)
    if (!item) {
      snapshot.items.delete(id)
    } else if (item.regionId === null) {
      snapshot.items.set(id, item)
    } else {
      const region = direct.data.regions.get(item.regionId)
      snapshot.regions.set(region.id, region)
      const destination = regionRead(region.id, direct.time)
      if (destination && !destination.data.items.has(id)) readItem(destination.time)
    }
  }
  if (!want.target || snapshot.items.has(want.target.itemId)) loadComments(boundary)
  return { ...result(), capturedAt }
}

function itemUrl(board, itemId) {
  const url = new URL(board)
  url.searchParams.set('moveToWidget', itemId)
  return url.href
}

export function destinationFor(snapshot, itemId) {
  const item = snapshot.items.get(itemId)
  if (!item) return null
  if (item.kind === 'text') {
    return { regionId: item.regionId, itemId, address: { miro_url: itemUrl(snapshot.board, item.regionId), is_repository: true } }
  }
  if (!Number.isFinite(item.position?.x) || !Number.isFinite(item.position?.y)) {
    throw new Error('missing comment coordinates for ' + itemId)
  }
  return { regionId: item.regionId, itemId, address: {
    miro_url: itemUrl(snapshot.board, itemId), is_repository: true, ...item.position
  } }
}

export function commentWrite(destination, content) {
  return { tool: 'mcp__miro__comment_create', input: { ...destination.address, content } }
}

function xml(text) {
  return text.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;').replaceAll('"', '&quot;')
}

function renderMarkdown(markdown) {
  return xml(markdown.replace(/\r\n?/g, '\n'))
    .replace(/^#{1,6}[ \t]+(.*)$/gm, '<b>$1</b>')
    .replace(/^[ \t]*[-*][ \t]+/gm, '• ')
    .replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (link, words, address) => words === address ? address : words + ' (' + address + ')')
    .replace(/`([^`]+)`|\*\*((?:(?!\n\n)[^])+?)\*\*/g,
      (span, code, bold) => code ?? '<b>' + bold.replace(/`([^`]+)`/g, '$1') + '</b>')
    .replaceAll('\n', '<br/>')
}

export function mirrorText(documentText) {
  return bodyText(svgTree('<svg><text>' + renderMarkdown(documentText) + '</text></svg>').children[0].text)
}

export function mirrorHolds(boardText, documentText) {
  return collapseWhitespace(boardText) === collapseWhitespace(mirrorText(documentText))
}

export function mirrorWrite(destination, documentText) {
  if (documentText === '') throw new MirrorUnavailable('Miro cannot clear a text widget with an empty document')
  const body = renderMarkdown(documentText)
  const svg = '<svg><textArea data-miro-id="' + xml(destination.itemId) + '">' + body + '</textArea></svg>'
  return { tool: 'mcp__miro__canvas_update_from_svg', input: { ...destination.address, svg } }
}

export function writeSucceeded(record) {
  try {
    const result = payload(record)
    if (record.tool_name === 'mcp__miro__canvas_update_from_svg') {
      return result.success === true && !result.failed_items?.length && !result.skipped?.length && result.updated_count !== 0
    }
    return typeof result.id === 'string' || result.success === true
  } catch {
    return false
  }
}
