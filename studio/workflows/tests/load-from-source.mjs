import { readFileSync } from 'node:fs'
import assert from 'node:assert/strict'

export function loadFunction(relSource, name, deps = []) {
  const src = readFileSync(new URL(relSource, import.meta.url), 'utf8')
  const re = new RegExp(`function ${name}\\(([^)]*)\\)\\s*\\{([\\s\\S]*?)\\n\\}`)
  const m = src.match(re)
  if (!m) {
    return () => {
      throw new Error(missingMessage(name, relSource))
    }
  }
  const preamble = deps.map((dep) => findDeclaration(src, dep) ?? missingFunctionSource(dep, relSource)).join('\n')
  return new Function(m[1], `${preamble}\n${m[2]}`)
}

function missingMessage(name, relSource) {
  return `${name} must be defined in ${relSource}`
}

function missingFunctionSource(name, relSource) {
  return `function ${name}() {\n  throw new Error(${JSON.stringify(missingMessage(name, relSource))})\n}`
}

export function loadConst(relSource, name) {
  const src = readFileSync(new URL(relSource, import.meta.url), 'utf8')
  return new Function(`${declarationSource(src, name, relSource)}\nreturn ${name}`)()
}

export function declarationSource(src, name, relSource) {
  const declaration = findDeclaration(src, name)
  assert.ok(declaration, missingMessage(name, relSource))
  return declaration
}

function findDeclaration(src, name) {
  const asFunction = src.match(new RegExp(`function ${name}\\([^)]*\\)\\s*\\{[\\s\\S]*?\\n\\}`))
  if (asFunction) return asFunction[0]
  const asObject = src.match(new RegExp(`^const ${name} = \\{[\\s\\S]*?\\n\\}`, 'm'))
  if (asObject) return asObject[0]
  const asConst = src.match(new RegExp(`const ${name} = .*`))
  return asConst ? asConst[0] : null
}
