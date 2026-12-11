import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { existsSync, readdirSync, readFileSync, symlinkSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import test from 'node:test'
import { config, invoke, repository } from './support.mjs'
import { board, config as miroConfig, response, search } from './fixtures/lantern-miro.mjs'

function hook(cwd, event) {
  const path = fileURLToPath(new URL('../capture.mjs', import.meta.url))
  const result = spawnSync(process.execPath, [path], {
    cwd, env: { CLAUDE_PROJECT_DIR: cwd }, input: typeof event === 'string' ? event : JSON.stringify(event)
  })
  assert.equal(result.status, 0, String(result.stderr))
}

test('PostToolUse saves only owned reads and writes with the capture time in each name', t => {
  const cwd = repository(t)
  const configPath = join(cwd, '.studio/board.json')
  writeFileSync(configPath, JSON.stringify(miroConfig))
  const dir = join(cwd, '.studio/board-reads/session')
  const event = {
    session_id: 'session', tool_name: search, tool_input: { miro_url: board, result_mode: 'overview' },
    tool_use_id: 'call-one', tool_response: { content: [{ type: 'text', text: 'unreadable' }] }
  }
  hook(cwd, event)
  const [name] = readdirSync(dir)
  assert.match(name, /^\d{17}-call-one\.json$/)
  assert.deepEqual(JSON.parse(readFileSync(join(dir, name))), {
    capturedAt: Number(name.slice(0, 17)), tool_name: search, tool_input: event.tool_input,
    tool_use_id: 'call-one', result: event.tool_response
  })
  for (const tool_name of ['mcp__miro__comment_create', 'mcp__miro__canvas_update_from_svg']) {
    hook(cwd, { ...event, tool_name, tool_use_id: tool_name })
  }
  for (const tool_name of ['file_read', 'mcp__other__canvas_search', 'mcp__miro__board_share']) hook(cwd, { ...event, tool_name })
  for (const bad of ['{', {}, { ...event, session_id: '..' }, { ...event, tool_use_id: '../escape' }]) hook(cwd, bad)
  writeFileSync(configPath, JSON.stringify(config))
  hook(cwd, event)
  writeFileSync(configPath, '{')
  hook(cwd, event)
  assert.equal(readdirSync(dir).length, 3)
})

test('session status follows printed requests through the hook to the saved five-row table', async t => {
  const cwd = repository(t)
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(miroConfig))
  const options = { readsRoot: join(cwd, '.studio/board-reads') }
  assert.equal((await invoke(cwd, ['begin', '--session', 's'], options)).code, 0)
  for (let round = 0; round < 8; round++) {
    const { code, stdout, stderr } = await invoke(cwd, ['status', '--session', 's'], options)
    if (code === 0) {
      assert.match(stdout, /m-built.*Built/)
      assert.match(stdout, /m-loose.*Covers nothing/)
      assert.equal(JSON.parse(readFileSync(join(cwd, 'state/s/table.json'))).length, 5)
      return
    }
    assert.equal(code, 1, stderr)
    for (const [i, line] of stdout.trim().split('\n').entries()) {
      const call = JSON.parse(line.slice(line.indexOf('{')))
      if (call.input.widget_ids?.includes('r-workshop')) assert.match(line.split('{')[0], /Workshop/)
      hook(cwd, { session_id: 's', tool_name: call.tool, tool_input: call.input, tool_use_id: 'call-' + round + '-' + i,
        tool_response: { structuredContent: response(call) } })
    }
  }
  assert.fail('status did not finish')
})

test('session replay takes freshness from the capture filename and identifies a failed call', async t => {
  const cwd = repository(t)
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(miroConfig))
  const options = { now: () => 12 }
  assert.equal((await invoke(cwd, ['begin', '--session', 's'], options)).code, 0)
  const status = () => invoke(cwd, ['status', '--session', 's'], options)
  const first = await status()
  assert.equal(first.code, 1)
  const call = JSON.parse(first.stdout.slice(first.stdout.indexOf('{')))
  function save(time, result) {
    const path = join(cwd, 'reads/s', String(time).padStart(17, '0') + '-call.json')
    writeFileSync(path, JSON.stringify({ capturedAt: 50, tool_name: call.tool, tool_input: call.input, result }))
  }
  save(12, response(call))
  assert.deepEqual(await status(), first)
  save(13, { success: false, message: 'read denied' })
  const failed = await status()
  assert.equal(failed.code, 2)
  assert.equal(failed.stdout, '')
  assert.ok(failed.stderr.includes(call.tool))
  assert.match(failed.stderr, /overview.*read denied/)
  save(14, response(call))
  assert.match((await status()).stdout, /matches/)
})

for (const [script, argv, saved] of [
  ['capture.mjs', [], '.studio/board-reads/session'],
  ['cli.mjs', ['begin', '--session', 'session'], '.studio/board-state/session']
]) {
  test(script + ' runs when the engine path crosses a symlink', t => {
    const cwd = repository(t)
    writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify(miroConfig))
    const linkedEngine = join(cwd, 'linked-engine')
    symlinkSync(fileURLToPath(new URL('..', import.meta.url)), linkedEngine)
    const event = {
      session_id: 'session', tool_name: search, tool_input: { miro_url: board, result_mode: 'overview' },
      tool_use_id: 'call-one', tool_response: { structuredContent: {} }
    }
    const result = spawnSync(process.execPath, [join(linkedEngine, script), ...argv], {
      cwd, env: { CLAUDE_PROJECT_DIR: cwd }, input: JSON.stringify(event)
    })
    assert.equal(result.status, 0, String(result.stderr))
    assert.ok(existsSync(join(cwd, saved)), 'nothing ran through ' + linkedEngine)
  })
}
