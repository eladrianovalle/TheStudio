import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { main } from '../cli.mjs'

export const config = { adapter: 'file', board: 'lantern.json', marker_tag: 'build-ready', comment_prefix: 'Build:' }
export const board = JSON.parse(readFileSync(new URL('./fixtures/lantern.json', import.meta.url)))

export function record(capturedAt, result = board) {
  return { capturedAt, tool_name: 'file_read', tool_input: { board: config.board }, tool_use_id: 'read-' + capturedAt, result }
}

export function repository(t) {
  const cwd = mkdtempSync(join(tmpdir(), 'board-test-'))
  t.after(() => rmSync(cwd, { recursive: true, force: true }))
  mkdirSync(join(cwd, '.studio'))
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(config))
  writeFileSync(join(cwd, config.board), JSON.stringify(board))
  return cwd
}

export function evidence(command, args) {
  if (command === 'git' && args[0] === 'fetch') return { status: 0 }
  if (command === 'git' && args[0] === 'show') {
    return { status: 0, stdout: JSON.stringify({
      'm-built': { 'm-built': 'Light a lamp', 'i-shade': null, 'i-lamp': 'Glows amber' },
      'm-edited': { 'm-edited': 'Tune the bell', 'i-bell': 'Ring once', 'i-gong': null },
      'm-pr': {}
    }) }
  }
  if (command === 'gh' && args[0] === 'pr' && args[1] === 'list') {
    return { status: 0, stdout: JSON.stringify([
      { headRefName: 'board/m-pr', number: 17 },
      { headRefName: 'board/m-loose', number: 21 }
    ]) }
  }
  throw new Error('Unexpected command ' + [command, ...args].join(' '))
}

export async function invoke(cwd, argv = ['status', '--session', 's'], options = {}) {
  let stdout = ''
  let stderr = ''
  const code = await main(argv, {
    cwd, readsRoot: join(cwd, 'reads'), stateRoot: join(cwd, 'state'), run: evidence,
    stdout: value => { stdout += value }, stderr: value => { stderr += value }, ...options
  })
  return { code, stdout, stderr }
}
