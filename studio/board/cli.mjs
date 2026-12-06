import { spawnSync } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { mkdirSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { pathToFileURL } from 'node:url'
import * as file from './adapter_file.mjs'
import { adapterFor, parseConfig } from './config.mjs'
import { statuses, table } from './core.mjs'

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

async function repositoryEvidence(run, unitsPath) {
  checked('git fetch', await run('git', ['fetch', 'origin', 'main']))
  const show = await run('git', ['show', 'origin/main:' + unitsPath])
  const missingPathErrors = [
    "fatal: path '" + unitsPath + "' does not exist in 'origin/main'",
    "fatal: path '" + unitsPath + "' exists on disk, but not in 'origin/main'"
  ]
  let units = {}
  if (!(show.status === 128 && missingPathErrors.includes(show.stderr?.trim()))) {
    units = JSON.parse(checked('git show', show))
    if (!isObject(units) || !Object.values(units).every(members =>
      isObject(members) && Object.values(members).every(text => text === null || typeof text === 'string'))) {
      throw new Error('invalid units record in ' + unitsPath)
    }
  }
  const limit = 1000
  const result = await run('gh', ['pr', 'list', '--state', 'open', '--limit', String(limit), '--json', 'headRefName,number'])
  const prs = JSON.parse(checked('gh pr list', result))
  if (!Array.isArray(prs)) throw new Error('gh pr list returned an invalid list')
  if (prs.length >= limit) throw new Error('gh pr list reached its limit of ' + limit)
  if (!prs.every(pr => typeof pr?.headRefName === 'string' && Number.isSafeInteger(pr.number) && pr.number > 0)) {
    throw new Error('gh pr list returned an invalid pull request')
  }
  return { units, prs }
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

function saveTable(path, rows) {
  mkdirSync(path, { recursive: true })
  const temporary = join(path, randomUUID() + '.tmp')
  try {
    writeFileSync(temporary, JSON.stringify(rows.map(row => row.markerId)) + '\n')
    renameSync(temporary, join(path, 'table.json'))
  } finally {
    rmSync(temporary, { force: true })
  }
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
    const [command, option, session] = argv
    if (!['begin', 'status'].includes(command)) throw new Error('expected begin or status')
    if (argv.length !== 1 || reads === undefined || command === 'begin') {
      if (argv.length !== 3 || option !== '--session' || !session || /[\\/]/.test(session) || session === '.' || session === '..') {
        throw new Error('expected ' + command + ' --session SESSION')
      }
    }
    if (command === 'begin') {
      for (const root of [readsRoot, stateRoot]) {
        const path = join(root, session)
        rmSync(path, { recursive: true, force: true })
        mkdirSync(path, { recursive: true })
      }
      if (adapter !== file) writeFileSync(join(stateRoot, session, 'begin.json'), JSON.stringify(now()))
      return 0
    }
    const want = { markerSearch: true }
    let records = reads
    if (session && adapter !== file) {
      want.after = JSON.parse(optionalFile(join(stateRoot, session, 'begin.json')) ?? 'null')
    }
    if (records === undefined && adapter !== file) records = sessionReads(join(readsRoot, session))
    if (records === undefined) {
      const call = file.readCall(config.board)
      records = [{
        capturedAt: now(), tool_name: call.tool, tool_input: call.input, tool_use_id: 'file-status',
        result: JSON.parse(readFileSync(resolve(cwd, config.board), 'utf8'))
      }]
    }
    validateReads(records)
    const state = adapter.interpret(records, want, config)
    if (state.state === 'incomplete') {
      for (const { call, region, why } of state.requests) {
        stdout((region ? region + ' — ' : '') + why + ' ' + JSON.stringify(call) + '\n')
      }
      return 1
    }
    if (state.state === 'failed') {
      throw new Error(state.failures.map(({ call, reason }) => JSON.stringify(call) + ' failed: ' + reason).join('\n'))
    }
    const { units, prs } = await repositoryEvidence(run, config.units_path)
    const rows = statuses(state.snapshot, config, units, prs, adapter.compareIds)
    if (session) saveTable(join(stateRoot, session), rows)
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
