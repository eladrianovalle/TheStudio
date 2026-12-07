import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

const text = readFileSync(new URL('../../../.claude/commands/board.md', import.meta.url), 'utf8')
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

test('the hook saves every board tool result through the installed capture script', () => {
  assert.match(frontmatter, /PostToolUse:\n\s+- matcher: "mcp__\.\*"\n\s+hooks:\n\s+- type: command\n\s+command: 'node "\$CLAUDE_PROJECT_DIR\/\.studio\/source\/board\/capture\.mjs"'\n/)
})

test('the command makes only the board calls the board tool printed, region and reason first', () => {
  assert.ok(body.includes('You make only the calls it prints'))
  assertInOrder(body, ['Print each request\'s region', 'and reason to the person first', 'make each call exactly as printed'])
  assert.ok(body.includes('--session ${CLAUDE_SESSION_ID}'))
})

test('the status and write steps run in order, one write per call', () => {
  assertInOrder(body, ['`board begin`', '`board status`', 'make the requested reads and run it again',
    'table first in your final message', '`board proposals`', 'Wait.', '`board approve --writes <keys>`',
    '`board next`, one write per call', 'exactly one write call', 'Exit 1', 'No write happens until those reads are'])
})

test('build N runs select to publish, then the small or feature path, and resume N picks a feature back up', () => {
  assertInOrder(section('Build N'), ['`board select N`', '`board unit`', 'numbered questions', 'build-spec.md',
    'Wait for a yes', '`board approve --build`', '`board record`', 'Commit what', '`board publish`',
    '**Small unit:** run `board forge-plan`', '**Feature:** run `/spec --id board-<id>`',
    '`gh pr edit`', '`spec-pr: <number>`', 'Then stop'])
  assertInOrder(section('Resume N'), ['`board select N`', 'Switch to `board/<id>` and merge `origin/main`',
    '`board forge-plan --approve`', '`board forge-plan`'])
})

test('each /forge line is followed by a push and a verdict comment, and a failed unit stops the run', () => {
  assertInOrder(section('Run the units'), ['Run the `/forge` line', '`git push`', '`gh pr comment`',
    'exited non-zero', 'and stop'])
})

test('the command says what happens with no board, that a build writes nothing to the board, and who merges', () => {
  assert.ok(body.includes('this repository declares no board and stop'))
  assert.ok(body.includes('The build path makes no board write'))
  assert.ok(body.includes('A person marks it ready and merges it'))
  assert.doesNotMatch(body, /gh pr ready|gh pr merge/)
})
