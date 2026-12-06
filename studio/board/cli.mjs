import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import * as file from './adapter_file.mjs'
import { adapterFor, parseConfig } from './config.mjs'
import { saveCapture } from './capture.mjs'
import { isCurrent, proposal } from './comments.mjs'
import { markers, statuses, table } from './core.mjs'
import { MirrorUnavailable, mirrorProposal } from './mirror.mjs'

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

function pathMissing(show, path) {
  return show.status === 128 && [
    "fatal: path '" + path + "' does not exist in 'origin/main'",
    "fatal: path '" + path + "' exists on disk, but not in 'origin/main'"
  ].includes(show.stderr?.trim())
}

async function fetchMain(run) {
  checked('git fetch', await run('git', ['fetch', 'origin', 'main']))
}

async function repositoryEvidence(run, unitsPath, withPlay) {
  await fetchMain(run)
  const show = await run('git', ['show', 'origin/main:' + unitsPath])
  let units = {}
  if (!pathMissing(show, unitsPath)) {
    units = JSON.parse(checked('git show', show))
    if (!isObject(units) || !Object.values(units).every(members =>
      isObject(members) && Object.values(members).every(text => text === null || typeof text === 'string'))) {
      throw new Error('invalid units record in ' + unitsPath)
    }
  }
  const open = await pullRequests(run, ['--state', 'open'], withPlay)
  return { units, open }
}

async function pullRequests(run, selection, withPlay) {
  const limit = 1000
  const fields = 'headRefName,number' + (withPlay ? ',state,body,mergedAt' : '')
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
    if (pending && mirror && item?.regionId === entry.destination.regionId && item.text === entry.content) {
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
    if (!['begin', 'status', 'proposals', 'approve', 'next'].includes(command)) throw new Error('unknown board command')
    const sessionless = ['status', 'proposals'].includes(command) && reads !== undefined && argv.length === 1
    if (!sessionless && (option !== '--session' || !session || /[\\/]/.test(session) || session === '.' || session === '..')) {
      throw new Error('expected ' + command + ' --session SESSION')
    }
    const dir = session && join(stateRoot, session)
    const captures = session && join(readsRoot, session)
    if (command === 'approve') {
      if (args.length !== 2 || args[0] !== '--writes') throw new Error('expected --writes KEY,...')
      return await withWriteTurn(dir, () => approve(dir, args[1].split(','), now()))
    }
    const applying = command === 'next' && args.length === 1 && args[0] === '--apply'
    if (applying && adapter !== file) throw new Error('--apply requires a file board')
    if (args.length && !applying) throw new Error('unexpected arguments for ' + command)
    if (command === 'begin') {
      for (const root of [readsRoot, stateRoot]) {
        const path = join(root, session)
        rmSync(path, { recursive: true, force: true })
        mkdirSync(path, { recursive: true })
      }
      if (adapter !== file) writeFileSync(join(stateRoot, session, 'begin.json'), JSON.stringify(now()))
      return 0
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

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  process.exitCode = await main(process.argv.slice(2))
}
