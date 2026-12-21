import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'

import { loadFunction } from './load-from-source.mjs'

function sourceFile(text) {
  const path = join(mkdtempSync(join(tmpdir(), 'load-from-source-')), 'module.mjs')
  writeFileSync(path, text)
  return pathToFileURL(path)
}

const source = sourceFile('function greet(name) {\n  return salutation() + \' \' + name\n}\n')

test('a function whose dependency is missing still loads and throws naming the dependency when it reaches it', () => {
  const greet = loadFunction(source, 'greet', ['salutation'])
  assert.throws(() => greet('ada'), /salutation must be defined in /)
})

test('a missing function loads and throws naming itself when called', () => {
  const farewell = loadFunction(source, 'farewell', ['salutation'])
  assert.throws(() => farewell('ada'), /farewell must be defined in /)
})

test('a function whose dependencies all exist runs them', () => {
  const withSalutation = sourceFile('function greet(name) {\n  return salutation() + \' \' + name\n}\n\nfunction salutation() {\n  return \'hello\'\n}\n')
  assert.equal(loadFunction(withSalutation, 'greet', ['salutation'])('ada'), 'hello ada')
})
