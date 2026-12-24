import { TestRunner, test } from 'vitest'

function fixturesClassOf (testApi) {
  const chainableContext = Object.getOwnPropertySymbols(testApi)
    .map(symbol => testApi[symbol])
    .find(value => typeof value?.getFixtures === 'function')
  return chainableContext?.getFixtures()?.constructor
}

const fixturesClass = fixturesClassOf(test)
const parseUserFixtures = fixturesClass?.prototype?.parseUserFixtures
const fixturesAreTracked = typeof parseUserFixtures === 'function'
let fixturesDefined = false

if (fixturesAreTracked) {
  fixturesClass.prototype.parseUserFixtures = function (...parameters) {
    fixturesDefined = true
    return parseUserFixtures.apply(this, parameters)
  }
}

const recordedBeforeBodyThrew = new WeakMap()

function recordedErrors (testCase) {
  return testCase.result?.errors?.length ?? 0
}

export default class StudioPhasesRunner extends TestRunner {
  async runTask (testCase) {
    const callback = TestRunner.getTestFn(testCase)
    try {
      await callback()
    } catch (error) {
      recordedBeforeBodyThrew.set(testCase, recordedErrors(testCase))
      throw error
    }
  }

  async onTaskFinished (testCase) {
    await super.onTaskFinished?.(testCase)
    if (!recordedBeforeBodyThrew.has(testCase)) {
      return
    }
    const recordedByBody = recordedErrors(testCase) - recordedBeforeBodyThrew.get(testCase)
    recordedBeforeBodyThrew.delete(testCase)
    if (fixturesAreTracked && !fixturesDefined) {
      testCase.meta.studioReplayBodyErrors = (testCase.meta.studioReplayBodyErrors ?? 0) + recordedByBody
    }
  }
}
