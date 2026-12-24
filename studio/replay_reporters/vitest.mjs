import { writeFileSync } from 'node:fs'
import { relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const VERIFIED_MAJOR_VERSIONS = ['4', '5']
const RUNNER = fileURLToPath(new URL('./vitest_runner.mjs', import.meta.url))
const MODULE_LOADING_MESSAGES = ['Cannot find module', 'Cannot find package', 'Failed to resolve import']
const TIMEOUT_ERROR_NAME = 'TestTimeoutError'
const TIMEOUT_MESSAGE = 'Test timed out in '
const FINISHED_MODULE_STATES = ['passed', 'skipped']
const INTERRUPTED_MODULE_STATES = ['queued', 'pending']

function messageOf (errors) {
  return errors.map(error => String(error.message ?? '')).join('\n')
}

function isModuleLoadingError (error) {
  if (error.code === 'ERR_MODULE_NOT_FOUND') {
    return true
  }
  const message = String(error.message ?? '')
  return MODULE_LOADING_MESSAGES.some(start => message.startsWith(start))
}

function isTestTimeout (error) {
  return error.name === TIMEOUT_ERROR_NAME || String(error.message ?? '').startsWith(TIMEOUT_MESSAGE)
}

function suitesAround (testCase) {
  const suites = []
  let parent = testCase.parent
  while (parent.type === 'suite') {
    suites.unshift(parent)
    parent = parent.parent
  }
  return suites
}

function failedCase (classname, name, phase, message) {
  return { classname, name, outcome: 'failed', phase, message }
}

export default class StudioPhasesReporter {
  constructor () {
    this.hooksRunning = new Map()
  }

  onInit (vitest) {
    this.vitest = vitest
    this.verified = VERIFIED_MAJOR_VERSIONS.includes(String(vitest.version).split('.')[0])
    if (this.verified) {
      vitest.config.runner = RUNNER
      for (const project of vitest.projects) {
        project.config.runner = RUNNER
      }
    }
  }

  onHookStart (hook) {
    this.hooksRunning.set(hook.entity.id, this.unfinishedHooks(hook.entity) + 1)
  }

  onHookEnd (hook) {
    this.hooksRunning.set(hook.entity.id, this.unfinishedHooks(hook.entity) - 1)
  }

  unfinishedHooks (entity) {
    return this.hooksRunning.get(entity.id) ?? 0
  }

  phaseOf (phase) {
    return this.verified ? phase : 'unknown'
  }

  caseOf (testModule, testCase) {
    const suites = suitesAround(testCase)
    const classname = suites.map(suite => suite.name).join(' > ')
    const broken = [testModule, ...suites].filter(container => container.errors().length > 0)
    if (broken.length > 0) {
      const inHook = broken.some(container => this.unfinishedHooks(container) > 0)
      const message = messageOf(broken.flatMap(container => container.errors()))
      return failedCase(classname, testCase.name, this.phaseOf(inHook ? 'hook' : 'unknown'), message)
    }
    const result = testCase.result()
    if (result.state === 'passed' || result.state === 'skipped') {
      return { classname, name: testCase.name, outcome: result.state, phase: null, message: '' }
    }
    if (result.state !== 'failed') {
      return failedCase(classname, testCase.name, 'unknown', `the test ended in state ${result.state}`)
    }
    const errors = result.errors ?? []
    let phase = 'unknown'
    if (this.unfinishedHooks(testCase) > 0) {
      phase = 'hook'
    } else if (errors.some(isTestTimeout)) {
      phase = 'timeout'
    } else if (errors.length > 0 && testCase.meta().studioReplayBodyErrors === errors.length) {
      phase = 'body'
    }
    return failedCase(classname, testCase.name, this.phaseOf(phase), messageOf(errors))
  }

  fileOf (testModule, unhandledErrors) {
    const path = relative(process.cwd(), testModule.moduleId)
    const errors = testModule.errors()
    const tests = [...testModule.children.allTests()]
    const entry = { path, load_error: null, cases: tests.map(testCase => this.caseOf(testModule, testCase)) }
    if (tests.length === 0) {
      const state = testModule.state()
      if (errors.length > 0 && errors.every(isModuleLoadingError)) {
        entry.load_error = messageOf(errors)
      } else if (errors.length > 0 || !FINISHED_MODULE_STATES.includes(state)) {
        const message = errors.length > 0 ? messageOf(errors) : `the file ended in state ${state}`
        entry.cases.push(failedCase('', path, 'unknown', message))
      }
    }
    if (unhandledErrors.length > 0) {
      entry.cases.push(failedCase('', 'unhandled error', 'unknown', messageOf(unhandledErrors)))
    }
    return entry
  }

  onTestRunEnd (testModules, unhandledErrors) {
    const outputFile = this.vitest.config.outputFile
    if (typeof outputFile !== 'string') {
      throw new Error('the Studio replay reporter needs --outputFile=<path>')
    }
    const interruptedModules = new Set(
      testModules.filter(testModule => INTERRUPTED_MODULE_STATES.includes(testModule.state())),
    )
    const files = testModules.map(testModule => {
      const fileErrors = unhandledErrors.filter(error => {
        if (error.VITEST_TEST_PATH) {
          return error.VITEST_TEST_PATH === testModule.moduleId
        }
        if (String(error.message ?? '').startsWith('[vitest-pool]: Worker ') && interruptedModules.size > 0) {
          return interruptedModules.has(testModule)
        }
        return true
      })
      return this.fileOf(testModule, fileErrors)
    })
    writeFileSync(resolve(this.vitest.config.root, outputFile), JSON.stringify({ files }))
  }
}
