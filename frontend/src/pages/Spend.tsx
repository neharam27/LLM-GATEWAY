import { useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api } from '../api/client'
import type { StatsCounts, StatsWindow } from '../api/types'
import { Card, EmptyState, ErrorState, Loading, Mono, PageHeader, Tile } from '../components/ui'
import { formatCost, formatNumber } from '../lib/format'

const PERIODS: { window: StatsWindow; label: string; spent: string }[] = [
  { window: 'today', label: 'Today', spent: 'Spent today' },
  { window: '7d', label: '7 days', spent: 'Spent, last 7 days' },
  { window: '30d', label: '30 days', spent: 'Spent, last 30 days' },
]

type Row = StatsCounts & { reference_cost_usd?: number }

/** Dearest first. Local models cost nothing, so ties are broken by what the tokens would have cost. */
const byCost = (a: Row, b: Row) => b.cost_usd - a.cost_usd || (b.reference_cost_usd ?? 0) - (a.reference_cost_usd ?? 0)

function Breakdown<T extends Row>({ caption, name, rows, label, count, reference }: {
  caption: string; name: string; rows: T[]; label: (row: T) => ReactNode
  count: { title: string; value: (row: T) => number }; reference: string
}) {
  const number = 'tabular px-1.5 py-2 text-right sm:px-3'
  return (
    <div className="-mx-4 -my-4 overflow-x-auto" tabIndex={0} role="region" aria-label={caption}>
      <table className="w-full text-xs sm:text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead className="border-b border-slate-200 text-xs text-slate-600 dark:border-slate-800 dark:text-slate-400">
          <tr>
            <th scope="col" className="px-3 py-2 text-left font-medium sm:px-4">{name}</th>
            <th scope="col" className="px-1.5 py-2 text-right font-medium sm:px-3">{count.title}</th>
            <th scope="col" className="px-1.5 py-2 text-right font-medium sm:px-3">Tokens</th>
            <th scope="col" className="px-1.5 py-2 text-right font-medium sm:px-3">Cost</th>
            <th scope="col" className="px-3 py-2 text-right font-medium sm:px-4">{reference}</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
          {[...rows].sort(byCost).map((row, i) => (
            <tr key={i}>
              <th scope="row" className="whitespace-nowrap px-3 py-2 text-left font-normal sm:px-4">{label(row)}</th>
              <td className={number}>{formatNumber(count.value(row))}</td>
              <td className={number}>{formatNumber(row.input_tokens + row.output_tokens)}</td>
              <td className={`${number} font-medium`}>{formatCost(row.cost_usd)}</td>
              <td className="tabular px-3 py-2 text-right sm:px-4 text-slate-600 dark:text-slate-400">{formatCost(row.reference_cost_usd)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Spend() {
  const [window, setWindow] = useState<StatsWindow>('today')
  const period = PERIODS.find(p => p.window === window) ?? PERIODS[0]
  const stats = useQuery({ queryKey: ['stats', window], queryFn: () => api.stats(window), refetchInterval: 5000 })

  const data = stats.data
  const totals = data?.totals
  const savings = data?.estimated_savings
  const reference = savings ? `At ${savings.reference_model} price` : 'Reference price'
  const models = data?.by_model.filter(m => m.successes > 0 || m.cost_usd > 0) ?? []

  return (
    <>
      <PageHeader title="Spend" subtitle="What each team and model has cost. Today starts at midnight UTC, when budgets reset."
        actions={
          <div role="group" aria-label="Time period" className="inline-flex rounded-md ring-1 ring-inset ring-slate-300 dark:ring-slate-600">
            {PERIODS.map(p => (
              <button key={p.window} type="button" aria-pressed={p.window === window} onClick={() => setWindow(p.window)}
                className={`px-3 py-1.5 text-sm font-medium first:rounded-l-md last:rounded-r-md ${p.window === window ? 'bg-accent-700 text-white' : 'bg-white hover:bg-slate-50 dark:bg-slate-800 dark:hover:bg-slate-700'}`}>
                {p.label}
              </button>
            ))}
          </div>
        } />

      <div className="space-y-5">
        {stats.isLoading ? <Loading label="Loading spend" /> : stats.error && !data ? (
          <ErrorState error={stats.error} onRetry={() => stats.refetch()} />
        ) : data && totals && (
          <>
            <dl className="grid gap-3 sm:grid-cols-3">
              <Tile label={period.spent} value={formatCost(totals.cost_usd)}
                hint={totals.cost_usd === 0 && totals.successes > 0 ? 'Local models are free' : undefined} />
              <Tile label="Tokens" value={formatNumber(totals.input_tokens + totals.output_tokens)}
                hint={`${formatNumber(totals.input_tokens)} in, ${formatNumber(totals.output_tokens)} out`} />
              {savings && <Tile label={`${reference} (estimate)`} value={formatCost(savings.would_have_cost_usd)}
                hint={savings.saved_usd > 0 ? `${formatCost(savings.saved_usd)} more than you paid` : undefined} />}
            </dl>

            {totals.requests === 0 ? (
              <EmptyState title="No requests in this period">Send some from the <Link to="/playground" className="underline">Playground</Link>.</EmptyState>
            ) : (
              <>
                <Card title="By team">
                  <Breakdown caption="Spend by team" name="Team" rows={data.by_team} reference={reference}
                    count={{ title: 'Requests', value: r => r.requests }}
                    label={r => <Link to={`/requests?team=${encodeURIComponent(r.team_id)}`} className="text-accent-700 underline dark:text-accent-500"><Mono>{r.team_id}</Mono></Link>} />
                </Card>
                <Card title="By model">
                  {models.length === 0 ? <p className="text-sm text-slate-600 dark:text-slate-400">No model has answered in this period.</p> : (
                    <Breakdown caption="Spend by model" name="Model" rows={models} reference={reference}
                      count={{ title: 'Answered', value: r => r.successes }}
                      label={r => <Mono>{r.provider}/{r.model}</Mono>} />
                  )}
                </Card>
                {savings && <p className="text-xs text-slate-600 dark:text-slate-400">
                  The {savings.reference_model} figures are an estimate from an assumed price per token, set with the REFERENCE_ settings. Request history is kept for 30 days.
                </p>}
              </>
            )}
          </>
        )}
      </div>
    </>
  )
}
