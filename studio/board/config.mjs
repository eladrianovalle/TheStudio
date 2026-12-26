import * as file from './adapter_file.mjs'
import * as miro from './adapter_miro.mjs'

export function adapterFor(name) {
  if (name === file.name) return file
  if (name === miro.name) return miro
  throw new Error('unsupported board adapter ' + name)
}

export function parseConfig(text, instructions = '') {
  const config = JSON.parse(text)
  if (!config || typeof config !== 'object' || Array.isArray(config)) throw new Error('expected an object in .studio/board.json')
  if (config.adapter === 'scene') {
    throw new Error('this board is a drawing, which the older board steps do not read: use `motora frames`')
  }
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
  const adapter = adapterFor(config.adapter)
  if (Object.hasOwn(config, 'units_path') && (typeof config.units_path !== 'string' || !config.units_path.trim())) {
    throw new Error('expected a path for units_path')
  }
  if (Object.hasOwn(config, 'mirror')) {
    for (const key of ['document', 'region']) {
      if (typeof config.mirror?.[key] !== 'string' || !config.mirror[key].trim()) {
        throw new Error('expected text for mirror.' + key)
      }
    }
  }
  for (const address of adapter.addressesIn(instructions)) {
    if (address !== config.board) throw new Error('CLAUDE.md names ' + address + ' but .studio/board.json names ' + config.board)
  }
  return { ...defaults, ...config }
}
