export type Vote = 'confirmed' | 'false_positive' | 'dismissed' | 'accepted' | 'unrated'
export type Severity = 'low' | 'medium' | 'high'
export type Finding = {
  file: string
  line: number
  severity: Severity
  title: string
  reviewer?: string
  category?: string
  vote?: Vote | null
  confidence?: number
}
export const labels = {
  done: 'Reviewed',
  running: 'Running',
  queued: 'Queued',
  failed: 'Failed',
  superseded: 'Superseded',
}
export type Review = {
  id: string
  pr: number
  repo: string
  head: string
  title?: string
  status: keyof typeof labels
  attempts: number
  created: number
  error?: string
  score?: number | null
  duration?: number
  findings?: Finding[]
  profile?: string
  tokens_in?: number
  tokens_out?: number
  cached?: number
  models?: string[]
  estimated_usd?: number
  index?: { unavailable?: boolean; files?: number; reused?: number }
}
export type Rules = { min_severity: Severity; include_suggestions: boolean; guidance: string }
export type History = {
  rows: Review[]
  rules: Record<string, Partial<Rules>>
  install?: string
  model: string
}
export type Diff = {
  files: { path: string; patch: string; additions: number; deletions: number }[]
  truncated?: boolean
  inferred_base?: boolean
}
export function summary(rows: Review[]) {
  const done = rows.filter((r) => r.status === 'done')
  const findings = done.flatMap((r) => r.findings || [])
  const scored = done.flatMap((r) => (typeof r.score === 'number' ? [r.score] : []))
  const average = scored.length ? scored.reduce((a, b) => a + b) / scored.length : null
  const correct = findings.filter((f) => f.vote === 'confirmed').length
  const wrong = findings.filter((f) => f.vote === 'false_positive').length
  const tokens = done.reduce((n, r) => n + (r.tokens_in || 0) + (r.tokens_out || 0), 0)
  return { done, findings, average, correct, wrong, tokens }
}
export function reviewName(r: Review) {
  return r.title || 'Pull request #' + r.pr
}
export function ago(time: number) {
  const seconds = Math.max(0, Date.now() / 1000 - time)
  return seconds < 60
    ? 'Just now'
    : seconds < 3600
      ? Math.floor(seconds / 60) + 'm ago'
      : seconds < 86400
        ? Math.floor(seconds / 3600) + 'h ago'
        : Math.floor(seconds / 86400) + 'd ago'
}
export function parsePatch(patch: string) {
  let old = 0,
    head = 0
  return patch.split('\n').map((text) => {
    const hunk = text.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/)
    if (hunk) {
      old = +hunk[1]
      head = +hunk[2]
      return { kind: 'hunk', text, previous: null, current: null }
    }
    const prefix = text.charAt(0)
    return {
      kind: prefix === '-' ? 'removed' : prefix === '+' ? 'added' : 'context',
      text,
      previous: ' -'.includes(prefix) && prefix ? old++ : null,
      current: ' +'.includes(prefix) && prefix ? head++ : null,
    }
  })
}
