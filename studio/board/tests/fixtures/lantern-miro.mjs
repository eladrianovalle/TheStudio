export const board = 'https://example.invalid/board/lantern'
export const config = { adapter: 'miro', board, marker_tag: 'build-ready', comment_prefix: 'Build:' }
export const search = 'mcp__miro__canvas_search'
export const read = 'mcp__miro__canvas_read_as_svg'
export const comments = 'mcp__miro__comment_list_comments'

export const overview = {
  overview: { container_count: 2 },
  results: [
    { type: 'frame', id: 'r-workshop', title: 'Workshop' },
    { type: 'frame', id: 'r-garden', title: 'Garden' }
  ]
}

export function hit(id, parent) {
  return { id, parent, type: 'sticky', matches: { tags: ['build-ready'] } }
}

export function page(results, next_cursor = null, total_results = results.length) {
  return { results, next_cursor, total_results }
}

export function sticky(id, text, tag = 'build-ready') {
  return '<rect id="local-' + id + '" data-miro-id="' + id + '" data-type="sticky" data-tags="' + tag +
    '" x="11" y="3" width="15" height="20" data-content="' + text + '"/>'
}

export function frame(id, title, content) {
  return '<g data-miro-id="' + id + '" data-frame="' + title + '" transform="translate(100,20)">' +
    '<rect data-type="frame" width="200" height="90"/>' + content + '</g>'
}

export function svg(content) {
  return { success: true, miro_url: board, svg: '<svg>' + content + '</svg>' }
}

const links = [
  ['l-a', 'm-built', 'i-lamp'], ['l-b', 'i-shade', 'm-built'], ['l-c', 'm-pr', 'm-built'],
  ['l-d', 'm-ready', 'l-b'], ['l-e', 'i-lens', 'i-lamp'], ['l-f', 'm-ready', 'i-bell']
].map(([id, start, end]) => '<line data-miro-id="' + id + '" id="local-' + id + '" data-start="local-' +
  start + '" data-end="' + (end === 'i-bell' ? end : 'local-' + end) + '"/>').join('')

export const captures = {
  'r-workshop': svg(frame('r-workshop', 'Workshop',
    sticky('m-built', 'Light a lamp') + sticky('m-pr', 'Fit the shade') + sticky('m-ready', 'Polish the lens', ' BUILD-Ready ') +
    '<text data-miro-id="i-lamp" id="local-i-lamp">Glows amber</text>' +
    '<path data-miro-id="i-shade" id="local-i-shade"/>' +
    '<rect data-miro-id="i-lens" id="local-i-lens" data-content="Clear glass"/>' + links)),
  'r-garden': svg(frame('r-garden', 'Garden', sticky('m-edited', 'Tune the bell') +
    '<text data-miro-id="i-bell">Ring twice</text><path data-miro-id="i-chime"/>')),
  'm-loose': svg(sticky('m-loose', 'Find a home'))
}

export function response(call) {
  if (call.tool === search && call.input.result_mode === 'overview') return overview
  if (call.tool === search && call.input.result_mode === 'matches') {
    return page([hit('m-edited', 'r-garden'), hit('m-built', 'r-workshop'), hit('m-loose', null),
      hit('m-pr', 'r-workshop'), hit('m-ready', 'r-workshop')])
  }
  if (call.tool === read && captures[call.input.widget_ids[0]]) return captures[call.input.widget_ids[0]]
  throw new Error('Unexpected call ' + JSON.stringify(call))
}

export function record(call, capturedAt, result) {
  return { capturedAt, tool_name: call.tool, tool_input: call.input, tool_use_id: 'call-' + capturedAt, result }
}
