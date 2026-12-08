import assert from 'node:assert/strict'
import test from 'node:test'
import { branch, buildRepo, play } from './build_support.mjs'

const ref = 'refs/heads/' + branch

for (const head of ['absent', 'raced', 'open', 'unknown', 'equal', 'ancestor', 'closed', 'merged']) {
  test('publish handles a remote that is ' + head, async t => {
    const repo = buildRepo(t)
    await repo.claim()
    const local = repo.git('rev-parse', 'HEAD')
    const base = repo.git('rev-parse', 'origin/main')
    const other = repo.git('commit-tree', 'HEAD^{tree}', '-p', base, '-m', 'Other work')
    if (head === 'equal' || head === 'ancestor') repo.git('push', 'origin', (head === 'equal' ? local : base) + ':' + ref)
    if (['unknown', 'closed', 'merged'].includes(head)) repo.git('push', 'origin', other + ':' + ref)
    if (['open', 'closed', 'merged'].includes(head)) {
      repo.hub.prs.push({ number: 8, state: head.toUpperCase(), headRefName: branch, headRefOid: other, body: '' })
    }
    const pushes = []
    const run = (command, args) => {
      if (command === 'git' && args[0] === 'push') {
        pushes.push(args)
        if (head === 'raced') repo.git('push', 'origin', base + ':' + ref)
      }
      return repo.run(command, args)
    }
    const result = await repo.call('publish', [], { run })
    if (['unknown', 'open', 'raced'].includes(head)) {
      assert.equal(result.code, 2)
      assert.deepEqual(repo.hub.creates, [])
      if (head !== 'raced') assert.equal(pushes.length, 0)
      if (head !== 'open') assert.equal(repo.git('--git-dir=remote.git', 'rev-parse', ref), head === 'raced' ? base : other)
      return
    }
    assert.equal(result.code, 0, result.stderr)
    assert.equal(repo.hub.creates.length, 1)
    assert.ok(repo.hub.prs.at(-1).body.split('\n').includes(play))
    assert.equal(repo.git('--git-dir=remote.git', 'rev-parse', ref), local)
    if (head === 'absent') assert.ok(pushes[0].includes('--force-with-lease=' + ref + ':'))
    if (['closed', 'merged'].includes(head)) {
      assert.ok(pushes[0].includes('--force-with-lease=' + ref + ':' + other))
      assert.equal(repo.git('branch', '--list', branch + '-before-*-remote', '--format=%(objectname)'), other)
    }
  })
}
