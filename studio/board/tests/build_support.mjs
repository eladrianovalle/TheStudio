import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { config, invoke, repository } from './support.mjs'

export const marker = 'm-ready'
export const branch = 'board/' + marker
export const path = '.studio/specs/board-' + marker + '.md'
export const play = 'Play: lamp=blue,garden'
export const small = [
  '---', 'feature: Polish the lens', 'status: draft', '---',
  '## Build Plan', '### 1. `lens_unit` — Polish the lens', '- [ ] The lens is clear.',
  '## Play line', play, ''
].join('\n')
export const oldUnits = { zebra: { old: 'Retain this' }, '2': {}, amber: {}, '10': {} }

export function buildRepo(t, { initialSpec } = {}) {
  const cwd = repository(t)
  function write(name, value) {
    mkdirSync(dirname(join(cwd, name)), { recursive: true })
    writeFileSync(join(cwd, name), value)
  }
  const read = name => readFileSync(join(cwd, name), 'utf8')
  const git = (...args) => execFileSync('git', ['-C', cwd, ...args], { encoding: 'utf8' }).trim()
  write('.gitignore', '/remote.git/\n')
  write('.studio/board.json', JSON.stringify({ ...config, decisions_region: 'Garden', play: { line_prefix: 'Play:' } }))
  write('.studio/board-units.json', JSON.stringify(oldUnits))
  if (initialSpec) write(path, initialSpec)
  git('init', '-q', '-b', 'main')
  git('config', 'user.name', 'Board Test')
  git('config', 'user.email', 'board@example.invalid')
  git('config', 'commit.gpgsign', 'false')
  git('add', '.')
  git('commit', '-qm', 'Board')
  git('init', '-q', '--bare', 'remote.git')
  git('remote', 'add', 'origin', join(cwd, 'remote.git'))
  git('push', '-qu', 'origin', 'main')
  const hub = { prs: [], creates: [], edits: [], spec: null }
  function run(command, args) {
    if (command !== 'gh') return spawnSync(command, args, { cwd, encoding: 'utf8', env: { ...process.env, LC_ALL: 'C' } })
    const flag = key => args[args.indexOf(key) + 1]
    let result
    if (args[1] === 'list') {
      result = hub.prs.filter(pr => flag('--state') === 'all' || pr.state === flag('--state').toUpperCase())
    } else if (args[1] === 'create') {
      assert.ok(args.includes('--draft'))
      assert.equal(flag('--head'), branch)
      assert.equal(flag('--base'), 'main')
      hub.creates.push(args)
      hub.prs.push({ number: 17, headRefName: branch, headRefOid: git('rev-parse', 'HEAD'),
        state: 'OPEN', isDraft: true, body: flag('--body') })
      return { status: 0, stdout: 'draft opened\n' }
    } else if (args[1] === 'view' && args[2] === '42') {
      result = hub.spec
    } else if (args[1] === 'edit' && args[2] === '17') {
      hub.edits.push(flag('--body'))
      hub.prs.at(-1).body = flag('--body')
      return { status: 0, stdout: '' }
    } else {
      throw new Error('unexpected gh call ' + args.join(' '))
    }
    return { status: 0, stdout: JSON.stringify(result) }
  }
  const call = (command, args = [], opts = {}) => invoke(cwd, [command, '--session', 's', ...args], { run, ...opts })
  async function ok(...args) {
    const result = await call(...args)
    assert.equal(result.code, 0, result.stderr || result.stdout)
    return result.stdout
  }
  async function approve(spec = small) {
    await ok('begin')
    await ok('status')
    await ok('select', ['5'])
    await ok('unit')
    write('state/s/build-spec.md', spec)
    await ok('approve', ['--build'])
  }
  async function claim(size = 'small') {
    await approve(size === 'small' ? small : 'size: feature\n\nPolish the lens in two steps.\n')
    await ok('record')
    git('add', '.')
    git('commit', '-qm', 'Record lens build')
  }
  return { cwd, git, write, read, run, hub, call, ok, approve, claim }
}
