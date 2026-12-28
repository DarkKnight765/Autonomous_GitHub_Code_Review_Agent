import { lazy, Suspense, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowUpRight,
  BookOpen,
  ChartNoAxesCombined,
  Check,
  ChevronRight,
  GitPullRequest,
  LayoutGrid,
  LoaderCircle,
  LogOut,
  Menu,
  RefreshCw,
  Search,
  Settings2,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { MarkGithubIcon, RepoIcon } from '@primer/octicons-react'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { Badge } from '@/components/ui/badge'
import { Sheet, SheetContent, SheetTitle } from '@/components/ui/sheet'
import { api, docs, Logo, ThemeButton, RequestFailed } from './shared'
import {
  ago,
  labels,
  reviewName,
  type History,
  type Review,
  type Rules,
  type Vote,
} from './reviews'
import { demoHistory } from './demo'
import ReviewPanel from './ReviewPanel'
import './workspace.css'

const Analytics = lazy(() => import('./Analytics'))
const pages = [
  ['', 'Overview', LayoutGrid],
  ['reviews', 'Reviews', GitPullRequest],
  ['analytics', 'Analytics', ChartNoAxesCombined],
  ['settings', 'Repository rules', SlidersHorizontal],
] as const
const active = (row: Review) => ['queued', 'running'].includes(row.status)
type Change =
  | { kind: 'vote'; job: string; idx: number; vote: Vote }
  | { kind: 'rules'; repo: string; rules: Rules }
function applyChange(data: History, change: Change): History {
  if (change.kind === 'rules')
    return { ...data, rules: { ...data.rules, [change.repo]: change.rules } }
  return {
    ...data,
    rows: data.rows.map((r) =>
      r.id === change.job
        ? {
            ...r,
            findings: r.findings?.map((f, i) =>
              i === change.idx ? { ...f, vote: change.vote } : f,
            ),
          }
        : r,
    ),
  }
}
export default function Workspace({ demo, route }: { demo: boolean; route: string }) {
  const root = demo ? '#demo' : '#dashboard'
  const page = pages.find((p) => p[0] === route.split('/')[1]) || pages[0]
  const [selected, choose] = useState('')
  const [detail, inspect] = useState('')
  const [mobile, showMenu] = useState(false)
  const cache = useQueryClient()
  const key = [root, 'reviews']
  const history = useQuery<History>({
    queryKey: key,
    queryFn: ({ signal }) => (demo ? demoHistory() : api('/api/reviews', { signal })),
    staleTime: demo ? Infinity : 0,
    gcTime: demo ? 300000 : 0,
    refetchInterval: (q) => (demo ? false : q.state.data?.rows.some(active) ? 5000 : 30000),
  })
  const change = useMutation({
    mutationFn: async (update: Change) => {
      if (demo) return update
      const rule = update.kind === 'rules'
      await api(
        rule ? '/api/rules/' + update.repo : '/api/reviews/' + update.job + '/' + update.idx,
        {
          method: 'PUT',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(rule ? update.rules : { vote: update.vote }),
        },
      )
      return update
    },
    onSuccess: async (update) => {
      await cache.cancelQueries({ queryKey: key })
      cache.setQueryData<History>(key, (d) => (d ? applyChange(d, update) : d))
    },
    onError: () => {
      if (!demo) void history.refetch()
    },
  })
  const { data, error } = history
  if (error instanceof RequestFailed && [401, 403, 503].includes(error.status)) {
    return (
      <div className="center-screen flex-col">
        <Logo />
        <p>Sign in as the GitHub App owner to open this workspace.</p>
        <Button asChild>
          <a href={error.status === 503 ? docs : '/auth/login'}>
            {error.status === 503 ? 'Setup guide' : 'Sign in with GitHub'}
          </a>
        </Button>
        <a href="#demo">Explore demo instead</a>
      </div>
    )
  }
  if (!data)
    return (
      <div className="center-screen" role="status">
        {error ? (
          <>
            <p>Could not load reviews.</p>
            <Button onClick={() => history.refetch()}>Retry</Button>
            <a href="#">Home</a>
          </>
        ) : (
          <>
            <LoaderCircle className="animate-spin" />
            Loading reviews
          </>
        )}
      </div>
    )
  const repos = Object.keys(data.rules)
  const repo = repos.includes(selected) ? selected : repos[0]
  const rows = data.rows.filter((r) => r.repo === repo)
  const show = rows.find((r) => r.id === detail)
  const nav = (
    <div className="nav-content">
      <Logo />
      <label className="repo-picker">
        <RepoIcon />
        <select
          value={repo}
          aria-label="Repository"
          title={repo}
          onChange={(e) => {
            choose(e.target.value)
            inspect('')
            showMenu(false)
            change.reset()
          }}
        >
          {repos.map((r) => (
            <option key={r}>{r}</option>
          ))}
        </select>
      </label>
      <div className="group-label">Workspace</div>
      <nav aria-label="Workspace">
        {pages.map(([slug, title, Icon]) => (
          <a
            key={slug}
            href={root + (slug ? '/' + slug : '')}
            aria-current={slug === page[0] ? 'page' : undefined}
            onClick={() => {
              showMenu(false)
              inspect('')
              change.reset()
            }}
          >
            <Icon />
            {title}
          </a>
        ))}
      </nav>
      <div className="mt-auto">
        <a className="side-link" href={docs} target="_blank" rel="noreferrer">
          <BookOpen />
          Documentation
          <ArrowUpRight className="ml-auto" />
        </a>
        {data.install && (
          <a className="side-link" href={data.install} target="_blank" rel="noreferrer">
            <Settings2 />
            GitHub installation
            <ArrowUpRight className="ml-auto" />
          </a>
        )}
        <div className="account">
          <MarkGithubIcon size={22} />
          <div className="min-w-0">
            <strong>{demo ? 'Demo workspace' : 'Owner workspace'}</strong>
            <p className="truncate" title={data.model}>
              {data.model}
            </p>
          </div>
          {demo ? (
            <a href="#" aria-label="Exit demo">
              <LogOut />
            </a>
          ) : (
            <form method="post" action="/auth/logout">
              <button aria-label="Sign out" title="Sign out">
                <LogOut />
              </button>
            </form>
          )}
        </div>
      </div>
    </div>
  )
  return (
    <div className="workspace">
      <aside className="sidebar">{nav}</aside>
      <Sheet open={mobile} onOpenChange={showMenu}>
        <SheetContent side="left" className="w-72 p-0" aria-describedby={undefined}>
          <SheetTitle className="sr-only">Workspace navigation</SheetTitle>
          {nav}
        </SheetContent>
      </Sheet>
      <div className="min-w-0">
        <header className="dash-header">
          <Button
            className="lg:hidden"
            variant="ghost"
            size="icon"
            aria-label="Open navigation"
            onClick={() => showMenu(true)}
          >
            <Menu />
          </Button>
          <div className="flex min-w-0 items-center gap-2">
            <RepoIcon />
            <span className="truncate">{repo || 'Workspace'}</span>
          </div>
          <div className="ml-auto flex shrink-0 items-center gap-2">
            {demo ? (
              <>
                <Badge variant="outline" className="demo-tag">
                  Sample data
                </Badge>
                <a className="exit-demo" href="#">
                  <ArrowLeft size={15} />
                  Exit demo
                </a>
              </>
            ) : (
              <>
                <span
                  className="live"
                  title="Checks every 5 seconds during active reviews and every 30 seconds when idle"
                >
                  {error ? 'Offline' : rows.some(active) ? 'Review in progress' : 'Auto-refresh on'}
                </span>
                <Button
                  variant="ghost"
                  size="icon"
                  aria-label="Refresh reviews"
                  title="Refresh reviews"
                  onClick={() => history.refetch()}
                >
                  <RefreshCw className={history.isFetching ? 'animate-spin' : ''} />
                </Button>
              </>
            )}
            <ThemeButton />
          </div>
        </header>
        <main className="dash-body">
          <h1>{page[1]}</h1>
          {error && <p role="alert">Refresh failed. Showing the last available history.</p>}
          {!repo ? (
            <p>
              No repositories configured. <a href={docs}>Open setup guide</a>
            </p>
          ) : (
            <>
              {(page[0] === '' || page[0] === 'analytics') && (
                <Suspense fallback={<div className="panel p-8">Loading charts…</div>}>
                  <Analytics key={repo} rows={rows} expanded={page[0] === 'analytics'} />
                </Suspense>
              )}
              {(page[0] === '' || page[0] === 'reviews') && (
                <HistoryTable
                  key={repo + page[0]}
                  rows={rows}
                  root={root}
                  all={page[0] === 'reviews'}
                  inspect={(id) => {
                    change.reset()
                    inspect(id)
                  }}
                />
              )}
              {page[0] === 'settings' && (
                <Policy
                  key={repo}
                  demo={demo}
                  repo={repo}
                  saved={data.rules[repo]}
                  submit={(rules) => change.mutateAsync({ kind: 'rules', repo, rules })}
                />
              )}
            </>
          )}
        </main>
      </div>
      {show && (
        <ReviewPanel
          row={show}
          demo={demo}
          close={() => inspect('')}
          pending={change.isPending}
          failed={change.isError}
          vote={(idx, vote) => change.mutate({ kind: 'vote', job: show.id, idx, vote })}
        />
      )}
    </div>
  )
}

function HistoryTable({
  rows,
  root,
  all,
  inspect,
}: {
  rows: Review[]
  root: string
  all: boolean
  inspect: (id: string) => void
}) {
  const [filter, setFilter] = useState('')
  const [search, searchFor] = useState('')
  const visible = all
    ? rows.filter(
        (r) =>
          (!filter || r.status === filter) &&
          [r.title, '#' + r.pr, r.head, ...(r.findings || []).map((f) => f.title)]
            .join(' ')
            .toLowerCase()
            .includes(search.toLowerCase().trim()),
      )
    : rows.slice(0, 5)
  return (
    <section className="panel history">
      <div className="panel-title">
        {all ? (
          <>
            <label className="search">
              <Search size={16} />
              <Input
                placeholder="Search PRs, commits or findings"
                aria-label="Search reviews"
                value={search}
                onChange={(e) => searchFor(e.target.value)}
              />
            </label>
            <select
              aria-label="Filter by status"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            >
              <option value="">All statuses</option>
              {Object.entries(labels).map(([value, label]) => (
                <option value={value} key={value}>
                  {label}
                </option>
              ))}
            </select>
          </>
        ) : (
          <>
            <h2>Recent reviews</h2>
            <a href={root + '/reviews'}>
              View all <ChevronRight size={15} />
            </a>
          </>
        )}
      </div>
      <div className="review-row headings">
        <span>Pull request</span>
        <span>Status</span>
        <span>Findings</span>
        <span>Score</span>
        <span>Time</span>
      </div>
      {visible.map((r) => (
        <button className="review-row" key={r.id} onClick={() => inspect(r.id)}>
          <span className="flex gap-3 items-center min-w-0">
            <GitPullRequest size={17} className="shrink-0 text-muted-foreground" />
            <span className="min-w-0">
              <strong className="truncate block">{reviewName(r)}</strong>
              <small>
                #{r.pr} · {r.head.slice(0, 8)}
              </small>
            </span>
          </span>
          <span>
            <span className={'job ' + r.status}>{labels[r.status]}</span>
          </span>
          <span>{r.status === 'done' ? r.findings?.length || 0 : '—'}</span>
          <span className="score">
            {r.score ?? '—'}
            {r.score != null && <small>/10</small>}
          </span>
          <span title={new Date(r.created * 1000).toLocaleString()}>{ago(r.created)}</span>
          <ChevronRight size={15} />
        </button>
      ))}
      {!visible.length && (
        <p className="empty">
          {rows.length
            ? 'No matching reviews. Try another search or status.'
            : 'No reviews yet. Open a pull request in this repository to start.'}
        </p>
      )}
    </section>
  )
}

function Policy({
  demo,
  repo,
  saved,
  submit,
}: {
  demo: boolean
  repo: string
  saved: Partial<Rules>
  submit: (r: Rules) => Promise<unknown>
}) {
  const [rules, edit] = useState<Rules>({
    min_severity: 'low',
    guidance: '',
    include_suggestions: false,
    ...saved,
  })
  const [status, setStatus] = useState('')
  function update(fields: Partial<Rules>) {
    setStatus('')
    edit({ ...rules, ...fields })
  }
  return (
    <form
      className="panel policy"
      onSubmit={async (e) => {
        e.preventDefault()
        setStatus('Saving')
        try {
          await submit(rules)
          setStatus('Saved')
        } catch {
          setStatus('Failed')
        }
      }}
    >
      <h2>{repo}</h2>
      <p>
        {demo
          ? 'Changes apply only to this demo and reset on reload.'
          : 'These rules apply to future reviews of this repository.'}
      </p>
      <fieldset disabled={status === 'Saving'}>
        <label>
          Minimum severity
          <select
            value={rules.min_severity}
            onChange={(e) => update({ min_severity: e.target.value as Rules['min_severity'] })}
          >
            <option value="low">Low and above</option>
            <option value="medium">Medium and above</option>
            <option value="high">High only</option>
          </select>
        </label>
        <label className="toggle">
          Include optional suggestions
          <Switch
            checked={rules.include_suggestions}
            onCheckedChange={(checked) => update({ include_suggestions: checked })}
          />
        </label>
        <label>
          Review guidance
          <Textarea
            value={rules.guidance}
            maxLength={600}
            placeholder="Prioritize changes to public APIs…"
            onChange={(e) => update({ guidance: e.target.value })}
          />
        </label>
        <small>{rules.guidance.length} / 600</small>
        <div className="flex gap-4 items-center">
          <Button type="submit">{status === 'Saving' ? 'Saving…' : 'Save rules'}</Button>
          <span className="flex items-center gap-1 text-sm" role="status">
            {status === 'Saved' ? (
              <>
                <Check size={16} />
                Rules saved
              </>
            ) : status === 'Failed' ? (
              <>
                <X size={16} />
                Could not save rules. Try again.
              </>
            ) : (
              ''
            )}
          </span>
        </div>
      </fieldset>
    </form>
  )
}
