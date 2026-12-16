import {runLoop} from '../../../studio/forge_loop.mjs'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { execFileSync } from 'node:child_process'

import { loadConst, loadFunction } from './load-from-source.mjs'

const collectReviewerConcerns = loadFunction('../../forge_loop.mjs', 'collectReviewerConcerns')

test('collectReviewerConcerns surfaces the editor\'s unresolved_concerns', () => {
  const concerns = [
    { concern: 'ships engine without shell', why_unresolved: 'out_of_unit_scope', suggested_followup: 'add to WORKFLOW_FILES' },
    { concern: 'x', why_unresolved: 'load_bearing' },
  ]
  assert.deepEqual(collectReviewerConcerns({ unresolved_concerns: concerns }), concerns)
})

test('collectReviewerConcerns is empty when there are none', () => {
  assert.deepEqual(collectReviewerConcerns({ unresolved_concerns: [] }), [])
})

test('collectReviewerConcerns defaults safely on a missing/absent field', () => {
  assert.deepEqual(collectReviewerConcerns({}), [])
  assert.deepEqual(collectReviewerConcerns(null), [])
  assert.deepEqual(collectReviewerConcerns(undefined), [])
})

test('collectReviewerConcerns defaults safely on a non-array field (never crashes)', () => {
  assert.deepEqual(collectReviewerConcerns({ unresolved_concerns: 'nope' }), [])
  assert.deepEqual(collectReviewerConcerns({ unresolved_concerns: null }), [])
  assert.deepEqual(collectReviewerConcerns({ unresolved_concerns: 42 }), [])
})

const concernsDisplayPath = loadFunction('../../forge_loop.mjs', 'concernsDisplayPath', ['concernsDir', 'concernsPath'])

test('concernsDisplayPath names the checkout when the unit ran in a work dir', () => {
  assert.equal(concernsDisplayPath({ unit_id: 'unit_demo', work_dir: '/tmp/wt/unit_demo' }),
    '/tmp/wt/unit_demo/reviewer-concerns/unit_demo.md')
})

test('concernsDisplayPath stays a bare relative path without a work dir', () => {
  assert.equal(concernsDisplayPath({ unit_id: 'unit_demo' }), 'reviewer-concerns/unit_demo.md')
  assert.equal(concernsDisplayPath({ unit_id: 'unit_demo', work_dir: undefined }), 'reviewer-concerns/unit_demo.md')
})

const unitCriteria = loadFunction('../../forge_loop.mjs', 'unitCriteria')
const writerPrompt = loadFunction('../../forge_loop.mjs', 'writerPrompt', ['unitCriteria', 'staticCheckCommands', 'runDir', 'gitIn', 'workDirPreamble', 'observeCommand', 'writerObserveLines'])
const editorPrompt = loadFunction('../../forge_loop.mjs', 'editorPrompt', ['editorMandate', 'unitCriteria', 'runDir', 'concernsDir', 'concernsPath', 'gitIn', 'workDirPreamble', 'observeCommand', 'editorObserveLines', 'unitBase', 'evidenceListing', 'evidenceGradingLines', 'hostEvidenceLines', 'criterionNumbers'])

const UNIT = {
  unit_id: 'unit_demo',
  title: 'Users can create and view a profile',
  test_command: 'pytest -q',
  static_checks: ['ruff check "src/profile.py"'],
  mutation_command: 'mutmut run',
  instructions: 'Build the profile page.',
}
const WRITER = { writer_sha: 'a1b2c3d', files_touched: ['src/profile.py'], load_bearing: [] }

const numberedLines = (prompt) => prompt.split('\n').filter((line) => /^\s+\d+\. /.test(line))

function insertedLines(before, after) {
  const original = before.split('\n')
  const updated = after.split('\n')
  let prefix = 0
  while (prefix < original.length && original[prefix] === updated[prefix]) prefix++
  let suffix = 0
  while (
    suffix < original.length - prefix &&
    original[original.length - 1 - suffix] === updated[updated.length - 1 - suffix]
  ) suffix++
  assert.equal(prefix + suffix, original.length,
    'carrying criteria must only ADD lines — the rest of the prompt has to stay untouched')
  return updated.slice(prefix, updated.length - suffix)
}

test('unitCriteria keeps the criteria the unit was handed, in order', () => {
  const criteria = ['The editor returns one verdict per criterion', 'A failure flags but never reverts']
  assert.deepEqual(unitCriteria({ acceptance_criteria: criteria }), criteria)
})

test('unitCriteria degrades to no criteria on a malformed payload', () => {
  assert.deepEqual(unitCriteria({ acceptance_criteria: 'not an array' }), [])
  assert.deepEqual(unitCriteria({ acceptance_criteria: 42 }), [])
  assert.deepEqual(unitCriteria({ acceptance_criteria: null }), [])
  assert.deepEqual(unitCriteria({}), [])
  assert.deepEqual(unitCriteria(null), [])
  assert.deepEqual(unitCriteria(undefined), [])
  assert.deepEqual(
    unitCriteria({ acceptance_criteria: ['keep me', '', '   ', null, 42, { criterion: 'x' }, 'keep me too'] }),
    ['keep me', 'keep me too'],
  )
})

test('writerPrompt shows the writer every criterion and changes nothing else', () => {
  const criteria = ['Rendering 1,000 rows takes under a second', 'A deleted profile 404s']
  const added = insertedLines(writerPrompt(UNIT), writerPrompt({ ...UNIT, acceptance_criteria: criteria }))
  assert.deepEqual(numberedLines(added.join('\n')), [
    '  1. Rendering 1,000 rows takes under a second',
    '  2. A deleted profile 404s',
  ])
  assert.match(added.join('\n'), /ACCEPTANCE CRITERIA/)
})

test('with zero criteria the writer prompt is what it always was', () => {
  const baseline = writerPrompt(UNIT)
  assert.equal(writerPrompt({ ...UNIT, acceptance_criteria: [] }), baseline)
  assert.equal(numberedLines(baseline).length, 0)
  assert.ok(!baseline.includes('ACCEPTANCE CRITERIA'))
})

test('editorPrompt asks for a graded verdict on each criterion it was handed', () => {
  const criteria = ['One verdict per criterion', 'Empty verdicts without a spec', 'A failure flags']
  const prompt = editorPrompt({ ...UNIT, acceptance_criteria: criteria }, WRITER)
  assert.deepEqual(numberedLines(prompt), ['  1. One verdict per criterion', '  2. Empty verdicts without a spec', '  3. A failure flags'])
  assert.match(prompt, /For EACH criterion, decide pass, fail, or unverifiable/)
  assert.match(prompt, /record it in criteria_verdicts/)
  assert.match(prompt, /the verdict, and the evidence you actually checked/)
  assert.match(prompt, /only if the unit is usable as a complete interaction AND every criterion passes/)
  assert.ok(!prompt.includes('no acceptance criteria were supplied'))
})

test('with zero criteria the editor still judges against the title', () => {
  const prompt = editorPrompt(UNIT, WRITER)
  assert.match(prompt, /AUTHORITATIVELY judge "if we stopped here, could someone use this unit\?"/)
  assert.ok(prompt.includes(`the title "${UNIT.title}"`))
  assert.ok(!prompt.includes('For EACH criterion'))
  assert.equal(numberedLines(prompt).length, 0)
  assert.match(prompt, /Leave\ncriteria_verdicts empty/)
  assert.equal(editorPrompt({ ...UNIT, acceptance_criteria: [] }, WRITER), prompt)
})

const staticCheckCommands = loadFunction('../../forge_loop.mjs', 'staticCheckCommands')

const runLine = (prompt) => prompt.split('\n').find((line) => line.startsWith('- Run the unit tests:'))

test('staticCheckCommands keeps the commands the unit was handed, and degrades to none', () => {
  assert.deepEqual(staticCheckCommands({ static_checks: ['make lint', 'npm run lint'] }), ['make lint', 'npm run lint'])
  assert.deepEqual(staticCheckCommands({ static_checks: [] }), [])
  assert.deepEqual(staticCheckCommands({ static_checks: ['keep me', '', '  ', null, 42] }), ['keep me'])
  assert.deepEqual(staticCheckCommands({ static_checks: 'ruff check .' }), [])
  assert.deepEqual(staticCheckCommands({}), [])
  assert.deepEqual(staticCheckCommands(null), [])
})

test('the writer prompt names the one configured static check', () => {
  assert.equal(runLine(writerPrompt(UNIT)), '- Run the unit tests: `pytest -q`  and the static check: `ruff check "src/profile.py"`.')
})

test('the writer prompt names EVERY configured static check, and says static_ok is the AND', () => {
  const two = { ...UNIT, static_checks: ['ruff check "a.py"', 'mypy "a.py"'] }
  const line = runLine(writerPrompt(two))
  assert.ok(line.includes('`ruff check "a.py"`'), line)
  assert.ok(line.includes('`mypy "a.py"`'), line)
  assert.match(line, /report static_ok true only if all of them are clean/)
})

test('an empty list still skips the check, exactly as it did', () => {
  const skipped = runLine(writerPrompt({ ...UNIT, static_checks: [] }))
  assert.equal(skipped, '- Run the unit tests: `pytest -q` (static check skipped — config static_checks=[]).')
  const { static_checks, ...noKey } = UNIT
  assert.equal(runLine(writerPrompt(noKey)), skipped)
  assert.equal(runLine(writerPrompt({ ...UNIT, static_checks: 'ruff' })), skipped)
})

test('no singular static_check identifier survives in the loop or in /motora:forge', () => {
  for (const rel of ['../../forge_loop.mjs', '../../commands/forge.md']) {
    const src = readFileSync(new URL(rel, import.meta.url), 'utf8')
    assert.deepEqual([...src.matchAll(/static_check(?!s)/g)].map((m) => src.slice(Math.max(0, m.index - 30), m.index + 20)), [], rel)
  }
})

const flat = (prompt) => prompt.replace(/\s+/g, ' ')

test('the editor is told to locate with an index and still quote the real file', () => {
  const prompt = flat(editorPrompt(UNIT, WRITER))
  assert.match(prompt, /if this repo has a code index or symbol search, use it to LOCATE code before grepping/)
  assert.match(prompt, /open the file at the returned file:line and quote what you read there/)
  assert.match(prompt, /An index summary or an inlined source excerpt is never the quote/)
  assert.match(prompt, /A quote taken from a summary rather than the file is `\(unverified\)`/)
  const graded = { ...UNIT, acceptance_criteria: ['One verdict per criterion'] }
  assert.match(flat(editorPrompt(graded, WRITER)), /code index or symbol search/)
})

test('the writer is told the same thing, by construction and not by convention', () => {
  const prompt = flat(writerPrompt(UNIT))
  assert.match(prompt, /if this repo has a code index or symbol search, use it to LOCATE code before grepping/)
  assert.match(prompt, /open the file at the returned file:line and read it there before you rely on it/)
  assert.match(prompt, /never a substitute for the file/)
  const graded = { ...UNIT, acceptance_criteria: ['One verdict per criterion'] }
  assert.match(flat(writerPrompt(graded)), /code index or symbol search/)
})

const unconfirmedCriteria = loadFunction('../../forge_loop.mjs', 'unconfirmedCriteria')
const passesExitGate = loadFunction('../../forge_loop.mjs', 'passesExitGate')
const passing = (criterion) => ({ criterion, verdict: 'pass', evidence: 'a test that fails without it' })

test('every criterion confirmed by a matching pass leaves nothing unconfirmed', () => {
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), passing('b')]), [])
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('b'), passing('a')]), [])
  assert.deepEqual(unconfirmedCriteria(['a'], [passing('  a  ')]), [])
})

test('a criterion that did not pass is unconfirmed, whatever mvi_verdict said', () => {
  const failed = { criterion: 'b', verdict: 'fail', evidence: 'the flag does not exist yet' }
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), failed]), ['b'])
  const unverifiable = { criterion: 'b', verdict: 'unverifiable', evidence: 'needs a browser' }
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), unverifiable]), ['b'])
})

test('grading one criterion three times does not confirm the other two', () => {
  assert.deepEqual(
    unconfirmedCriteria(['a', 'b', 'c'], [passing('a'), passing('a'), passing('a')]),
    ['b', 'c'],
  )
  assert.deepEqual(unconfirmedCriteria(['a'], [passing('x'), passing('y')]), ['a'])
  assert.deepEqual(unconfirmedCriteria(['renders in under a second'], [passing('renders fast')]),
    ['renders in under a second'])
  assert.deepEqual(unconfirmedCriteria(['a'], []), ['a'])
})

test('a pass with no evidence does not confirm anything', () => {
  assert.deepEqual(unconfirmedCriteria(['a'], [{ criterion: 'a', verdict: 'pass', evidence: '' }]), ['a'])
  assert.deepEqual(unconfirmedCriteria(['a'], [{ criterion: 'a', verdict: 'pass', evidence: '   ' }]), ['a'])
})

test('one criterion graded both pass and fail stays unconfirmed', () => {
  const failed = { criterion: 'a', verdict: 'fail', evidence: 'it does not' }
  assert.deepEqual(unconfirmedCriteria(['a'], [passing('a'), failed]), ['a'])
})

test('a junk verdict entry confirms nothing', () => {
  assert.deepEqual(unconfirmedCriteria(['a'], [null]), ['a'])
  assert.deepEqual(unconfirmedCriteria(['a'], [{ criterion: 'a' }]), ['a'])
})

test('a unit that carried no criteria has nothing to confirm', () => {
  assert.deepEqual(unconfirmedCriteria([], []), [])
  assert.deepEqual(unconfirmedCriteria([], [passing('never asked for')]), [])
})

const FRAME = '/repo/.git/studio-captures/attempt/writer-1/frame-001.png'
const recorded = (overrides = {}) => [{ criterion_index: 1, outcome: 'complete', frames: [{ elapsed_ms: 0, path: FRAME }], ...overrides }]
const citing = (evidence) => [{ criterion: 'a', verdict: 'pass', evidence }]

test('a pass on a recorded criterion counts only when it names one of its frames as a whole path', () => {
  for (const evidence of [FRAME, `The logo is in ${FRAME}.`, `Read \`${FRAME}\`, then "${FRAME}"`, `(${FRAME})`, `frame:${FRAME}, shown`,
    `${FRAME}.bak is not it, ${FRAME} is`, `Is the logo in ${FRAME}?`, `<${FRAME}>`, `[frame-001.png](${FRAME})`, `${FRAME}:12`,
    `See ${FRAME}:12.`, `\`${FRAME}:3\``]) {
    assert.deepEqual(unconfirmedCriteria(['a'], citing(evidence), recorded()), [], evidence)
  }
  for (const evidence of ['The logo is on screen.', `${FRAME}.bak`, `${FRAME}2`, `${FRAME}/thumb`, `/elsewhere${FRAME}`, `/backup/${FRAME}`,
    `x${FRAME}`, FRAME.replace('writer-1', 'delivered-1'), FRAME.slice(0, -4), `${FRAME}+copy.png`, `${FRAME}#x`, `${FRAME}?raw=1`,
    `${FRAME}(1).png`, `file://${FRAME}`, `${FRAME}:copy.png`, `${FRAME}:12+copy.png`, `${FRAME}+copy.png:12`]) {
    assert.deepEqual(unconfirmedCriteria(['a'], citing(evidence), recorded()), ['a'], evidence)
  }
})

const SPACED_FRAME = '/Users/someone/My Games/demo/.git/studio-captures/attempt/writer-1/frame-001.png'
const recordedWithSpace = () => recorded({ frames: [{ elapsed_ms: 0, path: SPACED_FRAME }] })

test('a frame path with a space counts when it is cited inside backticks or double quotes', () => {
  for (const evidence of [`\`${SPACED_FRAME}\``, `"${SPACED_FRAME}"`, `The logo is in \`${SPACED_FRAME}\`.`,
    `frame: "${SPACED_FRAME}", shown`, `\`${SPACED_FRAME}:12\``]) {
    assert.deepEqual(unconfirmedCriteria(['a'], citing(evidence), recordedWithSpace()), [], evidence)
  }
  for (const evidence of [SPACED_FRAME, `The logo is in ${SPACED_FRAME}.`, `\`${SPACED_FRAME}+copy.png\``,
    `"${SPACED_FRAME}+copy.png"`, `${SPACED_FRAME}+copy.png`, `\`/backup/${SPACED_FRAME}\``, `"The logo is in ${SPACED_FRAME}"`]) {
    assert.deepEqual(unconfirmedCriteria(['a'], citing(evidence), recordedWithSpace()), ['a'], evidence)
  }
})

test('a recorded criterion needs exactly one verdict and a complete capture', () => {
  assert.deepEqual(unconfirmedCriteria(['a'], [...citing(FRAME), ...citing(FRAME)], recorded()), ['a'])
  for (const outcome of ['partial', 'failed']) {
    assert.deepEqual(unconfirmedCriteria(['a'], citing(FRAME), recorded({ outcome })), ['a'])
  }
  assert.deepEqual(unconfirmedCriteria(['a'], [{ criterion: 'a', verdict: 'fail', evidence: FRAME }], recorded()), ['a'])
  assert.deepEqual(unconfirmedCriteria(['a'], [], recorded()), ['a'])
})

test('a recording belongs to the criterion at its index, and the others keep the old rule', () => {
  const second = recorded({ criterion_index: 2 })
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), passing('b')], second), ['b'])
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), { criterion: 'b', verdict: 'pass', evidence: FRAME }], second), [])
  assert.deepEqual(unconfirmedCriteria(['a', 'b'], [passing('a'), passing('a'), { criterion: 'b', verdict: 'pass', evidence: FRAME }], second), [])
})

const GREEN = { tests: { command: 'pytest -q', passed: true, exit_code: 0 }, mvi_verdict: true }

test('the exit gate holds on a green unit with nothing unconfirmed', () => {
  assert.equal(passesExitGate(GREEN, []), true)
})

test('the exit gate fails on an unconfirmed criterion even when the editor claims the unit is usable', () => {
  assert.equal(passesExitGate(GREEN, ['b']), false)
})

test('the exit gate still fails on red tests, a withheld MVI verdict, or a missing editor', () => {
  assert.equal(passesExitGate({ ...GREEN, tests: { command: 'pytest -q', passed: false, exit_code: 1 } }, []), false)
  assert.equal(passesExitGate({ ...GREEN, mvi_verdict: false }, []), false)
  assert.equal(passesExitGate(null, []), false)
  assert.equal(passesExitGate({ mvi_verdict: true }, []), false)
})

const passesEntryGate = loadFunction('../../forge_loop.mjs', 'passesEntryGate')

const GREEN_WRITER = {
  mvi_claimed: true,
  tests: { command: 'pytest -q', passed: true, exit_code: 0 },
  static_ok: true,
}

test('the entry gate opens for a green, claimed unit', () => {
  assert.equal(passesEntryGate(GREEN_WRITER, true), true)
})

test('an escalated writer fails the entry gate through the existing mechanics', () => {
  const escalated = {
    mvi_claimed: false,
    tests: { command: 'pytest -q', passed: false, exit_code: 1 },
    stuck: 'studio/nonexistent_ledger.py does not exist and the unit forbids creating it',
  }
  assert.equal(passesEntryGate(escalated, true), false)
  assert.equal(passesEntryGate({ ...escalated, mvi_claimed: true }, true), false)
  assert.equal(passesEntryGate({ ...escalated, tests: GREEN_WRITER.tests }, true), false)
  assert.equal(passesEntryGate({ mvi_claimed: true }, true), false)
})

test('an advisory stuck note on a green unit still gets its editor pass', () => {
  const greenButWorried = { ...GREEN_WRITER, stuck: 'the fixture naming still bothers me' }
  assert.equal(passesEntryGate(greenButWorried, true), true)
  assert.equal(passesEntryGate(greenButWorried, false), true)
})

test('static_ok shuts the entry gate only when it is explicitly false', () => {
  const noStaticField = { mvi_claimed: true, tests: GREEN_WRITER.tests }
  assert.equal(passesEntryGate(noStaticField, true), true)
  assert.equal(passesEntryGate({ ...GREEN_WRITER, static_ok: false }, true), false)
  assert.equal(passesEntryGate({ ...GREEN_WRITER, static_ok: false }, false), true)
})

const skippedMutationCheckWithoutReason = loadFunction('../../forge_loop.mjs', 'skippedMutationCheckWithoutReason')

test('a skipped mutation check is caught only when it gives no reason', () => {
  assert.equal(skippedMutationCheckWithoutReason({ mutation_check: { performed: false } }), true)
  assert.equal(skippedMutationCheckWithoutReason({ mutation_check: { performed: false, reason: 'not_reached' } }), false)
  assert.equal(skippedMutationCheckWithoutReason({ mutation_check: { performed: true, mutations_introduced: 2, caught: true } }), false)
  assert.equal(skippedMutationCheckWithoutReason({}), false)
})

const staticOkUnreported = loadFunction('../../forge_loop.mjs', 'staticOkUnreported')

test('an absent static_ok is flagged only when static checks were configured', () => {
  const noStaticField = { mvi_claimed: true, tests: GREEN_WRITER.tests }
  assert.equal(staticOkUnreported(noStaticField, true), true)
  assert.equal(staticOkUnreported({ ...noStaticField, static_ok: null }, true), true)
  assert.equal(passesEntryGate({ ...noStaticField, static_ok: null }, true), true)
  assert.equal(passesEntryGate(noStaticField, true), true)
  assert.equal(staticOkUnreported(noStaticField, false), false)
  assert.equal(staticOkUnreported(GREEN_WRITER, true), false)
  assert.equal(staticOkUnreported({ ...GREEN_WRITER, static_ok: false }, true), false)
})

const gitIn = loadConst('../../forge_loop.mjs', 'gitIn')
const WORK_DIR = '/Users/x/Repos/my repo-wt/wd'
const PINNED = `git -C "${WORK_DIR}"`
const occurrences = (haystack, needle) => haystack.split(needle).length - 1

test('gitIn pins git to the work dir, and quotes the path', () => {
  assert.equal(gitIn({ work_dir: WORK_DIR }), PINNED)
  assert.equal(gitIn({ work_dir: '/tmp/wt' }), 'git -C "/tmp/wt"')
})

test('gitIn falls back to bare git when no work dir was named', () => {
  assert.equal(gitIn(UNIT), 'git')
  assert.equal(gitIn({ work_dir: '' }), 'git')
  assert.equal(gitIn({}), 'git')
})

test('the writer prompt pins every git command, including the escalation commit', () => {
  const prompt = writerPrompt({ ...UNIT, work_dir: WORK_DIR })
  assert.ok(prompt.includes(`${PINNED} add -A && ${PINNED} commit -m "writer: unit_demo"`))
  assert.ok(prompt.includes(`${PINNED} add -A && ${PINNED} commit --allow-empty -m "writer(stuck): unit_demo"`))
  assert.ok(prompt.includes(`${PINNED} rev-parse --short HEAD`))
  assert.equal(occurrences(prompt, PINNED), 5)
})

test('the editor prompt pins its diff, its revert, and its commit', () => {
  const prompt = editorPrompt({ ...UNIT, work_dir: WORK_DIR }, WRITER)
  assert.ok(prompt.includes(`${PINNED} diff ${WRITER.writer_sha}^..${WRITER.writer_sha}`))
  assert.ok(!prompt.includes(`diff ${WRITER.writer_sha}..`))
  assert.ok(prompt.includes(`${PINNED} reset --hard ${WRITER.writer_sha}`))
  assert.ok(prompt.includes(`${PINNED} commit -am "editor: unit_demo"`))
  assert.equal(occurrences(prompt, PINNED), 3)
})

test('no prompt leaves a bare git command outside the preamble', () => {
  for (const prompt of [writerPrompt({ ...UNIT, work_dir: WORK_DIR }), editorPrompt({ ...UNIT, work_dir: WORK_DIR }, WRITER)]) {
    const body = prompt.slice(prompt.indexOf('\n\n') + 2)
    const bare = [...body.matchAll(/`git (?!-C)/g)].map((m) => body.slice(m.index, m.index + 44))
    assert.deepEqual(bare, [], `unpinned git command found in a prompt: ${JSON.stringify(bare)}`)
  }
})

test('both prompts open by telling the agent to cd into the work dir', () => {
  for (const prompt of [writerPrompt({ ...UNIT, work_dir: WORK_DIR }), editorPrompt({ ...UNIT, work_dir: WORK_DIR }, WRITER)]) {
    assert.equal(prompt.split('\n')[0], `ALL WORK HAPPENS IN ${WORK_DIR} — cd there before you do anything else, and stay there.`)
    assert.match(prompt, /Every command below \(tests, static checks, git\) must run in that directory/)
  }
})

test('the editor reviews every commit since the base the writer recorded', () => {
  const prompt = editorPrompt(UNIT, { ...WRITER, base_sha: '9f8e7d6' })
  assert.ok(prompt.includes('Scope of review: `git diff 9f8e7d6..a1b2c3d`'))
  assert.ok(!prompt.includes('a1b2c3d^'))
})

test('a missing or self-referencing base falls back to the writer commit\'s parent', () => {
  for (const base_sha of [undefined, '', '   ', WRITER.writer_sha]) {
    const prompt = editorPrompt(UNIT, { ...WRITER, base_sha })
    assert.ok(prompt.includes('Scope of review: `git diff a1b2c3d^..a1b2c3d`'), `base_sha=${JSON.stringify(base_sha)}`)
  }
})

test('the writer records its base before changing anything', () => {
  const prompt = writerPrompt(UNIT)
  const discipline = prompt.indexOf('Discipline:')
  const baseLine = prompt.indexOf('run `git rev-parse --short HEAD` and report it as base_sha')
  assert.ok(discipline >= 0 && baseLine > discipline, 'base_sha is the first discipline step')
  assert.ok(baseLine < prompt.indexOf('- Build a usable interaction'))
})

test('both prompts say to stop rather than fall back to bare git', () => {
  for (const prompt of [writerPrompt({ ...UNIT, work_dir: WORK_DIR }), editorPrompt({ ...UNIT, work_dir: WORK_DIR }, WRITER)]) {
    assert.match(prompt, /if a pinned command fails,\nSTOP and report the failure\. Never retry it as a bare `git`/)
  }
})

const BASELINE = JSON.parse(readFileSync(new URL('./fixtures/prompts-no-work-dir.json', import.meta.url), 'utf8'))

test('with no work dir both prompts are byte-identical to the pre-feature output', () => {
  assert.equal(writerPrompt(BASELINE.unit), BASELINE.writer_prompt)
  assert.equal(editorPrompt(BASELINE.unit, BASELINE.writer), BASELINE.editor_prompt)
  assert.deepEqual(BASELINE.unit, UNIT)
  assert.deepEqual(BASELINE.writer, WRITER)
})

test('a malformed criteria payload leaves both prompts on the no-criteria path', () => {
  const junk = { ...UNIT, acceptance_criteria: 'not an array' }
  assert.equal(writerPrompt(junk), writerPrompt(UNIT))
  assert.equal(editorPrompt(junk, WRITER), editorPrompt(UNIT, WRITER))
  const blank = { ...UNIT, acceptance_criteria: ['  ', ''] }
  assert.equal(writerPrompt(blank), writerPrompt(UNIT))
  assert.equal(editorPrompt(blank, WRITER), editorPrompt(UNIT, WRITER))
})

const observeCommand = loadFunction('../../forge_loop.mjs', 'observeCommand')
const OBSERVE = 'scripts/capture.sh'
const CRITERIA = ['The plant renders as it did before', 'A deleted profile 404s']

test('observeCommand returns the trimmed command, and nothing for anything malformed', () => {
  assert.equal(observeCommand({ observe_command: `  ${OBSERVE}  ` }), OBSERVE)
  for (const junk of ['', '   ', 42, null, undefined, ['x'], { cmd: 'x' }, true]) {
    assert.equal(observeCommand({ observe_command: junk }), '', `junk ${JSON.stringify(junk)}`)
  }
  assert.equal(observeCommand({}), '')
  assert.equal(observeCommand(null), '')
  assert.equal(observeCommand(undefined), '')
})

test('an absent, empty, blank or non-string observe_command renders both prompts unchanged', () => {
  for (const base of [UNIT, { ...UNIT, acceptance_criteria: CRITERIA }, { ...UNIT, work_dir: WORK_DIR }]) {
    for (const junk of ['', '  ', 42, null]) {
      const unit = { ...base, observe_command: junk }
      assert.equal(writerPrompt(unit), writerPrompt(base), `writer, junk ${JSON.stringify(junk)}`)
      assert.equal(editorPrompt(unit, WRITER), editorPrompt(base, WRITER), `editor, junk ${JSON.stringify(junk)}`)
    }
  }
})

test('with the key set the writer prompt only adds the look-at-the-product lines', () => {
  const added = insertedLines(writerPrompt(UNIT), writerPrompt({ ...UNIT, observe_command: OBSERVE })).join('\n')
  assert.ok(added.includes(`run \`${OBSERVE}\``))
  assert.match(added, /Read every file path it\n {2}prints/)
  assert.match(added, /Nothing the command wrote may be committed/)
  assert.match(added, /`git status` must show nothing the command wrote/)
  assert.match(added, /already edited or created goes back to the state you noted, not to `HEAD`/)
  assert.match(added, /Keep a file the command\n {2}generated for one of your own new files, such as Unity's `.meta`/)
  const lines = writerPrompt({ ...UNIT, observe_command: OBSERVE }).split('\n')
  const runAt = lines.findIndex((line) => line.startsWith('- Run the unit tests:'))
  assert.ok(lines[runAt + 1].startsWith('- See the product:'))
})

test('with the key set and criteria present the editor may grade from what it sees', () => {
  const prompt = editorPrompt({ ...UNIT, acceptance_criteria: CRITERIA, observe_command: OBSERVE }, WRITER)
  assert.ok(!prompt.includes('no browser and no Play mode'))
  assert.match(prompt, /or from what the observe command shows/)
  assert.ok(prompt.includes(`run \`${OBSERVE} <args>\` here`))
  assert.match(prompt, /Read every image it prints before grading anything a player sees/)
  assert.match(prompt, /A pass from a capture names the image's absolute path and the commit it was taken at/)
  assert.match(prompt, /A failure the unit caused \(a compile error[^)]*\) is fail/)
  assert.match(prompt, /A command that could not run for reasons outside\n {2}the unit \([^)]*\) is unverifiable, with the error quoted/)
  assert.match(editorPrompt({ ...UNIT, acceptance_criteria: CRITERIA }, WRITER), /you have no browser and no Play mode/)
})

test('with the key set the editor keeps everything the command wrote off its commit', () => {
  const prompt = editorPrompt({ ...UNIT, observe_command: OBSERVE }, WRITER)
  const flat = prompt.replace(/\n\s*/g, ' ')
  assert.match(flat, /Nothing the command wrote may be committed/)
  assert.match(flat, /Note `git status --porcelain`/)
  assert.match(flat, /compare afterwards: that is how you tell what it wrote from your own edits/)
  assert.match(flat, /restore each tracked file it changed and remove each new untracked file that `git status` shows/)
  assert.match(flat, /Before you commit or finish/)
  assert.match(flat, /Leave ignored files alone/)
  assert.match(flat, /already edited or created goes back to the state you noted, not to `HEAD`/)
  assert.match(flat, /Keep a file the command generated for one of the unit's own new files, such as Unity's `.meta`/)
  assert.match(flat, /stage it with `git add`/)
})

test('with the key set a before capture never moves the unit checkout', () => {
  const flat = editorPrompt({ ...UNIT, observe_command: OBSERVE }, WRITER).replace(/\n\s*/g, ' ')
  assert.ok(flat.includes(`needs a capture at \`${WRITER.writer_sha}^\``))
  assert.match(flat, /Never take it by moving this checkout: no `checkout`, `switch`, `stash` or `reset`/)
  assert.match(flat, /HEAD and working tree never change for a before capture/)
  assert.match(flat, /Use the repository's documented method, or add a separate worktree at `a1b2c3d\^` outside this checkout/)
})

test('with the key set the editor prompt only adds lines when the unit carries no criteria', () => {
  const added = insertedLines(editorPrompt(UNIT, WRITER), editorPrompt({ ...UNIT, observe_command: OBSERVE }, WRITER))
  assert.ok(added[0].startsWith('Seeing the product: this repo declares an observe command'))
})

test('the observe lines pin every git command they name to the work dir', () => {
  const unit = { ...UNIT, work_dir: WORK_DIR, observe_command: OBSERVE }
  for (const prompt of [writerPrompt(unit), editorPrompt(unit, WRITER)]) {
    const body = prompt.slice(prompt.indexOf('\n\n') + 2)
    const bare = [...body.matchAll(/`git (?!-C)/g)].map((m) => body.slice(m.index, m.index + 44))
    assert.deepEqual(bare, [], `unpinned git command found in a prompt: ${JSON.stringify(bare)}`)
  }
})

const MIXED_CRITERIA = ['The title shows the logo (observe: `title`)', 'A deleted profile 404s', 'The plant sways (observe: `plant`)']
const MIXED_UNIT = { ...UNIT, acceptance_criteria: MIXED_CRITERIA, observe_command: OBSERVE }
const hostCapture = (criterionIndex) => {
  const folder = `/repo/.git/studio-captures/attempt/writer-${criterionIndex}`
  return { criterion_index: criterionIndex, commit: WRITER.writer_sha, outcome: 'complete', reason: null,
    frames: [{ elapsed_ms: 0, path: `${folder}/frame-000.png` }, { elapsed_ms: 1500, path: `${folder}/frame-001.png` }],
    console_log: `${folder}/console.log`, end_state: { scene: 'title' } }
}
const numbersIn = (text) => [...text.matchAll(/\d+/g)].map((match) => Number(match[0]))

function instructedCriteria(prompt) {
  const lines = prompt.split('\n')
  const every = MIXED_CRITERIA.map((criterion, index) => index + 1)
  const gradingLine = lines.find((line) => line.startsWith('For EACH criterion'))
  const excepted = gradingLine ? numbersIn(gradingLine.split(',')[0]) : every
  const runLine = lines.find((line) => line.startsWith('- Before grading'))
  const runFor = runLine ? numbersIn(runLine.split(':')[0]) : []
  return {
    leftOutWhenEditing: lines.filter((line) => line.startsWith('- Criterion ')).map((line) => numbersIn(line)[0]),
    gradedByTheGeneralLine: every.filter((number) => !excepted.includes(number)),
    toldToRunTheObserveCommand: runLine && !runFor.length ? every : runFor,
  }
}

test('with host evidence each criterion gets one grading instruction and no recorded one is sent to the observe command', () => {
  assert.deepEqual(instructedCriteria(editorPrompt(MIXED_UNIT, WRITER, [hostCapture(1), hostCapture(3)])),
    { leftOutWhenEditing: [1, 3], gradedByTheGeneralLine: [2], toldToRunTheObserveCommand: [2] })
  assert.deepEqual(instructedCriteria(editorPrompt(MIXED_UNIT, WRITER, [1, 2, 3].map(hostCapture))),
    { leftOutWhenEditing: [1, 2, 3], gradedByTheGeneralLine: [], toldToRunTheObserveCommand: [] })
  assert.deepEqual(instructedCriteria(editorPrompt(MIXED_UNIT, WRITER)),
    { leftOutWhenEditing: [], gradedByTheGeneralLine: [1, 2, 3], toldToRunTheObserveCommand: [1, 2, 3] })
})

test('with host evidence the usability verdict asks only for the criteria the editor grades to pass', () => {
  const prompt = flat(editorPrompt(MIXED_UNIT, WRITER, [hostCapture(1)]))
  assert.match(prompt, /set mvi_verdict from usability and the other criteria alone/)
  assert.doesNotMatch(prompt, /AND every criterion passes/)
})

const editorMandate = loadFunction('../../forge_loop.mjs', 'editorMandate')

function contrarianMandateBeforeFindingBlocks() {
  const script = [
    'import json, sys',
    "sys.path.insert(0, 'studio')",
    'from scopes import CONTRARIAN_MANDATE',
    'lines = []',
    'for line in CONTRARIAN_MANDATE:',
    "    if 'FINDING' in line:",
    '        break',
    '    lines.append(line)',
    'print(json.dumps(lines))',
  ].join('\n')
  const repoRoot = new URL('../../../', import.meta.url)
  const output = execFileSync(process.env.PYTHON || 'python3', ['-c', script], { cwd: repoRoot, encoding: 'utf8' })
  return JSON.parse(output)
}
const SCOPES_MANDATE_LINES = contrarianMandateBeforeFindingBlocks()

test('editorMandate is the contrarian mandate up to its FINDING lines, character for character', () => {
  assert.equal(SCOPES_MANDATE_LINES.length, 18)
  assert.deepEqual(editorMandate().split('\n'), SCOPES_MANDATE_LINES)
})

test('the editor prompt prints every mandate line, in order, right under the line saying to adopt it', () => {
  for (const unit of [UNIT, { ...UNIT, acceptance_criteria: CRITERIA }, { ...UNIT, work_dir: WORK_DIR }, { ...UNIT, observe_command: OBSERVE }]) {
    const lines = editorPrompt(unit, WRITER).split('\n')
    const adoptAt = lines.findIndex((line) => line.startsWith('Adopt the contrarian mandate below, applied to code:'))
    assert.ok(adoptAt >= 0, 'the editor prompt must say to adopt the mandate')
    const mandateStart = adoptAt + 3
    assert.equal(lines[mandateStart - 1], '')
    assert.deepEqual(lines.slice(mandateStart, mandateStart + SCOPES_MANDATE_LINES.length), SCOPES_MANDATE_LINES)
  }
})

const LOOP_SOURCE = readFileSync(new URL('../../../studio/forge_loop.mjs', import.meta.url), 'utf8')

test('no prompt in the loop script names scopes.py or sends the editor to a file for its mandate', () => {
  for (const unit of [UNIT, { ...UNIT, acceptance_criteria: CRITERIA }, { ...UNIT, work_dir: WORK_DIR }, { ...UNIT, observe_command: OBSERVE }]) {
    for (const prompt of [writerPrompt(unit), editorPrompt(unit, WRITER)]) {
      assert.ok(!prompt.includes('scopes.py'), 'a rendered prompt names scopes.py')
      assert.ok(!prompt.includes('CONTRARIAN_MANDATE'), 'a rendered prompt points at CONTRARIAN_MANDATE')
    }
  }
  const defaultUnitStart = LOOP_SOURCE.indexOf('const DEFAULT_UNIT = {')
  const defaultUnitEnd = LOOP_SOURCE.indexOf('\n}\n', defaultUnitStart)
  const outsideDefaultUnit = LOOP_SOURCE.slice(0, defaultUnitStart) + LOOP_SOURCE.slice(defaultUnitEnd)
  const naming = outsideDefaultUnit.split('\n').filter((line) => line.includes('scopes.py') && !line.trim().startsWith('//'))
  assert.deepEqual(naming, [])
})

const agentCallLine = (promptFunction) => {
  const matches = LOOP_SOURCE.split('\n').filter((line) => line.includes(`await agent(${promptFunction}(`))
  assert.equal(matches.length, 1, `expected exactly one agent() call for ${promptFunction}`)
  return matches[0]
}

test('the editor runs on EDITOR_MODEL, a one-line opus constant, and the writer keeps the unit model', () => {
  assert.match(LOOP_SOURCE, /^const EDITOR_MODEL = 'opus'$/m)
  const editorCall = agentCallLine('editorPrompt')
  assert.match(editorCall, /[{,] model: EDITOR_MODEL \}\)$/)
  const writerCall = agentCallLine('writerPrompt')
  assert.match(writerCall, /[{,] model: unit\.model \}\)$/)
})

const runWithRecordingAgent = async (args) => {
  const spawned = []
  const agent = async (prompt, options) => {
    spawned.push(options.label)
    return null
  }
  const result = await runLoop(args, {agent, phase: () => {}, log: () => {}})
  return { result, spawned }
}

test('the loop spawns no agent and returns not_launched when its args carry no launched_at', async () => {
  for (const args of [
    { ...UNIT },
    JSON.stringify(UNIT),
    { ...UNIT, launched_at: '' },
    { ...UNIT, launched_at: null },
    undefined,
  ]) {
    const { result, spawned } = await runWithRecordingAgent(args)
    assert.deepEqual(result, { delivered: false, reason: 'not_launched' })
    assert.deepEqual(spawned, [])
  }
})

test('the loop starts its writer when its args carry the launch stamp, as an object or a JSON string', async () => {
  const launched = { ...UNIT, launched_at: '2026-11-26T12:00:00+00:00' }
  for (const args of [launched, JSON.stringify(launched)]) {
    const { result, spawned } = await runWithRecordingAgent(args)
    assert.deepEqual(spawned, ['writer:unit_demo'])
    assert.deepEqual(result, { delivered: false, reason: 'writer_failed' })
  }
})

const runWithEditorReply = async (editorReply) => {
  const unit = { ...UNIT, static_checks: [], acceptance_criteria: ['feature.txt exists'], launched_at: '2026-12-03T12:00:00+00:00' }
  const writerReply = { ...GREEN_WRITER, ...WRITER, unit_id: unit.unit_id, stage: 'writer' }
  const agent = async (prompt, options) => options.label.startsWith('writer:') ? writerReply : editorReply
  return runLoop(unit, {agent, phase: () => {}, log: () => {}})
}

test('a criterion met only by an edit the editor reverted earns no credit, so the unit stays flagged', async () => {
  const gradedOnItsOwnEdit = {
    ...GREEN, unit_id: 'unit_demo', stage: 'editor', edits: 'Added feature.txt',
    criteria_verdicts: [{ criterion: 'feature.txt exists', verdict: 'pass', evidence: 'test -f feature.txt returned 0' }],
  }
  const kept = await runWithEditorReply({ ...gradedOnItsOwnEdit, reverted: false, committed: true })
  assert.equal(kept.flagged, false)
  const reverted = await runWithEditorReply({ ...gradedOnItsOwnEdit, reverted: true, committed: false })
  assert.equal(reverted.finalVersion, 'writer')
  assert.equal(reverted.flagged, true)
})
