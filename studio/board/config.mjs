import * as file from './adapter_file.mjs'

export function parseConfig(text, instructions = '') {
  const config = JSON.parse(text)
  if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error('expected an object in .studio/board.json')
  const required = ['adapter', 'board', 'marker_tag', 'comment_prefix']
  const defaults = {
    units_path: '.studio/board-units.json', destinations: { default: 'Agent notes' },
    decisions_region: null, undecided_marker: null, feature_paths: []
  }
  const allowed = new Set([...required, ...Object.keys(defaults), 'mirror', 'play'])
  for (const key of Object.keys(config)) {
    if (!allowed.has(key)) throw new Error('unknown board config key ' + key)
  }
  for (const key of required) {
    if (!Object.hasOwn(config, key)) throw new Error('missing board config key ' + key)
    if (typeof config[key] !== 'string' || !config[key].trim()) throw new Error('expected text for ' + key)
  }
  if (config.adapter !== file.name) throw new Error('unsupported board adapter ' + config.adapter)
  if (Object.hasOwn(config, 'units_path') && (typeof config.units_path !== 'string' || !config.units_path.trim())) {
    throw new Error('expected a path for units_path')
  }
  for (const address of file.addressesIn(instructions)) {
    if (address !== config.board) throw new Error('CLAUDE.md names ' + address + ' but .studio/board.json names ' + config.board)
  }
  return { ...defaults, ...config }
}
