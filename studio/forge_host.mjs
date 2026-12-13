import { execFileSync, spawnSync } from 'node:child_process'
import { accessSync, constants, closeSync, existsSync, lstatSync, mkdirSync, mkdtempSync, openSync, readFileSync, realpathSync, renameSync, rmSync, statSync, unlinkSync, writeFileSync } from 'node:fs'
import { delimiter, dirname, join, isAbsolute, normalize, relative, sep } from 'node:path'
import { createHash, randomUUID } from 'node:crypto'
import { tmpdir } from 'node:os'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { runLoop, editorPrompt, EDITOR_HANDOFF, unconfirmedCriteria, passesExitGate } from './forge_loop.mjs'
import { codexThread, runCodex } from './forge_codex.mjs'
import { claudeLaunch, runClaude } from './forge_claude.mjs'

const adapters = {codex: runCodex, claude: runClaude}
const commentChecker = readFileSync(new URL('./code_comments.py', import.meta.url))
const gateRoutes = readFileSync(new URL('./gate_routes.py', import.meta.url))

function executable(name) {
  return (process.env.PATH || '').split(delimiter).some(dir => {
    try {
      const path = join(dir, process.platform === 'win32' ? name + '.exe' : name)
      accessSync(path, constants.X_OK)
      return statSync(path).isFile()
    } catch { return false }
  })
}

function saveJson(path, value) {
  const tmp = path + '.' + randomUUID() + '.tmp'
  writeFileSync(tmp, JSON.stringify(value, null, 2) + '\n', {mode: 0o600, flag: 'wx'})
  renameSync(tmp, path)
}


function execution({runtime, model}) {
  return {requested_runtime: runtime, requested_model: model, actual_runtime: null, session_id: null,
    observed_models: [], confirmed_aliases: [], reroutes: [], completed: false, status: 'skipped', policy_files: []}
}

function transportSchema(schema) {
  if (schema.type === 'array') return {...schema, items: transportSchema(schema.items)}
  if (schema.type !== 'object') return schema
  const properties = {}
  for (const [key, field] of Object.entries(schema.properties)) {
    const inner = transportSchema(field)
    properties[key] = schema.required.includes(key) ? inner : {anyOf: [inner, {type: 'null'}]}
  }
  return {...schema, required: Object.keys(properties), properties}
}

function handoffValue(value, schema) {
  const fail = () => { throw Error('Malformed ' + (schema.description || schema.type) + ' handoff field') }
  if (schema.type === 'object') {
    if (!value || typeof value !== 'object' || Array.isArray(value)) fail()
    for (const key of schema.required) if (value[key] == null) fail()
    const result = {}
    for (const [key, v] of Object.entries(value)) {
      if (!Object.hasOwn(schema.properties, key)) fail()
      if (v !== null) result[key] = handoffValue(v, schema.properties[key])
    }
    return result
  }
  if (schema.type === 'array') {
    if (!Array.isArray(value)) fail()
    return value.map(v => handoffValue(v, schema.items))
  }
  if (schema.type === 'integer' ? !Number.isInteger(value) : typeof value !== schema.type) fail()
  if (schema.enum && !schema.enum.includes(value)) fail()
  return value
}

const changesSchema = {type: 'array', items: {type: 'object', additionalProperties: false,
  required: ['path', 'blob'], properties: {path: {type: 'string'}, blob: {anyOf: [{type: 'string'}, {type: 'null'}]}}}}

const VOUCH_IDENTITY = ['file', 'pinned_blob', 'runner', 'classname', 'name']
const CANDIDATE_FIELDS = [...VOUCH_IDENTITY, 'phase', 'diagnostic', 'pinned_text']

const LOAD_FAILURE_VOUCHES = {type: 'array',
  description: 'one entry for each load-only test the prompt lists, copying its five identity fields exactly',
  items: {type: 'object', additionalProperties: false, required: [...VOUCH_IDENTITY, 'verdict'], properties: {
    file: {type: 'string'}, pinned_blob: {type: 'string'}, runner: {type: 'string'},
    classname: {type: 'string'}, name: {type: 'string'},
    verdict: {type: 'string', enum: ['vouched', 'not_vouched']},
    behavior: {type: 'string', description: 'what the pinned text checks about the unit'},
    wrong_result_rejected: {type: 'string', description: 'one wrong result, and the assertion in the pinned text that rejects it'},
  }}}

function candidateIdentity(entry) {
  return Object.fromEntries(VOUCH_IDENTITY.map(name => [name, entry[name]]))
}

function sameCase(first, second) {
  return VOUCH_IDENTITY.every(name => first[name] === second[name])
}

function usableCandidates(value) {
  const usable = Array.isArray(value) && value.every(entry => entry !== null && typeof entry === 'object' &&
    CANDIDATE_FIELDS.every(name => typeof entry[name] === 'string'))
  return usable ? value : []
}

function editorSchema(candidates) {
  if (!candidates.length) return EDITOR_HANDOFF
  return {...EDITOR_HANDOFF, properties: {...EDITOR_HANDOFF.properties, load_failure_vouches: LOAD_FAILURE_VOUCHES}}
}

function loadFailureLines(candidates) {
  if (!candidates.length) return []
  const pinnedFiles = new Map(candidates.map(entry => [entry.file + '\0' + entry.pinned_blob, entry]))
  return [
    'Load-only tests: on the commit this unit started from, the new tests listed below did not fail in their',
    'body. Their file could not load there, so nothing yet shows that they check what the unit does. Each one',
    'counts as proof only if you vouch for it. Judge the pinned text printed below: it is the exact text that',
    'was replayed, and it can differ from the file in the tree now. Repairing the file now does not change',
    'what was replayed, so never vouch for your own repair.',
    'Return one load_failure_vouches entry for each listed test, copying its file, pinned_blob, runner,',
    'classname and name exactly. Set verdict to "vouched" only when an assertion in the pinned text would fail',
    'on a wrong result from the unit\'s code; then say in behavior what the test checks, and in',
    'wrong_result_rejected name one wrong result and the assertion that rejects it. Set "not_vouched" when the',
    'test only imports the new code, asserts a constant, asserts on a value or a mock it set up itself, or',
    'accepts any return value.',
    ...candidates.map(entry => 'Load-only test: ' + JSON.stringify(candidateIdentity(entry)) +
      ' could not load on base (' + entry.phase + '): ' + entry.diagnostic),
    ...[...pinnedFiles.values()].flatMap(entry => [
      '----- pinned text of ' + entry.file + ' at blob ' + entry.pinned_blob + ' -----',
      entry.pinned_text,
      '----- end of pinned text -----',
    ]),
  ]
}

function forgePython() {
  return process.env.STUDIO_FORGE_PYTHON || 'python3'
}

export function commentCheckCommand(unit) {
  const checker = process.env.STUDIO_FORGE_COMMENT_CHECKER || fileURLToPath(new URL('./code_comments.py', import.meta.url))
  return `"${forgePython()}" "${checker}" --repo "${unit.work_dir}" --base HEAD --working-tree`
}

const roleGuardFailed = 'Studio guard (failed): the guard itself failed, with its error above, ' +
  'so this command was stopped instead of going through unchecked.'

export function roleGuardCommand(unit) {
  const guard = fileURLToPath(new URL('./command_guard.py', import.meta.url))
  const run = `STUDIO_PROJECT_ROOT=${shellQuote(unit.work_dir)} ${shellQuote(forgePython())} ${shellQuote(guard)}`
  return `${run} || { echo ${shellQuote(roleGuardFailed)} >&2; exit 2; }`
}

function studioEntryPoint(unit) {
  return `"${forgePython()}" "${unit.studio_entry_point}"`
}

function rolePrompt(prompt, stage, unitId, checkpoint, writer, commentCheck, studioCommand, candidates) {
  if (stage === 'writer') {
    prompt = prompt.slice(0, prompt.indexOf('- When (and only when) tests pass, COMMIT'))
    prompt += '\nDeclare mvi_claimed truthfully; set stuck and mvi_claimed=false if blocked. Report load_bearing choices.'
    prompt += '\nUse the full current base SHA for BOTH base_sha and writer_sha: ' + checkpoint
    prompt += '\nDo not edit files under .claude/. When one is a link, edit the file it points to and list that path.'
    prompt += '\nTo run Studio itself, run ' + studioCommand + ' followed by its arguments.'
  } else {
    prompt = prompt.slice(0, prompt.indexOf('Deliver: if you KEPT'))
      .replace(/- If an edit breaks tests[\s\S]*?Never deliver red code from an edit\./,
        '- If an edit breaks tests or needs a load_bearing change, request recovery by setting reverted=true.')
      .replace(/If it is non-empty, also write it as a[\s\S]*?survives a worktree being removed\./,
        'The host persists concerns from your structured response.')
    prompt += '\nWriter handoff: ' + JSON.stringify(writer) + '\nReturn committed=false; the host commits after testing.'
    prompt += loadFailureLines(candidates).map(line => '\n' + line).join('')
  }
  prompt += '\nIn the handoff, return unit_id ' + JSON.stringify(unitId) + ' and stage ' + JSON.stringify(stage) + ' exactly.'
  return prompt + '\nWork directly in the supplied directory. Leave Git refs and the index alone. ' +
    'Write zero comments in code and tests, including documentation comments and explanatory docstrings. ' +
    'Do not reword an existing comment either: when your change makes one wrong, delete it. ' +
    'Before you return, run ' + commentCheck + ' and fix what it names until it prints nothing. ' +
    'The host owns staging, commits, recovery and all run records. Return the structured envelope. ' +
    'For changes list ONLY files you personally changed with their final repository-relative path and ' +
    'exact blob from git hash-object -- <path> (null for a deletion). Recheck your changes before hashing. ' +
    'Include all of these paths in handoff.files_touched. Use [] for no changes. ' +
    'Do not write handoff files or reviewer concern records yourself.'
}

export function editorCommands(unit, writer) {
  const git = `git -C "${unit.work_dir}"`
  const observe = unit.observe_command ? [unit.observe_command, unit.observe_command + ' *'] : []
  const diff = `${git} diff ${writer.base_sha}..${writer.writer_sha}`
  const range = `${writer.base_sha}..${writer.writer_sha}`
  const commands = [unit.test_command, ...observe, commentCheckCommand(unit), git + ' hash-object -- *', git + ' status *',
    diff, diff + ' *', `${git} diff * ${range}`, `${git} diff * ${range} *`]
  const whole = commands.filter(command => command && !command.includes('{paths}'))
  const allowed = [...new Set([...whole, ...whole.flatMap(commandParts)])]
  return [...allowed, ...allowed.map(unquotedSpelling).filter(Boolean)]
}

function commandParts(command) {
  if (/\\\n|\$[({']|`/.test(command)) return []
  const parts = []
  let start = 0
  for (let i = 0; i < command.length; i++) {
    const c = command[i]
    if (c === '\\') {
      i++
    } else if (c === "'") {
      const end = command.indexOf("'", i + 1)
      if (end < 0) return []
      i = end
    } else if (c === '"') {
      i++
      while (i < command.length && command[i] !== '"') i += command[i] === '\\' ? 2 : 1
      if (i >= command.length) return []
    } else if (c === '#' || c === ')' || (c === '<' && command[i + 1] === '<')) {
      return []
    } else if (c === ';' || c === '|' || (c === '&' && command[i + 1] === '&')) {
      parts.push(command.slice(start, i))
      if (command[i + 1] === c) i++
      start = i + 1
    }
  }
  parts.push(command.slice(start))
  return parts.map(part => part.trim()).filter(Boolean)
}

function roleRequest(unit, stage, runtime, model, loopPrompt, loopSchema, checkpoint, writer, candidates = []) {
  const schema = {type: 'object', additionalProperties: false, required: ['handoff', 'changes'],
    properties: {handoff: transportSchema(loopSchema), changes: changesSchema}}
  const claude = runtime === 'claude'
  let prompt = rolePrompt(loopPrompt, stage, unit.unit_id, checkpoint, writer, commentCheckCommand(unit),
    studioEntryPoint(unit), candidates)
  if (claude && stage === 'writer' && unit.static_checks.some(command => command.includes('{paths}'))) {
    prompt += '\nThe host expands and runs static checks containing {paths}. ' +
      'Run any other configured static checks yourself.'
  }
  if (claude && stage === 'editor') {
    const commands = editorCommands(unit, writer)
    return {prompt, schema, commands, launch: claudeLaunch({schema, model, commands})}
  }
  const launch = claude ? claudeLaunch({schema, model}) : codexThread({cwd: unit.work_dir, model})
  return {prompt, schema, launch}
}

function sortedKeys(key, value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return value
  return Object.fromEntries(Object.keys(value).sort().map(name => [name, value[name]]))
}

function requestDigest(request) {
  const gateSource = unconfirmedCriteria.toString() + '\n' + passesExitGate.toString()
  const text = JSON.stringify({request, gate_source: gateSource}, sortedKeys)
  return createHash('sha256').update(text).digest('hex')
}

function renderEditor({unit, writer, checkpoint, runtime, model, candidates}) {
  const offered = usableCandidates(candidates)
  const request = roleRequest(unit, 'editor', runtime, model, editorPrompt(unit, writer), editorSchema(offered),
    checkpoint, writer, offered)
  return {request, request_sha256: requestDigest(request)}
}

function unquotedSpelling(command) {
  if (command.includes("$'") || command.includes('$"') || command.includes('<<')) return null
  let spelling = '', changed = false
  for (let i = 0; i < command.length; i++) {
    const c = command[i]
    if (c === '\\') {
      spelling += command.slice(i, i + 2)
      i++
    } else if (c === "'") {
      const end = command.indexOf("'", i + 1)
      if (end < 0) return null
      spelling += command.slice(i, end + 1)
      i = end
    } else if (c === '"') {
      let end = i + 1
      while (end < command.length && command[end] !== '"') end += command[end] === '\\' ? 2 : 1
      const part = command.slice(i + 1, end)
      if (end >= command.length || !/^[\w@%+:,./-]+$/.test(part) || !part.includes('/')) return null
      spelling += part
      changed = true
      i = end
    } else {
      spelling += c
    }
  }
  return changed ? spelling : null
}

function checkIdentity(record) {
  if (!record.completed || record.actual_runtime !== record.requested_runtime) throw Error('Role did not complete')
  const pin = record.requested_model
  if (!pin) return
  const matches = observed => observed === pin || record.confirmed_aliases.some(a => a.alias === pin && a.model === observed)
  if (!record.observed_models.length || !record.observed_models.every(matches) ||
      record.reroutes.some(route => !matches(route.to))) throw Error('Unverified model pin ' + pin)
}

function resolvedTarget(cwd, path) {
  const file = join(cwd, path)
  let ancestor = file
  try {
    while (!lstatSync(ancestor, {throwIfNoEntry: false})) ancestor = dirname(ancestor)
    const resolved = join(realpathSync(ancestor), relative(ancestor, file))
    return relative(realpathSync(cwd), resolved).split(sep).join('/')
  } catch {}
  return null
}

function insideRepo(target) {
  return target !== null && target !== '..' && !target.startsWith('../') && !isAbsolute(target)
}

function policyFiles(cwd) {
  return ['.claude/settings.json', '.claude/settings.local.json'].filter(path => {
    const file = join(cwd, path)
    try {
      if (!statSync(file).isFile()) return false
      const settings = JSON.parse(readFileSync(file, 'utf8'))
      return [settings.permissions?.deny, settings.permissions?.ask, settings.hooks?.PreToolUse]
        .some(rules => Array.isArray(rules) && rules.length)
    } catch { return false }
  })
}

function protectedPath(unit, path, listed) {
  if (path === '.claude/settings.json' || path === '.claude/settings.local.json' || path.startsWith('.claude/hooks/')) {
    return '/motora:forge roles may not change settings or hooks; make this change yourself'
  }
  const target = resolvedTarget(unit.work_dir, path)
  if (target && insideRepo(target) && target !== '.claude' && !target.startsWith('.claude/')) {
    return listed ? 'edit and list the file it points to: `' + target + '`' : null
  }
  if (unit.studio_owned?.includes(path)) return 'this file was installed by Studio; fix it in Studio, and run motora migrate to retire the installed copy'
  if (path.startsWith('.claude/commands/') || path.startsWith('.claude/skills/')) {
    return 'run /motora:studio-setup and accept moving your commands and skills out of .claude/, then run /motora:forge again'
  }
  return '/motora:forge roles cannot edit files under .claude/; make this change yourself'
}

const REPLAY_EDITABLE = ['.claude/commands/', '.claude/workflows/']

function refusalStop(unit, stage, record, changes, replay = null) {
  const clauses = new Map()
  let policyCount = 0
  for (const entry of record.refused_commands ?? []) {
    const path = entry.path?.split(sep).join('/')
    if (entry.tool === 'Edit' || entry.tool === 'Write') {
      if (path?.startsWith('.claude/')) {
        const remedy = protectedPath(unit, path, false)
        entry.kind = remedy ? 'protected' : 'linked'
        if (remedy) clauses.set(path, 'the ' + stage + ' was refused an edit to ' + path + '. ' + remedy)
        continue
      }
      entry.kind = path && insideRepo(resolvedTarget(unit.work_dir, path)) ? 'policy' : 'boundary'
    } else {
      entry.kind = [null, 'WebFetch', 'WebSearch'].includes(entry.tool) ? 'boundary' : 'policy'
    }
    if (entry.kind === 'policy') policyCount++
  }
  if (Array.isArray(changes)) {
    for (const change of changes) {
      if (typeof change?.path !== 'string') continue
      const path = normalize(change.path).split(sep).join('/')
      if (!path.startsWith('.claude/')) continue
      if (replay && REPLAY_EDITABLE.some(folder => path.startsWith(folder))) continue
      clauses.set(path, 'the ' + stage + ' changed ' + path + '. ' + protectedPath(unit, path, true))
    }
  }
  if (clauses.size) return 'protected-path: ' + [...clauses.values()].join('. ')
  if (unit.refusals === 'strict' && policyCount) {
    const files = record.policy_files.join(', ') || 'none found'
    const config = unit.gate.gate_config || '.studio/implementation_loop.toml'
    return `policy-refusal: the ${stage} was refused ${policyCount} action(s) by this repository's own rules; ` +
      `candidate rule files: ${files}. refusals = "strict" in ${config} makes that fail the unit`
  }
  return null
}

function retryNote(stage, first, checkpoint) {
  const lines = ['Your previous attempt at this stage did not finish.']
  if (stage === 'writer' && first.handoff?.stuck) lines.push('It reported stuck: ' + first.handoff.stuck)
  for (const {tool, path, kind} of first.refused_commands ?? []) {
    lines.push([tool || 'an action', path, '—', kind].filter(Boolean).join(' '))
    if (kind === 'policy') lines.push(first.policy_files.length
      ? "this repository's settings can refuse actions: " + first.policy_files.join(', ')
      : "the rule is outside the repository's settings files")
    if (kind === 'boundary') lines.push('outside the work directory or the network, which /motora:forge roles cannot reach')
  }
  if (first.stashed_as) lines.push(`Your files from that attempt are stashed as "${first.stashed_as}"; the tree is back at ${checkpoint}.`)
  lines.push('Do not repeat a refused action. ' + (stage === 'writer'
    ? 'Find another way, or set stuck and name what a person has to change.'
    : 'If it keeps you from grading a criterion, grade that criterion unverifiable and name what was refused.'))
  return lines.join('\n')
}

function unsuccessful(state) {
  return Boolean(state.error || !state.result?.delivered || state.result.flagged || state.gate_config_changed)
}

function shellQuote(value) {
  return "'" + value.replaceAll("'", "'\\''") + "'"
}

function resumeRecipe(unit, state, tip, commits, leftover) {
  const lines = []
  if (leftover.length) lines.push('Commit or stash the files the role left before resuming: ' + leftover.map(shellQuote).join(', '))
  lines.push(unit.check_command)
  if (!state.base_sha) return [...lines, unit.resume_command]
  if (!tip) return [...lines, 'not resumed: could not verify the stopped branch ' + shellQuote(state.branch)]
  const git = 'git -C ' + shellQuote(unit.work_dir)
  const onBranch = `[ "$(${git} symbolic-ref --short HEAD)" = ${shellQuote(state.branch)} ]`
  if (tip === state.base_sha) {
    const moved = `not resumed: ${state.branch} is no longer checked out at ${state.base_sha}, the base this unit is reviewed from; return it there by hand`
    lines.push(`if ${onBranch} && [ "$(${git} rev-parse HEAD)" = '${state.base_sha}' ]; then ${unit.resume_command}; else echo ${shellQuote(moved)}; fi`)
    return lines
  }
  const preserved = state.branch + '-stopped-' + state.attempt.slice(0, 8)
  const failure = `not resumed: ${state.branch} was not preserved and reset (it moved since the stop, or the reset was refused); compare it with ${preserved} by hand`
  const labels = commits.map(({sha, label}) => shellQuote(`Preserved commit ${sha} (${label})`)).join(' ')
  const describe = labels ? `printf '%s\\n' ${labels} >&2; ` : ''
  lines.push(`if ${git} branch ${shellQuote(preserved)} ${tip} && ` +
    `${onBranch} && [ "$(${git} rev-parse HEAD)" = '${tip}' ] && ` +
    `${git} reset --keep ${state.base_sha}; then ${describe}${unit.resume_command}; else echo ${shellQuote(failure)}; fi`)
  return lines
}

export async function forge(unit, runtimes = adapters, replay = null) {
  if (unit.roles.writer.runtime === unit.roles.editor.runtime || unit.editor_enabled === false) {
    throw Error('Forge requires an editor on the opposite runtime')
  }
  let checkpoint = replay ? replay.writer?.writer_sha : unit.base_sha
  if (replay && typeof checkpoint !== 'string') throw Error('Replayed writer handoff is missing its writer SHA')
  const cwd = unit.work_dir
  const git = (...args) => execFileSync('git', ['--literal-pathspecs', ...args],
    {cwd, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'], maxBuffer: 32 * 1024 * 1024})
  const head = () => git('rev-parse', 'HEAD').trim()
  const branch = () => git('branch', '--show-current').trim()
  const state = {attempt: randomUUID(), branch: unit.branch, base_sha: null, last_verified_sha: null,
    gate_config_changed: false,
    roles: {writer: execution(unit.roles.writer), editor: execution(unit.roles.editor)}}
  const gitDir = git('rev-parse', '--absolute-git-dir').trim()
  const lock = join(gitDir, 'studio-forge.lock')
  const loopRecord = join(gitDir, 'studio-forge.json')
  let fd
  try { fd = openSync(lock, 'wx') }
  catch (err) {
    if (err.code === 'EEXIST') throw Error('A Forge run owns this worktree (' + lock + ')')
    throw err
  }
  const commits = []
  let leftover = []
  let stage = 'preflight', recordPath, writer, dispatched = false, candidates = []
  const output = '.studio/output/impl_loop/' + unit.unit_id + '/'
  const dir = join(cwd, output)
  const handoffPath = role => join(dir, 'impl--' + unit.unit_id + '--' + role + '.json')
  function ensureLocation(expected = unit.branch) {
    if (branch() !== expected || head() !== checkpoint) throw Error('Branch or HEAD moved; preserving checkout')
  }
  function status() {
    return git('status', '--porcelain=v1', '-z', '--no-renames', '--untracked-files=all')
      .split('\0').filter(line => line && !(line.startsWith('?? ' + output) &&
        /^(attempt-[0-9a-f-]{36}|impl--[a-z0-9_]+--(writer|editor))\.json$/.test(line.slice(3 + output.length))))
  }
  function validateChanges(changes) {
    ensureLocation()
    if (!Array.isArray(changes)) throw Error('Missing change manifest; preserving checkout')
    const entries = status()
    if (entries.length !== changes.length) throw Error('Ambiguous edits; preserving checkout')
    const manifest = new Map(changes.map(c => [c.path, c.blob]))
    for (const line of entries) {
      const code = line.slice(0, 2), path = line.slice(3)
      if (![' M', ' D', '??'].includes(code) || !manifest.has(path) || isAbsolute(path) ||
          normalize(path) !== path || path.startsWith('../')) throw Error('Ambiguous or staged edits; preserving checkout')
      const info = code === ' D' ? null : lstatSync(join(cwd, path))
      if (info && !info.isFile()) throw Error('Unsupported file type; preserving checkout')
      const blob = info ? git('hash-object', '--', path).trim() : null
      if (blob !== manifest.get(path)) throw Error('Change content differs from role handoff; preserving checkout')
      if (code === ' M' && git('diff', '--summary', '--', path).includes('mode change')) {
        throw Error('Unverified file mode change; preserving checkout')
      }
    }
    return entries
  }
  function test(command) {
    const r = spawnSync(command, {cwd, shell: true, stdio: ['ignore', 2, 2]})
    return {command, passed: r.status === 0, exit_code: r.status ?? 1}
  }
  function verdict() {
    const temp = mkdtempSync(join(tmpdir(), 'studio-gate-'))
    try {
      const runner = join(temp, 'gate_routes.py')
      writeFileSync(runner, gateRoutes)
      const r = spawnSync(forgePython(), [runner, '--gate', '-', '--base', unit.base_sha],
        {cwd, input: JSON.stringify(unit.gate), encoding: 'utf8', stdio: ['pipe', 'pipe', 2], maxBuffer: 32 * 1024 * 1024})
      let report = null
      try { report = JSON.parse(r.stdout) } catch { report = null }
      const readable = report !== null && typeof report === 'object' && Array.isArray(report.runs) &&
        typeof report.config_changed === 'boolean'
      if (![0, 1].includes(r.status) || !readable) throw Error('Gate routing failed; preserving checkout')
      if (report.config_changed) state.gate_config_changed = true
      return {command: report.runs.map(run => run.command).join('; '), passed: r.status === 0,
        exit_code: r.status, runs: report.runs}
    } finally {
      rmSync(temp, {recursive: true, force: true})
    }
  }
  function previewCandidates() {
    if (replay) return usableCandidates(replay.candidates)
    if (!unit.replay_command) return []
    const preview = spawnSync(unit.replay_command, {cwd, shell: true, encoding: 'utf8', stdio: ['ignore', 'pipe', 2],
      maxBuffer: 64 * 1024 * 1024})
    if (preview.status !== 0) return []
    try { return usableCandidates(JSON.parse(preview.stdout).candidates) }
    catch { return [] }
  }
  function attest(disposition) {
    let record
    try { record = JSON.parse(readFileSync(loopRecord, 'utf8')) }
    catch { return }
    if (record === null || typeof record !== 'object' || !isThisLaunch(record)) return
    record.editor_attestation = {attempt: state.attempt, unit_id: unit.unit_id, disposition, delivered_sha: head(),
      handoff_sha256: createHash('sha256').update(readFileSync(handoffPath('editor'))).digest('hex'),
      offered: candidates.map(candidateIdentity)}
    saveJson(loopRecord, record)
  }
  function summary({command, passed, exit_code}) {
    return {command, passed, exit_code}
  }
  function recover(changes) {
    const entries = validateChanges(changes)
    for (const entry of entries) {
      const path = entry.slice(3)
      if (entry.startsWith('??')) unlinkSync(join(cwd, path))
      else git('restore', '--source', checkpoint, '--worktree', '--', path)
    }
    validateChanges([])
    const restored = verdict()
    if (!restored.passed) throw Error('Restored writer checkpoint failed its test')
    validateChanges([])
    return summary(restored)
  }
  function setAside(changes) {
    const entries = validateChanges(changes)
    if (!entries.length) return null
    const message = 'forge rejected writer ' + state.attempt
    git('stash', 'push', '--include-untracked', '-m', message, '--', ...entries.map(entry => entry.slice(3)))
    validateChanges([])
    state.roles.writer.stashed_as = message
    return message
  }
  function checkComments(changes) {
    const paths = changes.map(change => change.path)
    if (!paths.length) return git('rev-parse', checkpoint + '^{tree}').trim()
    const temp = mkdtempSync(join(tmpdir(), 'studio-index-'))
    try {
      const env = {...process.env, GIT_INDEX_FILE: join(temp, 'index')}
      const snapshot = (...args) => execFileSync('git', ['--literal-pathspecs', ...args], {cwd, env, encoding: 'utf8'})
      snapshot('read-tree', checkpoint)
      snapshot('add', '--', ...paths)
      const tree = snapshot('write-tree').trim()
      const staged = git('diff', '--name-only', '--no-renames', '-z', checkpoint, tree).split('\0').filter(Boolean)
      if (staged.length !== paths.length || staged.some(p => !paths.includes(p))) throw Error('Unexpected staged paths')
      for (const {path, blob} of changes) {
        const entry = git('ls-tree', '-z', tree, '--', path)
        const stagedBlob = entry ? entry.split('\t', 1)[0].split(' ')[2] : null
        if (stagedBlob !== blob) throw Error('Staged content changed; preserving index')
      }
      const checker = join(temp, 'code_comments.py')
      writeFileSync(checker, commentChecker)
      execFileSync(forgePython(), [checker, '--base', checkpoint, '--tree', tree],
        {cwd, stdio: ['ignore', 'pipe', 'pipe']})
      return tree
    } finally {
      rmSync(temp, {recursive: true, force: true})
    }
  }
  function commit(changes, label, checkedTree) {
    validateChanges(changes)
    const paths = changes.map(c => c.path)
    if (paths.length) git('add', '--', ...paths)
    ensureLocation()
    const tree = git('write-tree').trim()
    if (tree !== checkedTree) throw Error('Content changed after comment verification')
    const message = label + ': ' + unit.unit_id
    const next = git('commit-tree', tree, '-p', checkpoint, '-m', message).trim()
    ensureLocation()
    git('update-ref', '-m', message, 'refs/heads/' + unit.branch, next, checkpoint)
    commits.push({sha: next, label})
    if (label === 'writer(stuck)') state.stuck_sha = next
    if (branch() !== unit.branch || git('rev-parse', next + '^').trim() !== checkpoint) throw Error('Unexpected commit')
    checkpoint = next
    validateChanges([])
  }
  const isThisLaunch = record => typeof record.started_at === 'string' &&
    record.unit_id === unit.unit_id && record.started_at === unit.launched_at
  function dropUndispatchedRecord() {
    let record
    try { record = JSON.parse(readFileSync(loopRecord, 'utf8')) }
    catch { return }
    if (record?.checked_at === null && isThisLaunch(record)) unlinkSync(loopRecord)
  }
  function refuseUncheckedLoop() {
    if (!existsSync(loopRecord)) return
    let record
    try { record = JSON.parse(readFileSync(loopRecord, 'utf8')) }
    catch { record = null }
    const isObject = record !== null && typeof record === 'object' && !Array.isArray(record)
    const textFields = ['unit_id', 'branch', 'tree', 'base_sha', 'test_command', 'started_at']
    const optionalTextFields = ['pack_check', 'checked_at']
    const readable = isObject &&
      textFields.every(name => typeof record[name] === 'string') &&
      optionalTextFields.every(name => name in record && (record[name] === null || typeof record[name] === 'string')) &&
      Array.isArray(record.problems)
    if (!readable) {
      throw Error('unreadable-record: ' + loopRecord + ' is there but cannot be read as a /motora:forge loop record. ' +
        'A /motora:forge run may still be holding this tree, so nothing was launched. Once no /motora:forge run is using it, remove it and run Forge again.')
    }
    if (record.checked_at === null && !isThisLaunch(record)) {
      throw Error('unchecked-loop: the /motora:forge run of ' + record.unit_id + ' on ' + record.branch + ', started ' +
        record.started_at + ', was never checked. Check it before launching another:\n\n    ' + unit.check_command)
    }
  }
  try {
    refuseUncheckedLoop()
    ensureLocation(replay ? unit.branch : unit.starting_branch)
    if (status().length) throw Error('dirty-tree: commit or stash existing changes before running Forge')
    if (!replay && unit.starting_branch !== unit.branch) {
      const exists = git('branch', '--list', unit.branch).trim()
      if (exists && git('rev-parse', 'refs/heads/' + unit.branch).trim() !== checkpoint) {
        throw Error('Target branch has a different HEAD. Check it out first and repeat the plan so its spec and gate config are used.')
      }
      git('switch', ...(exists ? [] : ['-c']), unit.branch)
    }
    ensureLocation()
    state.base_sha = checkpoint
    state.last_verified_sha = checkpoint
    if (git('ls-files', '--', output)) throw Error('Run records are tracked; refusing to overwrite them')
    mkdirSync(dir, {recursive: true})
    recordPath = join(dir, 'attempt-' + state.attempt + '.json')
    state.record = recordPath
    const save = () => saveJson(recordPath, state)
    save()
    for (const role of ['writer', 'editor']) {
      const path = handoffPath(role)
      if (existsSync(path)) {
        const archive = join(dir, 'attempt-' + randomUUID() + '.json')
        renameSync(path, archive)
      }
    }
    if (runtimes === adapters) {
      for (const role of ['writer', 'editor']) {
        if (role === 'editor' && unit.editor_enabled === false) continue
        if (role === 'writer' && replay) continue
        stage = role
        const runtime = unit.roles[role].runtime
        if (!executable(runtime)) throw Error(runtime + ' executable missing')
        if (!runtimes[runtime]) throw Error('Unsupported runtime ' + runtime)
      }
    }
    async function dispatch(prompt, schema, record) {
      validateChanges([])
      const {runtime, model} = unit.roles[stage]
      const adapter = runtimes[runtime]
      if (!adapter) throw Error('Unsupported runtime ' + runtime)
      const request = roleRequest(unit, stage, runtime, model, prompt, schema, checkpoint, writer, candidates)
      if (record.first_try) request.prompt += '\n\n' + retryNote(stage, record.first_try, checkpoint)
      record.request_sha256 = requestDigest(request)
      record.status = 'running'
      record.policy_files = policyFiles(cwd)
      save()
      dispatched = true
      const canRetry = !replay && !record.first_try
      function rejected(err, stop) {
        if (stop || !canRetry || !record.refused_commands?.length) throw err
        record.status = 'failed'
        record.error = err.message
        return null
      }
      let reply
      try {
        const persistSession = (replay && stage === 'editor') ||
          (stage === 'writer' && process.env.STUDIO_FORGE_PERSIST_WRITER === '1')
        reply = await adapter({cwd, model, schema: request.schema, execution: record,
          prompt: request.prompt, commands: request.commands, guardCommand: roleGuardCommand(unit),
          ...(persistSession ? {persistSession: true} : {})})
      } catch (err) {
        const stop = refusalStop(unit, stage, record)
        leftover = status().map(line => line.slice(3))
        if (stop) throw Error(stop + '; ' + err.message, {cause: err})
        if (leftover.length) throw Error(err.message + '; the role left files the host cannot verify; nothing was retried', {cause: err})
        return rejected(err, false)
      }
      const stop = refusalStop(unit, stage, record, reply?.changes, replay)
      let handoff
      try {
        if (stop) throw Error(stop)
        handoff = handoffValue(reply?.handoff, schema)
        if (handoff.unit_id !== unit.unit_id || handoff.stage !== stage ||
            (stage === 'writer' && (handoff.base_sha !== checkpoint || handoff.writer_sha !== checkpoint))) {
          throw Error('Wrong handoff identity')
        }
        validateChanges(reply.changes)
        if (reply.changes.some(c => !handoff.files_touched?.includes(c.path))) {
          throw Error('Changes absent from handoff.files_touched')
        }
        checkIdentity(record)
      } catch (err) {
        record.rejected_reply = reply ?? null
        try {
          if (stage === 'editor') recover(reply?.changes)
          else {
            const stashed = setAside(reply?.changes)
            if (stashed) err.message += '; the writer\'s files are stashed as "' + stashed + '" (see git stash list)'
          }
        } catch (cleanup) {
          if (cleanup.message !== err.message) err.message += '; ' + cleanup.message
          leftover = status().map(line => line.slice(3))
          throw err
        }
        return rejected(err, stop)
      }
      if (canRetry && stage === 'writer' && handoff.stuck) {
        setAside(reply.changes)
        record.status = 'completed'
        record.handoff = handoff
        return null
      }
      return {handoff, changes: reply.changes}
    }
    async function agent(prompt, options) {
      stage = options.label.split(':')[0]
      if (replay && stage === 'writer') {
        const handoff = handoffValue(replay.writer, options.schema)
        const parent = git('rev-parse', 'HEAD^').trim()
        if (handoff.unit_id !== unit.unit_id || handoff.stage !== 'writer' ||
            handoff.base_sha !== unit.base_sha || unit.base_sha !== parent ||
            handoff.writer_sha !== checkpoint || checkpoint !== head()) {
          throw Error('Replayed writer handoff does not match this tree')
        }
        writer = handoff
        saveJson(handoffPath('writer'), handoff)
        return handoff
      }
      let record = state.roles[stage]
      if (stage === 'editor') candidates = previewCandidates()
      const schema = stage === 'editor' ? editorSchema(candidates) : options.schema
      let accepted = await dispatch(prompt, schema, record)
      if (!accepted) {
        validateChanges([])
        if (checkpoint !== state.last_verified_sha) throw Error('Retry checkpoint differs from the last verified SHA')
        record = state.roles[stage] = {...execution(unit.roles[stage]), first_try: record}
        accepted = await dispatch(prompt, schema, record)
      }
      const {handoff, changes} = accepted
      const paths = changes.map(c => c.path)
      const verified = verdict()
      validateChanges(changes)
      const reportedPass = handoff.tests.passed && handoff.tests.exit_code === 0
      handoff.tests = {...summary(verified), passed: verified.passed && reportedPass}
      record.host_test = verified
      if (stage === 'writer') {
        if (handoff.stuck) handoff.mvi_claimed = false
        const quoted = paths.map(p => "'" + p.replaceAll("'", "'\\''") + "'").join(' ')
        const checks = unit.static_checks.filter(cmd => quoted || !cmd.includes('{paths}'))
        for (const cmd of checks) {
          if (!test(cmd.replaceAll('{paths}', quoted)).passed) handoff.static_ok = false
        }
        const checkedTree = checkComments(changes)
        if (handoff.stuck || (handoff.tests.passed && handoff.mvi_claimed && (!checks.length || handoff.static_ok !== false))) {
          commit(changes, handoff.stuck ? 'writer(stuck)' : 'writer', checkedTree)
          if (!handoff.stuck) state.last_verified_sha = checkpoint
        }
        handoff.writer_sha = checkpoint
        writer = handoff
      } else if (!handoff.tests.passed || handoff.reverted) {
        handoff.reverted_edit_tests = handoff.tests
        handoff.tests = recover(changes)
        handoff.reverted = true
        handoff.committed = false
      } else {
        if (paths.length) commit(changes, 'editor', checkComments(changes))
        handoff.committed = true
        state.last_verified_sha = checkpoint
      }
      if (stage === 'editor' && handoff.load_failure_vouches) {
        handoff.load_failure_vouches = handoff.load_failure_vouches.filter(vouch =>
          candidates.some(candidate => sameCase(candidate, vouch)))
      }
      saveJson(handoffPath(stage), handoff)
      if (stage === 'editor') {
        const kept = paths.length ? 'committed' : 'unchanged'
        attest(handoff.reverted ? 'reverted' : kept)
      }
      record.status = 'completed'
      save()
      return handoff
    }
    state.result = await runLoop(unit, {agent, log: () => {}, phase: () => {}})
    if (state.result.pendingCommentCheck) {
      state.result.pendingCommentCheck = false
      state.result.delivered = true
    }
    const concerns = state.result.reviewerConcerns || []
    if (concerns.length) {
      const dir = join(cwd, 'reviewer-concerns')
      mkdirSync(dir, {recursive: true})
      writeFileSync(join(dir, unit.unit_id + '.md'), concerns.map(c =>
        '## ' + c.concern + '\n\n' + c.why_unresolved + '\n\n' + (c.suggested_followup || '')).join('\n\n'),
      {flag: 'wx'})
    }
  } catch (err) {
    state.failed_stage = stage
    if (state.roles[stage]) state.roles[stage].status = 'failed'
    state.error = err.message
  } finally {
    try {
      if (!replay && unsuccessful(state)) {
        let tip
        try { tip = git('rev-parse', '--verify', 'refs/heads/' + state.branch).trim() } catch {}
        state.resume = resumeRecipe(unit, state, tip, commits, leftover)
      }
      if (recordPath) saveJson(recordPath, state)
      if (state.resume) console.error('/motora:forge stopped. Fix the cause above, then start the unit again:\n' + state.resume.join('\n'))
    } finally {
      try {
        if (!dispatched) dropUndispatchedRecord()
      } finally {
        closeSync(fd)
        unlinkSync(lock)
      }
    }
  }
  return state
}

async function debateRole(runtime, prompt, record) {
  const schema = {type: 'object', additionalProperties: false, required: ['markdown'],
    properties: {markdown: {type: 'string'}}}
  const reply = await adapters[runtime]({cwd: process.cwd(), prompt, schema, model: null, execution: record, readOnly: true})
  checkIdentity(record)
  if (!record.session_id || typeof reply?.markdown !== 'string' || !reply.markdown.trim()) {
    throw Error('Incomplete role response')
  }
  return {runtime, session_id: record.session_id, models: record.observed_models, body: reply.markdown.trim() + '\n',
    usage: record.usage ?? null}
}

if (process.argv[1] && import.meta.url === pathToFileURL(realpathSync(process.argv[1])).href) {
  try {
    const input = readFileSync(0, 'utf8')
    if (process.argv[2] === 'debate-role') {
      const runtime = process.argv[3]
      const record = execution({runtime, model: null})
      try {
        console.log(JSON.stringify(await debateRole(runtime, input, record)))
      } catch (err) {
        console.log(JSON.stringify({usage: record.usage ?? null}))
        throw err
      }
    } else if (process.argv[2] === 'replay-editor') {
      const {unit, writer, candidates} = JSON.parse(input)
      const state = await forge(unit, adapters, {writer, candidates})
      console.log(JSON.stringify(state, null, 2))
      if (state.error || state.roles.editor.status !== 'completed') process.exitCode = 1
    } else if (process.argv[2] === 'render-editor') {
      console.log(JSON.stringify(JSON.parse(input).map(renderEditor)))
    } else {
      const state = await forge(JSON.parse(input))
      console.log(JSON.stringify(state, null, 2))
      if (unsuccessful(state)) process.exitCode = 1
    }
  } catch (err) {
    console.error(err.message)
    process.exitCode = 1
  }
}
