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

export default class StudioPhasesRunner extends TestRunner {
  async runTask (testCase) {
    const callback = TestRunner.getTestFn(testCase)
    try {
      await callback()
    } catch (error) {
      if (fixturesAreTracked && !fixturesDefined) {
        const thrown = Array.isArray(error) ? error.length : 1
        testCase.meta.studioReplayBodyErrors = (testCase.meta.studioReplayBodyErrors ?? 0) + thrown
      }
      throw error
    }
  }
}
