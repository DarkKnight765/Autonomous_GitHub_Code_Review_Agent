import { useQuery } from '@tanstack/react-query'
import { ArrowUpRight, Check, FileCode2, Flag, X } from 'lucide-react'
import { Sheet, SheetContent, SheetTitle, SheetDescription } from '@/components/ui/sheet'
import { Button } from '@/components/ui/button'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { api, RequestFailed } from './shared'
import { demoDiff } from './demo'
import { labels, parsePatch, reviewName, type Diff, type Review, type Vote } from './reviews'

type Props = {
  row: Review
  demo: boolean
  close: () => void
  pending: boolean
  failed: boolean
  vote: (idx: number, v: Vote) => void
}

export default function ReviewPanel(props: Props) {
  const { row: r, demo, close } = props
  const findings = r.findings || []
  return (
    <Sheet
      open
      onOpenChange={(open) => {
        if (!open) close()
      }}
    >
      <SheetContent className="w-full sm:max-w-2xl overflow-y-auto gap-5 p-5 sm:p-8">
        <div className="space-y-3 pr-6">
          <span className={'job ' + r.status}>{labels[r.status]}</span>
          <SheetTitle className="text-xl break-words">{reviewName(r)}</SheetTitle>
          <SheetDescription className="break-all">
            {r.repo} · #{r.pr} · {r.head.slice(0, 8)} ·{' '}
            {new Date(r.created * 1000).toLocaleString()}
          </SheetDescription>
          {!demo && (
            <a
              className="external"
              href={'https://github.com/' + r.repo + '/pull/' + r.pr}
              target="_blank"
              rel="noreferrer"
            >
              Open pull request <ArrowUpRight size={16} />
            </a>
          )}
        </div>
        {r.error && <p className="text-destructive text-sm break-words">{r.error}</p>}
        <div className="detail-numbers panel">
          <div>
            Score<b>{r.score == null ? '—' : r.score + '/10'}</b>
          </div>
          <div>
            Duration<b>{r.duration == null ? '—' : r.duration + 's'}</b>
          </div>
          <div>
            Attempt<b>{r.attempts}</b>
          </div>
        </div>
        {props.failed && <p role="alert">Could not save feedback. Please try again.</p>}
        <Tabs defaultValue="findings">
          <TabsList className="w-full mb-2">
            <TabsTrigger value="findings">Findings ({findings.length})</TabsTrigger>
            <TabsTrigger value="diff">Files changed</TabsTrigger>
            <TabsTrigger value="details">Run details</TabsTrigger>
          </TabsList>
          <TabsContent value="findings">
            {findings.map((_, i) => (
              <FindingCard key={i} {...props} idx={i} />
            ))}
            {!findings.length && (
              <p className="empty">
                {r.status === 'done'
                  ? 'No findings reported for this revision.'
                  : r.status === 'running' || r.status === 'queued'
                    ? 'Waiting for results. This view updates automatically.'
                    : 'No completed review for this commit.'}
              </p>
            )}
          </TabsContent>
          <TabsContent value="diff">
            <Files {...props} />
          </TabsContent>
          <TabsContent value="details">
            <dl className="details">
              {Object.entries({
                Models: r.models?.join(', '),
                Profile: r.profile,
                'Input tokens': r.tokens_in,
                'Output tokens': r.tokens_out,
                'Cache hits': r.cached,
                Index: r.index?.unavailable
                  ? 'Unavailable'
                  : r.index?.files != null
                    ? r.index.files + ' files, ' + (r.index.reused || 0) + ' reused'
                    : undefined,
                'Estimated cost':
                  r.estimated_usd != null ? '$' + r.estimated_usd.toFixed(5) : undefined,
              }).map(([k, v]) => (
                <div key={k}>
                  <dt>{k}</dt>
                  <dd>{v ?? '—'}</dd>
                </div>
              ))}
            </dl>
          </TabsContent>
        </Tabs>
      </SheetContent>
    </Sheet>
  )
}
function FindingCard({ row: r, idx, pending, vote }: Props & { idx: number }) {
  const f = r.findings![idx]
  return (
    <article className="finding panel">
      <div className="flex gap-2 items-center text-xs flex-wrap">
        <span className={'level ' + f.severity}>{f.severity}</span>
        <span className="capitalize">{f.reviewer || f.category}</span>
        <code className="text-muted-foreground break-all">
          {f.file}:{f.line}
        </code>
      </div>
      <h3>{f.title}</h3>
      {r.status === 'done' && (
        <div className="flex flex-wrap gap-1.5">
          {(
            [
              ['confirmed', 'Correct', Check],
              ['false_positive', 'False positive', Flag],
              ['dismissed', 'Dismiss', X],
              ['accepted', 'Helpful', Check],
            ] as const
          ).map(
            ([v, label, Icon]) =>
              (v !== 'accepted' || f.vote === v) && (
                <Button
                  type="button"
                  size="sm"
                  disabled={pending}
                  variant={f.vote === v ? 'default' : 'outline'}
                  aria-pressed={f.vote === v}
                  key={v}
                  onClick={() => vote(idx, f.vote === v ? 'unrated' : v)}
                >
                  <Icon />
                  {label}
                </Button>
              ),
          )}
        </div>
      )}
    </article>
  )
}
function Files(props: Props) {
  const { row, demo } = props
  const { data, isPending, error, refetch } = useQuery<Diff>({
    queryKey: ['diff', demo, row.id],
    queryFn: ({ signal }) =>
      demo ? demoDiff(row) : api('/api/reviews/' + row.id + '/diff', { signal }),
    gcTime: 0,
  })
  if (isPending)
    return (
      <p className="empty" role="status">
        Loading files…
      </p>
    )
  if (!data)
    return (
      <p className="empty">
        {error instanceof RequestFailed && error.status === 409 ? (
          'An exact diff is unavailable for this older revision. Open the pull request on GitHub.'
        ) : (
          <>
            Could not load changes.{' '}
            <button className="underline" onClick={() => refetch()}>
              Retry
            </button>
          </>
        )}
      </p>
    )
  return (
    <div>
      {data.truncated && (
        <p className="text-sm mb-3">This preview is limited. Open GitHub to see all changes.</p>
      )}
      {data.inferred_base && (
        <p className="text-sm mb-3">Older review shown against the current base branch.</p>
      )}
      {!data.files.length && <p className="empty">No changed files to display.</p>}
      {data.files.map((file) => {
        const notes = new Map<number, number[]>()
        row.findings?.forEach((f, i) => {
          if (f.file === file.path) notes.set(f.line, [...(notes.get(f.line) || []), i])
        })
        return (
          <section className="diff-file panel" key={file.path}>
            <h3>
              <FileCode2 size={16} />
              <code>{file.path}</code>
              <span>+{file.additions}</span>
              <span>−{file.deletions}</span>
            </h3>
            {!file.patch && <p className="empty">No text preview available for this file.</p>}
            {parsePatch(file.patch).map(({ text, kind, previous, current }, i) => (
              <div key={i}>
                <div className={'diff-line ' + kind}>
                  <span>{previous}</span>
                  <span>{current}</span>
                  <code>{text}</code>
                </div>
                {current != null &&
                  notes.get(current)?.map((idx) => <FindingCard {...props} key={idx} idx={idx} />)}
              </div>
            ))}
          </section>
        )
      })}
    </div>
  )
}
