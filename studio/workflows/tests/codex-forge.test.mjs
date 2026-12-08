import test from 'node:test'
import assert from 'node:assert/strict'
import {mkdtempSync, writeFileSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join, delimiter} from 'node:path'
import {runCodex} from '../../../studio/forge_codex.mjs'

const bin = mkdtempSync(join(tmpdir(), 'studio-codex-test-'))
writeFileSync(join(bin, 'codex'), '#!' + process.execPath + '\n' + String.raw`
const rl = require('node:readline').createInterface({input: process.stdin})
const send = m => console.log(JSON.stringify(m))
const scenario = process.env.CODEX_SCENARIO
let model
rl.on('line', line => {
  const m = JSON.parse(line)
  if (m.id === 1) send(scenario === 'rpc error' ? {id: 1, error: {code: -32600, message: 'refused'}} : {id: 1, result: {}})
  if (m.id === 2) {
    if (m.params.approvalPolicy !== 'never') process.exit(3)
    model = m.params.model
    send({id: 2, result: {model, thread: {id: 'own'}}})
    if (scenario === 'thread exits') process.exit(0)
  }
  if (m.id === 3) {
    send({id: 3, result: {turn: {id: 'turn1'}}})
    if (scenario === 'approval request') {
      send({id: 9, method: 'item/commandExecution/requestApproval', params: {threadId: 'own', turnId: 'turn1'}})
    }
    for (const [threadId, turnId] of [['other', 'turn1'], ['own', 'other']]) {
      send({method: 'model/rerouted', params: {threadId, turnId, fromModel: 'a', toModel: 'helper'}})
    }
    if (model === 'rerouted') send({method: 'model/rerouted', params: {threadId: 'own', turnId: 'turn1', fromModel: model, toModel: 'served'}})
    const text = scenario === 'malformed handoff' ? 'not json' : '{"result":true}'
    send({method: 'item/completed', params: {threadId: 'own', turnId: 'turn1', item: {type: 'agentMessage', text}}})
    const status = scenario === 'turn failed' ? 'failed' : 'completed'
    send({method: 'turn/completed', params: {threadId: 'own',
      turn: {id: 'turn1', status, error: {codexErrorInfo: 'usageLimitExceeded'}}}})
  }
})
`, {mode: 0o755})

async function callCodex({scenario = 'complete', model = null, path = bin + delimiter + process.env.PATH} = {}) {
  const record = {actual_runtime: null, observed_models: [], reroutes: [], completed: false}
  const saved = {PATH: process.env.PATH, CODEX_SCENARIO: process.env.CODEX_SCENARIO}
  process.env.PATH = path
  process.env.CODEX_SCENARIO = scenario
  try {
    const outcome = await runCodex({cwd: bin, prompt: 'fixture', schema: {}, model, execution: record})
      .then(value => ({value}), error => ({error: error.message}))
    return {record, outcome}
  } finally {
    process.env.PATH = saved.PATH
    if (saved.CODEX_SCENARIO === undefined) delete process.env.CODEX_SCENARIO
    else process.env.CODEX_SCENARIO = saved.CODEX_SCENARIO
  }
}

for (const [model, observed, reroutes] of [
  ['writer-pin', ['writer-pin'], []],
  ['editor-pin', ['editor-pin'], []],
  ['rerouted', ['served'], [{from: 'rerouted', to: 'served'}]],
  [null, [], []],
]) {
  test('Codex records only this thread and turn for model ' + model, async () => {
    const {record, outcome} = await callCodex({model})
    assert.deepEqual(outcome, {value: {result: true}})
    assert.equal(record.actual_runtime, 'codex')
    assert.deepEqual(record.observed_models, observed)
    assert.deepEqual(record.reroutes, reroutes)
    assert.equal(record.completed, true)
  })
}

test('Codex fails a thread that exits before the turn completes', async () => {
  const {record, outcome} = await callCodex({scenario: 'thread exits', model: 'thread-only'})
  assert.match(outcome.error, /before completing/)
  assert.equal(record.completed, false)
  assert.deepEqual(record.observed_models, [])
})

for (const [scenario, error] of [
  ['approval request', /^Codex requested interactive permission or input$/],
  ['turn failed', /^Codex turn failed \(usageLimitExceeded\)$/],
  ['rpc error', /^Codex rejected request 1 \(RPC -32600\)$/],
]) {
  test('Codex fails the role on a server ' + scenario, async () => {
    const {record, outcome} = await callCodex({scenario, model: 'writer-pin'})
    assert.match(outcome.error, error)
    assert.equal(record.completed, false)
    assert.deepEqual(record.observed_models, [])
  })
}

test('Codex fails a turn whose final message is not a JSON handoff', async () => {
  const {record, outcome} = await callCodex({scenario: 'malformed handoff', model: 'writer-pin'})
  assert.deepEqual(outcome, {error: 'Malformed Codex handoff'})
  assert.equal(record.completed, false)
  assert.deepEqual(record.observed_models, [])
})

test('Codex reports a missing executable without claiming the runtime ran', async () => {
  const empty = mkdtempSync(join(tmpdir(), 'studio-codex-empty-'))
  const {record, outcome} = await callCodex({path: empty})
  assert.deepEqual(outcome, {error: 'Codex executable missing'})
  assert.equal(record.actual_runtime, null)
  assert.equal(record.completed, false)
})
