import { spawn } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { createInterface } from 'node:readline';

const providerErrors = new Set([
  'authentication_failed', 'oauth_org_not_allowed', 'account_on_hold', 'billing_error',
  'rate_limit', 'overloaded', 'invalid_request', 'model_not_found', 'server_error',
  'cloud_credential_error', 'max_output_tokens',
]);

function modelId(value) {
  return typeof value === 'string' && /^[A-Za-z0-9][A-Za-z0-9._:/[\]-]{0,255}$/.test(value);
}

function withoutQuotes(command) {
  return command.replace(/["']/g, '').replace(/\s+/g, ' ').trim();
}

function summarizeRefusal(denial, tools, approved) {
  const toolName = denial?.tool_name;
  const command = denial?.tool_input?.command;
  const summary = { tool: tools.includes(toolName) ? toolName : null, program: null, near_miss: null };
  if (typeof command !== 'string') return summary;
  const typedProgram = command.trim().split(/\s+/)[0];
  if (approved.some(allowed => allowed.split(' ')[0] === typedProgram)) summary.program = typedProgram;
  const typed = withoutQuotes(command);
  for (const allowed of approved) {
    const wildcard = allowed.endsWith(' *');
    const fixed = withoutQuotes(wildcard ? allowed.slice(0, -2) : allowed);
    if (typed === fixed || (wildcard && typed.startsWith(fixed + ' '))) {
      summary.near_miss = allowed;
      break;
    }
  }
  return summary;
}

function claudeTools(readOnly) {
  return readOnly ? 'Read,Grep,Glob,StructuredOutput' : 'Read,Edit,Write,Grep,Glob,Bash,StructuredOutput';
}

function claudeApproved(readOnly, commands) {
  return readOnly ? [] : ['git hash-object -- *', ...commands];
}

export function claudeLaunch({ schema, model, commands = [], readOnly = false }) {
  const args = [
    '--print', '--verbose',
    '--input-format', 'stream-json', '--output-format', 'stream-json',
    '--json-schema', JSON.stringify(schema), '--permission-mode', readOnly ? 'dontAsk' : 'acceptEdits',
    '--strict-mcp-config', '--disable-slash-commands', '--setting-sources', 'project,local',
    '--tools', claudeTools(readOnly),
    '--allowedTools', ...(readOnly ? ['Read', 'Grep', 'Glob', 'StructuredOutput'] :
      claudeApproved(readOnly, commands).map(command => `Bash(${command})`)),
  ];
  if (model) args.push('--model', model);
  return args;
}

export async function runClaude({ cwd, prompt, schema, model, execution, commands = [], readOnly = false, persistSession = false }) {
  const sessionId = randomUUID();
  const requestId = randomUUID();
  Object.assign(execution, {
    actual_runtime: null, session_id: null, completed: false,
    observed_models: [], reroutes: [], confirmed_aliases: [], refused_commands: [],
  });
  const tools = claudeTools(readOnly);
  const approved = claudeApproved(readOnly, commands);
  const persistence = persistSession ? [] : ['--no-session-persistence'];
  const args = [...persistence, '--session-id', sessionId, ...claudeLaunch({ schema, model, commands, readOnly })];
  const env = { ...process.env, CLAUDE_CODE_DISABLE_BACKGROUND_TASKS: '1' };
  const child = spawn('claude', args, { cwd, env, stdio: ['pipe', 'pipe', 'ignore'] });
  let launchError;
  child.once('error', error => { launchError = error.code; });
  child.once('spawn', () => { execution.actual_runtime = 'claude'; });
  const closed = new Promise(resolve => child.once('close', resolve));
  child.stdin.on('error', () => {});
  const initialize = { type: 'control_request', request_id: requestId, request: { subtype: 'initialize' } };
  const turn = { type: 'user', session_id: sessionId, parent_tool_use_id: null,
    message: { role: 'user', content: prompt } };
  child.stdin.end(JSON.stringify(initialize) + '\n' + JSON.stringify(turn) + '\n');

  const models = new Set();
  let terminal, previousModel, failure, assistantError;
  function reroute(from, to) {
    if (modelId(from) && modelId(to) && from !== to &&
        !execution.reroutes.some(route => route.from === from && route.to === to)) {
      execution.reroutes.push({ from, to });
    }
  }

  try {
    for await (const line of createInterface({ input: child.stdout, crlfDelay: Infinity })) {
      if (!line.trim()) continue;
      const event = JSON.parse(line);
      if (event.type === 'control_response') {
        const reply = event.response;
        if (model && reply?.subtype === 'success' && reply.request_id === requestId) {
          const entries = reply.response?.models;
          const matches = Array.isArray(entries) ? entries.filter(entry => entry?.value === model) : [];
          if (matches.length === 1 && modelId(matches[0].resolvedModel)) {
            execution.confirmed_aliases = [{ alias: model, model: matches[0].resolvedModel }];
          }
        }
        continue;
      }
      if (event.session_id !== sessionId || event.parent_tool_use_id != null || event.agent_id) continue;
      execution.session_id = sessionId;
      if (event.type === 'result') {
        if (terminal) failure = 'Claude returned multiple role results';
        terminal = event;
        const usage = event.usage;
        if (readOnly && Number.isSafeInteger(usage?.input_tokens) && Number.isSafeInteger(usage.output_tokens)) {
          const cached = usage.cache_read_input_tokens ?? 0;
          execution.usage = {
            input_tokens: usage.input_tokens + (usage.cache_creation_input_tokens ?? 0) + cached,
            cached_input_tokens: cached,
            output_tokens: usage.output_tokens,
          };
        }
      } else if (!terminal && event.type === 'assistant' && event.parent_tool_use_id === null) {
        if (event.error) {
          assistantError = providerErrors.has(event.error) ? event.error : 'provider error';
        } else if (!event.aborted && event.message?.role === 'assistant' && modelId(event.message.model)) {
          const current = event.message.model;
          reroute(previousModel, current);
          previousModel = current;
          models.add(current);
        }
      } else if (!terminal && event.type === 'system') {
        if (event.subtype === 'model_refusal_fallback') reroute(event.original_model, event.fallback_model);
      }
    }
  } catch {
    failure = 'Invalid Claude event stream';
    child.kill();
  }
  const code = await closed;
  if (launchError) throw new Error('Claude executable unavailable');
  if (Array.isArray(terminal?.permission_denials)) {
    execution.refused_commands = terminal.permission_denials.map(denial => summarizeRefusal(denial, tools.split(','), approved));
  }
  if (failure) throw new Error(failure);
  if (assistantError && (code !== 0 || terminal?.is_error)) throw new Error('Claude: ' + assistantError);
  if (code !== 0) throw new Error('Claude process exited without success');
  if (!terminal || terminal.subtype !== 'success' || terminal.is_error !== false) {
    throw new Error('Claude role result missing or unsuccessful');
  }
  const output = terminal.structured_output;
  if (!readOnly && (!output || !output.handoff || typeof output.handoff !== 'object' ||
      Array.isArray(output.handoff) || !Array.isArray(output.changes))) {
    throw new Error('Claude returned an unusable structured handoff');
  }
  execution.observed_models = [...models];
  execution.completed = true;
  return readOnly ? output : { handoff: output.handoff, changes: output.changes };
}
