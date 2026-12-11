import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { api, ApiError } from '../api/client'
import type { Attempt, RequestRecord } from '../api/types'
import { AttemptBadge, OutcomeBadge } from '../components/badges'
import { ArrowIcon, BoltIcon } from '../components/icons'
import { Badge, Card, CopyButton, ErrorState, Loading, Mono, PageHeader } from '../components/ui'
import { answeredBy } from '../lib/request'
import { formatCost, formatDateTime, formatMs, formatNumber } from '../lib/format'

/** One plain sentence that says what happened, for someone new to the project. */
export function summarize(r: RequestRecord): string {
  const served = r.attempts.find(a => a.outcome === 'success')
  const failedBefore = r.attempts.filter(a => a.outcome !== 'success' && (!served || r.attempts.indexOf(a) < r.attempts.indexOf(served)))
  if (r.outcome === 'success' && served) {
    if (!r.served_by_fallback) return `Answered by ${served.model}, the first choice for the "${r.tier}" tier.`
    const first = failedBefore[0]
    const why = first?.outcome === 'skipped'
      ? `${first.model} was being skipped because its circuit breaker was open`
      : `${first?.model ?? 'the first choice'} failed`
    return `${why}, so the gateway fell back to ${served.model}, which answered.`
  }
  switch (r.outcome) {
    case 'rate_limited': return 'Turned away before reaching any model: the team was over its rate limit.'
    case 'budget_exceeded': return 'Turned away before reaching any model: the team had used up its daily budget.'
    case 'bad_request': return 'A model rejected this request as invalid. That says nothing about the model\'s health, so no fallback was tried.'
    case 'cancelled': return 'The caller hung up before the answer finished.'
    case 'error':
      return r.attempts.length
        ? `Every model for the "${r.tier}" tier failed or was skipped, so the gateway had nobody to answer.`
        : 'The gateway could not process this request.'
    default: return ''
  }
}

function Step({ attempt, index, last }: { attempt: Attempt; index: number; last: boolean }) {
  const dot = { success: 'bg-emerald-600', failed: 'bg-rose-600', skipped: 'bg-slate-400' }[attempt.outcome]
  return (
    <li className="relative flex gap-3 pb-5 last:pb-0">
      {!last && <span aria-hidden className="absolute left-[0.6rem] top-6 h-[calc(100%-1.25rem)] w-px bg-slate-300 dark:bg-slate-700" />}
      <span aria-hidden className={`mt-1.5 h-[1.2rem] w-[1.2rem] shrink-0 rounded-full ring-4 ring-white dark:ring-slate-900 ${dot}`} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-xs text-slate-600 dark:text-slate-400">Step {index + 1}</span>
          <Mono className="font-medium">{attempt.provider}/{attempt.model}</Mono>
          <AttemptBadge outcome={attempt.outcome} />
          {attempt.outcome !== 'skipped' && <span className="tabular text-sm text-slate-600 dark:text-slate-400">{formatMs(attempt.duration_ms)}</span>}
        </div>
        {attempt.error && <p className="mt-0.5 break-words text-sm text-slate-700 dark:text-slate-300">{attempt.error}</p>}
      </div>
    </li>
  )
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs text-slate-600 dark:text-slate-400">{label}</dt>
      <dd className="tabular mt-0.5 text-sm">{children}</dd>
    </div>
  )
}

export function RequestDetail() {
  const { id = '' } = useParams()
  const { data: r, error, isLoading, refetch } = useQuery({ queryKey: ['request', id], queryFn: () => api.request(id) })

  if (isLoading) return <Loading label="Loading request" />
  if (error instanceof ApiError && error.status === 404) {
    return (
      <>
        <PageHeader title="Request not found" subtitle="It may be older than the history kept, or belong to another team." />
        <Link to="/requests" className="text-accent-700 underline dark:text-accent-500">Back to requests</Link>
      </>
    )
  }
  if (error || !r) return <ErrorState error={error} onRetry={() => void refetch()} />

  return (
    <>
      <p className="mb-2 text-sm"><Link to="/requests" className="inline-flex items-center gap-1 text-accent-700 underline dark:text-accent-500"><ArrowIcon className="rotate-180" width={14} height={14} />All requests</Link></p>
      <PageHeader title="Request" subtitle={<span className="flex flex-wrap items-center gap-2"><Mono>{r.id}</Mono><CopyButton text={r.id} /></span>}
        actions={<><OutcomeBadge outcome={r.outcome} />{r.served_by_fallback && <Badge tone="info" icon={<BoltIcon width={12} height={12} />}>Served by fallback</Badge>}</>} />

      <div className="space-y-4">
        <Card title="What happened">
          <p className="mb-4 text-sm">{summarize(r)}</p>
          {r.attempts.length > 0 ? (
            <ol aria-label="Models tried, in order">
              {r.attempts.map((a, i) => <Step key={i} attempt={a} index={i} last={i === r.attempts.length - 1} />)}
            </ol>
          ) : (
            <p className="text-sm text-slate-600 dark:text-slate-400">No model was tried.</p>
          )}
          {r.stream && r.attempts.some(a => a.outcome === 'success') && (
            <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">For streamed answers the served step's time is the wait for the first token.</p>
          )}
        </Card>

        {r.error && (
          <Card title="Error">
            <p role="alert" className="break-words text-sm text-rose-800 dark:text-rose-300">{r.error}</p>
          </Card>
        )}

        <Card title="Details">
          <dl className="grid grid-cols-2 gap-x-4 gap-y-4 sm:grid-cols-4">
            <Fact label="Time">{formatDateTime(r.created_at)}</Fact>
            <Fact label="Team">{r.team_id}</Fact>
            <Fact label="Tier asked for">{r.tier}</Fact>
            <Fact label="HTTP status">{r.status_code}</Fact>
            <Fact label="Answered by">{answeredBy(r) ? <Mono>{r.provider}/{r.model}</Mono> : r.outcome === 'error' && r.attempts.length ? 'No model answered' : '–'}</Fact>
            <Fact label="Total time">{formatMs(r.latency_ms)}</Fact>
            <Fact label="Time to first token">{r.stream ? formatMs(r.first_token_ms) : 'not streamed'}</Fact>
            <Fact label="Cost">{formatCost(r.cost_usd)}</Fact>
            <Fact label="Tokens in">{formatNumber(r.input_tokens)}</Fact>
            <Fact label="Tokens out">{formatNumber(r.output_tokens)}</Fact>
            <Fact label="Mode">{r.stream ? 'Streamed' : 'Single response'}</Fact>
            <Fact label="Token counts">{r.tokens_estimated ? 'Estimated' : 'Reported by the model'}</Fact>
          </dl>
          <p className="mt-4 text-xs text-slate-600 dark:text-slate-400">The gateway never stores prompts or answers, only this record.</p>
        </Card>
      </div>
    </>
  )
}
