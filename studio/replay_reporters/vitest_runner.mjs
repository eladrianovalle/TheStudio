import { TestRunner, test } from 'vitest'

let fixturesDefined = false
const extend = test.extend

test.extend = function (...fixtures) {
  fixturesDefined = true
  return extend.apply(this, fixtures)
}

export default class StudioPhasesRunner extends TestRunner {
  async runTask (testCase) {
    const callback = TestRunner.getTestFn(testCase)
    try {
      await callback()
    } catch (error) {
      testCase.meta.studioReplayBodyFailed = !fixturesDefined
      throw error
    }
  }
}
