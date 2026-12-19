import { readFileSync } from 'node:fs'
import { pathToFileURL } from 'node:url'
import { loadConst, loadFunction, declarationSource } from './load-from-source.mjs'

const source = process.argv[3] ? pathToFileURL(process.argv[3]) : new URL('../../forge_loop.mjs', import.meta.url)
const input = JSON.parse(readFileSync(0, 'utf8'))
const gateNames = ['unconfirmedCriteria', 'passesExitGate']
const dependencies = ['editorMandate', 'unitCriteria', 'runDir', 'concernsDir', 'concernsPath', 'gitIn', 'workDirPreamble', 'observeCommand', 'editorObserveLines', 'unitBase', 'evidenceListing', 'evidenceGradingLines', 'hostEvidenceLines', 'criterionNumbers']
if (process.argv[2] !== 'render') {
  throw new Error('Expected render')
}
const render = loadFunction(source, 'editorPrompt', dependencies)
const script = readFileSync(source, 'utf8')
console.log(JSON.stringify({
  prompts: input.map(({ unit, writer }) => render(unit, writer)),
  schema: loadConst(source, 'EDITOR_HANDOFF'),
  model: loadConst(source, 'EDITOR_MODEL'),
  gate_source: gateNames.map(name => declarationSource(script, name, source)),
}))
