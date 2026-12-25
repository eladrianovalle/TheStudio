import { readFileSync, writeFileSync } from 'node:fs'
import { relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const VERIFIED_VERSIONS = ['1.57', '1.62', '1.66']
const REPORT_VARIABLE = 'STUDIO_REPLAY_REPORT'
const SETUP_AND_TEARDOWN_CATEGORIES = ['hook', 'fixture']
const BEFORE_HOOKS_TITLE = 'Before Hooks'
const ACTION_CATEGORY = 'pw:api'
const ACTION_TIMEOUT_NAME = 'TimeoutError: '
const ACTION_TIMEOUT_MESSAGE = /Timeout \d+ms exceeded/
const COLOUR_CODES = /\u001b\[[0-9;]*m/g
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

function isBefore (first, second) {
  return first.line < second.line || (first.line === second.line && first.column < second.column)
}

function setupLocationsOf (step) {
  const own = SETUP_AND_TEARDOWN_CATEGORIES.includes(step.category) && step.location ? [step.location] : []
  return own.concat(step.steps.flatMap(setupLocationsOf))
}

function declarationsIn (tests) {
  const declarations = []
  for (const testCase of tests) {
    declarations.push(testCase.location)
    for (const result of testCase.results) {
      declarations.push(...result.steps.flatMap(setupLocationsOf))
    }
  }
  return declarations
}

function isDeclaredWhereItSays (testCase, sources) {
  const { file, line, column } = testCase.location
  if (!sources.has(file)) {
    sources.set(file, readFileSync(file, 'utf8').split('\n'))
  }
  const declaration = (sources.get(file)[line - 1] ?? '').slice(column - 1)
  return testCase.title !== '' && declaration.includes(testCase.title)
}

function cameFromTheBody (error, testCase, declarations) {
  const frames = framesOf(error)
  if (frames.length === 0) {
    return false
  }
  const outermost = frames[frames.length - 1]
  const start = testCase.location
  if (outermost.name !== '' || outermost.file !== start.file || isBefore(outermost, start)) {
    return false
  }
  return !declarations.some(declaration =>
    declaration.file === start.file && isBefore(start, declaration) && !isBefore(outermost, declaration))
}

function phaseOf (result, testCase, declarations, sources) {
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
  const everyErrorCameFromTheBody = result.errors.length > 0 &&
    isDeclaredWhereItSays(testCase, sources) &&
    result.errors.every(error => cameFromTheBody(error, testCase, declarations))
  return everyErrorCameFromTheBody ? 'body' : 'unknown'
}

function failedCase (classname, name, phase, message) {
  return { classname, name, outcome: 'failed', phase, message }
}

export default class StudioPhasesReporter {
  constructor () {
    this.suite = null
    this.verified = false
    this.declarations = []
    this.sources = new Map()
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
    const phase = this.verified ? phaseOf(result, testCase, this.declarations, this.sources) : 'unknown'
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
    const tests = suite.allTests()
    this.declarations = declarationsIn(tests)
    for (const testCase of tests) {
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
