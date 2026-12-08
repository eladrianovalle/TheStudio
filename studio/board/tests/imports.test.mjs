import assert from 'node:assert/strict'
import { builtinModules } from 'node:module'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'

test('all board runtime imports resolve to Node built-ins or sibling modules', () => {
  const root = new URL('../', import.meta.url)
  const modules = readdirSync(root).filter(name => name.endsWith('.mjs'))
  assert.ok(modules.includes('cli.mjs'))
  const allowed = new Set([...modules.map(name => './' + name), ...builtinModules.map(name => 'node:' + name.replace(/^node:/, ''))])
  for (const name of modules) {
    const source = readFileSync(new URL(name, root), 'utf8')
    for (const [, path] of source.matchAll(/(?:\bfrom\s*|\bimport\s*(?:\(\s*)?)['"]([^'"]+)['"]/g)) {
      assert.ok(allowed.has(path), name + ' imports ' + path)
    }
  }
})

test('CI runs the workflow and board suites together', () => {
  const workflow = readFileSync(new URL('../../../.github/workflows/ci.yml', import.meta.url), 'utf8')
  assert.match(workflow, /^\s*run: node --test \.claude\/workflows\/tests\/\*\.test\.mjs studio\/board\/tests\/\*\.test\.mjs$/m)
})
