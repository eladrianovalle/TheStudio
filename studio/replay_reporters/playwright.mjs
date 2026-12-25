import { readFileSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join, relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const VERIFIED_VERSIONS = ['1.57', '1.62', '1.66']
const REPORT_VARIABLE = 'STUDIO_REPLAY_REPORT'
const SETUP_AND_TEARDOWN_CATEGORIES = ['hook', 'fixture']
const BEFORE_HOOKS_TITLE = 'Before Hooks'
const ACTION_CATEGORY = 'pw:api'
const ACTION_TIMEOUT_NAME = 'TimeoutError: '
const ACTION_TIMEOUT_MESSAGE = /Timeout \d+ms exceeded/
const COLOUR_CODES = /\u001b\[[0-9;]*m/g
const PARSER_MODULE = 'playwright/lib/transform/babelBundle'
const FUNCTION_TYPES = ['ArrowFunctionExpression', 'FunctionExpression']
const STACK_FRAME = /^\s*at (?:async )?(?:(.+?) \()?(.+):(\d+):(\d+)\)?$/

function textOf (error) {
  return String(error.message ?? error.value ?? '').replace(COLOUR_CODES, '')
}

function messageOf (errors) {
  return errors.map(textOf).join('\n')
}

function describesAround (testCase) {
  const titles = []
  let parent = testCase.parent
  while (parent && parent.type === 'describe') {
    if (parent.title) {
      titles.unshift(parent.title)
    }
    parent = parent.parent
  }
  return titles
}

function projectOf (testCase) {
  let parent = testCase.parent
  while (parent && parent.type !== 'project') {
    parent = parent.parent
  }
  return parent ? parent.title : ''
}

function nameOf (testCase) {
  const project = projectOf(testCase)
  return project ? `${testCase.title} [${project}]` : testCase.title
}

function hasError (step) {
  return Boolean(step.error) || step.steps.some(hasError)
}

function timedOutInAnAction (step) {
  const timedOut = step.category === ACTION_CATEGORY &&
    Boolean(step.error) &&
    ACTION_TIMEOUT_MESSAGE.test(textOf(step.error))
  return timedOut || step.steps.some(timedOutInAnAction)
}

function isActionTimeout (error) {
  return textOf(error).startsWith(ACTION_TIMEOUT_NAME)
}

function pathOf (file) {
  return file.startsWith('file:') ? fileURLToPath(file) : file
}

function framesOf (error) {
  return String(error.stack ?? '')
    .replace(COLOUR_CODES, '')
    .split('\n')
    .map(line => STACK_FRAME.exec(line))
    .filter(Boolean)
    .map(([, name, file, line, column]) => ({
      name: name ?? '',
      file: pathOf(file),
      line: Number(line),
      column: Number(column),
    }))
}

function parserOfTheProject () {
  const fromTheProject = createRequire(join(process.cwd(), 'package.json'))
  const fromPlaywright = createRequire(fromTheProject.resolve('@playwright/test'))
  return fromPlaywright(PARSER_MODULE).babelParse
}

function callsIn (node, found = []) {
  if (Array.isArray(node)) {
    for (const child of node) {
      callsIn(child, found)
    }
    return found
  }
  if (node === null || typeof node !== 'object') {
    return found
  }
  if (node.type === 'CallExpression') {
    found.push(node)
  }
  for (const child of Object.values(node)) {
    callsIn(child, found)
  }
  return found
}

function isAt (position, location) {
  return position.line === location.line && position.column + 1 === location.column
}

function textOfTitle (argument) {
  if (argument?.type === 'StringLiteral') {
    return argument.value
  }
  if (argument?.type === 'TemplateLiteral' && argument.expressions.length === 0) {
    return argument.quasis[0].value.cooked
  }
  return null
}

function declares (call, testCase) {
  const callee = call.callee
  const reportedPlaces = [callee.loc.start, callee.loc.end]
  if (callee.type === 'MemberExpression') {
    reportedPlaces.push(callee.property.loc.start)
  }
  return reportedPlaces.some(place => isAt(place, testCase.location)) &&
    textOfTitle(call.arguments[0]) === testCase.title
}

function bodyOf (testCase, calls) {
  const declaring = calls.filter(call => declares(call, testCase))
  if (declaring.length !== 1) {
    return null
  }
  const body = declaring[0].arguments[declaring[0].arguments.length - 1]
  return FUNCTION_TYPES.includes(body.type) ? body.loc : null
}

function isInside (frame, body) {
  const column = frame.column - 1
  const afterTheStart = frame.line > body.start.line ||
    (frame.line === body.start.line && column >= body.start.column)
  const beforeTheEnd = frame.line < body.end.line ||
    (frame.line === body.end.line && column < body.end.column)
  return afterTheStart && beforeTheEnd
}

function cameFromTheBody (error, file, body) {
  const frames = framesOf(error)
  if (frames.length === 0) {
    return false
  }
  const outermost = frames[frames.length - 1]
  return outermost.file === file && isInside(outermost, body)
}

function phaseOf (result, findBody, file) {
  if (result.status === 'timedOut') {
    return 'timeout'
  }
  if (result.status !== 'failed') {
    return 'unknown'
  }
  const aroundTheBody = result.steps.filter(step => SETUP_AND_TEARDOWN_CATEGORIES.includes(step.category))
  if (aroundTheBody.some(hasError)) {
    return 'hook'
  }
  if (!aroundTheBody.some(step => step.title === BEFORE_HOOKS_TITLE)) {
    return 'unknown'
  }
  if (result.errors.some(isActionTimeout) || result.steps.some(timedOutInAnAction)) {
    return 'timeout'
  }
  if (result.errors.length === 0) {
    return 'unknown'
  }
  const body = findBody()
  const everyErrorCameFromTheBody = body !== null && result.errors.every(error => cameFromTheBody(error, file, body))
  return everyErrorCameFromTheBody ? 'body' : 'unknown'
}

function failedCase (classname, name, phase, message) {
  return { classname, name, outcome: 'failed', phase, message }
}

export default class StudioPhasesReporter {
  constructor () {
    this.suite = null
    this.verified = false
    this.parse = null
    this.callsOf = new Map()
    this.runErrors = []
  }

  printsToStdio () {
    return false
  }

  onBegin (config, suite) {
    this.suite = suite
    const [major, minor] = String(config.version).split('.')
    this.verified = VERIFIED_VERSIONS.includes(`${major}.${minor}`)
  }

  onError (error) {
    this.runErrors.push(textOf(error))
  }

  bodyOf (testCase) {
    const file = testCase.location.file
    if (!this.callsOf.has(file)) {
      this.parse = this.parse ?? parserOfTheProject()
      this.callsOf.set(file, callsIn(this.parse(readFileSync(file, 'utf8'), file, true)))
    }
    return bodyOf(testCase, this.callsOf.get(file))
  }

  caseOf (testCase) {
    const classname = describesAround(testCase).join(' > ')
    const name = nameOf(testCase)
    const result = testCase.results[testCase.results.length - 1]
    if (result === undefined) {
      return failedCase(classname, name, 'unknown', 'the test did not run')
    }
    if (result.status === 'skipped' && testCase.expectedStatus === 'skipped') {
      return { classname, name, outcome: 'skipped', phase: null, message: '' }
    }
    const phase = this.verified ? phaseOf(result, () => this.bodyOf(testCase), testCase.location.file) : 'unknown'
    const failedInTheBody = result.status === 'failed' && phase === 'body'
    const endedAsExpected = result.status === testCase.expectedStatus
    if (endedAsExpected && (result.status !== 'failed' || failedInTheBody)) {
      return { classname, name, outcome: 'passed', phase: null, message: '' }
    }
    const message = messageOf(result.errors) || `the test ended ${result.status}, expected ${testCase.expectedStatus}`
    return failedCase(classname, name, phase, message)
  }

  filesOf (suite) {
    const files = new Map()
    for (const testCase of suite.allTests()) {
      const path = relative(process.cwd(), testCase.location.file)
      if (!files.has(path)) {
        files.set(path, { path, load_error: null, cases: [] })
      }
      files.get(path).cases.push(this.caseOf(testCase))
    }
    return [...files.values()]
  }

  onEnd () {
    const reportPath = process.env[REPORT_VARIABLE]
    if (!reportPath) {
      throw new Error(`the Studio replay reporter needs ${REPORT_VARIABLE}=<path>`)
    }
    const files = this.suite === null ? [] : this.filesOf(this.suite)
    writeFileSync(reportPath, JSON.stringify({ files, errors: this.runErrors }))
  }
}
