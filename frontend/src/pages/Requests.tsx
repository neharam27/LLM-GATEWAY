import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { RequestFilters, RequestRecord } from '../api/types'
import { useAuth } from '../auth/AuthContext'
import { OutcomeBadge } from '../components/badges'
import { BoltIcon } from '../components/icons'
import { Badge, Button, EmptyState, ErrorState, Field, inputClass, Loading, Mono, PageHeader } from '../components/ui'
import { answeredBy } from '../lib/request'
import { formatCost, formatDateTime, formatMs, formatNumber } from '../lib/format'

const OUTCOMES = [
  ['success', 'Success'], ['error', 'Failed'], ['rate_limited', 'Rate limited'],
  ['budget_exceeded', 'Over budget'], ['bad_request', 'Bad request'], ['cancelled', 'Cancelled'],
] as const
const POLL_MS = 5000

/** Adds new rows without replacing the ones already shown, so polling never reshuffles what is on screen. */
export function mergeRequests(existing: RequestRecord[], incoming: RequestRecord[]): RequestRecord[] {
  const seen = new Set(existing.map(r => r.id))
  const fresh = incoming.filter(r => !seen.has(r.id))
  if (fresh.length === 0) return existing
  return [...existing, ...fresh].sort((a, b) => b.created_at - a.created_at)
}

export function Requests() {
  const { isAdmin } = useAuth()
  const [params, setParams] = useSearchParams()
  const filters: RequestFilters = {
    outcome: params.get('outcome') ?? undefined,
    tier: params.get('tier') ?? undefined,
    team_id: params.get('team') ?? undefined,
    served_by_fallback: params.get('fallback') ?? undefined,
  }
  const active = Object.values(filters).some(Boolean)
  const [live, setLive] = useState(true)

  const models = useQuery({ queryKey: ['models'], queryFn: api.models })
  const teams = useQuery({ queryKey: ['teams'], queryFn: api.teams, enabled: isAdmin })

  const set = (key: string, value: string) => {
    const next = new URLSearchParams(params)
    if (value) next.set(key, value); else next.delete(key)
    setParams(next, { replace: true })
  }

  return (
    <>
      <PageHeader title="Requests" subtitle="Every request, including the models it tried on the way."
        actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={live} onChange={e => setLive(e.target.checked)} className="h-4 w-4 accent-teal-700" />
            Live updates
          </label>
        } />

      <form className="mb-4 grid grid-cols-2 gap-3 sm:grid-cols-4 lg:grid-cols-5" onSubmit={e => e.preventDefault()} aria-label="Filters">
        <Field label="Outcome">
          <select className={inputClass} value={filters.outcome ?? ''} onChange={e => set('outcome', e.target.value)}>
            <option value="">All</option>
            {OUTCOMES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </Field>
        <Field label="Tier">
          <select className={inputClass} value={filters.tier ?? ''} onChange={e => set('tier', e.target.value)}>
            <option value="">All</option>
            {Object.keys(models.data ?? {}).map(t => <option key={t}>{t}</option>)}
          </select>
        </Field>
        {isAdmin && (
          <Field label="Team">
            <select className={inputClass} value={filters.team_id ?? ''} onChange={e => set('team', e.target.value)}>
              <option value="">All</option>
              {(teams.data ?? []).map(t => <option key={t.team_id}>{t.team_id}</option>)}
              {filters.team_id && !(teams.data ?? []).some(t => t.team_id === filters.team_id) && <option>{filters.team_id}</option>}
            </select>
          </Field>
        )}
        <Field label="Fallback">
          <select className={inputClass} value={filters.served_by_fallback ?? ''} onChange={e => set('fallback', e.target.value)}>
            <option value="">Any</option>
            <option value="true">Served by fallback</option>
            <option value="false">Served by primary</option>
          </select>
        </Field>
        <div className="flex items-end">
          <Button disabled={!active} onClick={() => setParams({}, { replace: true })}>Clear filters</Button>
        </div>
      </form>

      {/* Remounting on a filter change starts the list afresh. */}
      <Feed key={JSON.stringify(filters)} filters={filters} live={live} />
    </>
  )
}

function Feed({ filters, live }: { filters: RequestFilters; live: boolean }) {
  const navigate = useNavigate()
  const [items, setItems] = useState<RequestRecord[]>([])
  const [cursor, setCursor] = useState<number | null | undefined>(undefined) // undefined: nothing loaded yet
  const [more, setMore] = useState<{ loading: boolean; error: unknown }>({ loading: false, error: null })

  const head = useQuery({
    queryKey: ['requests-head', filters],
    queryFn: () => api.requests(filters, null, 50),
    refetchInterval: live ? POLL_MS : false,
    refetchOnWindowFocus: false,
  })

  useEffect(() => {
    if (!head.data) return
    setItems(prev => mergeRequests(prev, head.data.items))
    setCursor(prev => (prev === undefined ? head.data.next_cursor : prev))
  }, [head.data])

  const loadMore = useCallback(async () => {
    if (typeof cursor !== 'number') return
    setMore({ loading: true, error: null })
    try {
      const page = await api.requests(filters, cursor, 50)
      setItems(prev => mergeRequests(prev, page.items))
      setCursor(page.next_cursor)
      setMore({ loading: false, error: null })
    } catch (error) {
      setMore({ loading: false, error })
    }
  }, [cursor, filters])

  const rows = useMemo(() => items, [items])

  if (head.isLoading) return <Loading label="Loading requests" />
  if (head.error && rows.length === 0) return <ErrorState error={head.error} onRetry={() => head.refetch()} />
  if (rows.length === 0) {
    return <EmptyState title="No requests match">{Object.values(filters).some(Boolean) ? 'Try removing a filter.' : 'Send one from the Playground and it will appear here.'}</EmptyState>
  }

  return (
    <div className="space-y-3">
      {head.error && <ErrorState error={head.error} title="Could not refresh" onRetry={() => head.refetch()} />}
      <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
        <table className="w-full min-w-[44rem] text-left text-sm">
          <caption className="sr-only">Requests, newest first</caption>
          <thead className="border-b border-slate-200 text-xs text-slate-600 dark:border-slate-800 dark:text-slate-400">
            <tr>
              {['Time', 'Outcome', 'Tier', 'Served by', 'Team', 'Latency', 'Tokens', 'Cost'].map(h => (
                <th key={h} scope="col" className={`px-3 py-2 font-medium ${['Latency', 'Tokens', 'Cost'].includes(h) ? 'text-right' : ''}`}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {rows.map(r => (
              <tr key={r.id} onClick={() => navigate(`/requests/${r.id}`)} className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-800/50">
                <td className="whitespace-nowrap px-3 py-2">
                  <Link to={`/requests/${r.id}`} className="tabular text-accent-700 underline dark:text-accent-500" onClick={e => e.stopPropagation()}>{formatDateTime(r.created_at)}</Link>
                </td>
                <td className="px-3 py-2"><OutcomeBadge outcome={r.outcome} /></td>
                <td className="px-3 py-2">{r.tier}</td>
                <td className="px-3 py-2">
                  {answeredBy(r) ? <span className="flex flex-wrap items-center gap-1.5"><Mono>{r.model}</Mono>
                    {r.served_by_fallback && <Badge tone="info" icon={<BoltIcon width={12} height={12} />}>Fallback</Badge>}</span>
                    : <span className="text-slate-600 dark:text-slate-400">{r.outcome === 'error' && r.attempts.length ? 'No model answered' : 'Rejected first'}</span>}
                </td>
                <td className="px-3 py-2">{r.team_id}</td>
                <td className="tabular px-3 py-2 text-right">{formatMs(r.latency_ms)}</td>
                <td className="tabular px-3 py-2 text-right">{r.input_tokens !== null ? `${formatNumber(r.input_tokens)} / ${formatNumber(r.output_tokens)}` : '–'}{r.tokens_estimated ? '*' : ''}</td>
                <td className="tabular px-3 py-2 text-right">{formatCost(r.cost_usd)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-slate-600 dark:text-slate-400">
        <span>{rows.length} loaded{rows.some(r => r.tokens_estimated) ? ' · * token counts are estimated' : ''}</span>
        {more.error ? <ErrorState error={more.error} title="Could not load more" onRetry={() => void loadMore()} /> : typeof cursor === 'number'
          ? <Button onClick={() => void loadMore()} disabled={more.loading}>{more.loading ? 'Loading…' : 'Load more'}</Button>
          : <span>That is everything.</span>}
      </div>
    </div>
  )
}
