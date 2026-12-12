import { spawn } from 'node:child_process'
import { createInterface } from 'node:readline'

export function codexThread({cwd, model, readOnly = false}) {
  const thread = {cwd, model, approvalPolicy: 'never', sandbox: readOnly ? 'read-only' : 'workspace-write'}
  if (!readOnly) {
    thread.config = {
      sandbox_workspace_write: {network_access: true},
      features: {network_proxy: {enabled: true, allow_local_binding: true}},
    }
  }
  return thread
}

export async function runCodex({cwd, prompt, schema, model, execution, readOnly = false, persistSession = false}) {
  const env = {...process.env, STUDIO_FORGE_ROLE: '1'}
  const child = spawn('codex', ['app-server'], {cwd, env, stdio: ['pipe', 'pipe', 'ignore']})
  child.stdin.on('error', () => {})
  return new Promise((resolve, reject) => {
    const lines = createInterface({input: child.stdout})
    let thread, turn, selected, finalText
    let settled = false
    const pending = []
    const finish = (error, result) => {
      if (settled) return
      settled = true
      clearTimeout(timeout)
      lines.close()
      child.stdin.end()
      child.kill()
      if (error) reject(new Error(error))
      else resolve(result)
    }
    const timeout = setTimeout(() => finish('Codex role timed out'), 60 * 60 * 1000)
    const send = (message) => child.stdin.write(JSON.stringify(message) + '\n')
    child.on('error', err => finish(err.code === 'ENOENT' ? 'Codex executable missing' : 'Codex process failed'))
    child.on('exit', () => finish('Codex exited before completing the role'))
    child.on('spawn', () => {
      execution.actual_runtime = 'codex'
      send({id: 1, method: 'initialize', params: {clientInfo: {name: 'studio_forge', version: '1.0'}}})
    })

    function notification({method, params: p}) {
      if (p?.threadId !== thread || (p.turnId ?? p.turn?.id) !== turn) return
      if (method === 'model/rerouted') {
        execution.reroutes.push({from: p.fromModel, to: p.toModel})
      } else if (readOnly && method === 'thread/tokenUsage/updated') {
        const total = p.tokenUsage?.total
        if (Number.isSafeInteger(total?.inputTokens) && Number.isSafeInteger(total.outputTokens)) {
          execution.usage = {input_tokens: total.inputTokens, cached_input_tokens: total.cachedInputTokens ?? 0,
            output_tokens: total.outputTokens}
        }
      } else if (method === 'item/completed' && p.item?.type === 'agentMessage') {
        finalText = p.item.text
      } else if (method === 'turn/completed') {
        if (p.turn.status !== 'completed') {
          const code = p.turn.error?.codexErrorInfo
          return finish('Codex turn ' + p.turn.status + (typeof code === 'string' ? ' (' + code + ')' : ''))
        }
        finalText ??= p.turn.items?.filter(i => i.type === 'agentMessage').at(-1)?.text
        if (!finalText) return finish('Codex completed without a model response')
        let handoff
        try { handoff = JSON.parse(finalText) }
        catch { return finish('Malformed Codex handoff') }
        execution.completed = true
        const served = execution.reroutes.at(-1)?.to ?? selected
        if (served) execution.observed_models.push(served)
        finish(null, handoff)
      }
    }

    lines.on('line', line => {
      if (settled) return
      try {
        const msg = JSON.parse(line)
        if (msg.method && msg.id != null) {
          send({id: msg.id, error: {code: -32601, message: 'Unsupported interactive request'}})
          return finish('Codex requested interactive permission or input')
        }
        if (msg.error) return finish('Codex rejected request ' + msg.id + ' (RPC ' + msg.error.code + ')')
        if (msg.id === 1) {
          send({method: 'initialized'})
          send({id: 2, method: 'thread/start', params: {...codexThread({cwd, model, readOnly}), ephemeral: !persistSession}})
        } else if (msg.id === 2) {
          thread = msg.result.thread.id
          execution.session_id = thread
          selected = msg.result.model
          send({id: 3, method: 'turn/start', params: {threadId: thread,
            input: [{type: 'text', text: prompt}], outputSchema: schema}})
        } else if (msg.id === 3) {
          turn = msg.result.turn.id
          for (const queued of pending) notification(queued)
          pending.length = 0
        } else if (turn) {
          notification(msg)
        } else if (thread && msg.params?.threadId === thread &&
                   ['turn/completed', 'item/completed', 'model/rerouted', 'thread/tokenUsage/updated'].includes(msg.method)) {
          pending.push(msg)
        }
      } catch {
        finish('Invalid Codex app-server response')
      }
    })
  })
}
