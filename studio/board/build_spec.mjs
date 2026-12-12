function frontmatter(spec) {
  const block = /^---\r?\n([\s\S]*?)^---[ \t]*\r?$/m.exec(spec)
  if (block?.index !== 0) throw new Error('expected spec frontmatter')
  return block[1]
}

function field(spec, key, optional = false) {
  const matches = [...frontmatter(spec).matchAll(new RegExp('^' + key + ':[ \\t]*([^\\r\\n]*)', 'gm'))]
  if (optional && !matches.length) return null
  if (matches.length !== 1) throw new Error('expected one ' + key + ': line in the spec frontmatter')
  return matches[0][1].trim()
}

function setField(spec, key, value) {
  const header = frontmatter(spec)
  if (field(spec, key, key === 'verification_due') === null) {
    const newline = header.endsWith('\r\n') ? '\r\n' : '\n'
    return spec.replace(header, () => header + key + ': ' + value + newline)
  }
  const updated = header.replace(new RegExp('^' + key + ':[^\\r\\n]*', 'm'), () => key + ': ' + value)
  return spec.replace(header, () => updated)
}

export function approvedSpec(spec) {
  const status = field(spec, 'status')
  if (status === 'approved') return spec
  if (status !== 'draft') throw new Error('expected a draft or approved spec')
  return setField(spec, 'status', 'approved')
}

function section(spec, title) {
  const heading = new RegExp('^## ' + title + '[ \\t]*\\r?$', 'm').exec(spec)
  if (!heading) return null
  return spec.slice(heading.index + heading[0].length).split(/^#{1,2} /m)[0]
}

export function playLine(spec, play) {
  if (play) return section(spec, 'Play line')?.split(/\r?\n/).find(line => line.startsWith(play.line_prefix))
}

export function forgeLines(spec, slug, ids) {
  const gate = section(spec, 'Gate')?.split(/\r?\n/).find(line => line.trim())
  const test = gate ? " --test '" + gate.replaceAll("'", "'\\''") + "'" : ''
  return ids.map(id => '/motora:forge --spec ' + slug + ' --unit ' + id + test + '\n').join('')
}

export function featureApproval(merged, slug, now, commandText) {
  let approved = approvedSpec(merged)
  const verification = section(merged, 'Verification')
  if (verification === null) return { approved }
  const today = new Date(Math.floor(now / 1000))
  const due = new Date(Date.UTC(today.getFullYear(), today.getMonth(), today.getDate() + 30))
  approved = setField(approved, 'verification_due', due.toISOString().slice(0, 10))
  const start = /^(?:- )?\*\*Pass criterion\.\*\*[ \t]*/m.exec(verification)
  const criterion = start && verification.slice(start.index + start[0].length).split(/^[-*] /m)[0].trim()
  if (!criterion) throw new Error('missing pass criterion in the Verification section')
  const template = commandText().match(/^([ \t]*)# <Feature> — Verification Results\r?\n[\s\S]*?(?=^[ \t]*```)/m)
  if (!template) throw new Error('missing verification evidence skeleton in /motora:spec')
  const skeleton = template[0].replace(new RegExp('^' + template[1], 'gm'), '')
  const evidence = skeleton.replace('<Feature>', () => field(merged, 'feature')).replaceAll('<slug>', slug)
    .replace("> _Copy the iff from the spec's Verification section, word for word._", () => '> ' + criterion)
  return { approved, evidence }
}

export function verifyFeature(merged, spec, hasEvidence) {
  if (field(spec, 'status', true) !== 'approved') return false
  let approved = setField(spec, 'status', 'approved')
  let expected = setField(merged, 'status', 'approved')
  if (section(merged, 'Verification') !== null) {
    if (!hasEvidence) return false
    const due = field(spec, 'verification_due', true)
    if (!/^\d{4}-\d\d-\d\d$/.test(due)) return false
    const date = new Date(due)
    if (Number.isNaN(date.valueOf()) || date.toISOString().slice(0, 10) !== due) return false
    expected = setField(expected, 'verification_due', due)
    approved = setField(approved, 'verification_due', due)
  }
  return expected === approved
}
