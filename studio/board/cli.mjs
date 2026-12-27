import { spawnSync } from 'node:child_process'
import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readdirSync, readFileSync, realpathSync, renameSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import * as file from './adapter_file.mjs'
import { adapterFor, parseConfig } from './config.mjs'
import { saveCapture } from './capture.mjs'
import { isCurrent, proposal } from './comments.mjs'
import { coverage, destinationView, markers, statuses, table } from './core.mjs'
import { MirrorUnavailable, mirroredText, mirrorProposal } from './mirror.mjs'
import { approvedSpec, featureApproval, forgeLines, playLine, verifyFeature } from './build_spec.mjs'

function optionalFile(path) {
  try {
    return readFileSync(path, 'utf8')
  } catch (error) {
    if (error.code === 'ENOENT') return null
    throw error
  }
}

function isObject(value) {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
}

function checked(command, result) {
  if (result.status !== 0) {
    throw new Error(command + ' failed: ' + (result.error?.message || result.stderr?.trim() || 'exit ' + result.status))
  }
  return result.stdout
}

function pathMissing(show, path, ref = 'origin/main') {
  return show.status === 128 && [
    "fatal: path '" + path + "' does not exist in '" + ref + "'",
    "fatal: path '" + path + "' exists on disk, but not in '" + ref + "'"
  ].includes(show.stderr?.trim())
}

async function fetchMain(run) {
  checked('git fetch', await run('git', ['fetch', 'origin', 'main']))
}

async function repositoryEvidence(run, unitsPath, withPlay, pinMain = false) {
  await fetchMain(run)
  const base = pinMain ? checked('git rev-parse', await run('git', ['rev-parse', 'origin/main'])).trim() : 'origin/main'
  const show = await run('git', ['show', base + ':' + unitsPath])
  let units = {}
  if (!pathMissing(show, unitsPath, base)) {
    units = JSON.parse(checked('git show', show))
    if (!isObject(units) || !Object.values(units).every(members =>
      isObject(members) && Object.values(members).every(text => text === null || typeof text === 'string'))) {
      throw new Error('invalid units record in ' + unitsPath)
    }
  }
  const open = await pullRequests(run, ['--state', 'open'], withPlay)
  return { units, open, base }
}

async function pullRequests(run, selection, withPlay, extraFields = '') {
  const limit = 1000
  const fields = 'headRefName,number' + (withPlay ? ',state,body,mergedAt' : '') + extraFields
  const result = await run('gh', ['pr', 'list', ...selection, '--limit', String(limit), '--json', fields])
  const prs = JSON.parse(checked('gh pr list', result))
  if (!Array.isArray(prs)) throw new Error('gh pr list returned an invalid list')
  if (prs.length >= limit) throw new Error('gh pr list reached its limit of ' + limit)
  if (!prs.every(pr => typeof pr?.headRefName === 'string' && Number.isSafeInteger(pr.number) && pr.number > 0)) {
    throw new Error('gh pr list returned an invalid pull request')
  }
  if (withPlay && !prs.every(pr => ['OPEN', 'MERGED', 'CLOSED'].includes(pr.state) && typeof pr.body === 'string')) {
    throw new Error('gh pr list returned incomplete play evidence')
  }
  return prs
}

async function mergedPullRequests(run, rows) {
  const merged = []
  for (const row of rows.filter(row => ['Built', 'Edited'].includes(row.status))) {
    merged.push(...await pullRequests(run, ['--head', 'board/' + row.markerId, '--state', 'merged'], true))
  }
  return merged
}

function sessionReads(path) {
  let names
  try {
    names = readdirSync(path)
  } catch (error) {
    if (error.code === 'ENOENT') return []
    throw error
  }
  return names.filter(name => /^\d{17}-.+\.json$/.test(name)).sort().map(name => ({
    ...JSON.parse(readFileSync(join(path, name), 'utf8')), capturedAt: Number(name.slice(0, 17))
  }))
}

function validateReads(reads) {
  if (!Array.isArray(reads)) throw new Error('reads must be an array')
  let last = -1
  for (const record of reads) {
    if (!Number.isSafeInteger(record?.capturedAt) || record.capturedAt <= last) {
      throw new Error('capturedAt values must be strictly increasing integer microsecond timestamps')
    }
    last = record.capturedAt
  }
}

function save(path, name, value) {
  mkdirSync(path, { recursive: true })
  const temporary = join(path, randomUUID() + '.tmp')
  try {
    writeFileSync(temporary, JSON.stringify(value) + '\n')
    renameSync(temporary, join(path, name))
  } finally {
    rmSync(temporary, { force: true })
  }
}

function load(dir, name) {
  return JSON.parse(optionalFile(join(dir, name)) ?? 'null')
}

function reportReads(state, stdout) {
  if (state.state === 'failed') {
    throw new Error(state.failures.map(({ call, reason }) => JSON.stringify(call) + ' failed: ' + reason).join(' '))
  }
  for (const { call, region, why } of state.requests) {
    stdout((region ? region + ' — ' : '') + why + ' ' + JSON.stringify(call) + '\n')
  }
  return 1
}

async function withWriteTurn(dir, action) {
  mkdirSync(dir, { recursive: true })
  const release = file.claimFile(join(dir, 'approval.json'))
  if (!release) throw new Error('another write command is running in this session')
  try {
    return await action()
  } finally {
    release()
  }
}

function approve(dir, keys, mark) {
  const proposals = load(dir, 'proposals.json')
  if (!proposals || !keys.length || keys.some(key => !proposals.some(entry => entry.key === key))) {
    throw new Error('choose keys from the displayed proposals')
  }
  if (load(dir, 'pending.json')) throw new Error('run next to settle the pending write before approving')
  save(dir, 'approval.json', { mark, entries: proposals.filter(entry => keys.includes(entry.key)) })
  return 0
}

function difference(before, after) {
  if (!after) return before.key + ' dropped: ' + before.destination.itemId + ' is no longer a marked note'
  const changes = []
  function compare(label, previous, current) {
    if (isDeepStrictEqual(previous, current)) return
    changes.push(label + ' ' + JSON.stringify(previous) + ' -> ' + JSON.stringify(current))
  }
  compare('source', before.source, after.source)
  compare('destination', before.destination, after.destination)
  compare('content', before.content, after.content)
  const oldItems = new Map(before.view.items.map(item => [item.id, item]))
  for (const item of after.view.items) {
    compare(item.id, oldItems.get(item.id) ?? null, item)
    oldItems.delete(item.id)
  }
  for (const item of oldItems.values()) compare(item.id, item, null)
  compare('comments', before.view.comments, after.view.comments)
  return changes.length ? before.key + ' dropped: ' + changes.join('\n') : null
}

async function next({ dir, adapter, records, interpret, regenerate, stdout, now, apply }) {
  const approval = load(dir, 'approval.json')
  if (!approval) throw new Error('approve the displayed proposals first')
  let progress = load(dir, 'settled.json')
  if (progress?.mark !== approval.mark) progress = { mark: approval.mark, count: 0, boundary: approval.mark }
  let pending = load(dir, 'pending.json')
  function settle(boundary) {
    progress = { ...progress, count: progress.count + 1, boundary }
    save(dir, 'settled.json', progress)
    rmSync(join(dir, 'pending.json'), { force: true })
    pending = null
  }
  if (pending && pending.key !== approval.entries[progress.count]?.key) {
    rmSync(join(dir, 'pending.json'), { force: true })
    pending = null
  }
  while (progress.count < approval.entries.length) {
    const entry = approval.entries[progress.count]
    const { itemId } = entry.destination
    const mirror = entry.key === 'mirror'
    const want = mirror ? { mirrorRegion: entry.region } : { target: entry.destination, comments: [itemId] }
    let after = progress.boundary
    if (pending) {
      const result = records.findLast(record => record.capturedAt > pending.emitted &&
        adapter.sameCall(record, pending.call))
      if (result && adapter.writeSucceeded(result)) {
        settle(result.capturedAt)
        continue
      }
      after = pending.emitted
      if (!mirror) {
        const check = interpret({ after, commentsOnly: true, comments: [itemId] })
        if (check.state !== 'complete') return reportReads(check, stdout)
        if (adapter.writeLanded(check.snapshot, entry.destination, entry.content, entry.view.comments)) {
          settle(check.capturedAt)
          continue
        }
      }
    }
    const state = interpret({ after, ...want })
    if (state.state !== 'complete') return reportReads(state, stdout)
    const item = state.snapshot.items.get(itemId)
    if (pending && mirror && item?.regionId === entry.destination.regionId &&
      adapter.mirrorHolds(mirroredText(state.snapshot, item), entry.content)) {
      settle(state.capturedAt)
      continue
    }
    let current
    let diff
    try {
      current = await regenerate(state.snapshot, entry)
      diff = difference(entry, current)
    } catch (error) {
      if (!(error instanceof MirrorUnavailable)) throw error
      diff = 'mirror dropped: ' + error.message
    }
    if (diff) {
      settle(progress.boundary)
      stdout(diff + (mirror ? '\nRun proposals for a new proposal.' : '') + '\n')
      continue
    }
    const call = mirror ? current.call : adapter.commentWrite(current.destination, current.content)
    save(dir, 'pending.json', { key: entry.key, call, emitted: now() })
    if (apply) {
      settle(apply(call))
      continue
    }
    stdout(JSON.stringify(call) + '\n')
    return 3
  }
  return 0
}

function select(dir, choice, mark) {
  const table = load(dir, 'table.json')
  if (!Array.isArray(table)) throw new Error('run status to display the table first')
  const row = /^[1-9]\d*$/.test(choice) && Number(choice) <= table.length ? Number(choice) : null
  const markerId = row ? table[row - 1] : choice
  if (!table.includes(markerId)) throw new Error('choose a row or marker id from the displayed table')
  for (const name of ['build-proposal.json', 'build-approval.json', 'recorded.json', 'build-spec.md']) {
    rmSync(join(dir, name), { force: true })
  }
  save(dir, 'selection.json', { markerId, row, mark })
  return 0
}

function hash(text) {
  return createHash('sha256').update(text).digest('hex')
}

async function forgeUnits(run, path) {
  const parser = fileURLToPath(new URL('../spec_rules.py', import.meta.url))
  return JSON.parse(checked('Forge unit parser', await run('python3', [parser, path])))
}

async function approveBuild(dir, mark, run) {
  const proposal = load(dir, 'build-proposal.json')
  if (!proposal) throw new Error('run unit to see the current proposal first')
  const path = join(dir, 'build-spec.md')
  const spec = readFileSync(path, 'utf8')
  if (!spec.trim()) throw new Error('build-spec.md is empty')
  let size = 'feature'
  if (!/^size:[ \t]*feature[ \t]*\r?$/m.test(spec) && /^## Build Plan[ \t]*\r?$/m.test(spec)) {
    if ((await forgeUnits(run, path)).length === 1) size = 'small'
  }
  save(dir, 'build-approval.json', { proposal, size, hash: hash(spec), mark })
  rmSync(join(dir, 'recorded.json'), { force: true })
  return 0
}

function gitClient(run) {
  return async (...args) => checked('git ' + args[0], await run('git', args)).trimEnd()
}

async function requireClean(git) {
  if (await git('status', '--porcelain', '--untracked-files=all')) throw new Error('the working tree is dirty')
}

async function requireBranch(git, branch) {
  if (await git('branch', '--show-current') !== branch) throw new Error('switch to ' + branch + ' first')
}

function replaceText(path, content) {
  const parent = dirname(path)
  mkdirSync(parent, { recursive: true })
  const temporary = join(parent, randomUUID() + '.tmp')
  try {
    const mode = statSync(path, { throwIfNoEntry: false })?.mode
    writeFileSync(temporary, content, { flag: 'wx', mode })
    renameSync(temporary, path)
  } finally {
    rmSync(temporary, { force: true })
  }
}

async function withBuildFiles(cwd, files, finish) {
  const written = []
  try {
    for (const [name, content] of files) {
      const path = join(cwd, name)
      const previous = optionalFile(path)
      replaceText(path, content)
      written.push({ path, previous })
    }
    await finish()
  } catch (error) {
    for (const { path, previous } of written.reverse()) {
      if (previous === null) rmSync(path)
      else replaceText(path, previous)
    }
    throw error
  }
}

function orderedUnits(units, markerId, members, compareIds) {
  const sorted = entries => Object.fromEntries(entries.sort(([a], [b]) => compareIds(a, b)))
  const updated = { ...units, [markerId]: Object.fromEntries(members.map(item => [item.id, item.text])) }
  return JSON.stringify(sorted(Object.entries(updated).map(([id, entry]) => [id, sorted(Object.entries(entry))])), null, 2) + '\n'
}

async function buildFromBoard({ command, selection, dir, interpret, config, adapter, run, stdout, cwd, now }) {
  const { markerId, row } = selection
  const recording = command === 'record'
  const approval = recording && load(dir, 'build-approval.json')
  if (recording && !approval) throw new Error('approve the displayed build first')
  if (!recording) {
    for (const name of ['build-proposal.json', 'build-approval.json', 'recorded.json']) rmSync(join(dir, name), { force: true })
  }
  const want = { markerSearch: true, after: recording ? approval.mark : selection.mark }
  let state = interpret(want)
  if (state.state !== 'complete') return reportReads(state, stdout)
  let decisions = null
  if (config.decisions_region) {
    const matches = [...state.snapshot.regions.values()].filter(region => region.title === config.decisions_region)
    if (matches.length !== 1) throw new Error('expected one decisions region named ' + config.decisions_region)
    decisions = matches[0]
    state = interpret({ ...want, regions: [decisions.id] })
    if (state.state !== 'complete') return reportReads(state, stdout)
  }
  const { snapshot } = state
  const { units, open, base } = await repositoryEvidence(run, config.units_path, false, recording)
  const rows = statuses(snapshot, config, units, open, adapter.compareIds)
  const current = rows.find(entry => entry.markerId === markerId)
  if (!current || (!recording && row && rows[row - 1]?.markerId !== markerId)) {
    throw new Error('the selected marker or row changed. Look at the table again.')
  }
  const marker = snapshot.items.get(markerId)
  const regionView = destinationView(snapshot, { regionId: marker.regionId, itemId: marker.regionId ? null : markerId }, adapter.compareIds)
  const decisionsView = decisions && destinationView(snapshot, { regionId: decisions.id }, adapter.compareIds)
  const proposal = { markerId, regionView, decisionsRegionId: decisions?.id ?? null, decisionsView, status: current.status }
  const members = coverage(snapshot, marker, config.marker_tag, adapter.compareIds)
  if (!recording) {
    save(dir, 'build-proposal.json', proposal)
    stdout(JSON.stringify({ ...current, members, decisions: decisionsView?.items ?? [] }, null, 2) + '\n')
    return 0
  }
  if (!['Ready', 'Edited'].includes(current.status)) throw new Error(markerId + ' is ' + current.status)
  if (!isDeepStrictEqual({ ...approval.proposal, status: current.status }, proposal)) {
    throw new Error('the marker or decisions region changed. Propose the build again.')
  }
  const spec = readFileSync(join(dir, 'build-spec.md'), 'utf8')
  if (hash(spec) !== approval.hash) throw new Error('build-spec.md differs from the approved spec')
  const small = approval.size === 'small' ? approvedSpec(spec) : null
  const content = orderedUnits(units, markerId, members, adapter.compareIds)
  const git = gitClient(run)
  await requireClean(git)
  const branch = 'board/' + markerId
  const existing = await git('branch', '--list', branch, '--format=%(objectname)')
  if (existing) await git('branch', branch + '-before-' + now(), existing)
  await git('switch', '-C', branch, base)
  const files = [[config.units_path, content]]
  if (small !== null) files.push([specPath(markerId), small])
  await withBuildFiles(cwd, files, () => save(dir, 'recorded.json', {
    markerId, size: approval.size, unitsHash: hash(content), specHash: small && hash(small)
  }))
  stdout('Commit the recorded build on ' + branch + ' before publishing.\n')
  return 0
}

function specPath(markerId) {
  return '.studio/specs/board-' + markerId + '.md'
}

async function publish({ markerId, dir, config, run, stdout, now }) {
  const record = load(dir, 'recorded.json')
  if (record?.markerId !== markerId) throw new Error('record and commit this build first')
  const branch = 'board/' + markerId
  const ref = 'refs/heads/' + branch
  const git = gitClient(run)
  await requireBranch(git, branch)
  const blob = async path => checked('git show', await run('git', ['show', 'HEAD:' + path]))
  if (hash(await blob(config.units_path)) !== record.unitsHash) throw new Error('commit the approved units record first')
  let body = 'Board marker ' + markerId + '\nsize: ' + record.size
  if (record.size === 'small') {
    const spec = await blob(specPath(markerId))
    if (hash(spec) !== record.specHash) throw new Error('commit the approved spec first')
    body += '\nspec-sha256: ' + record.specHash
    const play = playLine(spec, config.play)
    if (play) body += '\n' + play
  }
  const remote = await git('ls-remote', '--heads', 'origin', ref)
  const head = remote.split('\t')[0]
  if (remote && (!/^[0-9a-f]{40,64}$/.test(head) || remote !== head + '\t' + ref)) {
    throw new Error('invalid remote head for ' + branch)
  }
  const prs = await pullRequests(run, ['--head', branch, '--state', 'all'], true, ',headRefOid')
  const open = prs.find(pr => pr.headRefName === branch && pr.state === 'OPEN')
  if (open) throw new Error('In PR #' + open.number)
  const local = await git('rev-parse', 'HEAD')
  if (head) {
    if (prs.some(pr => pr.headRefName === branch && pr.headRefOid === head && ['CLOSED', 'MERGED'].includes(pr.state))) {
      const backup = branch + '-before-' + now() + '-remote'
      await git('fetch', 'origin', head)
      await git('branch', backup, head)
    } else if (local !== head) {
      const ancestor = await run('git', ['merge-base', '--is-ancestor', head, local])
      if (ancestor.status !== 0) throw new Error('unknown head ' + head + ' on ' + branch)
    }
  }
  const pushed = await git('push', '--porcelain', '--force-with-lease=' + ref + ':' + head, 'origin', 'HEAD:' + ref)
  if (!head && !pushed.split('\n').some(line => line.startsWith('*\t'))) throw new Error(branch + ' was claimed concurrently')
  stdout(checked('gh pr create', await run('gh', ['pr', 'create', '--draft', '--base', 'main', '--head', branch,
    '--title', 'Build board marker ' + markerId, '--body', body])))
  return 0
}

async function mergedFeatureSpec(run, draft, path) {
  const numbers = [...draft.body.matchAll(/^spec-pr:[ \t]*([1-9]\d*)[ \t]*\r?$/gm)]
  if (numbers.length !== 1) throw new Error('expected one spec-pr: <number> line in the draft body')
  const pr = JSON.parse(checked('gh pr view', await run('gh', ['pr', 'view', numbers[0][1], '--json', 'state,mergeCommit,files'])))
  const oid = pr?.mergeCommit?.oid
  if (pr?.state !== 'MERGED' || !/^(?:[0-9a-f]{40}|[0-9a-f]{64})$/.test(oid)) throw new Error('the named spec PR must be merged')
  if (!pr.files?.some(file => file.path === path)) throw new Error('spec PR at ' + oid + ' did not change ' + path)
  const merged = checked('git show ' + oid, await run('git', ['show', oid + ':' + path]))
  return { merged, oid }
}

async function commitFeatureApproval({ cwd, git, path, spec, slug, evidencePath, now }) {
  await requireClean(git)
  const { approved, evidence } = featureApproval(spec, slug, now(), () =>
    readFileSync(new URL('../commands/spec.md', import.meta.url), 'utf8'))
  const files = [[path, approved]]
  if (evidence !== undefined) files.push([evidencePath, evidence])
  const paths = files.map(([name]) => name)
  await withBuildFiles(cwd, files, async () => {
    try {
      await git('add', '--', ...paths)
      await git('commit', '--only', '-m', 'Approve ' + slug, '--', ...paths)
    } catch (error) {
      await git('reset', '-q', 'HEAD', '--', ...paths)
      throw error
    }
  })
}

async function forgePlan({ markerId, cwd, run, approve, config, now, stdout }) {
  const git = gitClient(run)
  const branch = 'board/' + markerId
  await requireBranch(git, branch)
  const path = specPath(markerId)
  const spec = readFileSync(join(cwd, path), 'utf8')
  const committed = checked('git show', await run('git', ['show', 'HEAD:' + path]))
  if (spec !== committed) throw new Error('the working spec differs from the committed spec')
  const slug = 'board-' + markerId
  const prs = await pullRequests(run, ['--head', branch, '--state', 'open'], true, ',isDraft')
  const drafts = prs.filter(pr => pr.headRefName === branch && pr.isDraft && pr.state === 'OPEN')
  if (drafts.length !== 1) throw new Error('expected one open draft PR on ' + branch)
  const draft = drafts[0]
  const feature = !/^size: small\r?$/m.test(draft.body)
  if (feature) {
    const evidencePath = path.replace(/\.md$/, '-eval-results.md')
    const { merged, oid } = await mergedFeatureSpec(run, draft, path)
    if (approve && spec === merged && approvedSpec(spec) !== spec) {
      await commitFeatureApproval({ cwd, git, path, spec, slug, evidencePath, now })
      return 0
    }
    if (!verifyFeature(merged, spec, optionalFile(join(cwd, evidencePath)) !== null)) {
      throw new Error('expected the approved spec from merge commit ' + oid)
    }
    if (approve) return 0
  } else {
    if (approve) throw new Error('--approve requires a feature build')
    await fetchMain(run)
    if (approvedSpec(spec) !== spec) throw new Error('the spec must be approved')
    if (!draft.body.split(/\r?\n/).includes('spec-sha256: ' + hash(spec))) {
      throw new Error('the small spec differs from the approved build')
    }
    const lastChange = await git('log', '-1', '--format=%H', 'HEAD', '--', path)
    const onMain = await run('git', ['merge-base', '--is-ancestor', lastChange, 'origin/main'])
    if (onMain.status !== 1 || !(await git('diff', '--name-only', 'origin/main', 'HEAD', '--', path))) {
      throw new Error('the small spec must be changed in origin/main..HEAD')
    }
  }
  const ids = await forgeUnits(run, path)
  if (feature) {
    const play = playLine(spec, config.play)
    if (play && !draft.body.split(/\r?\n/).some(line => line.startsWith(config.play.line_prefix))) {
      const body = draft.body + (draft.body.endsWith('\n') ? '' : '\n') + play
      checked('gh pr edit', await run('gh', ['pr', 'edit', String(draft.number), '--body', body]))
    }
  }
  stdout(forgeLines(spec, slug, ids))
  return 0
}

export async function main(argv, {
  cwd = process.cwd(), reads, readsRoot = join(cwd, '.studio/board-reads'), stateRoot = join(cwd, '.studio/board-state'),
  stdout = text => process.stdout.write(text), stderr = text => process.stderr.write(text),
  now = () => Math.floor((performance.timeOrigin + performance.now()) * 1000),
  run = (command, args) => spawnSync(command, args, { cwd, encoding: 'utf8', env: { ...process.env, LC_ALL: 'C' } })
} = {}) {
  try {
    const configText = optionalFile(join(cwd, '.studio/board.json'))
    if (configText === null) throw new Error('this repository has no `.studio/board.json`')
    const config = parseConfig(configText, optionalFile(join(cwd, 'CLAUDE.md')) ?? '')
    const adapter = adapterFor(config.adapter)
    const [command, option, session, ...args] = argv
    if (!['begin', 'status', 'proposals', 'approve', 'next', 'select', 'unit', 'record', 'publish', 'forge-plan'].includes(command)) throw new Error('unknown board command')
    const sessionless = ['status', 'proposals'].includes(command) && reads !== undefined && argv.length === 1
    if (!sessionless && (option !== '--session' || !session || /[\\/]/.test(session) || session === '.' || session === '..')) {
      throw new Error('expected ' + command + ' --session SESSION')
    }
    const dir = session && join(stateRoot, session)
    const captures = session && join(readsRoot, session)
    if (command === 'select') {
      if (args.length !== 1) throw new Error('select one displayed row or marker id')
      return await withWriteTurn(dir, () => select(dir, args[0], now()))
    }
    if (command === 'approve') {
      if (args.length === 1 && args[0] === '--build') return await withWriteTurn(dir, () => approveBuild(dir, now(), run))
      if (args.length !== 2 || args[0] !== '--writes') throw new Error('expected --writes KEY,...')
      return await withWriteTurn(dir, () => approve(dir, args[1].split(','), now()))
    }
    const applying = command === 'next' && args.length === 1 && args[0] === '--apply'
    if (applying && adapter !== file) throw new Error('--apply requires a file board')
    const approvingSpec = command === 'forge-plan' && args.length === 1 && args[0] === '--approve'
    if (args.length && !applying && !approvingSpec) throw new Error('unexpected arguments for ' + command)
    if (command === 'begin') {
      for (const root of [readsRoot, stateRoot]) {
        const path = join(root, session)
        rmSync(path, { recursive: true, force: true })
        mkdirSync(path, { recursive: true })
        writeFileSync(join(root, '.gitignore'), '*\n')
      }
      if (adapter !== file) writeFileSync(join(stateRoot, session, 'begin.json'), JSON.stringify(now()))
      return 0
    }
    const buildCommand = ['unit', 'record', 'publish', 'forge-plan'].includes(command)
    function selected() {
      const selection = load(dir, 'selection.json')
      if (!selection) throw new Error('select a displayed marker first')
      return selection
    }
    if (command === 'publish' || command === 'forge-plan') {
      return await withWriteTurn(dir, () => {
        const context = { markerId: selected().markerId, dir, config, run, stdout, cwd, now, approve: approvingSpec }
        return command === 'publish' ? publish(context) : forgePlan(context)
      })
    }
    let records = reads ?? sessionReads(captures)
    validateReads(records)
    const boardPath = resolve(cwd, config.board)
    let expectedFile
    if (adapter === file && (reads === undefined || applying)) {
      expectedFile = readFileSync(boardPath, 'utf8')
      const call = file.readCall(config.board)
      records = [...records, { capturedAt: now(), tool_name: call.tool, tool_input: call.input,
        tool_use_id: 'file-read', result: JSON.parse(expectedFile) }]
      validateReads(records)
    }
    const interpret = want => adapter.interpret(records, want, config)
    if (buildCommand) {
      return await withWriteTurn(dir, () =>
        buildFromBoard({ command, selection: selected(), dir, interpret, config, adapter, run, stdout, cwd, now }))
    }
    async function rowsFor(snapshot) {
      const withPlay = command !== 'status' && config.play
      const { units, open } = await repositoryEvidence(run, config.units_path, withPlay)
      const rows = statuses(snapshot, config, units, open, adapter.compareIds)
      return { rows, prs: withPlay ? [...open, ...await mergedPullRequests(run, rows)] : open }
    }
    async function entriesFor(snapshot, itemId) {
      const { rows, prs } = await rowsFor(snapshot)
      return rows.filter(row => !itemId || row.markerId === itemId)
        .map(row => proposal(snapshot, row, config, prs, adapter))
    }
    async function mirrorFor(snapshot) {
      const path = config.mirror.document
      const show = await run('git', ['show', 'origin/main:' + path])
      if (pathMissing(show, path)) throw new MirrorUnavailable('Missing document on origin/main: ' + path)
      return mirrorProposal(snapshot, config.mirror, checked('git show origin/main:' + path, show), adapter)
    }
    if (command === 'next') {
      async function regenerate(snapshot, entry) {
        if (entry.key !== 'mirror') return (await entriesFor(snapshot, entry.destination.itemId))[0]
        if (entry.region !== config.mirror?.region) throw new MirrorUnavailable('Mirror region configuration changed')
        await fetchMain(run)
        return mirrorFor(snapshot)
      }
      function apply(call) {
        const record = { tool_name: call.tool, tool_input: call.input, tool_use_id: randomUUID() }
        try {
          if (file.applyWrite(boardPath, call, expectedFile) !== 'written') throw new Error('board file changed, write refused')
          record.result = { success: true }
        } catch (error) {
          record.error = error.message
          saveCapture(captures, record, now())
          throw error
        }
        return saveCapture(captures, record, now())
      }
      return await withWriteTurn(dir, () =>
        next({ dir, adapter, records, interpret, regenerate, stdout, now, apply: applying && apply }))
    }
    const want = { markerSearch: true, after: dir && load(dir, 'begin.json') }
    if (command === 'proposals' && config.mirror) {
      want.mirrorRegion = config.mirror.region
      if (dir) rmSync(join(dir, 'proposals.json'), { force: true })
    }
    let state = interpret(want)
    if (state.state !== 'complete') return reportReads(state, stdout)
    if (command === 'proposals') {
      const notes = markers(state.snapshot, config.marker_tag, adapter.compareIds)
      state = interpret({ ...want, comments: notes.map(note => note.id) })
      if (state.state !== 'complete') return reportReads(state, stdout)
      const entries = (await entriesFor(state.snapshot)).filter(entry => !isCurrent(entry, config.comment_prefix))
      if (config.mirror) {
        const entry = await mirrorFor(state.snapshot)
        if (entry.call) entries.push(entry)
      }
      if (dir) save(dir, 'proposals.json', entries)
      stdout(JSON.stringify(entries, null, 2) + '\n')
      return entries.length ? 3 : 0
    }
    const { rows } = await rowsFor(state.snapshot)
    if (dir) save(dir, 'table.json', rows.map(row => row.markerId))
    stdout(table(rows))
    return 0
  } catch (error) {
    stderr(error.message.replace(/\s*\n\s*/g, ' ') + '\n')
    return 2
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  process.exitCode = await main(process.argv.slice(2))
}
