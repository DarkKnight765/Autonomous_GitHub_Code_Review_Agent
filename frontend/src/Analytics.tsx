import { useState } from 'react'
import {
  Area,
  AreaChart,
  CartesianGrid,
  Cell,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts'
import { CircleAlert, Cpu, GitPullRequest, Star, TriangleAlert } from 'lucide-react'
import { summary, type Review } from './reviews'

export default function Analytics({ rows, expanded }: { rows: Review[]; expanded: boolean }) {
  const [range, select] = useState('all')
  const recent =
    range === 'all'
      ? rows
      : rows.filter((r) => r.created >= Date.now() / 1000 - Number(range) * 86400)
  const { done, findings, average, correct, wrong, tokens } = summary(recent)
  const rated = correct + wrong
  const trend = done
    .filter((r) => r.score != null)
    .slice(0, expanded ? 100 : 15)
    .reverse()
    .map((r) => ({ pr: '#' + r.pr, score: r.score, head: r.head.slice(0, 7) }))
  const counts = { high: 0, medium: 0, low: 0 }
  for (const finding of findings) counts[finding.severity]++
  const severities = (['high', 'medium', 'low'] as const).map((s, i) => ({
    name: s,
    value: counts[s],
    color: ['var(--red)', 'var(--amber)', 'var(--blue)'][i],
  }))
  const metrics = [
    ['Reviewed commits', done.length, GitPullRequest, 'var(--mint)'],
    ['Findings', findings.length, CircleAlert, 'var(--amber)'],
    ['Average score', average?.toFixed(1) ?? '—', Star, 'var(--blue)'],
    expanded
      ? ([
          'Model tokens',
          new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 }).format(tokens),
          Cpu,
          'var(--purple)',
          tokens.toLocaleString(),
        ] as const)
      : (['High-severity issues', counts.high, TriangleAlert, 'var(--red)'] as const),
  ] as const
  return (
    <>
      <div className="time-range">
        <select
          aria-label="Time range for metrics"
          value={range}
          onChange={(e) => select(e.target.value)}
        >
          <option value="all">All loaded reviews</option>
          <option value="7">Last 7 days</option>
          <option value="30">Last 30 days</option>
        </select>
      </div>
      <section aria-label="Review metrics" className="metrics">
        {metrics.map(([title, value, Icon, color, tooltip], i) => (
          <article className="panel" key={title}>
            <div>
              {title}
              <Icon size={18} color={color} />
            </div>
            <b title={tooltip}>
              {value}
              {i === 2 && average != null && <small> / 10</small>}
            </b>
          </article>
        ))}
      </section>
      <div className="chart-grid">
        <section className="panel chart">
          <h2>Review scores</h2>
          <p>Last {trend.length} scored commits · oldest first</p>
          {trend.length ? (
            <div className="chart-space">
              <ResponsiveContainer width="100%" height="100%" minWidth={0}>
                <AreaChart data={trend} margin={{ left: -23, right: 18, bottom: 0, top: 12 }}>
                  <defs>
                    <linearGradient id="grade" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="var(--mint)" stopOpacity=".3" />
                      <stop offset="100%" stopColor="var(--mint)" stopOpacity=".01" />
                    </linearGradient>
                  </defs>
                  <CartesianGrid vertical={false} stroke="var(--line)" strokeDasharray="3 4" />
                  <XAxis
                    dataKey="pr"
                    axisLine={false}
                    tickLine={false}
                    tickMargin={10}
                    tick={{ fontSize: 11, fill: 'var(--sub)' }}
                    minTickGap={22}
                  />
                  <YAxis
                    domain={[0, 10]}
                    ticks={[0, 2, 4, 6, 8, 10]}
                    axisLine={false}
                    tickLine={false}
                    tick={{ fontSize: 11, fill: 'var(--sub)' }}
                  />
                  <Tooltip
                    content={({ active, payload }) => {
                      const item = payload?.[0]?.payload
                      return active && item ? (
                        <div className="chart-tip">
                          {item.pr} · {item.head}
                          <br />
                          {item.score} / 10
                        </div>
                      ) : null
                    }}
                  />
                  <Area
                    type="linear"
                    dataKey="score"
                    stroke="var(--mint)"
                    strokeWidth={2.3}
                    dot={{ r: trend.length > 22 ? 0 : 3, strokeWidth: 1, fill: 'var(--panel)' }}
                    fill="url(#grade)"
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="empty">No scores in this period.</div>
          )}
        </section>
        <section className="panel chart">
          <h2>Finding severity</h2>
          <p>Across completed reviews</p>
          {findings.length ? (
            <div className="severity-body">
              <div className="donut">
                <PieChart width={146} height={146}>
                  <Pie
                    data={severities.filter((s) => s.value)}
                    dataKey="value"
                    innerRadius={53}
                    outerRadius={69}
                    stroke="none"
                    paddingAngle={3}
                    startAngle={90}
                    endAngle={-270}
                    cornerRadius={3}
                    isAnimationActive={false}
                  >
                    {severities
                      .filter((s) => s.value)
                      .map((s) => (
                        <Cell key={s.name} fill={s.color} />
                      ))}
                  </Pie>
                </PieChart>
                <strong>
                  {findings.length}
                  <small>Findings</small>
                </strong>
              </div>
              <div className="legend">
                {severities.map((s) => (
                  <div key={s.name}>
                    <i className={s.name} />
                    {s.name}
                    <strong>{s.value}</strong>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="empty">No findings in this period.</div>
          )}
        </section>
      </div>
      {expanded && (
        <>
          <div className="chart-grid extra">
            <section className="panel">
              <h2>Finding feedback</h2>
              <b>{rated ? ((100 * wrong) / rated).toFixed(1) + '%' : '—'}</b>
              <p>False positives among {rated} rated findings</p>
              <p>
                {correct} correct · {wrong} false positives · {findings.length - rated} without a
                verdict
              </p>
              <p>Only explicit ratings count. Dismissals and missed defects are excluded.</p>
            </section>
            <section className="panel">
              <h2>Model usage</h2>
              <b>{tokens.toLocaleString()}</b>
              <p>Tokens across completed reviews</p>
              <p>{done.reduce((n, r) => n + (r.cached || 0), 0)} cached responses</p>
              <p>Usage covers the latest attempt for each commit.</p>
            </section>
          </div>
          <p className="text-muted-foreground text-sm">
            Metrics use the latest 100 jobs loaded across repositories, filtered to this repository
            and time range. Scores reflect finding severity.
          </p>
        </>
      )}
    </>
  )
}
