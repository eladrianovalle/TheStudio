import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { invoke, repository } from './support.mjs'

const text = readFileSync(new URL('../../commands/board.md', import.meta.url), 'utf8')
const [, frontmatter, body] = text.split(/^---\n/m)

function assertInOrder(source, steps) {
  let from = 0
  for (const step of steps) {
    const at = source.indexOf(step, from)
    assert.ok(at >= 0, 'missing or out of order: ' + step)
    from = at + step.length
  }
}

function section(heading) {
  const start = body.indexOf('\n## ' + heading + '\n')
  assert.ok(start >= 0, 'no section ' + heading)
  const end = body.indexOf('\n## ', start + 1)
  return body.slice(start, end < 0 ? undefined : end)
}

test('the command declares no hook of its own, so the installed capture hook saves each result once', () => {
  assert.doesNotMatch(frontmatter, /hooks:/)
})

test('the command makes only the board calls the board tool printed, region and reason first', () => {
  assert.ok(body.includes('You make only the calls it prints'))
  assertInOrder(body, ['Print each request\'s region', 'and reason to the person first', 'make each call exactly as printed'])
  assert.ok(body.includes('--session "$CLAUDE_CODE_SESSION_ID"'))
})

test('the status and write steps run in order, one write per call', () => {
  assertInOrder(body, ['`board begin`', '`board status`', 'make the requested reads and run it again',
    'table first in your final message', '`board proposals`', 'Wait.', '`board approve --writes <keys>`',
    '`board next`, one write per call', 'exactly one write call', 'Exit 1', 'No write happens until those reads are'])
})

test('build N runs select to publish, then the small or feature path, and resume N picks a feature back up', () => {
  assertInOrder(section('Build N'), ['`board select N`', '`board unit`', 'numbered questions', 'build-spec.md',
    'Wait for a yes', '`board approve --build`', '`board record`', 'Commit what', '`board publish`',
    '**Small unit:** run `board forge-plan`', '**Feature:** run `/motora:spec --id board-<id>`',
    '`gh pr edit board/<id>`', '`spec-pr: <number>`', 'Then stop'])
  assertInOrder(section('Resume N'), ['`board begin`', 'status loop', '`board select N`', '`git fetch origin main`',
    'switch to `board/<id>` and merge `origin/main`', '`board forge-plan --approve`', '`board forge-plan`'])
})

test('each /motora:forge line is followed by a push and a verdict comment, and a failed unit stops the run', () => {
  assertInOrder(section('Run the units'), ['Run the `/motora:forge` line', '`git push origin HEAD:board/<id>`', '`gh pr comment`',
    'exited non-zero', 'and stop'])
})

test('the command says what happens with no board, that a build writes nothing to the board, and who merges', () => {
  assert.ok(body.includes('this repository declares no board and stop'))
  assert.ok(body.includes('The build path makes no board write'))
  assert.ok(body.includes('A person marks it ready and merges it'))
  assert.doesNotMatch(body, /gh pr ready|gh pr merge/)
})

function wordsTheBashToolRuns(line) {
  const result = spawnSync('/bin/sh', ['-c', 'printf "%s\\n" ' + line], {
    env: { CLAUDE_CODE_SESSION_ID: 's' }, encoding: 'utf8'
  })
  assert.equal(result.status, 0, result.stderr)
  return result.stdout.split('\n').slice(0, -1)
}

test('every board step the command names parses as the board tool expects in the shell the Bash tool runs', async t => {
  const template = body.match(/`node "\$\(motora where --engine-dir\)\/board\/cli\.mjs" (<step> --session "\$CLAUDE_CODE_SESSION_ID" \[arguments\])`/)
  assert.ok(template, 'the command defines how a board step expands')
  const steps = [...body.matchAll(/`board ([a-z-]+)((?: [^`<]*| <keys>)?)`/g)]
  assert.ok(steps.length >= 12)
  const cwd = repository(t)
  for (const [written, step, rest] of steps) {
    const argumentsText = rest.replace('<keys>', 'k1,k2').replace(/\bN\b/, '1').trim()
    const argv = wordsTheBashToolRuns(template[1].replace('<step>', step).replace('[arguments]', argumentsText))
    assert.deepEqual(argv.slice(0, 3), [step, '--session', 's'], written)
    const { stderr } = await invoke(cwd, argv)
    assert.doesNotMatch(stderr, /expected .*--session|unexpected arguments|expected --writes|select one|unknown board command|--apply requires/, written)
  }
})

test('a read the hook did not save stops the run instead of looping', () => {
  assertInOrder(body, ['asks again for a read you already made', 'Write nothing and stop', 'run `/motora:board` again', 'the Studio plugin is installed and enabled'])
})
