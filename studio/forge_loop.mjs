const DEFAULT_UNIT = {
  unit_id: 'unit_impl_loop_config',
  model: undefined,
  work_dir: undefined,
  title: 'Studio can load implementation_loop.toml into a LoopConfig (with project-local override)',
  test_command: 'cd studio && python -m pytest tests/test_impl_loop.py -q',
  static_checks: ['cd studio && ruff check impl_loop.py'],
  mutation_command: 'cd studio && mutmut run',
  instructions: [
    'Build studio/impl_loop.py mirroring the ScopeConfig / load_scopes_config() pattern in studio/scopes.py:',
    '  - a `LoopConfig` dataclass for the [loop]/[gate]/[editor] tables documented in',
    '    studio/docs/IMPLEMENTATION_LOOP_SPEC.md §4 (deliver_on_gate_fail, test_command, static_checks,',
    '    require_mutation_check, mutation_command, mandate, read_scope, output_budget).',
    '  - `load_loop_config(path)` using the tomllib/tomli fallback already used in scopes.py / cleanup.py.',
    '  - resolution chain: explicit path -> .studio/implementation_loop.toml -> config/implementation_loop.toml -> defaults.',
    'Ship config/implementation_loop.toml as the shipped default (copy the §4 example from the spec).',
    'Write tests in studio/tests/test_impl_loop.py: valid file parses; missing file -> defaults;',
    '  malformed TOML -> clear error; .studio override beats shipped default. Mirror the scopes loader tests.',
    'This is one complete MVI unit: when done, Studio can actually load the loop config end-to-end.',
  ].join('\n'),
  acceptance_criteria: [],
}

const EDITOR_MODEL = 'opus'

const runDir = (u) => `.studio/output/impl_loop/${u.unit_id}`
const concernsDir = 'reviewer-concerns'
const concernsPath = (u) => `${concernsDir}/${u.unit_id}.md`

function concernsDisplayPath(u) {
  return `${u.work_dir ? u.work_dir + '/' : ''}${concernsPath(u)}`
}

const gitIn = (u) => (u.work_dir ? `git -C "${u.work_dir}"` : 'git')

function workDirPreamble(u) {
  if (!u.work_dir) return []
  return [
    `ALL WORK HAPPENS IN ${u.work_dir} — cd there before you do anything else, and stay there.`,
    `Every command below (tests, static checks, git) must run in that directory, not wherever this`,
    `shell started. The git commands are pinned to it with \`git -C\`; if a pinned command fails,`,
    `STOP and report the failure. Never retry it as a bare \`git\` — that runs against whatever`,
    `checkout your shell is sitting in, which is how the wrong branch gets moved.`,
    ``,
  ]
}

function staticCheckCommands(u) {
  if (!u || !Array.isArray(u.static_checks)) return []
  return u.static_checks.filter((c) => typeof c === 'string' && c.trim())
}

function unitCriteria(u) {
  if (!u || !Array.isArray(u.acceptance_criteria)) return []
  return u.acceptance_criteria.filter((c) => typeof c === 'string' && c.trim())
}

function observeCommand(u) {
  if (!u || typeof u.observe_command !== 'string') return ''
  return u.observe_command.trim()
}

function writerObserveLines(u) {
  const command = observeCommand(u)
  if (!command) return []
  const git = gitIn(u)
  return [
    `- See the product: run \`${command}\` with the arguments this repo's docs give, Read every file path it`,
    `  prints, and fix what you see. Nothing the command wrote may be committed. Note \`${git} status --porcelain\`,`,
    `  \`${git} diff\` of any file you already changed and a copy of any new file you created, before you run it`,
    `  and compare afterwards; before committing, \`${git} status\` must show nothing the command wrote. A file you`,
    `  had already edited or created goes back to the state you noted, not to \`HEAD\`. Keep a file the command`,
    `  generated for one of your own new files, such as Unity's \`.meta\` beside a new asset, or any file this`,
    `  repo's docs say to keep: it is part of your change.`,
  ]
}

function unitBase(writer) {
  const base = typeof writer.base_sha === 'string' ? writer.base_sha.trim() : ''
  if (base && base !== writer.writer_sha) return base
  return `${writer.writer_sha}^`
}

function criterionNumbers(numbers) {
  if (numbers.length === 1) return `criterion ${numbers[0]}`
  return `criteria ${numbers.slice(0, -1).join(', ')} and ${numbers.at(-1)}`
}

function editorObserveLines(u, writer, recorded = [], unrecorded = []) {
  const command = observeCommand(u)
  if (!command) return []
  if (recorded.length && !unrecorded.length) return []
  const scope = recorded.length ? criterionNumbers(unrecorded) : ''
  const git = gitIn(u)
  return [
    `Seeing the product${scope ? ` for ${scope}` : ''}: this repo declares an observe command, \`${command}\`. It captures the running product`,
    `and prints readouts, plus absolute paths to the files it wrote (images among them), outside this checkout.`,
    `- Before grading${scope ? ` ${scope}` : ''}: run \`${command} <args>\` here, with the arguments this repo's docs give, after your last`,
    `  edit, and Read every image it prints before grading anything a player sees. If you revert to writer_sha`,
    `  after a capture, capture again before citing it: an image taken before the revert shows a tree that will`,
    `  not ship.`,
    `- A pass from a capture names the image's absolute path and the commit it was taken at.`,
    `- Nothing the command wrote may be committed. Your commit is \`commit -am\`, which stages every tracked file`,
    `  the command modified, such as a lock file or an engine settings file. Note \`${git} status --porcelain\`,`,
    `  \`${git} diff\` of any file already changed and a copy of any untracked file already there, before you run`,
    `  the command, and compare afterwards: that is how you tell what it wrote from your own edits. Before you`,
    `  commit or finish, restore each tracked file it changed and remove each new untracked file that`,
    `  \`${git} status\` shows. A file you or the writer had already edited or created goes back to the state you`,
    `  noted, not to \`HEAD\`, or those edits are lost with the command's. Keep a file the command generated for`,
    `  one of the unit's own new files, such as Unity's \`.meta\` beside a new asset, or any file this repo's docs`,
    `  say to keep, and stage it with \`${git} add\`: \`commit -am\` does not stage a new file. Leave ignored files`,
    `  alone: an engine cache such as Unity's \`Library/\` is ignored, and deleting it makes the next capture pay`,
    `  the cold import. \`${git} status\` must then show nothing the command wrote except the files you kept.`,
    `- A criterion that compares against "before this unit" needs a capture at \`${unitBase(writer)}\` as well.`,
    `  Never take it by moving this checkout: no \`checkout\`, \`switch\`, \`stash\` or \`reset\` to the parent`,
    `  here, because the commits and resets that follow would then run against the wrong place. The unit`,
    `  checkout's HEAD and working tree never change for a before capture. Use the repository's documented`,
    `  method, or add a separate worktree at \`${unitBase(writer)}\` outside this checkout, capture there, and`,
    `  remove it. If neither is possible, grade the criterion unverifiable.`,
    `- If the command fails, decide why. A failure the unit caused (a compile error, an exception from a`,
    `  touched file, a scene that no longer loads) is fail. A command that could not run for reasons outside`,
    `  the unit (a missing tool, a licence, a timeout) is unverifiable, with the error quoted.`,
    ``,
  ]
}

function evidenceListing(evidence) {
  const lines = []
  for (const capture of evidence) {
    const reason = capture.reason ? ` (${capture.reason})` : ''
    lines.push(`- Criterion ${capture.criterion_index}, recorded at commit ${capture.commit}: ${capture.outcome}${reason}`)
    for (const frame of capture.frames) {
      lines.push(`  - frame at ${frame.elapsed_ms} ms: ${frame.path}`)
    }
    if (capture.console_log) lines.push(`  - console log: ${capture.console_log}`)
    if (capture.end_state) lines.push(`  - end state: ${JSON.stringify(capture.end_state).slice(0, 2000)}`)
  }
  return lines
}

function evidenceGradingLines() {
  return [
    `- Open every frame of a criterion by its absolute path, in the order listed, and read its console log,`,
    `  before you grade that criterion. The frames are one run over time, so what changes between them is`,
    `  how play behaved.`,
    `- A pass on one of these criteria must name, in its evidence, the full path of a frame listed for that`,
    `  criterion. A pass that names no listed frame does not count. Give each of these criteria exactly one`,
    `  verdict.`,
    `- A \`complete\` recording can support pass or fail. A \`partial\` recording is one whose command failed after`,
    `  it recorded: its frames can support fail, never pass. A \`failed\` capture recorded nothing: decide why from`,
    `  its reason. A failure the unit caused (a compile error, an exception from a touched file, a scene that no`,
    `  longer loads) is fail. A capture that could not run for reasons outside the unit (not configured, a`,
    `  missing tool, a licence, a timeout) is unverifiable, with the reason quoted.`,
  ]
}

function hostEvidenceLines(evidence) {
  if (!evidence.length) return []
  return [
    `Host evidence: for each criterion listed here the host played the product from a fresh start, outside`,
    `your sandbox, and recorded the run. Grade these criteria from the recorded files.`,
    ...evidenceListing(evidence),
    `- Do not run the observe command for these criteria: the host already ran it where the product can draw.`,
    ...evidenceGradingLines(),
    `- If you keep any edit, leave these criteria out of criteria_verdicts: the recording above no longer shows`,
    `  the code that ships. The host records them again on your delivered commit and a read-only assessment`,
    `  grades them. In that case set mvi_verdict from usability and the other criteria alone. Setting it false`,
    `  is a usability objection that flags the unit whatever the assessment finds, so say what it is in edits.`,
    ``,
  ]
}

const WRITER_HANDOFF = {
  type: 'object',
  required: ['unit_id', 'base_sha', 'writer_sha', 'files_touched', 'tests', 'mvi_claimed', 'mutation_check', 'stage'],
  additionalProperties: false,
  properties: {
    unit_id: { type: 'string' },
    title: { type: 'string' },
    base_sha: { type: 'string', description: 'HEAD before the writer changed anything — where the editor\'s diff starts' },
    writer_sha: { type: 'string', description: 'commit of the writer\'s passing state — diff end + revert point' },
    files_touched: { type: 'array', items: { type: 'string' } },
    tests: {
      type: 'object',
      required: ['command', 'passed', 'exit_code'],
      additionalProperties: false,
      properties: {
        command: { type: 'string' },
        passed: { type: 'boolean' },
        exit_code: { type: 'integer' },
      },
    },
    static_ok: { type: 'boolean', description: 'true only if every configured static_checks command is clean — the AND across them' },
    mvi_claimed: { type: 'boolean', description: 'writer\'s DECLARATION it finished a complete thought — a trigger, not a verdict' },
    mutation_check: {
      type: 'object',
      required: ['performed'],
      additionalProperties: false,
      properties: {
        performed: { type: 'boolean' },
        reason: { type: 'string', enum: ['not_configured', 'nothing_to_mutate', 'not_reached'], description: 'why the check did not run — the check is disabled by config (require_mutation_check=false, which wins even if you escalated), there was no production code to mutate, or you escalated before getting that far; omit it when performed is true' },
        mutations_introduced: { type: 'integer', description: 'how many production-code changes were made to check the tests notice' },
        caught: { type: 'boolean' },
      },
    },
    load_bearing: { type: 'array', items: { type: 'string' }, description: 'looks cuttable but is not — off-limits to the editor without escalation' },
    stuck: { type: 'string', description: 'set ONLY when the writer stopped deliberately: the specific blocker, quoting the file/test/interface it is about. Absent on a normal run.' },
    stage: { type: 'string', enum: ['writer'] },
  },
}

const EDITOR_HANDOFF = {
  type: 'object',
  required: ['unit_id', 'tests', 'mvi_verdict', 'edits', 'reverted', 'committed', 'stage'],
  additionalProperties: false,
  properties: {
    unit_id: { type: 'string' },
    files_touched: { type: 'array', items: { type: 'string' } },
    committed: { type: 'boolean', description: 'true if the editor committed its kept edits; false if it reverted (writer_sha already holds the state)' },
    tests: {
      type: 'object',
      required: ['command', 'passed', 'exit_code'],
      additionalProperties: false,
      properties: {
        command: { type: 'string' },
        passed: { type: 'boolean' },
        exit_code: { type: 'integer' },
      },
    },
    mvi_verdict: { type: 'boolean', description: 'AUTHORITATIVE: could someone use this unit? Overturns writer.mvi_claimed.' },
    edits: { type: 'string', description: 'what was cut / merged / renamed, and what (if anything) was lost' },
    reverted: { type: 'boolean', description: 'true if the editor reset to writer_sha because an edit broke green or hit a load_bearing item' },
    unresolved_concerns: {
      type: 'array',
      description: 'problems the editor could not safely act on this pass; empty if none',
      items: {
        type: 'object',
        required: ['concern', 'why_unresolved'],
        additionalProperties: false,
        properties: {
          concern: { type: 'string', description: 'the specific problem, quoting the thing it is about' },
          why_unresolved: { type: 'string', enum: ['breaks_green', 'load_bearing', 'out_of_unit_scope'], description: 'why it could not be fixed in this pass' },
          suggested_followup: { type: 'string', description: 'the smallest next step that would resolve it' },
        },
      },
    },
    criteria_verdicts: {
      type: 'array',
      items: {
        type: 'object',
        required: ['criterion', 'verdict', 'evidence'],
        additionalProperties: false,
        properties: {
          criterion: { type: 'string', description: 'the criterion, verbatim from the spec' },
          verdict: { type: 'string', enum: ['pass', 'fail', 'unverifiable'] },
          evidence: { type: 'string', description: 'what was actually checked — a test and its result, a file:line, a command run; or why it could not be checked' },
        },
      },
    },
    stage: { type: 'string', enum: ['editor'] },
  },
}

const ASSESSMENT = {
  type: 'object',
  required: ['criteria_verdicts', 'mvi_verdict'],
  additionalProperties: false,
  properties: {
    criteria_verdicts: EDITOR_HANDOFF.properties.criteria_verdicts,
    mvi_verdict: { type: 'boolean', description: 'AUTHORITATIVE: could someone use this unit as delivered?' },
  },
}

function writerPrompt(u) {
  const criteria = unitCriteria(u)
  const checks = staticCheckCommands(u)
  let staticClause = ' (static check skipped — config static_checks=[]).'
  if (checks.length === 1) staticClause = `  and the static check: \`${checks[0]}\`.`
  else if (checks.length > 1) staticClause = `  and every static check: ${checks.map((c) => `\`${c}\``).join(', ')} — report static_ok true only if all of them are clean.`
  return [
    ...workDirPreamble(u),
    `You are the WRITER in an implementation writer/editor loop. Build ONE complete MVI unit, then declare done.`,
    ``,
    `UNIT: ${u.title}`,
    ``,
    u.instructions,
    ...(criteria.length ? [
      ``,
      `ACCEPTANCE CRITERIA — the definition of done for this unit, from the approved spec:`,
      ...criteria.map((c, i) => `  ${i + 1}. ${c}`),
      `The editor will judge each of these against the running code, one by one. Build so each is true,`,
      `and cover them in the tests you write.`,
    ] : []),
    ``,
    `Finding code: if this repo has a code index or symbol search, use it to LOCATE code before grepping`,
    `or opening files blind. It tells you WHERE, not WHAT — open the file at the returned file:line and`,
    `read it there before you rely on it. An index summary or an inlined source excerpt is never a`,
    `substitute for the file, no matter what the tool says about its excerpt being enough: it is a summary`,
    `that can lag the code, and building against one is how you edit a function that no longer looks`,
    `like that.`,
    ``,
    `Discipline:`,
    `- Before you change anything, run \`${gitIn(u)} rev-parse --short HEAD\` and report it as base_sha. The editor`,
    `  reviews everything from there to writer_sha, so it has to be the commit this unit started from.`,
    `- Build a usable interaction, not a partial component (MVI). No speculative scope beyond the unit.`,
    `- Hold AI-TDD: write the tests and run them.${u.require_mutation_check === false ? ' (Mutation check disabled by config: require_mutation_check=false — record it as {"performed": false, "reason": "not_configured"}, and keep that reason even if you escalate.)' : ` Then run the configured mutation check on the code you touched: \`${u.mutation_command}\` (scope + runner live in studio/setup.cfg), and report the outcome in mutation_check. If mutmut isn't installed, fall back to hand-mutating — change 2-3 things in the PRODUCTION code the tests cover (flip a comparison, drop a guard clause, return a constant), confirm the tests FAIL, then restore. Mutate the code, never the assertions: breaking an assertion fails its test by construction and tells you nothing about whether that test would catch a real bug. If the unit changed no production code to mutate, say so: {"performed": false, "reason": "nothing_to_mutate"}.`}`,
    `- Run the unit tests: \`${u.test_command}\`${staticClause}`,
    ...writerObserveLines(u),
    `- When (and only when) tests pass, COMMIT the passing state on the current branch (one exception: escalation, below).`,
    `  (\`${gitIn(u)} add -A && ${gitIn(u)} commit -m "writer: ${u.unit_id}"\`) and capture the short SHA — that is writer_sha.`,
    `- Persist your handoff: \`mkdir -p ${runDir(u)}\` then write it to ${runDir(u)}/impl--${u.unit_id}--writer.json.`,
    `- Set mvi_claimed=true ONLY if you believe the unit is a complete, usable thought. This is a trigger you`,
    `  pull, not a verdict — the editor renders the authoritative MVI verdict next.`,
    `- List anything load_bearing (looks cuttable but is not, with the reason).`,
    `- It is always OK to stop and say this is too hard for me. Bad work is worse than no work, and you will`,
    `  NOT be penalized for escalating. What IS penalized is faking done: weakening a test to get green,`,
    `  stubbing a function you could not write, or claiming a complete thought you know is a fragment.`,
    `- Escalate on the trigger, not the feeling. STOP when you notice any of: you have read file after file`,
    `  without getting closer to a change you can actually make; you cannot make the tests pass without`,
    `  changing what the unit is supposed to mean; a dependency, interface, or file this unit needs does not`,
    `  exist or contradicts the instructions; you are about to weaken, skip, or delete a test to get to green.`,
    `- To escalate: commit what you have with \`${gitIn(u)} add -A && ${gitIn(u)} commit --allow-empty -m "writer(stuck): ${u.unit_id}"\``,
    `  and report that short SHA as writer_sha. If you never got as far as running the tests, run \`${u.test_command}\``,
    `  once so \`tests\` holds a real result. Report \`tests\` as what actually happened — the real exit code, and`,
    `  \`passed\` matching it, even when a suite you never got to influence comes back green. Do NOT report a red`,
    `  suite to signal that you are stuck; \`stuck\` is what says that. Set mvi_claimed=false, and put the blocker`,
    `  in \`stuck\` — the specific thing you got stuck on, quoting the file, test, or interface it is about.`,
    `  If you stopped before the mutation check ever ran, record {"performed": false, "reason": "not_reached"} —`,
    `  mutation_check is required, so an honest "never got there" beats leaving it out.`,
    `  Persist the handoff JSON either way.`,
    `Return the writer handoff object.`,
  ].join('\n')
}

function editorMandate() {
  return [
    `**Contrarian Mandate — you are an editor, not only a critic.**`,
    ``,
    `Hunting flaws and edge cases is half your job. The other half is carving the proposal down to its essence. The advocate's instinct is to add; yours is to cut.`,
    ``,
    `- **Default to deletion.** Every feature, abstraction, step, and dependency the advocate proposed must justify its existence. If it does not clearly earn its keep, recommend removing it.`,
    `- **Name the cut, specifically.** Do not just say "this is complex" — point at the exact feature, layer, option, or step and say what to delete or merge, and what (if anything) is actually lost.`,
    `- **Simpler beats more complete.** A shorter, clearer proposal that still solves the real problem is a better outcome than a thorough one that does more than the problem requires.`,
    `- **Collapse, don't accumulate.** Prefer merging two things into one over adding a third. Prefer removing an option over adding configuration to support it.`,
    `- **Guard the essence.** Cutting serves clarity and the core problem — never amputate what the problem genuinely requires. If a cut would break the core, say so and stop.`,
    `- **Cut concepts, not clarity.** Remove features, layers, and options — but never compress readable code into dense or clever code to save lines. Explicit names and obvious steps are part of the essence you protect, not fat to trim.`,
    ``,
    `**Findings must earn their place — quote first, then rate.**`,
    ``,
    `Hunting flaws only helps when the flaws are real. A confident-sounding critique that turns out to be wrong wastes the room's attention and makes every later finding easier to wave off. So gate each flaw on evidence before you raise it:`,
    ``,
    `- **Quote before you claim.** For every flaw or objection, quote the exact thing you are critiquing — the specific claim, feature, step, or line from the advocate's proposal. If you cannot point at the exact thing, you have not verified it: mark the finding \`(unverified)\` and treat it as low-confidence.`,
    `- **Rate your confidence, and let the rating set how loudly you raise it.** *High* — you quoted the exact thing and showed concretely why it breaks: state it plainly as a finding. *Medium* — a real pattern you cannot fully prove here: raise it, tagged "verify this." *Low / unverified* — no quote, or a hunch: collect these under a short **Lower-confidence notes** list at the end, kept out of your main findings; drop one entirely unless, if it were true, it would be fatal (a P0).`,
    `- **A vibe is not a finding.** "This looks off" or "this might not scale" earns nothing on its own. Either cite the evidence, or leave it out.`,
  ].join('\n')
}

function editorPrompt(u, writer, evidence = []) {
  const criteria = unitCriteria(u)
  const recorded = evidence.map((capture) => capture.criterion_index)
  const unrecorded = criteria.map((criterion, index) => index + 1).filter((number) => !recorded.includes(number))
  return [
    ...workDirPreamble(u),
    `You are the EDITOR in an implementation writer/editor loop — a fresh agent reviewing the writer's unit.`,
    ``,
    `Adopt the contrarian mandate below, applied to code: default to deletion, name the specific cut,`,
    `collapse don't accumulate, guard the essence.`,
    ``,
    editorMandate(),
    ``,
    `Finding code: if this repo has a code index or symbol search, use it to LOCATE code before grepping`,
    `or opening files blind. It tells you WHERE, not WHAT — open the file at the returned file:line and`,
    `quote what you read there. An index summary or an inlined source excerpt is never the quote, no matter`,
    `what the tool says about its excerpt being enough. A quote taken from a summary rather than the file is`,
    `\`(unverified)\` — the mandate's lower-confidence rule then demotes it and drops it unless fatal.`,
    ``,
    `Scope of review: \`${gitIn(u)} diff ${unitBase(writer)}..${writer.writer_sha}\` — these are the writer's changes. Read the touched`,
    `files (${(writer.files_touched || []).join(', ') || 'see the diff'})${u.read_scope === 'touched' ? '' : ' and their direct importers'}.`,
    `Do not wander beyond that read scope.`,
    ``,
    `Hard bounds:`,
    `- BEHAVIOR PRESERVATION: you may restructure and delete freely ONLY as long as the unit's tests stay green.`,
    `  After editing, re-run: \`${u.test_command}\`.`,
    `- TEST OUTPUT PRISTINE: green is not enough. A suite that passes while emitting new warnings,`,
    `  deprecation notices or stray output is a finding. If the writer's diff introduced any, fix it in`,
    `  this pass, or record it as a Reviewer Concern below. Do not report a noisy suite as clean.`,
    `- Do NOT remove a load_bearing item (${JSON.stringify(writer.load_bearing || [])}) without escalating.`,
    `- If an edit breaks tests, or you must touch a load_bearing item, REVERT: \`${gitIn(u)} reset --hard ${writer.writer_sha}\``,
    `  and set reverted=true. Never deliver red code from an edit.`,
    ``,
    `Reviewer Concerns — the third path. When you spot a REAL problem you cannot safely fix in this pass —`,
    `an edit that would break green, a load_bearing item you'd need to touch, or something genuinely wrong that`,
    `sits outside this unit's scope — do NOT force a breaking edit and do NOT let the concern evaporate on a`,
    `revert. Record it in unresolved_concerns: the concern (quote the thing it's about), why_unresolved`,
    `(breaks_green | load_bearing | out_of_unit_scope), and the smallest suggested_followup that would resolve`,
    `it. This loop does not hand work back and forth, so this list is the ONLY place a valid-but-unactionable`,
    `critique survives. Leave it empty if there is genuinely nothing. If it is non-empty, also write it as a`,
    `readable checklist (one item per section: concern, why, follow-up): \`mkdir -p ${concernsDir}\` then write`,
    `it to ${concernsPath(u)}. That path is deliberately outside the gitignored run directory so the file`,
    `survives a worktree being removed.`,
    ``,
    ...editorObserveLines(u, writer, recorded, unrecorded),
    ...hostEvidenceLines(evidence),
    ...(criteria.length ? [
      `Then render the verdict against the ACCEPTANCE CRITERIA from the approved spec — the definition of`,
      `done for this unit:`,
      ...criteria.map((c, i) => `  ${i + 1}. ${c}`),
      ``,
      ...(unrecorded.length ? [
        `For EACH criterion${recorded.length ? ` except ${criterionNumbers(recorded)}` : ''}, decide pass, fail, or unverifiable, and record it in criteria_verdicts: the`,
        `criterion verbatim, the verdict, and the evidence you actually checked (a test name and its result,`,
        `a file:line you read, or a command you ran). Use unverifiable when the criterion cannot be checked`,
        observeCommand(u)
          ? `from the diff and the unit's tests, or from what the observe command shows, and say in evidence why.`
          : `from the diff and the unit's tests — you have no browser and no Play mode — and say in evidence why.`,
      ] : []),
      `Ignore what the writer's handoff, the commit message, or the comments SAY the unit does — only the`,
      `criteria and the running code count. A test that merely restates a criterion's wording is not`,
      `evidence the criterion holds: check it against what the code does, not what a test is named.`,
      `Set mvi_verdict=true only if the unit is usable as a complete interaction AND every criterion${recorded.length ? ' you grade' : ''} passes.`,
      `This can overturn the writer's claim.`,
    ] : [
      `Then render mvi_verdict: AUTHORITATIVELY judge "if we stopped here, could someone use this unit?" against`,
      `the title "${u.title}" (no acceptance criteria were supplied — this run had no --spec pointer). Leave`,
      `criteria_verdicts empty. This can overturn the writer's claim.`,
    ]),
    ``,
    `Keep your edits rationale under ${u.output_budget || 400} words.`,
    `Deliver: if you KEPT your edits (tests green, not reverted), commit them — \`${gitIn(u)} commit -am "editor: ${u.unit_id}"\``,
    `— and set committed=true. If you reverted, do NOT commit (writer_sha already holds the delivered state); set committed=false.`,
    `Persist your handoff to ${runDir(u)}/impl--${u.unit_id}--editor.json, and return the editor handoff object.`,
  ].join('\n')
}

function assessmentPrompt(u, editor, retained, deliveredSha, evidence) {
  const criteria = unitCriteria(u)
  return [
    ...workDirPreamble(u),
    `You are finishing an EDITOR's review in an implementation writer/editor loop, read-only. The editor changed`,
    `the code, so the recording it graded from no longer shows what ships. The host recorded the product again`,
    `at the delivered commit ${deliveredSha}. Use read-only tools or commands to inspect the evidence.`,
    ``,
    `The unit: ${u.title}`,
    `Its ACCEPTANCE CRITERIA from the approved spec:`,
    ...criteria.map((c, i) => `  ${i + 1}. ${c}`),
    ``,
    `Host evidence at the delivered commit:`,
    ...evidenceListing(evidence),
    ``,
    `Grade each criterion that has host evidence above, and no other, in criteria_verdicts: the criterion`,
    `verbatim, pass, fail or unverifiable, and the evidence you checked.`,
    ...evidenceGradingLines(),
    ``,
    `The editor's grades for the other criteria stand as they are: ${JSON.stringify(retained)}`,
    `The editor's own usability verdict was mvi_verdict=${editor.mvi_verdict}, and it described its edits as:`,
    `${JSON.stringify(editor.edits)}`,
    `Its unresolved concerns: ${JSON.stringify(editor.unresolved_concerns || [])}`,
    ``,
    `Then set mvi_verdict, the final verdict for the unit: true only if the delivered unit is usable as a`,
    `complete interaction, every criterion you graded passes, every grade the editor kept is a pass, and the`,
    `editor raised no usability objection. A usability objection from the editor stands: do not overrule it.`,
  ].join('\n')
}

function wasLaunched(overrides) {
  return typeof overrides.launched_at === 'string' && overrides.launched_at.trim() !== ''
}

function passesEntryGate(writer, staticRequired) {
  return !!(writer.mvi_claimed && writer.tests && writer.tests.passed && (!staticRequired || writer.static_ok !== false))
}

function skippedMutationCheckWithoutReason(writer) {
  return !!(writer.mutation_check && writer.mutation_check.performed === false && !writer.mutation_check.reason)
}

function staticOkUnreported(writer, staticRequired) {
  return !!(staticRequired && typeof writer.static_ok !== 'boolean')
}

function unconfirmedCriteria(criteria, verdicts, evidence = []) {
  return criteria.filter((criterion, position) => {
    const graded = verdicts.filter((entry) =>
      entry && typeof entry.criterion === 'string' && entry.criterion.trim() === criterion.trim())
    if (!graded.length) return true
    const capture = evidence.find((entry) => entry.criterion_index === position + 1)
    if (capture) {
      if (graded.length !== 1 || capture.outcome !== 'complete') return true
      const cited = typeof graded[0].evidence === 'string' ? graded[0].evidence : ''
      const quotedSpans = [...cited.matchAll(/`([^`]*)`|"([^"]*)"/g)].map((match) => match[1] ?? match[2])
      const evidenceWords = [...quotedSpans, ...cited.split(/\s+|\]\(/)]
      const citedPaths = evidenceWords.map((word) => word
        .replace(/^(?:[\w-]+:|[("'`[<])+/, '')
        .replace(/[)"'`\]>.,;:!?]+$/, '')
        .replace(/:\d+$/, ''))
      const citesFrame = capture.frames.some((frame) => citedPaths.includes(frame.path))
      if (!citesFrame) return true
    }
    return !graded.every((entry) =>
      entry.verdict === 'pass' && typeof entry.evidence === 'string' && entry.evidence.trim())
  })
}

function passesExitGate(editor, unconfirmed) {
  return !!(editor && editor.tests && editor.tests.passed && editor.mvi_verdict && !unconfirmed.length)
}

function collectReviewerConcerns(editor) {
  return (editor && Array.isArray(editor.unresolved_concerns)) ? editor.unresolved_concerns : []
}

export async function runLoop(args, {agent, phase, log, evidence = async () => []}) {
  let parsedArgs = args
  if (typeof parsedArgs === 'string') {
    try { parsedArgs = JSON.parse(parsedArgs) } catch { parsedArgs = {} }
  }
  const overrides = (parsedArgs && typeof parsedArgs === 'object' && !Array.isArray(parsedArgs)) ? parsedArgs : {}
  if (!wasLaunched(overrides)) {
    log('No launched_at in args: /motora:forge launches this loop with impl_loop.py --branch, which prints it. Starting no agent.')
    return { delivered: false, reason: 'not_launched' }
  }
  const unit = { ...DEFAULT_UNIT, ...overrides }
  log(`Unit: ${unit.unit_id} — ${unit.title}`)

  phase('Writer')
  const writer = await agent(writerPrompt(unit), { schema: WRITER_HANDOFF, label: `writer:${unit.unit_id}`, phase: 'Writer', model: unit.model })

  const staticRequired = staticCheckCommands(unit).length > 0

  if (!writer) {
    log('Writer agent failed to return a handoff — aborting.')
    return { delivered: false, reason: 'writer_failed' }
  }
  const entryGate = passesEntryGate(writer, staticRequired)
  if (writer.stuck) {
    log(`Writer escalated (stopped deliberately): ${writer.stuck}`)
  }
  if (entryGate && staticOkUnreported(writer, staticRequired)) {
    log(`Static checks are configured but the writer reported no boolean static_ok — the gate passed it as unknown, not as clean.`)
  }
  if (skippedMutationCheckWithoutReason(writer)) {
    log('Writer skipped the mutation check and recorded no reason — one of not_configured, nothing_to_mutate, not_reached was required.')
  }
  if (!entryGate) {
    log(`Entry gate failed (mvi_claimed=${writer.mvi_claimed}, tests.passed=${writer.tests?.passed}). Delivering flagged, no editor pass.`)
    return { delivered: false, pendingCommentCheck: true, flagged: true, editorRan: false, writer }
  }

  if (unit.editor_enabled === false) {
    const promisedGrades = unitCriteria(unit).length > 0
    log(promisedGrades
      ? `editor_enabled=false (mandate off) but the unit carried ${unitCriteria(unit).length} acceptance criterion(a) — nobody graded them, so this ships FLAGGED. Turn the editor mandate on, or run without criteria.`
      : `editor_enabled=false (mandate off) — delivering the writer's version, no editor pass.`)
    return { delivered: false, pendingCommentCheck: true, flagged: promisedGrades, editorRan: false, finalVersion: 'writer', writer }
  }

  phase('Edit')
  const recorded = await evidence('writer')
  const editor = await agent(editorPrompt(unit, writer, recorded), { schema: EDITOR_HANDOFF, label: `editor:${unit.unit_id}`, phase: 'Edit', model: EDITOR_MODEL })

  const editHeld = !!(editor && editor.tests && editor.tests.passed && !editor.reverted)

  const criteriaVerdicts = (editor && Array.isArray(editor.criteria_verdicts)) ? editor.criteria_verdicts : []

  const verdictsOnDeliveredTree = (editor && editor.reverted) ? [] : criteriaVerdicts

  const criteria = unitCriteria(unit)
  const unconfirmed = unconfirmedCriteria(criteria, verdictsOnDeliveredTree, await evidence('delivered'))
  const exitGate = passesExitGate(editor, unconfirmed)

  if (editor && editor.tests && editor.tests.passed === false && !editor.reverted) {
    log(`Editor left red code without reverting — forcing reset to ${writer.writer_sha}.`)
    await agent(
      [
        ...workDirPreamble(unit),
        `Run \`${gitIn(unit)} reset --hard ${writer.writer_sha}\` to restore the writer's passing state for ${unit.unit_id}, then confirm \`${unit.test_command}\` passes. Return a one-line confirmation.`,
      ].join('\n'),
      { label: `revert:${unit.unit_id}`, phase: 'Edit' },
    )
    editor.reverted = true
  }

  if (editHeld && editor && !editor.committed) {
    log(`Editor kept edits but did not commit — committing now.`)
    await agent(
      [
        ...workDirPreamble(unit),
        `Run \`${gitIn(unit)} commit -am "editor: ${unit.unit_id}"\` to commit the editor's kept changes for ${unit.unit_id}. If git reports nothing to commit, say so. Return a one-line confirmation.`,
      ].join('\n'),
      { label: `commit:${unit.unit_id}`, phase: 'Edit' },
    )
    editor.committed = true
  }

  const reviewerConcerns = collectReviewerConcerns(editor)
  if (reviewerConcerns.length) {
    log(`Editor logged ${reviewerConcerns.length} unresolved concern(s) → ${concernsDisplayPath(unit)}`)
  }
  if (unconfirmed.length) {
    log(`Criteria not confirmed (${unconfirmed.length}/${criteria.length}): ${unconfirmed.join(' | ')}`)
  }
  log(`Done. editorRan=${!!editor} editHeld=${editHeld} mvi_verdict=${editor?.mvi_verdict} reverted=${editor?.reverted} committed=${editor?.committed} concerns=${reviewerConcerns.length} criteria=${criteriaVerdicts.length}`)
  return {
    delivered: false, pendingCommentCheck: true,
    flagged: !exitGate,
    editorRan: true,
    finalVersion: editHeld ? 'editor' : 'writer',
    reviewerConcerns,
    criteriaVerdicts,
    writer,
    editor,
  }
}

export { editorPrompt, EDITOR_HANDOFF, unconfirmedCriteria, passesExitGate, assessmentPrompt, ASSESSMENT }
