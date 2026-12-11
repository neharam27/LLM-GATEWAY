import { Bar, BarChart, CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import type { Stats } from '../../api/types'
import { formatClock, formatMs } from '../../lib/format'
import { Card } from '../../components/ui'

const COLORS = {
  primary: '#059669',
  fallback: '#2563eb',
  failed: '#e11d48',
  limited: '#d97706',
  other: '#64748b',
}

function axisTime(stats: Stats) {
  return (ts: number) => stats.bucket_seconds >= 3600
    ? new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit' })
    : formatClock(ts, false)
}

/** The numbers behind a chart, for screen readers. Empty buckets are left out. */
function DataTable({ caption, headers, rows }: { caption: string; headers: string[]; rows: (string | number)[][] }) {
  if (rows.length === 0) return null
  return (
    <table className="sr-only">
      <caption>{caption}</caption>
      <thead><tr>{headers.map(h => <th key={h} scope="col">{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => (j === 0 ? <th key={j} scope="row">{c}</th> : <td key={j}>{c}</td>))}</tr>)}</tbody>
    </table>
  )
}

export function TrafficChart({ stats }: { stats: Stats }) {
  const data = stats.series.map(p => {
    const fallback = Math.min(p.fallbacks, p.successes)
    const rest = p.requests - p.successes - p.errors - p.rate_limited
    return { timestamp: p.timestamp, primary: p.successes - fallback, fallback, failed: p.errors, limited: p.rate_limited, other: Math.max(0, rest) }
  })
  const total = stats.totals.requests
  return (
    <Card title="Traffic by outcome">
      <div role="img" aria-label={`Bar chart of ${total} requests over the last ${stats.window}, split into served, served by fallback, failed, rate limited and other.`}
        className="h-64 text-slate-600 dark:text-slate-400">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={data} margin={{ top: 4, right: 4, bottom: 0, left: -16 }}>
            <CartesianGrid stroke="currentColor" strokeOpacity={0.15} vertical={false} />
            <XAxis dataKey="timestamp" tickFormatter={axisTime(stats)} tick={{ fill: 'currentColor', fontSize: 11 }} stroke="currentColor" strokeOpacity={0.4} minTickGap={32} />
            <YAxis allowDecimals={false} tick={{ fill: 'currentColor', fontSize: 11 }} stroke="currentColor" strokeOpacity={0.4} />
            <Tooltip labelFormatter={v => new Date(Number(v) * 1000).toLocaleString()} cursor={{ fill: 'currentColor', fillOpacity: 0.08 }}
              contentStyle={{ background: 'var(--tooltip-bg, #fff)', color: '#0f172a', borderRadius: 6, fontSize: 12 }} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Bar dataKey="primary" name="Served" stackId="a" fill={COLORS.primary} isAnimationActive={false} />
            <Bar dataKey="fallback" name="Served by fallback" stackId="a" fill={COLORS.fallback} isAnimationActive={false} />
            <Bar dataKey="failed" name="Failed" stackId="a" fill={COLORS.failed} isAnimationActive={false} />
            <Bar dataKey="limited" name="Rate limited" stackId="a" fill={COLORS.limited} isAnimationActive={false} />
            <Bar dataKey="other" name="Other" stackId="a" fill={COLORS.other} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <DataTable caption="Requests per time bucket, by outcome"
        headers={['Time', 'Served', 'Served by fallback', 'Failed', 'Rate limited', 'Other']}
        rows={data.filter(d => d.primary + d.fallback + d.failed + d.limited + d.other > 0)
          .map(d => [new Date(d.timestamp * 1000).toLocaleString(), d.primary, d.fallback, d.failed, d.limited, d.other])} />
    </Card>
  )
}

export function LatencyChart({ stats }: { stats: Stats }) {
  const data = stats.series.map(p => ({ timestamp: p.timestamp, latency: p.avg_latency_ms }))
  const any = data.some(d => d.latency !== null)
  return (
    <Card title="Average latency">
      <div role="img" aria-label={any ? `Line chart of average latency over the last ${stats.window}.` : 'No successful requests in this window.'}
        className="h-64 text-slate-600 dark:text-slate-400">
        {any ? (
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: -8 }}>
              <CartesianGrid stroke="currentColor" strokeOpacity={0.15} vertical={false} />
              <XAxis dataKey="timestamp" tickFormatter={axisTime(stats)} tick={{ fill: 'currentColor', fontSize: 11 }} stroke="currentColor" strokeOpacity={0.4} minTickGap={32} />
              <YAxis tickFormatter={v => formatMs(Number(v))} tick={{ fill: 'currentColor', fontSize: 11 }} stroke="currentColor" strokeOpacity={0.4} width={56} />
              <Tooltip labelFormatter={v => new Date(Number(v) * 1000).toLocaleString()} formatter={v => [formatMs(Number(v)), 'Average']}
                contentStyle={{ borderRadius: 6, fontSize: 12, color: '#0f172a' }} />
              {/* Buckets with no successful request are null: a gap, not a zero. */}
              <Line dataKey="latency" stroke="#0d9488" strokeWidth={2} dot={{ r: 2 }} connectNulls={false} isAnimationActive={false} />
            </LineChart>
          </ResponsiveContainer>
        ) : <p className="grid h-full place-items-center text-sm">No successful requests in this window yet.</p>}
      </div>
      <DataTable caption="Average latency per time bucket" headers={['Time', 'Average latency']}
        rows={data.filter(d => d.latency !== null).map(d => [new Date(d.timestamp * 1000).toLocaleString(), formatMs(d.latency)])} />
    </Card>
  )
}
