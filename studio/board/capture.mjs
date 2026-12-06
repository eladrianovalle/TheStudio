import { mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { adapterFor, parseConfig } from './config.mjs'

function capture(event, cwd) {
  const { session_id, tool_use_id, tool_name, tool_input, tool_response, error } = event
  for (const part of [session_id, tool_use_id]) {
    if (typeof part !== 'string' || !/^[\w-][\w.-]*$/.test(part)) return
  }
  const config = parseConfig(readFileSync(join(cwd, '.studio/board.json'), 'utf8'))
  if (!adapterFor(config.adapter).ownsTool(tool_name) || !tool_input || (tool_response === undefined && !error)) return
  const dir = join(cwd, '.studio/board-reads', session_id)
  mkdirSync(dir, { recursive: true })
  let capturedAt = Math.floor((performance.timeOrigin + performance.now()) * 1000)
  while (true) {
    const prefix = String(capturedAt).padStart(17, '0')
    const temporary = join(dir, prefix + '.tmp')
    const record = { capturedAt, tool_name, tool_input, tool_use_id, result: tool_response, error }
    try {
      writeFileSync(temporary, JSON.stringify(record), { flag: 'wx' })
    } catch (error) {
      if (error.code !== 'EEXIST') throw error
      capturedAt++
      continue
    }
    try {
      if (!readdirSync(dir).some(name => name.startsWith(prefix + '-'))) {
        renameSync(temporary, join(dir, prefix + '-' + tool_use_id + '.json'))
        return
      }
    } catch (error) {
      rmSync(temporary, { force: true })
      throw error
    }
    rmSync(temporary)
    capturedAt++
  }
}

try {
  const event = JSON.parse(readFileSync(0, 'utf8'))
  capture(event, process.env.CLAUDE_PROJECT_DIR ?? event.cwd ?? process.cwd())
} catch {
  process.exitCode = 0
}
