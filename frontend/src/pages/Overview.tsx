import { useCallback, useState } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { StatsWindow } from '../api/types'
import { OutcomeBadge } from '../components/badges'
import { Badge, Card, EmptyState, ErrorState, Loading, Mono, PageHeader } from '../components/ui'
import { BoltIcon } from '../components/icons'
import { answeredBy } from '../lib/request'
import { costHint, formatAgo, formatClock, formatCost, formatMs, formatNumber, formatPercent } from '../lib/format'
import { useNow } from '../lib/useNow'
import { LatencyChart, TrafficChart } from './overview/Charts'
import { DemoPanel } from './overview/DemoPanel'
import { ProviderCards } from './overview/ProviderCards'

const WINDOWS: StatsWindow[] = ['15m', '1h', '24h', '7d']
const SLOW_POLL = 5000
const FAST_POLL = 2000

function Tile({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-4 py-3 dark:border-slate-800 dark:bg-slate-900">
      <dt className="text-xs font-medium text-slate-600 dark:text-slate-400">{label}</dt>
      <dd className="tabular mt-1 text-2xl font-semibold tracking-tight">{value}</dd>
      {hint && <dd className="mt-0.5 text-xs text-slate-600 dark:text-slate-400">{hint}</dd>}
    </div>
  )
}

export function Overview() {
  const [window, setWindow] = useState<StatsWindow>('1h')
  const [trafficRunning, setTrafficRunning] = useState(false)
  const onTrafficRunning = useCallback((r: boolean) => setTrafficRunning(r), [])

  // Poll faster while something is changing. React Query pauses polling in a hidden tab.
  const providers = useQuery({
    queryKey: ['providers'], queryFn: api.providers,
    refetchInterval: q => {
      const d = q.state.data
      const busy = trafficRunning || d?.targets.some(t => t.circuit !== 'closed' || t.simulated_outage_ends_in_seconds !== null)
      return busy ? FAST_POLL : SLOW_POLL
    },
  })
  const interval = trafficRunning || providers.data?.targets.some(t => t.circuit !== 'closed') ? FAST_POLL : SLOW_POLL
  const stats = useQuery({ queryKey: ['stats', window], queryFn: () => api.stats(window), refetchInterval: interval, placeholderData: prev => prev })
  const recent = useQuery({ queryKey: ['requests-recent'], queryFn: () => api.requests({}, null, 8), refetchInterval: interval })

  const counting = !!providers.data?.targets.some(t => t.retry_in_seconds !== null || t.simulated_outage_ends_in_seconds !== null)
  const now = useNow(counting, 500)

  const t = stats.data?.totals
  const answered = t ? t.successes : 0
  const successRate = t && t.requests > 0 ? t.successes / t.requests : null

  return (
    <>
      <PageHeader title="Overview" subtitle="Traffic, provider health and failover, refreshed automatically."
        actions={
          <div role="group" aria-label="Time window" className="inline-flex rounded-md ring-1 ring-inset ring-slate-300 dark:ring-slate-600">
            {WINDOWS.map(w => (
              <button key={w} type="button" aria-pressed={w === window} onClick={() => setWindow(w)}
                className={`px-3 py-1.5 text-sm font-medium first:rounded-l-md last:rounded-r-md ${w === window ? 'bg-accent-700 text-white' : 'bg-white hover:bg-slate-50 dark:bg-slate-800 dark:hover:bg-slate-700'}`}>
                {w}
              </button>
            ))}
          </div>
        } />

      <div className="space-y-5">
        {stats.isLoading ? <Loading label="Loading stats" /> : stats.error && !stats.data ? (
          <ErrorState error={stats.error} onRetry={() => stats.refetch()} />
        ) : stats.data && t && (
          <>
            <dl className="grid grid-cols-2 gap-3 lg:grid-cols-5">
              <Tile label="Requests" value={formatNumber(t.requests)} hint={`${formatNumber(t.input_tokens + t.output_tokens)} tokens`} />
              <Tile label="Success rate" value={formatPercent(successRate)} hint={t.requests ? `${t.successes} of ${t.requests}` : 'No traffic yet'} />
              <Tile label="p95 latency" value={formatMs(t.p95_latency_ms)} hint={t.p50_latency_ms !== null ? `median ${formatMs(t.p50_latency_ms)}` : 'No successful requests'} />
              <Tile label="Cost" value={formatCost(t.cost_usd)} hint={costHint(t.cost_usd, answered, stats.data.estimated_savings)} />
              <Tile label="Served by fallback" value={formatNumber(t.fallbacks)} hint={t.successes ? `${formatPercent(t.fallbacks / t.successes)} of answers` : undefined} />
            </dl>
            {t.requests === 0 && (
              <EmptyState title="No requests in this window">Send some from the Playground, or use the test traffic button below.</EmptyState>
            )}
            <div className="grid gap-4 lg:grid-cols-2">
              <TrafficChart stats={stats.data} />
              <LatencyChart stats={stats.data} />
            </div>
          </>
        )}

        {providers.isLoading ? <Loading label="Checking providers" /> : providers.error && !providers.data ? (
          <ErrorState error={providers.error} onRetry={() => providers.refetch()} />
        ) : providers.data && (
          <>
            <ProviderCards data={providers.data} fetchedAt={providers.dataUpdatedAt} now={now || Date.now()} />
            <DemoPanel providers={providers.data} fetchedAt={providers.dataUpdatedAt} now={now || Date.now()} onTrafficRunning={onTrafficRunning} />
          </>
        )}

        <Card title="Latest requests" action={<Link to="/requests" className="text-sm text-accent-700 underline dark:text-accent-500">See all</Link>}>
          {recent.isLoading ? <Loading /> : recent.error && !recent.data ? <ErrorState error={recent.error} onRetry={() => recent.refetch()} /> :
            recent.data?.items.length === 0 ? <p className="text-sm text-slate-600 dark:text-slate-400">Nothing yet.</p> : (
              <ul className="divide-y divide-slate-200 dark:divide-slate-800">
                {recent.data?.items.map(r => (
                  <li key={r.id}>
                    <Link to={`/requests/${r.id}`} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm hover:bg-slate-50 dark:hover:bg-slate-800/50">
                      <span className="tabular w-20 text-slate-600 dark:text-slate-400" title={formatAgo(r.created_at)}>{formatClock(r.created_at)}</span>
                      <OutcomeBadge outcome={r.outcome} />
                      <Mono>{answeredBy(r) ?? '–'}</Mono>
                      {r.served_by_fallback && <Badge tone="info" icon={<BoltIcon width={12} height={12} />}>Fallback</Badge>}
                      <span className="text-slate-600 dark:text-slate-400">{r.tier} · {r.team_id}</span>
                      <span className="tabular ml-auto">{formatMs(r.latency_ms)}</span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
        </Card>
      </div>
    </>
  )
}
