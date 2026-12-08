import assert from 'node:assert/strict'
import { existsSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import test from 'node:test'
import { config, evidence, invoke, repository } from './support.mjs'

test('status looks up the configured units on fetched main and all open PRs', async t => {
  const cwd = repository(t)
  const units_path = 'records/units.json'
  writeFileSync(join(cwd, '.studio/board.json'), JSON.stringify({ ...config, units_path }))
  const calls = []
  const run = (command, args) => {
    calls.push([command, ...args])
    if (args[0] === 'show') return { status: 128, stderr: "fatal: path 'records/units.json' does not exist in 'origin/main'" }
    return evidence(command, args)
  }
  const { code, stdout, stderr } = await invoke(cwd, undefined, { run })
  assert.equal(code, 0, stderr)
  assert.match(stdout, /m-built.*Ready/)
  assert.match(stdout, /m-edited.*Ready/)
  assert.match(stdout, /m-pr.*In PR #17/)
  assert.deepEqual(calls.slice(0, 2), [['git', 'fetch', 'origin', 'main'], ['git', 'show', 'origin/main:' + units_path]])
  const [gh] = calls.slice(2)
  assert.deepEqual(gh.slice(0, 3), ['gh', 'pr', 'list'])
  assert.equal(gh[gh.indexOf('--state') + 1], 'open')
  assert.equal(gh[gh.indexOf('--limit') + 1], '1000')
})

for (const [name, failing, response, error] of [
  ['failed fetch', 'fetch', { status: 1, stderr: 'offline' }, /fetch.*offline/],
  ['bad ref', 'show', { status: 128, stderr: 'fatal: invalid object name origin/main' }, /show.*invalid object/],
  ['wrong missing path', 'show', { status: 128, stderr: "fatal: path 'elsewhere' does not exist in 'origin/main'" }, /show.*elsewhere/],
  ['failed lookup', 'pr', { status: 1, stderr: 'authentication required' }, /gh pr list.*authentication/],
  ['truncated lookup', 'pr', { status: 0, stdout: JSON.stringify(Array(1000).fill({ number: 8, headRefName: 'other' })) }, /limit.*1000|1000.*limit/],
  ['malformed PR', 'pr', { status: 0, stdout: '[{}]' }, /gh pr list/],
  ['malformed units', 'show', { status: 0, stdout: '[]' }, /units/]
]) {
  test(name + ' stops before saving or printing the table', async t => {
    const cwd = repository(t)
    const run = (command, args) => args[0] === failing ? response : evidence(command, args)
    const { code, stdout, stderr } = await invoke(cwd, undefined, { run })
    assert.equal(code, 2)
    assert.equal(stdout, '')
    assert.match(stderr, error)
    assert.equal(existsSync(join(cwd, 'state/s/table.json')), false)
  })
}
